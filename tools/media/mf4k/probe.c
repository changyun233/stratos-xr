/* Private MFReadWrite probe for the generated 4K AVC fixture. */
#define COBJMACROS
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <mfapi.h>
#include <mfidl.h>
#include <mferror.h>
#include <mfreadwrite.h>
#include <mftransform.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { WIDTH = 3840, HEIGHT = 2160, FRAMES = 180 };
#define TRY(op) do { step = #op; hr = (op); if (FAILED(hr)) goto done; } while (0)
#define CHECK(x) do { step = #x; if (!(x)) { hr = E_FAIL; goto done; } } while (0)

static const char *format_name(const GUID *guid)
{
    if (IsEqualGUID(guid, &MFVideoFormat_NV12)) return "NV12";
    if (IsEqualGUID(guid, &MFVideoFormat_I420)) return "I420";
    if (IsEqualGUID(guid, &MFVideoFormat_IYUV)) return "IYUV";
    if (IsEqualGUID(guid, &MFVideoFormat_YV12)) return "YV12";
    if (IsEqualGUID(guid, &MFVideoFormat_H264)) return "H264";
    return "other";
}

static void print_type(const char *stage, unsigned index, const char *side, IMFMediaType *type)
{
    GUID subtype = {0};
    UINT64 size = 0;
    static const struct { const char *name; const GUID *guid; } fields[] = {
        {"stride", &MF_MT_DEFAULT_STRIDE}, {"interlace", &MF_MT_INTERLACE_MODE},
        {"range", &MF_MT_VIDEO_NOMINAL_RANGE}, {"matrix", &MF_MT_YUV_MATRIX},
        {"primaries", &MF_MT_VIDEO_PRIMARIES}, {"transfer", &MF_MT_TRANSFER_FUNCTION},
        {"chroma", &MF_MT_VIDEO_CHROMA_SITING}
    };
    IMFMediaType_GetGUID(type, &MF_MT_SUBTYPE, &subtype);
    IMFMediaType_GetUINT64(type, &MF_MT_FRAME_SIZE, &size);
    printf("media-type stage=%s index=%u side=%s format=%s subtype=%08lx size=%ux%u",
            stage, index, side, format_name(&subtype), subtype.Data1, (UINT)(size >> 32), (UINT)size);
    for (unsigned i = 0; i < sizeof(fields)/sizeof(fields[0]); i++) {
        UINT32 value;
        if (SUCCEEDED(IMFMediaType_GetUINT32(type, fields[i].guid, &value)))
            printf(" %s=%ld", fields[i].name, (LONG)value);
    }
    putchar('\n');
}

static HRESULT report_mfts(IMFSourceReader *reader)
{
    IMFSourceReaderEx *extended = NULL;
    HRESULT hr = IMFSourceReader_QueryInterface(reader, &IID_IMFSourceReaderEx, (void **)&extended);
    if (FAILED(hr)) return hr;
    for (unsigned index = 0; ; index++) {
        IMFTransform *transform = NULL;
        IMFMediaType *input = NULL, *output = NULL;
        GUID category;
        hr = IMFSourceReaderEx_GetTransformForStream(extended, MF_SOURCE_READER_FIRST_VIDEO_STREAM,
                                                     index, &category, &transform);
        if (hr == MF_E_INVALIDINDEX) { printf("visible-mfts=%u\n",index); hr = S_OK; break; }
        if (FAILED(hr)) break;
        const char *stage = IsEqualGUID(&category, &MFT_CATEGORY_VIDEO_DECODER) ? "decoder" :
                            IsEqualGUID(&category, &MFT_CATEGORY_VIDEO_PROCESSOR) ? "processor" : "mft";
        hr = IMFTransform_GetInputCurrentType(transform, 0, &input);
        if (SUCCEEDED(hr)) hr = IMFTransform_GetOutputCurrentType(transform, 0, &output);
        if (SUCCEEDED(hr)) {
            print_type(stage, index, "in", input);
            print_type(stage, index, "out", output);
        }
        if (output) IMFMediaType_Release(output);
        if (input) IMFMediaType_Release(input);
        IMFTransform_Release(transform);
        if (FAILED(hr)) break;
    }
    IMFSourceReaderEx_Release(extended);
    return hr;
}

/* Hash visible bytes in Y,U,V order for the tightly packed 4K probe only.
 * Lock through IMF2DBuffer when available to request a contiguous copy. */
static uint64_t hash_bytes(uint64_t hash, const BYTE *data, size_t n, size_t step)
{
    for (size_t i = 0; i < n; i++) hash = (hash ^ data[i*step]) * UINT64_C(1099511628211);
    return hash;
}
static HRESULT fingerprint(IMFSample *sample, const GUID *format, BYTE *scratch,
                           UINT32 stride, DWORD frame, LONGLONG pts)
{
    const DWORD y = WIDTH * HEIGHT, c = y / 4;
    const DWORD expected = y + 2 * c;
    IMFMediaBuffer *buffer = NULL;
    IMF2DBuffer *two = NULL;
    BYTE *bytes = NULL;
    DWORD length = 0;
    BOOL locked = FALSE;
    HRESULT hr = IMFSample_ConvertToContiguousBuffer(sample, &buffer);
    if (FAILED(hr)) return hr;
    if (SUCCEEDED(IMFMediaBuffer_QueryInterface(buffer, &IID_IMF2DBuffer, (void **)&two))) {
        hr = IMF2DBuffer_GetContiguousLength(two, &length);
        if (SUCCEEDED(hr) && length != expected) hr = MF_E_INVALIDMEDIATYPE;
        if (SUCCEEDED(hr)) hr = IMF2DBuffer_ContiguousCopyTo(two, scratch, expected);
        bytes = scratch;
    } else {
        hr = IMFMediaBuffer_Lock(buffer, &bytes, NULL, &length);
        locked = SUCCEEDED(hr);
        if (locked && (length != expected || (stride && (LONG)stride != WIDTH))) hr = MF_E_INVALIDMEDIATYPE;
    }
    if (SUCCEEDED(hr) && !bytes) hr = E_POINTER;
    if (SUCCEEDED(hr)) {
        uint64_t hash = hash_bytes(UINT64_C(14695981039346656037), bytes, y, 1);
        if (IsEqualGUID(format, &MFVideoFormat_NV12)) {
            hash = hash_bytes(hash, bytes+y, c, 2);
            hash = hash_bytes(hash, bytes+y+1, c, 2);
        } else {
            hash = hash_bytes(hash, bytes+y, 2*c, 1);
        }
        printf("fingerprint frame=%lu pts=%lld layout=YUV420 fnv64=%016llx\n",
               frame, pts, (unsigned long long)hash);
    }
    if (locked) IMFMediaBuffer_Unlock(buffer);
    if (two) IMF2DBuffer_Release(two);
    IMFMediaBuffer_Release(buffer);
    return hr;
}

static ULONGLONG file_time(FILETIME value)
{
    return ((ULONGLONG)value.dwHighDateTime << 32) | value.dwLowDateTime;
}
static BOOL cpu_time(ULONGLONG *cpu)
{
    FILETIME start, end, kernel, user;
    if (!GetProcessTimes(GetCurrentProcess(), &start, &end, &kernel, &user)) return FALSE;
    *cpu = file_time(kernel) + file_time(user);
    return TRUE;
}


/* Wine exposes its Unix PID in ProcessWineUnixPid. Read only this process's
 * task counters, twice, when its private prefix maps Z: to the Unix root. */
static void sched_snapshot(const char *phase)
{
    typedef LONG (WINAPI *query_type)(HANDLE, ULONG, void *, ULONG, ULONG *);
    query_type query = (query_type)(void *)GetProcAddress(GetModuleHandleA("ntdll"), "NtQueryInformationProcess");
    int pid = 0, observed = 0;
    char path[MAX_PATH], line[2048];
    WIN32_FIND_DATAA entry;
    if (!query || query(GetCurrentProcess(), 1101, &pid, sizeof(pid), NULL) || pid <= 0) goto missing;
    snprintf(path, sizeof(path), "Z:\\proc\\%d\\task\\*", pid);
    HANDLE search = FindFirstFileA(path, &entry);
    if (search == INVALID_HANDLE_VALUE) goto missing;
    do {
        char *end;
        long tid = strtol(entry.cFileName, &end, 10);
        if (*end || tid <= 0) continue;
        snprintf(path, sizeof(path), "Z:\\proc\\%d\\task\\%ld\\stat", pid, tid);
        FILE *file = fopen(path, "rb");
        if (!file) continue;
        char *read = fgets(line, sizeof(line), file);
        fclose(file);
        if (!read) continue;
        char *left = strchr(line,'('), *right = strrchr(line,')');
        if (!left || !right || right <= left) continue;
        *right = '\0';
        observed++;
        char *name = left + 1;
        if (strncmp(name, "pool-", 5) || !name[5] || name[5+strspn(name+5,"0123456789")]) continue;
        char *token = strtok(right+1," ");
        unsigned long long ticks = 0, birth = 0;
        for (unsigned field = 3; token && field <= 22; ++field, token = strtok(NULL," ")) {
            if (field == 14 || field == 15) ticks += strtoull(token,NULL,10);
            if (field == 22) birth = strtoull(token,NULL,10);
        }
        if (birth) printf("pool phase=%s tid=%ld birth=%llu name=%s ticks=%llu\n",phase,tid,birth,name,ticks);
    } while (FindNextFileA(search, &entry));
    FindClose(search);
    if (!observed) goto missing;
    printf("thread-snapshot phase=%s unix_pid=%d accessible_threads=%d\n",phase,pid,observed);
    return;
missing:
    printf("thread-snapshot phase=%s unix_pid=%d unavailable=1\n",phase,pid);
}

int main(int argc, char **argv)
{
    const DWORD video = MF_SOURCE_READER_FIRST_VIDEO_STREAM;
    const GUID *wanted;
    IMFSourceReader *reader = NULL;
    IMFMediaType *requested = NULL, *actual = NULL;
    IMFSample *sample = NULL;
    BYTE *scratch = NULL;
    HRESULT hr = E_FAIL;
    const char *step = "start";
    BOOL com = FALSE, mf = FALSE;
    DWORD n = 0, eos = 0;
    UINT32 stride = 0;
    UINT64 size = 0;
    LONGLONG first_pts = 0;
    GUID format;
    ULONGLONG start = 0, end = 0, cpu_before = 0, cpu_after = 0;
    setvbuf(stdout, NULL, _IONBF, 0);
    /* Refuse accidental standalone playback outside the audited registry. */
    const char *ready = getenv("STRATOS_MF4K_READY");
    if (!ready || strcmp(ready, "1")) return 2;
    if (argc != 3 || (strcmp(argv[2], "metrics") && strcmp(argv[2], "hash"))) return 2;
    if (!strcmp(argv[1],"NV12")) wanted = &MFVideoFormat_NV12;
    else if (!strcmp(argv[1],"I420")) wanted = &MFVideoFormat_I420;
    else return 2;
    if (!strcmp(argv[2], "hash")) {
        scratch = malloc(WIDTH * HEIGHT * 3 / 2);
        CHECK(scratch);
    }
    TRY(CoInitializeEx(NULL, COINIT_MULTITHREADED)); com = TRUE;
    TRY(MFStartup(MF_VERSION, MFSTARTUP_FULL)); mf = TRUE;
    TRY(MFCreateSourceReaderFromURL(L"sample.mp4", NULL, &reader));
    TRY(IMFSourceReader_SetStreamSelection(reader, MF_SOURCE_READER_ALL_STREAMS, FALSE));
    TRY(IMFSourceReader_SetStreamSelection(reader, video, TRUE));
    TRY(MFCreateMediaType(&requested));
    TRY(IMFMediaType_SetGUID(requested, &MF_MT_MAJOR_TYPE, &MFMediaType_Video));
    TRY(IMFMediaType_SetGUID(requested, &MF_MT_SUBTYPE, wanted));
    TRY(IMFSourceReader_SetCurrentMediaType(reader, video, NULL, requested));
    TRY(IMFSourceReader_GetCurrentMediaType(reader, video, &actual));
    TRY(IMFMediaType_GetUINT64(actual, &MF_MT_FRAME_SIZE, &size));
    TRY(IMFMediaType_GetGUID(actual, &MF_MT_SUBTYPE, &format));
    CHECK(IsEqualGUID(&format,wanted) && (size >> 32) == WIDTH && (UINT32)size == HEIGHT);
    IMFMediaType_GetUINT32(actual, &MF_MT_DEFAULT_STRIDE, &stride);
    print_type("reader", 0, "out", actual);
    printf("mf4k phase=read format=%s mode=direct test=%s\n", argv[1], argv[2]);
    sched_snapshot("begin");
    BOOL have_cpu = cpu_time(&cpu_before);
    start = GetTickCount64();
    for (unsigned i = 0; i < 2*FRAMES+4; i++) {
        DWORD flags = 0, length = 0;
        LONGLONG pts = -1;
        TRY(IMFSourceReader_ReadSample(reader, video, 0, NULL, &flags, &pts, &sample));
        CHECK(!(flags & (MF_SOURCE_READERF_ERROR | MF_SOURCE_READERF_CURRENTMEDIATYPECHANGED)));
        if (sample) {
            TRY(IMFSample_GetTotalLength(sample, &length));
            CHECK(length >= WIDTH * HEIGHT * 3u / 2);
            if (!n) {
                first_pts = pts;
                TRY(report_mfts(reader));
            }
            CHECK(n < FRAMES && first_pts >= 0 && pts >= first_pts &&
                  llabs(pts - first_pts - (LONGLONG)n * 10000000 / 30) <= 10);
            if (scratch) TRY(fingerprint(sample, wanted, scratch, stride, n, pts));
            IMFSample_Release(sample); sample = NULL;
            n++;
        }
        if (flags & MF_SOURCE_READERF_ENDOFSTREAM) { eos = 1; break; }
    }
    end = GetTickCount64();
    have_cpu = cpu_time(&cpu_after) && have_cpu && cpu_after > cpu_before;
    sched_snapshot("end");
    CHECK(eos && n == FRAMES);
    printf("mf4k frames=%lu eos=%lu first_pts=%lld read_wall_ms=%llu ",n,eos,first_pts,end-start);
    if (have_cpu) printf("wine_process_cpu_us=%llu\n",(cpu_after-cpu_before)/10);
    else puts("wine_process_cpu_us=unavailable");
    hr = S_OK; step = "complete";
done:
    if (sample) IMFSample_Release(sample);
    if (actual) IMFMediaType_Release(actual);
    if (requested) IMFMediaType_Release(requested);
    if (reader) IMFSourceReader_Release(reader);
    if (mf) {
        HRESULT shutdown = MFShutdown();
        if (SUCCEEDED(hr) && FAILED(shutdown)) { hr = shutdown; step = "MFShutdown"; }
    }
    if (com) CoUninitialize();
    free(scratch);
    printf("mf4k result=%08lx step=%s\n",(unsigned long)hr,step);
    return FAILED(hr);
}
