/* A local FM dial demo. No real tuner, audio or device I/O. */
#include "ce.h"

static UINT dc;
static int frequency = 984, muted;
static const int presets[] = {886, 924, 984, 1012, 1058};

enum { INK = 0x101b23, PANEL = 0x1d303b, ICE = 0xe9f3f5,
       MINT = 0x64e1c4, MUTED = 0x9bb4c1, DARK = 0x0b161b };

/* CE COLORREF has red in the low byte. */
static UINT color(UINT rgb) {
    return (rgb >> 16) | (rgb & 0xff00) | ((rgb & 255) << 16);
}

static void box(int x, int y, int w, int h, UINT rgb) {
    Rect area = {x, y, x + w, y + h};
    UINT brush = CreateSolidBrush(color(rgb));
    FillRect(dc, &area, brush);
    DeleteObject(brush);
}

static void label(int x, int y, int w, int h, int height, UINT ink, Text text) {
    Font font = {.height = -height, .weight = height >= 24 ? 700 : 400};
    Rect area = {x, y, x + w, y + h};
    UINT handle = CreateFontIndirectW(&font);
    UINT old = SelectObject(dc, handle);
    SetTextColor(dc, color(ink));
    DrawTextW(dc, text, -1, &area, 0x25); /* Center a single line. */
    SelectObject(dc, old);
    DeleteObject(handle);
}

static void number(int f, int x, int y, int w, int h, int height, UINT ink) {
    WCHAR digits[] = {'1', '0' + f / 100 % 10, '0' + f / 10 % 10, '.', '0' + f % 10, 0};
    label(x, y, w, h, height, ink, digits + (f < 1000));
}

static void paint(UINT window) {
    dc = GetDC(window);
    SetBkMode(dc, 1);
    box(0, 0, 800, 480, INK);
    box(0, 0, 800, 60, DARK);
    box(30, 21, 5, 18, MINT);
    label(42, 0, 186, 60, 21, ICE, L"MEDIA NAV  /  LAB");
    label(520, 0, 150, 60, 18, MUTED, L"FM SIMULATOR");
    label(696, 0, 84, 60, 20, ICE, L"EXIT");
    label(345, 78, 110, 30, 19, MINT, L"FM   MHz");
    number(frequency, 190, 100, 420, 108, 104, ICE);
    box(30, 122, 102, 74, PANEL);
    box(668, 122, 102, 74, PANEL);
    label(30, 122, 102, 74, 32, MINT, L"-");
    label(668, 122, 102, 74, 32, MINT, L"+");

    /* The scale and presets are drawn by the guest, including on each tap. */
    for (int i = -20; i <= 20; ++i) {
        int major = (frequency + i) % 5 == 0;
        int height = i == 0 ? 39 : major ? 23 : 12;
        box(398 + 18 * i, 262 - height, i == 0 ? 4 : 2, height, i == 0 ? MINT : MUTED);
    }
    for (int i = 0; i < 5; ++i) {
        int x = 30 + 150 * i, active = presets[i] == frequency;
        box(x, 297, 140, 80, active ? MINT : PANEL);
        number(presets[i], x, 297, 140, 80, 28, active ? INK : ICE);
    }
    box(0, 410, 800, 70, DARK);
    label(24, 410, 262, 70, 18, MUTED, L"MIPS  /  CE 6.0     800 x 480");
    label(576, 410, 194, 70, 21, MINT, muted ? L"UNMUTE" : L"MUTE");
    ReleaseDC(window, dc);
}

int start(void) {
    WindowClass klass = {.proc = DefWindowProcW, .name = L"LabDial"};
    Message msg;
    if (GetSystemMetrics(0) != 800 || GetSystemMetrics(1) != 480) return 1;
    klass.instance = GetModuleHandleW(0);
    if (!RegisterClassW(&klass)) return 2;
    UINT window = CreateWindowExW(0, klass.name, L"FM demo", 0x90000000,
                                  0, 0, 800, 480, 0, 0, klass.instance, 0);
    if (!window) return 3;
    OutputDebugStringW(L"FM demo started");
    while (GetMessageW(&msg, 0, 0, 0) > 0) {
        if (msg.message == 0x000f) { /* WM_PAINT */
            paint(window);
            ValidateRect(window, 0);
        } else if (msg.message == 0x0202) { /* WM_LBUTTONUP */
            int x = msg.lp & 65535, y = msg.lp >> 16;
            if (y < 60 && x >= 696) break;
            if (y >= 122 && y < 196) {
                if (x >= 30 && x < 132) --frequency;
                if (x >= 668 && x < 770) ++frequency;
                if (frequency < 875) frequency = 1080;
                if (frequency > 1080) frequency = 875;
            }
            if (y >= 297 && y < 377 && x >= 30 && x < 770 && (x - 30) % 150 < 140)
                frequency = presets[(x - 30) / 150];
            if (y >= 410 && x >= 576) muted = !muted;
            paint(window);
        } else {
            DispatchMessageW(&msg);
        }
    }
    DestroyWindow(window);
    return 0;
}
