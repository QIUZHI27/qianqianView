// Private direct-load smoke client, without registration or an Explorer process.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <propsys.h>
#include <thumbcache.h>
#include <shlwapi.h>

static const CLSID ProviderId = {0xca4127ca,0xd3d6,0x4292,{0x87,0xa3,0xa1,0x02,0xd7,0x43,0x6b,0x96}};

template<typename T> struct Ref {
    T *p = nullptr;
    T *operator->() { return p; }
    ~Ref() { if (p) p->Release(); }
};

static bool output(void *data, DWORD size) {
    DWORD written;
    return WriteFile(GetStdHandle(STD_OUTPUT_HANDLE), data, size, &written, nullptr) && written == size;
}

static int probe(HMODULE dll, LPCWSTR path, UINT edge) {
    auto factory = reinterpret_cast<decltype(&DllGetClassObject)>(GetProcAddress(dll, "DllGetClassObject"));
    auto unload = reinterpret_cast<decltype(&DllCanUnloadNow)>(GetProcAddress(dll, "DllCanUnloadNow"));
    if (!factory || !unload || unload()!=S_OK) return 3;
    Ref<IClassFactory> f;
    if (factory(__uuidof(IUnknown), IID_PPV_ARGS(&f.p)) != CLASS_E_CLASSNOTAVAILABLE) return 4;
    if (FAILED(factory(ProviderId, IID_PPV_ARGS(&f.p))) || unload()!=S_FALSE) return 5;
    Ref<IInitializeWithStream> init;
    Ref<IThumbnailProvider> object;
    Ref<IStream> source;
    if (FAILED(f->CreateInstance(nullptr, IID_PPV_ARGS(&init.p))) ||
        FAILED(init->QueryInterface(IID_PPV_ARGS(&object.p)))) return 6;
    if (FAILED(SHCreateStreamOnFileEx(path, STGM_READ | STGM_SHARE_DENY_WRITE, 0, FALSE, nullptr, &source.p)))
        return 7;
    HBITMAP bmp = nullptr;
    WTS_ALPHATYPE alpha;
    if (object->GetThumbnail(edge,&bmp,&alpha)!=E_UNEXPECTED ||
        FAILED(init->Initialize(source.p, STGM_READ)) ||
        init->Initialize(source.p, STGM_READ)!=HRESULT_FROM_WIN32(ERROR_ALREADY_INITIALIZED) ||
        object->GetThumbnail(0, &bmp, &alpha)!=E_INVALIDARG) return 8;
    if (FAILED(object->GetThumbnail(edge, &bmp, &alpha))) return 9;
    DIBSECTION section = {};
    BITMAP &b = section.dsBm;
    int status = 10;
    if (GetObjectW(bmp, sizeof(section), &section) == sizeof(section) && b.bmBitsPixel == 32 &&
        alpha == WTSAT_ARGB && b.bmWidth > 0 && b.bmHeight > 0 &&
        UINT(b.bmWidth) <= edge && UINT(b.bmHeight) <= edge && b.bmBits &&
        b.bmWidthBytes == 4*b.bmWidth) {
        DWORD header[] = {0x3233564C, DWORD(b.bmWidth), DWORD(b.bmHeight)};
        status = output(header, sizeof(header)) && output(b.bmBits, b.bmWidthBytes*b.bmHeight) ? 0 : 11;
    }
    DeleteObject(bmp);
    return status;
}

int wmain(int argc, WCHAR **argv) {
    if (argc != 3 || FAILED(CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED))) return 1;
    WCHAR path[2048];
    DWORD n = GetModuleFileNameW(nullptr, path, 2048);
    UINT edge = wcstoul(argv[2], nullptr, 10);
    if (!edge || edge > 2048 || n >= 2020) return 1;
    while (n && path[n-1] != L'\\') --n;
    if (!n) return 1;
    wcscpy(path+n, L"千千看图缩略图.dll");
    HMODULE dll = LoadLibraryExW(path, nullptr, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
    if (!dll) return 2;
    int result = probe(dll, argv[1], edge);
    auto unload = reinterpret_cast<decltype(&DllCanUnloadNow)>(GetProcAddress(dll, "DllCanUnloadNow"));
    if (!unload || unload()!=S_OK) result = 12;
    FreeLibrary(dll);
    CoUninitialize();
    return result;
}
