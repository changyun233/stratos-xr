/* Exercise the Wine source reader using only a generated, local MP4.
 * The launcher supplies the isolated GStreamer registry. It also verifies
 * the selected decoder independently before accepting a result. */
#define COBJMACROS
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <mfapi.h>
#include <mfidl.h>
#include <mferror.h>
#include <mfreadwrite.h>
#include <stdio.h>
#include <stdint.h>

#define TRY(op) do { step = #op; hr = (op); if (FAILED(hr)) goto done; } while (0)
#define CHECK(condition) do { if (!(condition)) { hr = E_FAIL; step = #condition; goto done; } } while (0)

int main(void)
{
    IMFSourceReader *reader = NULL;
    IMFMediaType *requested = NULL, *actual = NULL;
    IMFSample *sample = NULL;
    HRESULT hr = E_FAIL;
    const char *step = "start";
    int com = 0, mf = 0;
    DWORD n = 0, eos = 0;
    LONGLONG first_pts = 0;
    const DWORD video = MF_SOURCE_READER_FIRST_VIDEO_STREAM;
    ULONGLONG start = GetTickCount64();
    GUID format;
    UINT64 size = 0;
    setvbuf(stdout, NULL, _IONBF, 0);
    TRY(CoInitializeEx(NULL, COINIT_MULTITHREADED));
    com = 1;
    TRY(MFStartup(MF_VERSION, MFSTARTUP_FULL));
    mf = 1;
    puts("mf-source phase=open");
    TRY(MFCreateSourceReaderFromURL(L"sample.mp4", NULL, &reader));
    TRY(IMFSourceReader_SetStreamSelection(reader, MF_SOURCE_READER_ALL_STREAMS, FALSE));
    TRY(IMFSourceReader_SetStreamSelection(reader, video, TRUE));
    TRY(MFCreateMediaType(&requested));
    TRY(IMFMediaType_SetGUID(requested, &MF_MT_MAJOR_TYPE, &MFMediaType_Video));
    TRY(IMFMediaType_SetGUID(requested, &MF_MT_SUBTYPE, &MFVideoFormat_NV12));
    puts("mf-source phase=negotiate");
    TRY(IMFSourceReader_SetCurrentMediaType(reader, video, NULL, requested));
    TRY(IMFSourceReader_GetCurrentMediaType(reader, video, &actual));
    TRY(IMFMediaType_GetUINT64(actual, &MF_MT_FRAME_SIZE, &size));
    TRY(IMFMediaType_GetGUID(actual, &MF_MT_SUBTYPE, &format));
    CHECK(IsEqualGUID(&format, &MFVideoFormat_NV12));
    CHECK((size >> 32) == 1920 && (UINT32)size == 1080);
    puts("mf-source phase=read mode=1920x1080 format=NV12");
    for (unsigned i = 0; i < 120; ++i) {
        DWORD flags = 0, length = 0;
        LONGLONG pts = -1;
        TRY(IMFSourceReader_ReadSample(reader, video, 0, NULL, &flags, &pts, &sample));
        CHECK(!(flags & (MF_SOURCE_READERF_ERROR | MF_SOURCE_READERF_CURRENTMEDIATYPECHANGED)));
        if (sample) {
            TRY(IMFSample_GetTotalLength(sample, &length));
            if (n < 3 || n % 15 == 0)
                printf("mf-source frame=%lu pts=%lld length=%lu\n", n, pts, length);
            CHECK(length >= 1920 * 1080 * 3 / 2);
            /* GStreamer's MP4 demuxer may shift the segment by two B-frame
             * decode times to avoid negative DTS. Report that offset and
             * validate every presentation interval relative to the first. */
            if (!n) {
                first_pts = pts;
                CHECK(pts == 0 || llabs(pts - 666667) <= 1);
            }
            CHECK(llabs(pts - first_pts - (LONGLONG)n * 10000000 / 30) <= 10);
            IMFSample_Release(sample);
            sample = NULL;
            n++;
        }
        if (flags & MF_SOURCE_READERF_ENDOFSTREAM) { eos = 1; break; }
    }
    CHECK(eos && n == 60);
    hr = S_OK;
    step = "complete";
done:
    printf("mf-source frames=%lu eos=%lu result=%08lx elapsedMs=%llu step=%s\n",
           n, eos, (unsigned long)hr, GetTickCount64() - start, step);
    if (sample) IMFSample_Release(sample);
    if (actual) IMFMediaType_Release(actual);
    if (requested) IMFMediaType_Release(requested);
    if (reader) IMFSourceReader_Release(reader);
    if (mf) {
        HRESULT shutdown = MFShutdown();
        if (FAILED(shutdown)) {
            printf("mf-source MFShutdown failed=%08lx\n", (unsigned long)shutdown);
            hr = shutdown;
        }
    }
    if (com) CoUninitialize();
    printf("mf-source shutdown=%s\n", SUCCEEDED(hr) ? "ok" : "failed");
    return FAILED(hr);
}
