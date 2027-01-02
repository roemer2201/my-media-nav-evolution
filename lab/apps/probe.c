/* Native MIPS CE desktop probe. Run from a private FAT stick in the lab. */
#include "ce.h"

extern void *memcpy(void *, const void *, UINT);

enum { WIDTH = 320, HEIGHT = 200, ARENA = 16 << 20, PAGE = 4096 };
typedef unsigned short Pixel;
static const BitmapInfo dib = {
    40, WIDTH, HEIGHT, 1, 16, 3, WIDTH * HEIGHT * 2, 0, 0, 0, 0,
    {0xf800, 0x07e0, 0x001f} /* BI_BITFIELDS, bottom-up RGB565 */
};
static WCHAR file[] = L"MD  00000000";
static WCHAR touch[] = L"TOUCH  --- / ---";

static void digits(WCHAR *out, UINT n, int width) {
    while (width) {
        out[--width] = '0' + n % 10;
        n /= 10;
    }
}

static Text read_stick(void) {
    unsigned char data[4];
    UINT count = 0;
    /* GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING */
    UINT handle = CreateFileW(L"\\MD\\PROBE.BIN", 0x80000000, 1, 0, 3, 0, 0);
    if (handle == ~0u) return L"MD  OPEN FAILED";
    int ok = ReadFile(handle, data, sizeof(data), &count, 0);
    CloseHandle(handle);
    if (!ok || count != sizeof(data)) return L"MD  READ FAILED";
    for (int i = 0; i < 4; ++i) {
        file[4 + 2*i] = L"0123456789ABCDEF"[data[i] >> 4];
        file[5 + 2*i] = L"0123456789ABCDEF"[data[i] & 15];
    }
    return file;
}

static int check_pages(volatile UINT *words) {
    for (UINT i = 0; i < ARENA / sizeof(UINT); i += PAGE / sizeof(UINT))
        words[i] = 0xceed0000u ^ i;
    for (UINT i = 0; i < ARENA / sizeof(UINT); i += PAGE / sizeof(UINT))
        if (words[i] != (0xceed0000u ^ i)) return 0;
    return 1;
}

static void label(UINT dc, int x, int y, int width, Text text) {
    Rect box = {x, y, x + width, y + 60};
    DrawTextW(dc, text, -1, &box, 0x25);
}

static int paint(UINT dc, Pixel *image, UINT frame, Text storage) {
    static const Pixel colors[] = {0x13ba, 0x265c, 0x2e96, 0xb70b, 0xfda6, 0xf34b, 0xc234, 0x739c};
    Pixel bars[WIDTH], dark[WIDTH], line[WIDTH];
    for (int x = 0; x < WIDTH; ++x) {
        bars[x] = colors[x / 40];
        dark[x] = 0x10e4;
        line[x] = 0xffff;
    }
    UINT scan = 30 + (frame % 35) * 4;
    for (UINT y = 0; y < HEIGHT; ++y) {
        Pixel *row = y < 25 || y >= 175 ? dark : y - scan < 3 ? line : bars;
        memcpy(image + (HEIGHT - 1 - y) * WIDTH, row, sizeof(bars));
    }

    SystemTime now;
    WCHAR clock[] = L"00:00:00   0000000000 ms";
    GetLocalTime(&now);
    digits(clock, now.hour, 2);
    digits(clock + 3, now.minute, 2);
    digits(clock + 6, now.second, 2);
    digits(clock + 11, GetTickCount(), 10);
    if (!StretchDIBits(dc, 0, 0, 800, 480, 0, 0, WIDTH, HEIGHT,
                       image, &dib, 0, 0x00cc0020)) return 0; /* DIB_RGB_COLORS, SRCCOPY */
    SetBkMode(dc, 1);
    SetTextColor(dc, 0xffffff);
    label(dc, 0, 0, 270, L"MIPS CE   /   320 x 200");
    label(dc, 270, 0, 160, L"16 MiB OK");
    label(dc, 430, 0, 270, storage);
    label(dc, 0, 420, 400, clock);
    SetTextColor(dc, 0xbff365);
    label(dc, 700, 0, 100, L"EXIT");
    label(dc, 400, 420, 400, touch);
    if (frame < 2) OutputDebugStringW(clock);
    return 1;
}

static int run(UINT window, UINT dc, Pixel *image, Text storage) {
    UINT timer = SetTimer(window, 1, 250, 0);
    if (!timer) {
        OutputDebugStringW(L"Probe timer failed");
        return 1;
    }
    Message msg;
    UINT frame = 0;
    int result;
    while ((result = GetMessageW(&msg, 0, 0, 0)) > 0) {
        if (msg.message == 0x0202) { /* WM_LBUTTONUP */
            UINT x = msg.lp & 65535, y = msg.lp >> 16;
            if (x >= 800 || y >= 480) continue;
            if (x >= 700 && y < 60) break;
            digits(touch + 7, x, 3);
            digits(touch + 13, y, 3);
            OutputDebugStringW(touch);
        } else if (msg.message != 0x000f && msg.message != 0x0113) { /* paint or timer */
            DispatchMessageW(&msg);
            continue;
        }
        int ok = paint(dc, image, frame++, storage);
        UINT screen = GetDC(window);
        if (ok && screen) ok = BitBlt(screen, 0, 0, 800, 480, dc, 0, 0, 0x00cc0020);
        if (screen) ReleaseDC(window, screen);
        if (!ok || !screen) {
            OutputDebugStringW(L"Probe drawing failed");
            result = -1;
            break;
        }
        if (msg.message == 0x000f) ValidateRect(window, 0);
    }
    KillTimer(window, timer);
    return result < 0 || storage != file;
}

/* Compose the entire frame off-screen so scaling cannot erase the labels. */
static int display(UINT window, Pixel *image, Text storage) {
    static const Font style = {.height = -20, .weight = 600};
    UINT screen = GetDC(window);
    if (!screen) return 1;
    UINT dc = CreateCompatibleDC(screen);
    UINT bitmap = CreateCompatibleBitmap(screen, 800, 480);
    ReleaseDC(window, screen);
    UINT font = CreateFontIndirectW(&style);
    UINT oldImage = dc && bitmap ? SelectObject(dc, bitmap) : 0;
    UINT oldFont = dc && font ? SelectObject(dc, font) : 0;
    int error = 1;
    if (oldImage && oldFont) error = run(window, dc, image, storage);
    else OutputDebugStringW(L"Probe buffer failed");
    if (oldFont) SelectObject(dc, oldFont);
    if (oldImage) SelectObject(dc, oldImage);
    if (dc) DeleteDC(dc);
    if (font) DeleteObject(font);
    if (bitmap) DeleteObject(bitmap);
    return error;
}

int start(void) {
    WindowClass klass = {.proc = DefWindowProcW, .name = L"LabProbe"};
    klass.instance = GetModuleHandleW(0);
    if (!RegisterClassW(&klass)) return 1;
    UINT window = CreateWindowExW(0, klass.name, L"Runtime probe", 0x90000000,
                                  0, 0, 800, 480, 0, 0, klass.instance, 0);
    if (!window) return 1;
    int error = 1;
    /* Reserve and commit together, then keep the buffer until exit. */
    void *arena = VirtualAlloc(0, ARENA, 0x3000, 4);
    if (arena && check_pages(arena)) {
        OutputDebugStringW(L"Probe 16 MiB OK");
        Text storage = read_stick();
        OutputDebugStringW(storage);
        error = display(window, arena, storage);
    } else {
        OutputDebugStringW(L"Probe memory failed");
    }
    if (arena) VirtualFree(arena, 0, 0x8000);
    DestroyWindow(window);
    OutputDebugStringW(L"Probe closed");
    return error;
}
