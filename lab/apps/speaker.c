/* CE-only speaker test. Submit a quarter second of 1 kHz PCM and wait
 * for the real wave driver. The right channel has half the amplitude.
 * Build with lab/main.py build, then run in the emulated CE desktop.
 */
#include "ce.h"

extern UINT waveOutOpen(UINT *, UINT, void *, UINT, UINT, UINT);
extern UINT waveOutPrepareHeader(UINT, void *, UINT);
extern UINT waveOutWrite(UINT, void *, UINT);
extern UINT waveOutReset(UINT);
extern UINT waveOutClose(UINT);
extern UINT waveOutUnprepareHeader(UINT, void *, UINT);
extern void Sleep(UINT);

static short data[24000];
static struct {
    unsigned short format, channels;
    UINT rate, bytesPerSecond;
    unsigned short align, bits, extra;
} fmt = {1, 2, 48000, 192000, 4, 16, 0};
static struct {
    short *samples;
    UINT length, recorded, user;
    volatile UINT flags;
    UINT loops, next, reserved;
} header;

int start(void) {
    UINT handle = 0;
    for (int i = 0; i < 12000; i++) {
        data[i*2] = i % 48 < 24 ? 4000 : -4000;
        data[i*2+1] = data[i*2] / 2;
    }
    header.samples = data;
    header.length = sizeof(data);
    if (waveOutOpen(&handle, 0, &fmt, 0, 0, 0)) return 1;
    if (waveOutPrepareHeader(handle, &header, sizeof(header))) {
        waveOutClose(handle);
        return 2;
    }
    UINT error = waveOutWrite(handle, &header, sizeof(header));
    if (!error) {
        for (int i = 0; i < 300 && !(header.flags & 1); i++) Sleep(10);
        if (header.flags & 1) {
            /* The driver can return the source while two DMA pages remain. */
            Sleep(150);
            OutputDebugStringW(L"Lab speaker completed");
        } else {
            OutputDebugStringW(L"Lab speaker timeout");
            waveOutReset(handle);
            error = 1;
        }
    }
    waveOutUnprepareHeader(handle, &header, sizeof(header));
    waveOutClose(handle);
    return error ? 3 : 0;
}
