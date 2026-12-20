// 64-bit Windows thumbnail handler. Only the caller's stream is decoded.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0A00
#endif
#include <windows.h>
#include <propsys.h>
#include <thumbcache.h>
#include <wincodec.h>
#include <stdint.h>
#include <string.h>

static const CLSID ProviderId = {0xca4127ca,0xd3d6,0x4292,{0x87,0xa3,0xa1,0x02,0xd7,0x43,0x6b,0x96}};
static HMODULE module;
static volatile LONG live = 0;
static constexpr DWORD maxBytes = 256u * 1024 * 1024;

BOOL WINAPI DllMain(HINSTANCE instance, DWORD reason, LPVOID) {
    if (reason == DLL_PROCESS_ATTACH) module = instance;
    return TRUE;
}

struct Buffer {
    BYTE *ptr;
    explicit Buffer(size_t size): ptr(static_cast<BYTE*>(HeapAlloc(GetProcessHeap(), 0, size))) {}
    ~Buffer() { if (ptr) HeapFree(GetProcessHeap(), 0, ptr); }
    Buffer(const Buffer&) = delete;
};

struct Bitmap {
    UINT width = 0, height = 0;
    BYTE *pixels = nullptr;
    HBITMAP bitmap = nullptr;
    ~Bitmap() { if (bitmap) DeleteObject(bitmap); }
    bool create(UINT w, UINT h, UINT edge) {
        if (!w || !h || w > 300000 || h > 300000 || !edge || edge > 2048) return false;
        if (bitmap) { DeleteObject(bitmap); bitmap = nullptr; }
        UINT longest = w > h ? w : h;
        width = w;
        height = h;
        if (longest > edge) {
            width = (w * edge + longest/2) / longest;
            height = (h * edge + longest/2) / longest;
            if (!width) width = 1;
            if (!height) height = 1;
        }
        BITMAPINFO bi = {};
        bi.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
        bi.bmiHeader.biWidth = width;
        bi.bmiHeader.biHeight = -static_cast<LONG>(height);
        bi.bmiHeader.biPlanes = 1;
        bi.bmiHeader.biBitCount = 32;
        bi.bmiHeader.biCompression = BI_RGB;
        void *data = nullptr;
        bitmap = CreateDIBSection(nullptr, &bi, DIB_RGB_COLORS, &data, nullptr, 0);
        pixels = static_cast<BYTE*>(data);
        return bitmap && pixels;
    }
};

template<typename T> struct Com {
    T *p = nullptr;
    T *operator->() { return p; }
    ~Com() { if (p) p->Release(); }
};

static bool wic(BYTE *data, DWORD size, UINT edge, Bitmap& result) {
    Com<IWICImagingFactory> factory;
    Com<IWICStream> stream;
    Com<IWICBitmapDecoder> decoder;
    Com<IWICBitmapFrameDecode> frame;
    Com<IWICBitmapScaler> scaler;
    Com<IWICFormatConverter> converter;
    UINT w = 0, h = 0;
    if (FAILED(CoCreateInstance(CLSID_WICImagingFactory, nullptr, CLSCTX_INPROC_SERVER,
                                IID_PPV_ARGS(&factory.p))) ||
        FAILED(factory->CreateStream(&stream.p)) ||
        FAILED(stream->InitializeFromMemory(data, size)) ||
        FAILED(factory->CreateDecoderFromStream(stream.p, nullptr, WICDecodeMetadataCacheOnDemand, &decoder.p)) ||
        FAILED(decoder->GetFrame(0, &frame.p)) || FAILED(frame->GetSize(&w, &h)) ||
        static_cast<uint64_t>(w) * h > 150000000 ||
        !result.create(w, h, edge) || FAILED(factory->CreateBitmapScaler(&scaler.p)) ||
        FAILED(scaler->Initialize(frame.p, result.width, result.height, WICBitmapInterpolationModeFant)) ||
        FAILED(factory->CreateFormatConverter(&converter.p)) ||
        FAILED(converter->Initialize(scaler.p, GUID_WICPixelFormat32bppPBGRA, WICBitmapDitherTypeNone,
                                     nullptr, 0, WICBitmapPaletteTypeCustom))) return false;
    return SUCCEEDED(converter->CopyPixels(nullptr, 4 * result.width,
                                          4 * result.width * result.height, result.pixels));
}

#include "formats.h"

static HRESULT thumbnail(IStream *source, UINT edge, HBITMAP *out, WTS_ALPHATYPE *alpha) {
    LARGE_INTEGER zero = {};
    ULARGE_INTEGER length = {};
    STATSTG stat = {};
    if (SUCCEEDED(source->Stat(&stat, STATFLAG_NONAME))) length = stat.cbSize;
    else if (FAILED(source->Seek(zero, STREAM_SEEK_END, &length))) return STG_E_READFAULT;
    if (length.QuadPart < 8 || length.QuadPart > maxBytes) return WINCODEC_ERR_BADIMAGE;
    if (FAILED(source->Seek(zero, STREAM_SEEK_SET, nullptr))) return STG_E_SEEKERROR;
    DWORD size = length.LowPart;
    Buffer bytes(size);
    if (!bytes.ptr) return E_OUTOFMEMORY;
    for (DWORD offset = 0; offset < size;) {
        ULONG got = 0;
        ULONG need = size - offset;
        if (need > 1048576) need = 1048576;
        if (FAILED(source->Read(bytes.ptr + offset, need, &got)) || !got || got > need) return STG_E_READFAULT;
        offset += got;
    }
    Bitmap result;
    if (!decode(bytes.ptr, size, edge, result)) return WINCODEC_ERR_BADIMAGE;
    *out = result.bitmap;
    *alpha = WTSAT_ARGB;
    result.bitmap = nullptr;
    return S_OK;
}

inline void *operator new(size_t, void *ptr) noexcept { return ptr; }

template<class T> static HRESULT instantiate(REFIID iid, void **out) {
    if (!out) return E_POINTER;
    *out = nullptr;
    void *buf = HeapAlloc(GetProcessHeap(), 0, sizeof(T));
    if (!buf) return E_OUTOFMEMORY;
    T *object = new(buf) T();
    InterlockedIncrement(&live);
    HRESULT hr = object->QueryInterface(iid, out);
    object->Release();
    return hr;
}

template<class T> struct Counted {
    volatile LONG references = 1;
    ULONG drop() {
        LONG count = InterlockedDecrement(&references);
        if (!count) {
            T *obj = static_cast<T*>(this);
            obj->~T();
            HeapFree(GetProcessHeap(), 0, obj);
            InterlockedDecrement(&live);
        }
        return count;
    }
};

struct Provider final : IInitializeWithStream, IThumbnailProvider, Counted<Provider> {
    Com<IStream> stream;
    ULONG STDMETHODCALLTYPE AddRef() override { return InterlockedIncrement(&references); }
    ULONG STDMETHODCALLTYPE Release() override { return drop(); }
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID iid, void **out) override {
        if (!out) return E_POINTER;
        *out = nullptr;
        if (iid == __uuidof(IUnknown) || iid == __uuidof(IInitializeWithStream))
            *out = static_cast<IInitializeWithStream*>(this);
        else if (iid == __uuidof(IThumbnailProvider))
            *out = static_cast<IThumbnailProvider*>(this);
        else return E_NOINTERFACE;
        AddRef();
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE Initialize(IStream *input, DWORD) override {
        if (!input) return E_POINTER;
        if (stream.p) return HRESULT_FROM_WIN32(ERROR_ALREADY_INITIALIZED);
        input->AddRef();
        stream.p = input;
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE GetThumbnail(UINT cx, HBITMAP *out, WTS_ALPHATYPE *alpha) override {
        if (!out || !alpha) return E_POINTER;
        *out = nullptr;
        *alpha = WTSAT_UNKNOWN;
        if (!stream.p) return E_UNEXPECTED;
        if (!cx) return E_INVALIDARG;
        return thumbnail(stream.p, cx > 2048 ? 2048 : cx, out, alpha);
    }
};

struct Factory final : IClassFactory, Counted<Factory> {
    ULONG STDMETHODCALLTYPE AddRef() override { return InterlockedIncrement(&references); }
    ULONG STDMETHODCALLTYPE Release() override { return drop(); }
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID iid, void **out) override {
        if (!out) return E_POINTER;
        *out = nullptr;
        if (iid != __uuidof(IUnknown) && iid != __uuidof(IClassFactory)) return E_NOINTERFACE;
        *out = static_cast<IClassFactory*>(this);
        AddRef();
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE CreateInstance(IUnknown *outer, REFIID iid, void **out) override {
        if (outer) return CLASS_E_NOAGGREGATION;
        return instantiate<Provider>(iid, out);
    }
    HRESULT STDMETHODCALLTYPE LockServer(BOOL lock) override {
        if (lock) InterlockedIncrement(&live); else InterlockedDecrement(&live);
        return S_OK;
    }
};

extern "C" HRESULT WINAPI DllGetClassObject(REFCLSID id, REFIID iid, void **out) {
    if (!out) return E_POINTER;
    *out = nullptr;
    return id == ProviderId ? instantiate<Factory>(iid, out) : CLASS_E_CLASSNOTAVAILABLE;
}
extern "C" HRESULT WINAPI DllCanUnloadNow() {
    return InterlockedCompareExchange(&live, 0, 0) ? S_FALSE : S_OK;
}
