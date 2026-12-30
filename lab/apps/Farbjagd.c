/* Farbjagd - small touch game for the Media Nav CE lab (800 x 480). */
#include "ce.h"

static UINT dc;
static int step;
static const int tiles[] = {4, 2, 6, 1, 8, 3, 5, 0, 7};
enum { BG = 0x101c31, TILE = 0x273953, TEXT = 0xf3f8ff, CORAL = 0xff7959,
       MINT = 0x61e6c6, MUTED = 0xa2bad1 };

static UINT color(UINT c) {
    return (c >> 16) | (c & 0xff00) | ((c & 255) << 16);
}

static void box(int x, int y, int w, int h, UINT rgb) {
    Rect r = {x, y, x + w, y + h};
    UINT b = CreateSolidBrush(color(rgb));
    FillRect(dc, &r, b);
    DeleteObject(b);
}

static void label(int x, int y, int w, int h, int height, UINT ink, Text text) {
    Font f = {.height = -height, .weight = height >= 24 ? 700 : 400};
    Rect r = {x, y, x + w, y + h};
    UINT font = CreateFontIndirectW(&f);
    UINT old = SelectObject(dc, font);
    SetTextColor(dc, color(ink));
    DrawTextW(dc, text, -1, &r, 0x25);
    SelectObject(dc, old);
    DeleteObject(font);
}

static void paint(UINT window) {
    WCHAR score[] = {'0' + step, ' ', '/', ' ', '9', 0};
    dc = GetDC(window);
    SetBkMode(dc, 1);
    box(0, 0, 800, 480, BG);
    box(38, 42, 12, 12, MINT);
    label(58, 25, 166, 46, 26, TEXT, L"FARBJAGD");
    box(650, 22, 126, 50, TILE);
    label(650, 22, 126, 50, 20, TEXT, L"Ende");
    label(24, 117, 244, 44, 21, MUTED, L"Treffer in Folge");
    label(24, 157, 244, 86, 62, MINT, score);
    label(24, 260, 244, 40, 22, TEXT, step == 9 ? L"Geschafft!" : L"Tippe auf Orange.");
    label(24, 302, 244, 36, 16, MUTED, step == 9 ? L"Alle neun getroffen." : L"Fehler? Zurueck auf 0.");
    box(48, 377, 196, 60, TILE);
    label(48, 377, 196, 60, 21, TEXT, L"Neues Spiel");
    for (int i = 0; i < 9; i++) {
        int x = 300 + 160 * (i % 3), y = 100 + 118 * (i / 3);
        int hit = step < 9 && tiles[step] == i;
        box(x, y, 146, 104, step == 9 ? MINT : hit ? CORAL : TILE);
        if (hit) label(x, y, 146, 104, 37, BG, L"+");
    }
    ReleaseDC(window, dc);
}

int start(void) {
    WindowClass klass = {.proc = DefWindowProcW, .name = L"LabFarbjagd"};
    Message msg;
    klass.instance = GetModuleHandleW(0);
    if (!RegisterClassW(&klass)) return 1;
    UINT window = CreateWindowExW(0, klass.name, L"Farbjagd", 0x90000000,
                                  0, 0, 800, 480, 0, 0, klass.instance, 0);
    if (!window) return 2;
    OutputDebugStringW(L"Farbjagd ready");
    while (GetMessageW(&msg, 0, 0, 0) > 0) {
        if (msg.message == 0x000f) {
            paint(window);
            ValidateRect(window, 0);
        } else if (msg.message == 0x0202) {
            int x = msg.lp & 65535, y = msg.lp >> 16;
            if (x >= 650 && x < 776 && y >= 22 && y < 72) break;
            if (x >= 48 && x < 244 && y >= 377 && y < 437) step = 0;
            if (x >= 300 && x < 780 && y >= 100 && y < 454 && step < 9) {
                int dx = x - 300, dy = y - 100;
                if (dx % 160 < 146 && dy % 118 < 104) {
                    int i = dx / 160 + 3 * (dy / 118);
                    step = i == tiles[step] ? step + 1 : 0;
                    if (step == 1) OutputDebugStringW(L"Farbjagd first hit");
                    if (step == 9) OutputDebugStringW(L"Farbjagd complete");
                }
            }
            paint(window);
        } else {
            DispatchMessageW(&msg);
        }
    }
    DestroyWindow(window);
    OutputDebugStringW(L"Farbjagd exit");
    return 0;
}
