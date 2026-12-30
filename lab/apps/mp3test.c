/* CE DirectShow test for a locally generated four-second USB clip.
 * 1. Load COM and create the graph using the interfaces used by MgrUSB.
 * 2. Render the test file and let the guest run its own filters.
 * 3. Stop playback after a bounded interval and release the interfaces.
 * Build with lab/main.py build, then run in the emulated CE desktop.
 */
#include "ce.h"

extern UINT LoadLibraryW(Text);
extern UINT GetProcAddressW(UINT, Text);
extern int FreeLibrary(UINT);
extern void Sleep(UINT);

typedef int (*Init)(void *, UINT);
typedef void (*Uninit)(void);
typedef int (*Create)(const UINT *, void *, UINT, const UINT *, UINT *);
typedef int (*Render)(UINT, Text, void *);
typedef int (*Query)(UINT, const UINT *, UINT *);
typedef int (*Call)(UINT);

/* Little-endian COM identifiers for FilterGraph, IGraphBuilder and IMediaControl. */
static const UINT cls[] = {0xe436ebb3, 0x11ce524f, 0x2000539f, 0x70a70baf};
static const UINT graph[] = {0x56a868a9, 0x11ce0ad4, 0x20003ab0, 0x70a70baf};
static const UINT control[] = {0x56a868b1, 0x11ce0ad4, 0x20003ab0, 0x70a70baf};

static int play(UINT object) {
    UINT *methods = *(UINT **)object;
    UINT media = 0;
    Render renderFile = (Render)methods[13];
    Query queryInterface = (Query)methods[0];
    if (renderFile(object, L"\\MD\\TONE16.MP3", 0) < 0) return 3;
    if (queryInterface(object, control, &media) < 0) return 4;
    UINT *player = *(UINT **)media;
    Call run = (Call)player[7], stop = (Call)player[9], release = (Call)player[2];
    int result = run(media);
    if (result >= 0) {
        Sleep(7000);
        result = stop(media);
    }
    release(media);
    return result < 0 ? 5 : 0;
}

int start(void) {
    UINT dll = LoadLibraryW(L"ole32.dll");
    if (!dll) return 1;
    Init init = (Init)GetProcAddressW(dll, L"CoInitializeEx");
    Uninit uninit = (Uninit)GetProcAddressW(dll, L"CoUninitialize");
    Create create = (Create)GetProcAddressW(dll, L"CoCreateInstance");
    int error = 1;
    if (init && uninit && create && init(0, 0) >= 0) {
        UINT object = 0;
        error = 2;
        if (create(cls, 0, 1, graph, &object) >= 0) {
            error = play(object);
            Call release = (Call)(*(UINT **)object)[2];
            release(object);
        }
        uninit();
    }
    FreeLibrary(dll);
    OutputDebugStringW(error ? L"Lab graph failed" : L"Lab graph closed");
    return error;
}
