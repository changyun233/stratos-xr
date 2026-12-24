#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
root=$PWD
toolchain=${XR_BRIDGE_TOOLCHAIN:-$root/build/fibers/toolchain/bin}
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

echo "=== 1. Build stratos_xr.dll + stratos_xr.so + stratos_xr.json ==="
bash scripts/build-stratos-xr-bridge.sh

echo "=== 2. Verify PE Wine builtin stamp @64, COFF-ARM64EC, and Android ELF64 ==="
dll="$root/build/xr-bridge/aarch64-windows/stratos_xr.dll"
so="$root/build/xr-bridge/aarch64-unix/stratos_xr.so"
printf 'Wine builtin DLL\0' | cmp -n 17 -i 0:64 - "$dll"
"$toolchain/llvm-readobj" --file-header "$dll" | grep -F 'IMAGE_FILE_MACHINE_ARM64EC (0xA641)'
"$toolchain/llvm-readobj" --coff-exports "$dll" | grep -F 'xrNegotiateLoaderRuntimeInterface'
"$toolchain/llvm-readobj" --coff-exports "$dll" | grep -F 'xrGetInstanceProcAddr'
file "$so" | grep -F 'ARM aarch64'

echo "=== 3. Cross-ABI _Static_assert check (LP64 host + LLP64 ARM64EC + Bionic LP64) ==="
clang -std=c11 -Wall -Wextra -Werror -Ibridge -fsyntax-only -x c - <<< '#include "stratos_xr_bridge.h"'
"$toolchain/arm64ec-w64-mingw32-clang" -std=c11 -Wall -Wextra -Werror -Ibridge -fsyntax-only -x c - <<< '#include "stratos_xr_bridge.h"'
build/android-sdk/ndk/27.0.12077973/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android28-clang \
    -std=c11 -Wall -Wextra -Werror -Ibridge -fsyntax-only -x c - <<< '#include "stratos_xr_bridge.h"'

echo "=== 4. Host end-to-end AF_UNIX SOCK_SEQPACKET + gaze seqlock + 8-frame release_sync_fd test ==="
cat > "$work/e2e_test.c" <<'EOF'
#define _GNU_SOURCE
#include <assert.h>
#include <math.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/eventfd.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

#include "stratos_xr_bridge.h"

/* Include host-test mode runtime & unixlib directly */
#include "stratos_xr_pe.c"
#ifndef XR_TYPE_VIEW_LOCATE_INFO
#define XR_TYPE_VIEW_LOCATE_INFO 6
#endif
#ifndef XR_TYPE_COMPOSITION_LAYER_PROJECTION_VIEW
#define XR_TYPE_COMPOSITION_LAYER_PROJECTION_VIEW 48
#endif

extern void stratos_xr_test_set_socket(const char *name);

struct mock_host_args {
    char sock_path[104];
    int shm_fd;
    struct stratos_xr_gaze_shm *shm;
    uint32_t rmax;
    uint32_t hello_flags;
    uint32_t buffers_seen;
    uint32_t frames_seen;
    uint32_t depth_frames_seen;
    pthread_barrier_t step;
};

static void *mock_host_thread(void *arg) {
    struct mock_host_args *ha = (struct mock_host_args *)arg;
    int lfd = socket(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0);
    assert(lfd >= 0);
    struct sockaddr_un addr = { .sun_family = AF_UNIX };
    strncpy(addr.sun_path, ha->sock_path, sizeof(addr.sun_path) - 1);
    addr.sun_path[0] = 0;
    assert(bind(lfd, (struct sockaddr *)&addr,
                offsetof(struct sockaddr_un, sun_path) + strlen(ha->sock_path)) == 0);
    assert(listen(lfd, 1) == 0);

    pthread_barrier_wait(&ha->step);
    int cfd = accept(lfd, NULL, NULL);
    assert(cfd >= 0);

    /* 1. Receive HELLO */
    struct wxr_v3_hello hi;
    assert(recv(cfd, &hi, sizeof(hi), 0) == (ssize_t)sizeof(hi));
    assert(hi.hdr.type == WXR_DIRECT_V3_HELLO && hi.hdr.version == WXR_DIRECT_V3_VERSION);
    ha->hello_flags = hi.flags;

    /* 2. Send WELCOME + gaze shm fd via SCM_RIGHTS */
    struct wxr_v3_welcome wc;
    memset(&wc, 0, sizeof(wc));
    wc.hdr.type = WXR_DIRECT_V3_WELCOME;
    wc.hdr.version = WXR_DIRECT_V3_VERSION;
    wc.has_gaze_shm = 1u;
    wc.display_width = 3840u;
    wc.display_height = 3552u;
    char cbuf[CMSG_SPACE(sizeof(int))];
    memset(cbuf, 0, sizeof(cbuf));
    struct iovec iov = { .iov_base = &wc, .iov_len = sizeof(wc) };
    struct msghdr mh = { .msg_iov = &iov, .msg_iovlen = 1, .msg_control = cbuf, .msg_controllen = sizeof(cbuf) };
    struct cmsghdr *cm = CMSG_FIRSTHDR(&mh);
    cm->cmsg_level = SOL_SOCKET; cm->cmsg_type = SCM_RIGHTS; cm->cmsg_len = CMSG_LEN(sizeof(int));
    memcpy(CMSG_DATA(cm), &ha->shm_fd, sizeof(int));
    assert(sendmsg(cfd, &mh, 0) == (ssize_t)sizeof(wc));

    /* 3. Exercise delayed and out-of-order releases on a real seqpacket socket. */
    struct wxr_v3_release deferred = { 0 };
    for (;;) {
        uint8_t buf[1024];
        ssize_t n = recv(cfd, buf, sizeof(buf), 0);
        if (n <= 0) break;
        struct wxr_v3_msg_hdr *hdr = (struct wxr_v3_msg_hdr *)buf;
        if (hdr->type == WXR_DIRECT_V3_BUFFER) {
            assert(n == (ssize_t)sizeof(struct wxr_v3_buffer));
            ha->buffers_seen++;
        } else if (hdr->type == WXR_DIRECT_V3_FRAME) {
            assert(n == (ssize_t)sizeof(struct wxr_v3_frame));
            struct wxr_v3_frame *fr = (struct wxr_v3_frame *)buf;
            assert(fr->view_count == 4u);
            assert(fr->views[0].has_depth == 1u);
            assert((fr->views[0].reserved & 0xFFFFu) == 960u);
            assert(((fr->views[0].reserved >> 16) & 0xFFFFu) == 888u);
            assert((fr->views[2].reserved & 0xFFFFu) == 1440u);
            assert(((fr->views[2].reserved >> 16) & 0xFFFFu) == 1440u);
            assert(fabsf(fr->views[0].near_z - 0.1f) < 1e-4f);
            assert(fabsf(fr->views[0].far_z - 10000.0f) < 1e-2f);
            ha->frames_seen++;
            ha->depth_frames_seen++;

            /* Hold frame 1 until the client has tried to reuse ring 0. */
            if (fr->frame_id == 1) pthread_barrier_wait(&ha->step);
            struct wxr_v3_release rel;
            memset(&rel, 0, sizeof(rel));
            rel.hdr.type = WXR_DIRECT_V3_RELEASE;
            rel.hdr.version = WXR_DIRECT_V3_VERSION;
            rel.hdr.payload_size = sizeof(rel) - sizeof(rel.hdr);
            rel.frame_id = fr->frame_id;
            rel.ring_index = fr->ring_index;
            if (fr->frame_id == ha->rmax + 1u) {
                deferred = rel;
                continue;
            }
            int efd = eventfd(fr->frame_id != 1, EFD_CLOEXEC | EFD_NONBLOCK);
            assert(efd >= 0);
            rel.has_sync_fd = 1u;
            iov.iov_base = &rel; iov.iov_len = sizeof(rel);
            mh.msg_control = cbuf; mh.msg_controllen = sizeof(cbuf);
            cm = CMSG_FIRSTHDR(&mh);
            cm->cmsg_level = SOL_SOCKET; cm->cmsg_type = SCM_RIGHTS; cm->cmsg_len = CMSG_LEN(sizeof(int));
            memcpy(CMSG_DATA(cm), &efd, sizeof(int));
            assert(sendmsg(cfd, &mh, 0) == (ssize_t)sizeof(rel));
            if (fr->frame_id == 1) {
                pthread_barrier_wait(&ha->step);
                pthread_barrier_wait(&ha->step);
                assert(eventfd_write(efd, 1) == 0);
            }
            close(efd);
            if (fr->frame_id == ha->rmax + 2u) {
                /* Previous frame was dropped without GPU reads, no release fence needed. */
                assert(send(cfd, &deferred, sizeof(deferred), 0) == sizeof(deferred));
            }
        }
    }
    close(cfd);
    close(lfd);
    return NULL;
}

int main(void) {
    struct mock_host_args ha;
    memset(&ha, 0, sizeof(ha));
    const char *tr_env = getenv("STRATOS_XR_TRIPLE_RING");
    uint32_t rmax = (tr_env && atoi(tr_env) == 1) ? 3u : 2u;
    ha.rmax = rmax;
    snprintf(ha.sock_path, sizeof(ha.sock_path), "@sxr-e2e-%d", (int)getpid());
    ha.shm_fd = memfd_create("sxr_gaze_test", MFD_CLOEXEC);
    assert(ha.shm_fd >= 0);
    assert(ftruncate(ha.shm_fd, sizeof(struct stratos_xr_gaze_shm)) == 0);
    ha.shm = mmap(NULL, sizeof(struct stratos_xr_gaze_shm), PROT_READ | PROT_WRITE, MAP_SHARED, ha.shm_fd, 0);
    assert(ha.shm != MAP_FAILED);

    /* Publish +15 deg yaw right gaze quaternion in seqlock shm */
    struct stratos_xr_gaze_shm w;
    memset(&w, 0, sizeof(w));
    w.gaze_valid = 1u;
    w.session_active = 1u;
    w.refresh_hz_x100 = 9000u;
    float half_ang = -0.5f * 0.26179939f; /* -15 deg yaw around Y -> +X ray */
    w.gaze_orientation[1] = sinf(half_ang);
    w.gaze_orientation[3] = cosf(half_ang);
    w.head_orientation[3] = 1.0f;
    w.ipd_meters = 0.064f;
    stratos_gaze_shm_write(ha.shm, &w);

    assert(pthread_barrier_init(&ha.step, NULL, 2) == 0);
    pthread_t th;
    assert(pthread_create(&th, NULL, mock_host_thread, &ha) == 0);
    pthread_barrier_wait(&ha.step);

    /* 1. Negotiate runtime */
    XrNegotiateLoaderInfo li = { 0 };
    XrNegotiateRuntimeRequest rr = { 0 };
    assert(xrNegotiateLoaderRuntimeInterface(&li, &rr) == XR_SUCCESS);
    assert(rr.getInstanceProcAddr != NULL);

    XrInstance inst = 0;
    PFN_xrVoidFunction fn = NULL;
    assert(rr.getInstanceProcAddr(0, "xrCreateInstance", &fn) == XR_SUCCESS);
    assert(((XrResult (*)(const void *, XrInstance *))fn)(NULL, &inst) == XR_SUCCESS);

    /* Verify advertised extensions include QUAD_VIEWS, EYE_GAZE, DEPTH, D3D12 */
    uint32_t ec = 0;
    assert(sxr_EnumerateInstanceExtensionProperties(NULL, 0, &ec, NULL) == XR_SUCCESS);
    XrExtensionProperties eps[8];
    assert(sxr_EnumerateInstanceExtensionProperties(NULL, 8, &ec, eps) == XR_SUCCESS);
    int saw_quad = 0, saw_gaze = 0, saw_depth = 0, saw_d3d12 = 0;
    for (uint32_t i = 0; i < ec; i++) {
        if (!strcmp(eps[i].extensionName, "XR_VARJO_quad_views")) saw_quad = 1;
        if (!strcmp(eps[i].extensionName, "XR_EXT_eye_gaze_interaction")) saw_gaze = 1;
        if (!strcmp(eps[i].extensionName, "XR_KHR_composition_layer_depth")) saw_depth = 1;
        if (!strcmp(eps[i].extensionName, "XR_KHR_D3D12_enable")) saw_d3d12 = 1;
    }
    assert(saw_quad && saw_gaze && saw_depth && saw_d3d12);

    /* 2. Enumerate PRIMARY_QUAD_VARJO views (960x888x2 + 1440x1440x2) */
    uint32_t vc = 0;
    XrViewConfigurationView vcv[4];
    assert(sxr_EnumerateViewConfigurationViews(inst, 1, XR_VIEW_CONFIGURATION_TYPE_PRIMARY_QUAD_VARJO, 4, &vc, vcv) == XR_SUCCESS);
    assert(vc == 4 && vcv[0].recommendedImageRectWidth == 960 && vcv[2].recommendedImageRectWidth == 1440);

    /* 3. Create session over SOCK_SEQPACKET */
    stratos_xr_test_set_socket(ha.sock_path);
    XrGraphicsBindingD3D12KHR bind = { .type = XR_TYPE_GRAPHICS_BINDING_D3D12_KHR };
    XrSessionCreateInfo sci = { .type = XR_TYPE_SESSION_CREATE_INFO, .next = &bind, .systemId = 1 };
    XrSession sess = 0;
    assert(sxr_CreateSession(inst, &sci, &sess) == XR_SUCCESS);

    /* 4. Enumerate & create Color (DXGI 29) & MSFS Depth (DXGI 20 = D32_FLOAT_S8X24_UINT) swapchains */
    uint32_t fmt_count = 0;
    int64_t fmts[16];
    assert(sxr_EnumerateSwapchainFormats(sess, 0, &fmt_count, NULL) == XR_SUCCESS);
    assert(sxr_EnumerateSwapchainFormats(sess, 16, &fmt_count, fmts) == XR_SUCCESS);
    int saw_d32s8 = 0, saw_d32f = 0, saw_d24s8 = 0;
    for (uint32_t i = 0; i < fmt_count; i++) {
        if (fmts[i] == DXGI_FORMAT_D32_FLOAT_S8X24_UINT) saw_d32s8 = 1;
        if (fmts[i] == DXGI_FORMAT_D32_FLOAT) saw_d32f = 1;
        if (fmts[i] == DXGI_FORMAT_D24_UNORM_S8_UINT) saw_d24s8 = 1;
    }
    assert(saw_d32s8 && saw_d32f && saw_d24s8);

    XrSwapchainCreateInfo cinfo = { .width = 1440, .height = 1440, .format = DXGI_FORMAT_R8G8B8A8_UNORM_SRGB, .arraySize = 2 };
    XrSwapchainCreateInfo dinfo = { .width = 1440, .height = 1440, .format = DXGI_FORMAT_D32_FLOAT_S8X24_UINT, .arraySize = 2 };
    XrSwapchain csw = 0, dsw = 0;
    assert(sxr_CreateSwapchain(sess, &cinfo, &csw) == XR_SUCCESS);
    assert(sxr_CreateSwapchain(sess, &dinfo, &dsw) == XR_SUCCESS);

    /* 4b. Verify XR_EXT_eye_gaze_interaction Action + ActionSpace tracking */
    XrActionSet aset = 0;
    XrAction gaze_act = 0;
    assert(sxr_CreateActionSet(inst, NULL, &aset) == XR_SUCCESS);
    assert(sxr_CreateAction(aset, NULL, &gaze_act) == XR_SUCCESS);
    XrPath prof_path = 0, gaze_path = 0;
    assert(sxr_StringToPath(inst, "/interaction_profiles/ext/eye_gaze_interaction", &prof_path) == XR_SUCCESS);
    assert(sxr_StringToPath(inst, "/user/eyes_ext/input/gaze_ext/pose", &gaze_path) == XR_SUCCESS);
    XrActionSuggestedBinding sb = { .action = gaze_act, .binding = gaze_path };
    XrInteractionProfileSuggestedBinding ipsb = {
        .type = 51, .interactionProfile = prof_path, .countSuggestedBindings = 1, .suggestedBindings = &sb
    };
    assert(sxr_SuggestInteractionProfileBindings(inst, &ipsb) == XR_SUCCESS);
    XrSpace local_sp = 0, gaze_sp = 0;
    XrReferenceSpaceCreateInfo rsci = { .referenceSpaceType = XR_REFERENCE_SPACE_TYPE_LOCAL,
                                        .poseInReferenceSpace.orientation.w = 1.0f };
    assert(sxr_CreateReferenceSpace(sess, &rsci, &local_sp) == XR_SUCCESS);
    XrActionSpaceCreateInfo asci = { .action = gaze_act, .poseInActionSpace.orientation.w = 1.0f };
    assert(sxr_CreateActionSpace(sess, &asci, &gaze_sp) == XR_SUCCESS);

    /* Sync gaze shm via WaitFrame first so last_head is initialized */
    XrFrameState fst = { .type = XR_TYPE_FRAME_STATE };
    assert(sxr_WaitFrame(sess, NULL, &fst) == XR_SUCCESS);

    XrActionStateGetInfo asgi = { .action = gaze_act };
    XrActionStatePose asp = { 0 };
    assert(sxr_GetActionStatePose(sess, &asgi, &asp) == XR_SUCCESS);
    assert(asp.isActive == XR_TRUE);
    XrEyeGazeSampleTimeEXT gst = { .type = XR_TYPE_EYE_GAZE_SAMPLE_TIME_EXT };
    XrSpaceLocation gloc = { .type = XR_TYPE_SPACE_LOCATION, .next = &gst };
    assert(sxr_LocateSpace(gaze_sp, local_sp, 12345678LL, &gloc) == XR_SUCCESS);
    assert((gloc.locationFlags & (XR_SPACE_LOCATION_ORIENTATION_VALID_BIT | XR_SPACE_LOCATION_ORIENTATION_TRACKED_BIT)) != 0);
    assert(fabsf(gloc.pose.orientation.y - sinf(half_ang)) < 1e-4f);
    assert(gst.time > 0);

    /* 5. LocateViews with live +15 deg gaze shift */
    XrViewLocateInfo vli = { .type = XR_TYPE_VIEW_LOCATE_INFO, .viewConfigurationType = XR_VIEW_CONFIGURATION_TYPE_PRIMARY_QUAD_VARJO };
    XrViewState vst = { .type = XR_TYPE_VIEW_STATE };
    XrView views[4];
    assert(sxr_LocateViews(sess, &vli, &vst, 4, &vc, views) == XR_SUCCESS);
    assert(vc == 4);
    float foveal_center = 0.5f * (views[2].fov.angleLeft + views[2].fov.angleRight);
    assert(foveal_center > 0.24f && foveal_center < 0.28f); /* ~+15 deg = 0.2618 rad */

    /* 6. Submit 8 frames with DepthInfoKHR + release_sync_fd recycling */
    XrSwapchainImageWaitInfo wait = { .timeout = 500000000 };
    for (int f = 0; f < 8; f++) {
        uint32_t ci = 0, di = 0;
        assert(sxr_AcquireSwapchainImage(csw, NULL, &ci) == XR_SUCCESS);
        assert(ci == ((uint32_t)f % rmax));
        if (f == (int)rmax) {
            XrSwapchainImageWaitInfo probe = { .timeout = 0 };
            assert(sxr_WaitSwapchainImage(csw, &probe) == XR_TIMEOUT_EXPIRED);
            pthread_barrier_wait(&ha.step);
            pthread_barrier_wait(&ha.step);
            probe.timeout = 1000000;
            assert(sxr_WaitSwapchainImage(csw, &probe) == XR_TIMEOUT_EXPIRED);
            assert(sxr_WaitSwapchainImage(csw, &probe) == XR_TIMEOUT_EXPIRED);
            pthread_barrier_wait(&ha.step);
        }
        assert(sxr_WaitSwapchainImage(csw, &wait) == XR_SUCCESS);
        assert(sxr_AcquireSwapchainImage(dsw, NULL, &di) == XR_SUCCESS);
        assert(sxr_WaitSwapchainImage(dsw, &wait) == XR_SUCCESS);

        XrCompositionLayerDepthInfoKHR depths[4];
        XrCompositionLayerProjectionView pviews[4];
        for (int v = 0; v < 4; v++) {
            memset(&depths[v], 0, sizeof(depths[v]));
            depths[v].type = XR_TYPE_COMPOSITION_LAYER_DEPTH_INFO_KHR;
            depths[v].subImage.swapchain = dsw;
            depths[v].subImage.imageArrayIndex = (uint32_t)(v & 1);
            depths[v].subImage.imageRect.extent.width = (v < 2) ? 960 : 1440;
            depths[v].subImage.imageRect.extent.height = (v < 2) ? 888 : 1440;
            depths[v].minDepth = 0.0f; depths[v].maxDepth = 1.0f;
            depths[v].nearZ = 0.1f; depths[v].farZ = 10000.0f;

            memset(&pviews[v], 0, sizeof(pviews[v]));
            pviews[v].type = XR_TYPE_COMPOSITION_LAYER_PROJECTION_VIEW;
            pviews[v].next = &depths[v];
            pviews[v].pose = views[v].pose;
            pviews[v].fov = views[v].fov;
            pviews[v].subImage.swapchain = csw;
            pviews[v].subImage.imageArrayIndex = (uint32_t)(v & 1);
            pviews[v].subImage.imageRect.extent.width = (v < 2) ? 960 : 1440;
            pviews[v].subImage.imageRect.extent.height = (v < 2) ? 888 : 1440;
        }
        XrCompositionLayerProjection proj = {
            .type = XR_TYPE_COMPOSITION_LAYER_PROJECTION,
            .space = 1,
            .viewCount = 4,
            .views = pviews,
        };
        const XrCompositionLayerBaseHeader *layers[] = { (const XrCompositionLayerBaseHeader *)&proj };
        XrFrameEndInfo fei = {
            .type = XR_TYPE_FRAME_END_INFO,
            .displayTime = 1000000LL * (f + 1),
            .layerCount = 1,
            .layers = layers,
        };
        assert(sxr_EndFrame(sess, &fei) == XR_SUCCESS);
    }
    for (uint32_t r = 0; r < rmax; r++) {
        struct sxr_wait_ring_params wp = { .ring_index = r, .timeout_ms = 500 };
        assert(unix_call(STRATOS_XR_OP_WAIT_RING, &wp) == 0 && !wp.out_status);
    }

    assert(sxr_DestroySession(sess) == XR_SUCCESS);
    assert(sxr_DestroyInstance(inst) == XR_SUCCESS);
    pthread_join(th, NULL);
    pthread_barrier_destroy(&ha.step);
    munmap(ha.shm, sizeof(struct stratos_xr_gaze_shm));
    close(ha.shm_fd);

    if (rmax == 3u) assert((ha.hello_flags & WXR_HELLO_FLAG_TRIPLE_RING) != 0);
    else assert((ha.hello_flags & WXR_HELLO_FLAG_TRIPLE_RING) == 0);
    assert(ha.buffers_seen == 4u * rmax); /* 2 swapchains * rmax ring * 2 array layers */
    assert(ha.frames_seen == 8u);
    assert(ha.depth_frames_seen == 8u);
    printf("STRATOS_XR_E2E=PASS ring=%u buffers=%u frames=%u depth_frames=%u foveal_center=%.4f\n",
           rmax, ha.buffers_seen, ha.frames_seen, ha.depth_frames_seen, foveal_center);
    return 0;
}
EOF

echo "  -> -O2 (2-ring + 3-ring)"
clang -std=c11 -O2 -Wall -Wextra -Werror -DSTRATOS_XR_HOST_TEST -Ibridge \
    bridge/stratos_xr_unix.c "$work/e2e_test.c" -lm -lpthread -o "$work/e2e_o2"
(cd "$work" && ./e2e_o2 && STRATOS_XR_TRIPLE_RING=1 ./e2e_o2)

echo "  -> ASan+UBSan (2-ring + 3-ring)"
clang -std=c11 -O1 -g -fsanitize=address,undefined -fno-omit-frame-pointer \
    -Wall -Wextra -Werror -DSTRATOS_XR_HOST_TEST -Ibridge \
    bridge/stratos_xr_unix.c "$work/e2e_test.c" -lm -lpthread -o "$work/e2e_asan"
(cd "$work" && ASAN_OPTIONS=detect_leaks=1 ./e2e_asan && STRATOS_XR_TRIPLE_RING=1 ASAN_OPTIONS=detect_leaks=1 ./e2e_asan)

if [[ ${STRATOS_TEST_ANDROID:-0} == 1 ]]; then
    echo "=== Android Bionic IPC test (mock compositor, no Wine or GPU) ==="
    # memfd_create in the test harness requires API 30. The unixlib targets 28.
    build/android-sdk/ndk/27.0.12077973/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android30-clang \
        -std=c11 -O2 -Wall -Wextra -Werror -DSTRATOS_XR_HOST_TEST -Ibridge \
        bridge/stratos_xr_unix.c "$work/e2e_test.c" -lm -o "$work/e2e_android"
    remote=$(adb shell mktemp -d /data/local/tmp/stratos-ipc.XXXXXXXX | tr -d '\r')
    [[ $remote =~ ^/data/local/tmp/stratos-ipc[.][a-zA-Z0-9]{8}$ ]]
    trap 'adb shell "cd $remote && rm -f e2e_android && cd .. && rmdir $remote"; rm -rf "$work"' EXIT
    adb push "$work/e2e_android" "$remote/e2e_android"
    adb shell "cd $remote && chmod 700 e2e_android && timeout 10 ./e2e_android"
fi
echo "ALL STRATOS_XR BRIDGE CHECKS PASSED"
