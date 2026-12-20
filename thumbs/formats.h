#pragma once

// The DLL lives in _internal\thumbs, beside the app's existing codec folders.
// Never search the submitted image's directory for executable code.
struct Library {
    HMODULE dll = nullptr;
    explicit Library(const WCHAR *relative) {
        WCHAR file[2048];
        DWORD n = GetModuleFileNameW(module, file, 2048);
        if (!n || n >= 2048) return;
        for (int i = 0; i < 2; ++i) {
            while (n && file[n-1] != L'\\') --n;
            if (!n) return;
            if (!i) --n;
        }
        size_t len = wcslen(relative);
        if (n + len >= 2048) return;
        memcpy(file+n, relative, (len+1)*sizeof(WCHAR));
        dll = LoadLibraryExW(file, nullptr, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
    }
    ~Library() { if (dll) FreeLibrary(dll); }
};

#define LOAD(name, type) auto name = reinterpret_cast<type>(GetProcAddress(lib.dll, #name)); if (!name) return false

static bool pdf(BYTE *data, DWORD size, UINT edge, Bitmap& result) {
    static SRWLOCK mutex = SRWLOCK_INIT;
    Library lib(L"pypdfium2_raw\\pdfium.dll");
    if (!lib.dll) return false;
    LOAD(FPDF_InitLibrary, void(*)());
    LOAD(FPDF_DestroyLibrary, void(*)());
    LOAD(FPDF_LoadMemDocument64, void*(*)(const void*,size_t,const char*));
    LOAD(FPDF_CloseDocument, void(*)(void*));
    LOAD(FPDF_LoadPage, void*(*)(void*,int));
    LOAD(FPDF_ClosePage, void(*)(void*));
    LOAD(FPDF_GetPageWidthF, float(*)(void*));
    LOAD(FPDF_GetPageHeightF, float(*)(void*));
    LOAD(FPDFBitmap_CreateEx, void*(*)(int,int,int,void*,int));
    LOAD(FPDFBitmap_Destroy, void(*)(void*));
    LOAD(FPDF_RenderPageBitmap, void(*)(void*,void*,int,int,int,int,int,int));
    bool ok = false;
    AcquireSRWLockExclusive(&mutex);
    FPDF_InitLibrary();
    if (void *doc = FPDF_LoadMemDocument64(data, size, nullptr)) {
        if (void *page = FPDF_LoadPage(doc, 0)) {
            float w = FPDF_GetPageWidthF(page), h = FPDF_GetPageHeightF(page);
            if (w >= 0.01f && h >= 0.01f && w <= 300000 && h <= 300000) {
                float factor = edge / (w > h ? w : h);
                UINT width = (UINT)(w*factor + 0.5f), height = (UINT)(h*factor + 0.5f);
                if (result.create(width ? width : 1, height ? height : 1, edge)) {
                    UINT x = result.width, y = result.height;
                    if (void *bmp = FPDFBitmap_CreateEx(x, y, 4, result.pixels, x*4)) {
                        memset(result.pixels, 255, x*y*4);
                        FPDF_RenderPageBitmap(bmp, page, 0, 0, x, y, 0, 1);
                        FPDFBitmap_Destroy(bmp);
                        ok = true;
                    }
                }
            }
            FPDF_ClosePage(page);
        }
        FPDF_CloseDocument(doc);
    }
    FPDF_DestroyLibrary();
    ReleaseSRWLockExclusive(&mutex);
    return ok;
}

// Stable C ABI in libraw_types.h (0.22). Prefer the camera's own preview.
struct RawImage {
    int type;
    uint16_t height, width, colors, bits;
    uint32_t data_size;
    BYTE data[1];
};

static bool raw(BYTE *data, DWORD size, UINT edge, Bitmap& result) {
    Library lib(L"rawpy\\raw_r.dll");
    if (!lib.dll) return false;
    LOAD(libraw_init, void*(*)(unsigned));
    LOAD(libraw_open_buffer, int(*)(void*,void*,size_t));
    LOAD(libraw_unpack_thumb, int(*)(void*));
    LOAD(libraw_dcraw_make_mem_thumb, RawImage*(*)(void*,int*));
    LOAD(libraw_dcraw_clear_mem, void(*)(RawImage*));
    LOAD(libraw_close, void(*)(void*));
    void *context = libraw_init(0);
    if (!context) return false;
    RawImage *img = nullptr;
    bool ok = false;
    int err = 0;
    if (!libraw_open_buffer(context, data, size)) {
        if (!libraw_unpack_thumb(context)) img = libraw_dcraw_make_mem_thumb(context, &err);
        if (img && img->type == 1 && img->data_size <= maxBytes)
            ok = wic(img->data, img->data_size, edge, result);
        if (img && img->type == 2 && img->colors >= 3 && img->bits == 8 &&
            uint64_t(img->width)*img->height*img->colors <= img->data_size &&
            result.create(img->width, img->height, edge)) {
            BYTE *dst = result.pixels;
            for (UINT y = 0; y < result.height; ++y) {
                UINT line = y * img->height / result.height;
                for (UINT x = 0; x < result.width; ++x) {
                    UINT col = x * img->width / result.width;
                    const BYTE *src = img->data + (line * img->width + col) * img->colors;
                    *dst++ = src[2]; *dst++ = src[1]; *dst++ = src[0]; *dst++ = 255;
                }
            }
            ok = true;
        }
    }
    if (img) libraw_dcraw_clear_mem(img);
    libraw_close(context);
    return ok;
}
#undef LOAD

static UINT be16(const BYTE *p) { return (UINT(p[0]) << 8) | p[1]; }
static UINT be32(const BYTE *p) { return (be16(p) << 16) | be16(p+2); }

struct Reader {
    BYTE *p;
    size_t left;
    BYTE *take(size_t count) {
        if (count > left) return nullptr;
        BYTE *previous = p;
        p += count;
        left -= count;
        return previous;
    }
};

static bool preview(Reader resources, UINT edge, Bitmap& result) {
    while (resources.left) {
        BYTE *tag = resources.take(7);
        if (!tag || memcmp(tag, "8BIM", 4)) break;
        UINT id = be16(tag+4);
        if (!resources.take(tag[6] | 1u)) break;
        BYTE *len = resources.take(4);
        if (!len) break;
        size_t size = be32(len);
        BYTE *payload = resources.take(size + (size & 1));
        if (!payload) break;
        if ((id == 1036 || id == 1033) && size > 28 && be32(payload) == 1 &&
            be32(payload+20) <= size-28 && wic(payload+28, be32(payload+20), edge, result)) {
            if (id == 1033) {
                for (UINT i = 0; i < result.width * result.height * 4; i += 4) {
                    BYTE b = result.pixels[i];
                    result.pixels[i] = result.pixels[i+2];
                    result.pixels[i+2] = b;
                }
            }
            return true;
        }
    }
    return false;
}

static bool unpack(Reader row, BYTE *dest, size_t n) {
    while (row.left && n) {
        int control = *row.take(1);
        if (control == 128) continue;
        size_t count = control < 128 ? control + 1 : 257 - control;
        if (count > n) return false;
        BYTE *value = row.take(control < 128 ? count : 1);
        if (!value) return false;
        if (control < 128) memcpy(dest, value, count);
        else memset(dest, *value, count);
        n -= count;
        dest += count;
    }
    return n == 0;
}

static bool photoshop(Reader file, UINT edge, Bitmap& result) {
    BYTE *header = file.take(26);
    if (!header || (be16(header+4) != 1 && be16(header+4) != 2)) return false;
    bool psb = be16(header+4) == 2;
    UINT channels = be16(header+12), height = be32(header+14), width = be32(header+18);
    UINT depth = be16(header+22), mode = be16(header+24);
    BYTE *color = file.take(4);
    if (!color || !file.take(be32(color))) return false;
    BYTE *res = file.take(4);
    if (!res) return false;
    BYTE *blocks = file.take(be32(res));
    if (!blocks) return false;
    if (preview({blocks, be32(res)}, edge, result)) return true;
    if (!width || !height || width > 300000 || height > 300000 ||
        (depth != 8 && depth != 16) || (mode != 1 && mode != 3 && mode != 4) ||
        channels < mode || channels > 56) return false;
    BYTE *layers = file.take(psb ? 8 : 4);
    if (!layers || (psb && be32(layers)) || !file.take(be32(layers+(psb?4:0)))) return false;
    BYTE *encoding = file.take(2);
    if (!encoding || be16(encoding) > 1) return false;
    const UINT word = psb ? 4 : 2, bytes = depth / 8, stride = width * bytes;
    BYTE *lengths = nullptr;
    if (be16(encoding) == 1) {
        lengths = file.take(size_t(height)*channels*word);
        if (!lengths) return false;
    }
    Buffer scratch(stride);
    if (!scratch.ptr || !result.create(width, height, edge)) return false;
    memset(result.pixels, 255, result.width*result.height*4);
    for (UINT c = 0; c < mode; ++c) {
        UINT outY = 0;
        for (UINT row = 0; row < height; ++row) {
            UINT length = stride;
            if (lengths) {
                length = psb ? be32(lengths) : be16(lengths);
                lengths += word;
            }
            BYTE *line = file.take(length);
            if (!line) return false;
            if (outY == result.height || row != (2*outY+1)*height/(2*result.height)) continue;
            if (lengths) {
                if (!unpack({line, length}, scratch.ptr, stride)) return false;
                line = scratch.ptr;
            }
            BYTE *pixel = result.pixels + 4 * result.width * outY;
            for (UINT x = 0; x < result.width; ++x, pixel += 4) {
                BYTE sample = line[((2*x+1)*width/(2*result.width))*bytes];
                if (mode == 1) pixel[0] = pixel[1] = pixel[2] = sample;
                else if (c < 3) pixel[2-c] = sample;
                else for (UINT k = 0; k < 3; ++k) pixel[k] = BYTE(pixel[k] * sample / 255);
            }
            ++outY;
        }
    }
    return true;
}

static bool decode(BYTE *p, DWORD len, UINT edge, Bitmap& result) {
    if (!memcmp(p, "8BPS", 4)) return photoshop({p, len}, edge, result);
    for (DWORD i = 0; i < 1024 && i + 5 <= len; ++i)
        if (!memcmp(p+i, "%PDF-", 5)) return pdf(p, len, edge, result);
    // WIC can return the CFA mosaic of a TIFF-based RAW; ask LibRaw first.
    bool regular = !memcmp(p, "\x89PNG", 4) || (p[0] == 255 && p[1] == 216) ||
                   !memcmp(p, "RIFF", 4) || !memcmp(p, "GIF8", 4) || !memcmp(p, "BM", 2);
    if (!regular && raw(p, len, edge, result)) return true;
    if (!regular && len > 8 && (!memcmp(p,"II*\0",4) || !memcmp(p,"MM\0*",4))) {
        const bool little = p[0] == 'I';
        UINT ifd = little ? UINT(p[4]) | (UINT(p[5])<<8) | (UINT(p[6])<<16) | (UINT(p[7])<<24) : be32(p+4);
        if (ifd < 8 || ifd > len-2) return false;
        UINT entries = little ? UINT(p[ifd]) | (UINT(p[ifd+1])<<8) : be16(p+ifd);
        if (entries > (len-ifd-2)/12) return false;
        for (UINT i=0; i<entries; ++i) {
            BYTE *tag = p + ifd + 2 + 12*i;
            UINT key = little ? UINT(tag[0]) | UINT(tag[1])<<8 : be16(tag);
            if (key == 50706) return false; // DNG is not an ordinary TIFF.
        }
    }
    return wic(p, len, edge, result);
}
