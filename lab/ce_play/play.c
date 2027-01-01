/* SPDX-License-Identifier: GPL-2.0-only
 * Native CE single player. Drive doomgeneric's level and renderer directly,
 * without the desktop console, networking, config, demo or savegame loops.
 */
#include "ce.h"
#include "touch.h"
#include "doomgeneric.h"
#include "doomstat.h"
#include "d_main.h"
#include "g_game.h"
#include "i_system.h"
#include "i_video.h"
#include "m_argv.h"
#include "p_setup.h"
#include "p_tick.h"
#include "r_main.h"
#include "s_sound.h"
#include "v_video.h"
#include "w_wad.h"
#include "z_zone.h"
#include <string.h>
#include <stdio.h>
#include <stdarg.h>

extern void R_ExecuteSetViewSize(void);
extern void *VirtualAlloc(void *, UINT, UINT, UINT);
extern int VirtualFree(void *, UINT, UINT);
extern UINT CreateFileW(Text, UINT, UINT, void *, UINT, UINT, UINT);
extern UINT SetFilePointer(UINT, int, void *, UINT);
extern int ReadFile(UINT, void *, UINT, UINT *, void *);
extern int CloseHandle(UINT);
extern UINT GetTickCount(void);
extern void Sleep(UINT);
extern void ExitThread(UINT) __attribute__((noreturn));
extern int PeekMessageW(Message *, UINT, UINT, UINT, UINT);
extern UINT SetCapture(UINT);
extern int ReleaseCapture(void);
extern int StretchDIBits(UINT, int, int, int, int, int, int, int, int,
                         const void *, const void *, UINT, UINT);

int gametic, ticdup = 1, screenblocks = 11, detailLevel;
boolean menuactive;
static UINT window, file = ~0u;
static byte *zone;
static unsigned short *bitmap;
static struct pointer finger;
static int closing, playing, painted;
static enum action tap;
static wad_file_t wad;
extern wad_file_class_t stdc_wad_file;

static void cleanup(void)
{
    if (finger.down) ReleaseCapture();
    if (window) DestroyWindow(window);
    if (file != ~0u) CloseHandle(file);
    if (zone) VirtualFree(zone, 0, 0x8000);
}

void I_Error(char *fmt, ...)
{
    char message[160] = {0};
    WCHAR text[160];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(message, sizeof(message) - 1, fmt, ap);
    va_end(ap);
    for (int i = 0; i < 160; ++i) text[i] = (unsigned char)message[i];
    OutputDebugStringW(L"CE play: error");
    OutputDebugStringW(text);
    cleanup();
    ExitThread(1);
}

byte *I_ZoneBase(int *size)
{
    *size = 16 << 20;
    zone = VirtualAlloc(0, *size, 0x3000, 4);
    if (!zone) I_Error("no zone");
    return zone;
}

static wad_file_t *open_wad(char *name)
{
    file = CreateFileW(L"\\MD\\PLAY.WAD", 0x80000000, 1, NULL, 3, 0, 0);
    if (file == ~0u) return NULL;
    if (SetFilePointer(file, 0, NULL, 2) != WAD_BYTES) I_Error("wrong IWAD length");
    wad.length = WAD_BYTES;
    wad.file_class = &stdc_wad_file;
    return &wad;
}

static size_t read_wad(wad_file_t *w, unsigned offset, void *dest, size_t size)
{
    UINT n;
    if (offset > w->length || size > w->length - offset ||
        SetFilePointer(file, offset, NULL, 0) != offset ||
        (size && (!ReadFile(file, dest, size, &n, NULL) || n != size)))
        I_Error("IWAD read failed");
    return size;
}

static void close_wad(wad_file_t *w) { CloseHandle(file); file = ~0u; }
wad_file_class_t stdc_wad_file = {open_wad, close_wad, read_wad};

/* No console, network peers, desktop status bar or keyboard. */
boolean automapactive;
FILE *const stderr = NULL;
int fprintf(FILE *stream, const char *fmt, ...) { return 0; }
boolean I_ConsoleStdout(void) { return false; }
boolean I_GetMemoryValue(unsigned offset, void *value, int size)
{
    memset(value, 0, size);
    return false;
}
void AM_Stop(void) {}
void I_Tactile(int on, int off, int total) {}
void S_ResumeSound(void) {}
int printf(const char *fmt, ...) { return 0; }
void NetUpdate(void) {}
void ST_Start(void) {}
void HU_Start(void) {}
void S_StartMusic(int track) {}
void S_Start(void) {}
void S_StopSound(mobj_t *origin) {}
void S_StartSound(void *origin, int id) {}
void DG_SleepMs(uint32_t ms) { Sleep(ms); }
uint32_t DG_GetTicksMs(void) { return GetTickCount(); }
int DG_GetKey(int *pressed, unsigned char *key) { return 0; }
void DG_SetWindowTitle(const char *title) {}

static void panel(UINT dc)
{
    static const Text labels[] = {
        L"Vor", L"Links", L"Rechts", L"Zurueck", L"Seit <", L"Seit >",
        L"Ende", L"Neu", L"Waffe", L"Nutzen", L"Feuer", L"Laufen"
    };
    UINT base = CreateSolidBrush(0x302319), key = CreateSolidBrush(0x503b28);
    UINT stop = CreateSolidBrush(0x39389a);
    SetBkMode(dc, 1);
    SetTextColor(dc, 0xffffff);
    for (int i = 0; i < 12; ++i) {
        int x = i < 6 ? 0 : 720, y = (i % 6) * 80;
        Rect r = {x, y, x + 80, y + 80};
        FillRect(dc, &r, i == 6 ? stop : i % 2 ? key : base);
        DrawTextW(dc, i == 7 && !playing ? L"Start" : labels[i], -1, &r, 0x25);
    }
    DeleteObject(stop);
    DeleteObject(key);
    DeleteObject(base);
}

static void present(void)
{
    static const UINT info[] = {40, 320, 200, 1 | (16 << 16), 3, 128000,
                                0, 0, 0, 0, 0xf800, 0x07e0, 0x001f};
    UINT dc = GetDC(window);
    if (!dc) I_Error("no DC");
    int rows = StretchDIBits(dc, 80, 0, 640, 480, 0, 0, 320, 200, bitmap, info, 0, 0xcc0020);
    if (!painted) panel(dc);
    painted = 1;
    ReleaseDC(window, dc);
    if (rows <= 0) I_Error("blit failed");
    ValidateRect(window, NULL);
}

void DG_DrawFrame(void)
{
    const byte *src = (const byte *)DG_ScreenBuffer;
    for (int y = 0; y < 200; ++y)
        memcpy(bitmap + (199 - y) * 320, src + y * 640, 640);
    present();
}

static int proc(UINT hwnd, UINT msg, UINT wp, UINT lp)
{
    enum action key = hit(lp & 65535, lp >> 16);
    switch (msg) {
    case 0x201: /* WM_LBUTTONDOWN */
        if (key) SetCapture(hwnd);
        press(&finger, key);
        return 0;
    case 0x202: /* WM_LBUTTONUP */
        tap = release(&finger, key);
        ReleaseCapture();
        if (tap == LEAVE) closing = 1;
        return 0;
    case 0x215: /* WM_CAPTURECHANGED */
        cancel(&finger);
        return 0;
    case 8: case 31: /* WM_KILLFOCUS / WM_CANCELMODE */
        cancel(&finger);
        tap = IDLE;
        return 0;
    case 15: /* WM_PAINT */
        painted = 0;
        if (bitmap && window) present();
        else ValidateRect(hwnd, NULL);
        return 0;
    case 16: /* WM_CLOSE */
        closing = 1;
        return 0;
    case 2: /* WM_DESTROY */
        window = 0;
        closing = 1;
        return 0;
    }
    return DefWindowProcW(hwnd, msg, wp, lp);
}

void DG_Init(void)
{
    WindowClass klass = {.proc = proc, .name = L"CEPlay"};
    klass.instance = GetModuleHandleW(NULL);
    if (!RegisterClassW(&klass)) I_Error("register failed");
    window = CreateWindowExW(0, klass.name, L"CE Play", 0x90000000,
                             0, 0, 800, 480, 0, 0, klass.instance, NULL);
    if (!window) I_Error("window failed");
}

static void new_level(void)
{
    if (!playing) {
        gamemode = W_CheckNumForName("MAP01") >= 0 ? commercial : retail;
        gamemission = gamemode == commercial ? doom2 : doom;
        gameversion = gamemode == commercial ? exe_doom_1_9 : exe_ultimate;
        playeringame[0] = true;
        precache = false;
        R_Init();
        P_Init();
        R_ExecuteSetViewSize();
    }
    G_InitNew(sk_easy, 1, 1);
    if (!players[0].mo) I_Error("missing player start");
    playing = 1;
    painted = 0;
    OutputDebugStringW(L"CE play: level loaded");
}

static void tick(enum action a)
{
    player_t *p = &players[0];
    ticcmd_t cmd = {0};
    switch (a) {
    case FORWARD: cmd.forwardmove = 25; break;
    case RUN: cmd.forwardmove = 50; break;
    case BACKWARD: cmd.forwardmove = -25; break;
    case TURN_LEFT: cmd.angleturn = 960; break;
    case TURN_RIGHT: cmd.angleturn = -960; break;
    case STEP_LEFT: cmd.sidemove = -24; break;
    case STEP_RIGHT: cmd.sidemove = 24; break;
    case FIRE: cmd.buttons = BT_ATTACK; break;
    case USE: cmd.buttons = BT_USE; break;
    case WEAPON:
        for (int i = 1; i < NUMWEAPONS; ++i) {
            int w = (p->readyweapon + i) % NUMWEAPONS;
            if (p->weaponowned[w]) {
                cmd.buttons = BT_CHANGE | (w << BT_WEAPONSHIFT);
                break;
            }
        }
        break;
    default: break;
    }
    p->cmd = cmd;
    fixed_t x = p->mo->x, y = p->mo->y;
    P_Ticker();
    ++gametic;
    if (a == FORWARD && (p->mo->x != x || p->mo->y != y))
        OutputDebugStringW(L"CE play: moved");
    R_RenderPlayerView(p);
    I_FinishUpdate();
}

int start(void)
{
    static char *argv[] = {"Play.exe", "-gfxmode", "rgb565", NULL};
    myargc = 3;
    myargv = argv;
    OutputDebugStringW(L"CE play: start");
    Z_Init();
    if (!W_AddFile("PLAY.WAD")) I_Error("missing PLAY.WAD");
    W_GenerateHashTable();
    DG_Init();
    DG_ScreenBuffer = Z_Malloc(320 * 200 * sizeof(pixel_t), PU_STATIC, NULL);
    bitmap = Z_Malloc(320 * 200 * 2, PU_STATIC, NULL);
    I_InitGraphics();
    V_RestoreBuffer();
    I_SetPalette(W_CacheLumpName("PLAYPAL", PU_STATIC));
    D_StartTitle();
    D_DoAdvanceDemo();
    D_PageDrawer();
    I_FinishUpdate();
    OutputDebugStringW(L"CE play: title");

    while (!closing) {
        UINT before = DG_GetTicksMs();
        Message msg;
        while (!closing && !tap && PeekMessageW(&msg, 0, 0, 0, 1)) {
            if (msg.message == 18) closing = 1; /* WM_QUIT */
            else DispatchMessageW(&msg);
        }
        if (closing) break;
        enum action a = tap ? tap : sample(&finger);
        tap = IDLE;
        if (a == RESTART || (playing && players[0].playerstate == PST_REBORN)) new_level();
        if (playing) tick(a);
        UINT elapsed = DG_GetTicksMs() - before;
        if (elapsed < 1000 / TICRATE) DG_SleepMs(1000 / TICRATE - elapsed);
    }
    cleanup();
    OutputDebugStringW(L"CE play: exit");
    return 0;
}
