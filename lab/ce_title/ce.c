/* SPDX-License-Identifier: GPL-2.0-only
 * Windows CE 6, MIPS II. Stop after the first doomgeneric title page.
 * The private USB image contains a read-only, two-lump IWAD.
 */
#include "ce.h"
#include "doomgeneric.h"
#include "d_main.h"
#include "i_system.h"
#include "i_video.h"
#include "m_argv.h"
#include "v_video.h"
#include "w_wad.h"
#include "z_zone.h"
#include <string.h>

extern void *VirtualAlloc(void *, UINT, UINT, UINT);
extern UINT CreateFileW(Text, UINT, UINT, void *, UINT, UINT, UINT);
extern int ReadFile(UINT, void *, UINT, UINT *, void *);
extern int CloseHandle(UINT);
extern UINT GetTickCount(void);
extern void Sleep(UINT);
extern void ExitThread(UINT) __attribute__((noreturn));
extern int stretch(UINT, int, int, int, int, int, int, int, int,
                   const void *, const void *, UINT, UINT) __asm__("StretchDIBits");

static UINT window;
static unsigned short *bottom_up;
static wad_file_t wad;

static void fail(Text reason) __attribute__((noreturn));
static void fail(Text reason)
{
    OutputDebugStringW(reason);
    ExitThread(1);
}

void I_Error(char *message, ...)
{
    WCHAR text[128];
    int i = 0;
    while (i < 127 && message[i]) {
        text[i] = (unsigned char)message[i];
        ++i;
    }
    text[i] = 0;
    fail(text);
}

byte *I_ZoneBase(int *size)
{
    *size = 4 << 20;
    byte *zone = VirtualAlloc(0, *size, 0x3000, 4);
    if (!zone) fail(L"CE title: no zone");
    return zone;
}

/* The CE application has no console or audio driver. */
int printf(const char *format, ...) { return 0; }
void S_StartMusic(int track) {}

void DG_Init(void)
{
    WindowClass klass = {.proc = DefWindowProcW, .name = L"CEGenericTitle"};
    klass.instance = GetModuleHandleW(0);
    if (!RegisterClassW(&klass)) fail(L"CE title: register failed");
    window = CreateWindowExW(0, klass.name, L"FreeDM", 0x90000000,
                             0, 0, 800, 480, 0, 0, klass.instance, 0);
    if (!window) fail(L"CE title: window failed");
}

void DG_SleepMs(uint32_t ms) { Sleep(ms); }
uint32_t DG_GetTicksMs(void) { return GetTickCount(); }
int DG_GetKey(int *pressed, unsigned char *key) { return 0; }
void DG_SetWindowTitle(const char *title) {}  /* Fixed full-screen caption. */

static void present(void)
{
    /* BITMAPINFOHEADER, then the three BI_BITFIELDS masks. */
    static const UINT info[] = {40, 320, 200, 1 | (16 << 16), 3, 128000,
                                0, 0, 0, 0, 0xf800, 0x07e0, 0x001f};
    UINT dc = GetDC(window);
    if (!dc) fail(L"CE title: no DC");
    int rows = stretch(dc, 0, 0, 800, 480, 0, 0, 320, 200, bottom_up, info, 0, 0xcc0020);
    ReleaseDC(window, dc);
    if (rows <= 0) fail(L"CE title: blit failed");
    ValidateRect(window, 0);
}

void DG_DrawFrame(void)
{
    /* doomgeneric's -gfxmode rgb565 writes packed 16-bit scanlines. */
    const byte *src = (const byte *)DG_ScreenBuffer;
    for (int y = 0; y < 200; ++y)
        memcpy(bottom_up + (199 - y) * 320, src + y * 640, 640);
    present();
    OutputDebugStringW(L"CE title: frame presented");
}

/* Map the exact private input before the engine follows any WAD offsets. */
static wad_file_t *open_title(char *name)
{
    UINT file = CreateFileW(L"\\MD\\TITLE.WAD", 0x80000000, 1, 0, 3, 0, 0);
    if (file == ~0u) return NULL;
    byte *data = Z_Malloc(WAD_BYTES + 1, PU_STATIC, NULL);
    UINT count = 0;
    int ok = ReadFile(file, data, WAD_BYTES + 1, &count, NULL);
    CloseHandle(file);
    if (!ok || count != WAD_BYTES) fail(L"CE title: read failed");
    UINT sum = 2166136261u;
    for (UINT i = 0; i < count; ++i) sum = (sum ^ data[i]) * 16777619u;
    if (sum != WAD_CHECK) fail(L"CE title: unexpected IWAD");
    wad.length = count;
    wad.mapped = data;
    return &wad;
}

static size_t read_title(wad_file_t *file, unsigned offset, void *dest, size_t len)
{
    if (offset > file->length || len > file->length - offset)
        fail(L"CE title: invalid lump");
    memcpy(dest, file->mapped + offset, len);
    return len;
}

static void close_title(wad_file_t *file) { Z_Free(file->mapped); }
wad_file_class_t stdc_wad_file = {open_title, close_title, read_title};

int start(void)
{
    static char *argv[] = {"Demo.exe", "-gfxmode", "rgb565", NULL};
    myargc = 3;
    myargv = argv;
    OutputDebugStringW(L"CE title: start");
    Z_Init();
    wad.file_class = &stdc_wad_file;
    if (!W_AddFile("TITLE.WAD")) fail(L"CE title: missing TITLE.WAD");
    W_GenerateHashTable();
    DG_Init();
    DG_ScreenBuffer = Z_Malloc(320 * 200 * sizeof(pixel_t), PU_STATIC, NULL);
    bottom_up = Z_Malloc(320 * 200 * 2, PU_STATIC, NULL);
    I_InitGraphics();
    V_RestoreBuffer();
    I_SetPalette(W_CacheLumpName("PLAYPAL", PU_STATIC));

    /* Use the engine's own sequence selection, WAD cache and patch renderer.
       No level setup, demo playback, menu loop or sound initialization. */
    D_StartTitle();
    D_DoAdvanceDemo();
    D_PageDrawer();
    I_FinishUpdate();

    Message msg;
    int result;
    while ((result = GetMessageW(&msg, 0, 0, 0)) > 0) {
        if (msg.message == 15) present(); /* WM_PAINT */
        else DispatchMessageW(&msg);
    }
    return result < 0;
}
