/* Minimal 32-bit declarations for this lab's Unicode CE GUI calls. */
#ifndef LAB_CE_H
#define LAB_CE_H

typedef unsigned int UINT;
typedef unsigned short WCHAR;
typedef const WCHAR *Text;
typedef struct { int left, top, right, bottom; } Rect;
typedef struct { UINT hwnd, message, wp, lp, time; int x, y; } Message;
typedef struct {
    UINT style;
    int (*proc)(UINT, UINT, UINT, UINT);
    int clsExtra, wndExtra;
    UINT instance, icon, cursor, background;
    Text menu, name;
} WindowClass;
typedef struct {
    int height, width, escapement, orientation, weight;
    unsigned char italic, underline, strikeout, charset, outPrecision, clipPrecision, quality, pitch;
    WCHAR face[32];
} Font;

extern UINT GetModuleHandleW(Text);
extern int GetSystemMetrics(int);
extern UINT RegisterClassW(const WindowClass *);
extern int DefWindowProcW(UINT, UINT, UINT, UINT);
extern UINT CreateWindowExW(UINT, Text, Text, UINT, int, int, int, int, UINT, UINT, UINT, void *);
extern int DestroyWindow(UINT);
extern int GetMessageW(Message *, UINT, UINT, UINT);
extern int DispatchMessageW(const Message *);
extern int ValidateRect(UINT, const Rect *);
extern UINT GetDC(UINT);
extern int ReleaseDC(UINT, UINT);
extern UINT CreateSolidBrush(UINT);
extern int FillRect(UINT, const Rect *, UINT);
extern UINT CreateFontIndirectW(const Font *);
extern UINT SelectObject(UINT, UINT);
extern int DeleteObject(UINT);
extern int SetBkMode(UINT, int);
extern UINT SetTextColor(UINT, UINT);
extern int DrawTextW(UINT, Text, int, Rect *, UINT);
extern void OutputDebugStringW(Text);

#endif
