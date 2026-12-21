/* Raw NV12 -> RGB32 color MFT only. No file input, source reader or decoder. */
#define COBJMACROS
#define _WIN32_WINNT 0x0a00
#include <windows.h>
#include <d3d11.h>
#include <mfapi.h>
#include <mfidl.h>
#include <mftransform.h>
#include <stdio.h>
#include <stdint.h>
#include <string.h>
#include <stdlib.h>
static const GUID color_clsid = {
    0x98230571, 0x87, 0x4204, {0xb0, 0x20, 0x32, 0x82, 0x53, 0x8e, 0x57, 0xd3}};
enum { W = 3840, H = 2160, NV = W * H * 3 / 2, RGB = W * H * 4 };
#define TRY(call)                                                                                       \
    do {                                                                                                \
        hr = (call);                                                                                    \
        if (FAILED(hr))                                                                                 \
            goto done;                                                                                  \
    } while (0)
static HRESULT media_type(BOOL rgb, IMFMediaType **out)
{
    IMFMediaType *t = NULL;
    HRESULT hr;
    TRY(MFCreateMediaType(&t));
    TRY(IMFMediaType_SetGUID(t, &MF_MT_MAJOR_TYPE, &MFMediaType_Video));
    TRY(IMFMediaType_SetGUID(t, &MF_MT_SUBTYPE, rgb ? &MFVideoFormat_RGB32 : &MFVideoFormat_NV12));
    TRY(IMFMediaType_SetUINT64(t, &MF_MT_FRAME_SIZE, ((UINT64)W << 32) | H));
    TRY(IMFMediaType_SetUINT64(t, &MF_MT_FRAME_RATE, ((UINT64)30 << 32) | 1));
    TRY(IMFMediaType_SetUINT64(t, &MF_MT_PIXEL_ASPECT_RATIO, ((UINT64)1 << 32) | 1));
    TRY(IMFMediaType_SetUINT32(t, &MF_MT_INTERLACE_MODE, MFVideoInterlace_Progressive));
    TRY(IMFMediaType_SetUINT32(t, &MF_MT_DEFAULT_STRIDE, rgb ? W * 4 : W));
    *out = t;
    t = NULL;
done:
    if (t)
        IMFMediaType_Release(t);
    return hr;
}
static HRESULT device_new(ID3D11Device **out)
{
    ID3D11Device *d = NULL;
    IDXGIDevice *dx = NULL;
    IDXGIAdapter *a = NULL;
    DXGI_ADAPTER_DESC desc;
    HRESULT hr;
    TRY(D3D11CreateDevice(NULL, D3D_DRIVER_TYPE_HARDWARE, NULL, D3D11_CREATE_DEVICE_BGRA_SUPPORT, NULL,
                          0, D3D11_SDK_VERSION, &d, NULL, NULL));
    TRY(ID3D11Device_QueryInterface(d, &IID_IDXGIDevice, (void **)&dx));
    TRY(IDXGIDevice_GetAdapter(dx, &a));
    TRY(IDXGIAdapter_GetDesc(a, &desc));
    if (desc.VendorId != 0x5143) {
        hr = E_FAIL;
        goto done;
    }
    *out = d;
    d = NULL;
done:
    if (a)
        IDXGIAdapter_Release(a);
    if (dx)
        IDXGIDevice_Release(dx);
    if (d)
        ID3D11Device_Release(d);
    return hr;
}
static HRESULT sample_new(BOOL rgb, ID3D11Device *d, const BYTE *raw, IMFSample **out)
{
    IMFMediaBuffer *buffer = NULL;
    IMFSample *s = NULL;
    ID3D11Texture2D *t = NULL;
    BYTE *data;
    HRESULT hr;
    if (d) {
        D3D11_TEXTURE2D_DESC desc = {0};
        D3D11_SUBRESOURCE_DATA init = {0};
        desc.Width = W;
        desc.Height = H;
        desc.MipLevels = 1;
        desc.ArraySize = 1;
        desc.SampleDesc.Count = 1;
        desc.Format = rgb ? DXGI_FORMAT_B8G8R8A8_UNORM : DXGI_FORMAT_NV12;
        desc.BindFlags = rgb ? (D3D11_BIND_SHADER_RESOURCE | D3D11_BIND_RENDER_TARGET) : 0;
        desc.Usage = D3D11_USAGE_DEFAULT;
        init.pSysMem = raw;
        init.SysMemPitch = W;
        init.SysMemSlicePitch = NV;
        TRY(ID3D11Device_CreateTexture2D(d, &desc, rgb ? NULL : &init, &t));
        TRY(MFCreateDXGISurfaceBuffer(&IID_ID3D11Texture2D, (IUnknown *)t, 0, FALSE, &buffer));
    } else {
        TRY(MFCreateMemoryBuffer(rgb ? RGB : NV, &buffer));
        if (!rgb) {
            TRY(IMFMediaBuffer_Lock(buffer, &data, NULL, NULL));
            memcpy(data, raw, NV);
            TRY(IMFMediaBuffer_Unlock(buffer));
        }
    }
    if (!rgb)
        TRY(IMFMediaBuffer_SetCurrentLength(buffer, NV));
    TRY(MFCreateSample(&s));
    TRY(IMFSample_AddBuffer(s, buffer));
    if (!rgb) {
        TRY(IMFSample_SetSampleTime(s, 0));
        TRY(IMFSample_SetSampleDuration(s, 333333));
    }
    *out = s;
    s = NULL;
done:
    if (s)
        IMFSample_Release(s);
    if (buffer)
        IMFMediaBuffer_Release(buffer);
    if (t)
        ID3D11Texture2D_Release(t);
    return hr;
}
static HRESULT one(const BYTE *raw, ID3D11Device *src, ID3D11Device *dst, BYTE *reference, BOOL compare)
{
    IMFTransform *m = NULL;
    IMFMediaType *it = NULL, *ot = NULL;
    IMFSample *in = NULL, *out = NULL;
    MFT_OUTPUT_DATA_BUFFER result = {0};
    DWORD status = 0, n = 0;
    IMFMediaBuffer *b = NULL;
    BYTE *p;
    HRESULT hr;
    TRY(CoCreateInstance(&color_clsid, NULL, CLSCTX_INPROC_SERVER, &IID_IMFTransform, (void **)&m));
    TRY(media_type(FALSE, &it));
    TRY(media_type(TRUE, &ot));
    TRY(IMFTransform_SetInputType(m, 0, it, 0));
    TRY(IMFTransform_SetOutputType(m, 0, ot, 0));
    TRY(sample_new(FALSE, src, raw, &in));
    TRY(sample_new(TRUE, dst, NULL, &out));
    TRY(IMFTransform_ProcessInput(m, 0, in, 0));
    result.pSample = out;
    TRY(IMFTransform_ProcessOutput(m, 0, 1, &result, &status));
    TRY(IMFSample_GetBufferByIndex(out, 0, &b));
    TRY(IMFMediaBuffer_Lock(b, &p, NULL, &n));
    hr = n == RGB && (!compare || !memcmp(reference, p, RGB)) ? S_OK : E_FAIL;
    if (SUCCEEDED(hr) && !compare)
        memcpy(reference, p, RGB);
    if (FAILED(IMFMediaBuffer_Unlock(b)))
        hr = E_FAIL;
done:
    if (b)
        IMFMediaBuffer_Release(b);
    if (result.pEvents)
        IMFCollection_Release(result.pEvents);
    if (out)
        IMFSample_Release(out);
    if (in)
        IMFSample_Release(in);
    if (ot)
        IMFMediaType_Release(ot);
    if (it)
        IMFMediaType_Release(it);
    if (m)
        IMFTransform_Release(m);
    return hr;
}
int main(void)
{
    ID3D11Device *device = NULL;
    HRESULT hr;
    BOOL started = FALSE, co = FALSE;
    unsigned completed = 0;
    BYTE *raw = malloc(NV), *reference = malloc(RGB);
    if (!raw || !reference) {
        hr = E_OUTOFMEMORY;
        goto done;
    }
    for (size_t i = 0; i < NV; i++)
        raw[i] = (BYTE)((i * 17u + i / W) % 251u);
    TRY(CoInitializeEx(NULL, COINIT_MULTITHREADED));
    co = TRUE;
    TRY(MFStartup(MF_VERSION, MFSTARTUP_FULL));
    started = TRUE;
    TRY(one(raw, NULL, NULL, reference, FALSE));
    ++completed;
    TRY(device_new(&device));
    TRY(one(raw, device, NULL, reference, TRUE));
    ++completed;
    TRY(one(raw, NULL, device, reference, TRUE));
    ++completed;
done:
    if (device)
        ID3D11Device_Release(device);
    if (started && FAILED(MFShutdown()) && SUCCEEDED(hr))
        hr = E_FAIL;
    if (co)
        CoUninitialize();
    free(reference);
    free(raw);
    printf("stratos-mf-surface-test passed=%u hr=%08lx\n", completed, (unsigned long)hr);
    return FAILED(hr) ? 1 : 0;
}
