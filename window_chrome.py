"""Captionless Windows window with native moving and resizing."""

import ctypes
from ctypes import wintypes

import webview


GWL_STYLE = -16
WS_CAPTION = 0x00C00000
WS_THICKFRAME = 0x00040000
SWP_FRAMECHANGED = 0x0020
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
WM_NCCALCSIZE = 0x0083
WM_NCHITTEST = 0x0084
WM_NCDESTROY = 0x0082
WM_NCLBUTTONDOWN = 0x00A1
WM_BEGIN_WINDOW_MOVE = 0x8001
HTCAPTION = 2
VK_LBUTTON = 1
MONITOR_DEFAULTTONEAREST = 2
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_ROUND = 2
DWMWA_BORDER_COLOR = 34
DWMWA_COLOR_NONE = 0xFFFFFFFE

RESIZE_HIT_TESTS = {
    (-1, 0): 10,   # HTLEFT
    (1, 0): 11,    # HTRIGHT
    (0, -1): 12,   # HTTOP
    (-1, -1): 13,  # HTTOPLEFT
    (1, -1): 14,   # HTTOPRIGHT
    (0, 1): 15,    # HTBOTTOM
    (-1, 1): 16,   # HTBOTTOMLEFT
    (1, 1): 17,    # HTBOTTOMRIGHT
}


class MonitorInfo(ctypes.Structure):
    _fields_ = (
        ("size", wintypes.DWORD),
        ("monitor", wintypes.RECT),
        ("work", wintypes.RECT),
        ("flags", wintypes.DWORD),
    )


subclass_proc = ctypes.WINFUNCTYPE(
    ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
    wintypes.LPARAM, ctypes.c_size_t, ctypes.c_size_t,
)

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int)
user32.GetWindowLongW.restype = ctypes.c_long
user32.SetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int, ctypes.c_long)
user32.SetWindowLongW.restype = ctypes.c_long
user32.SetWindowPos.argtypes = (
    wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, ctypes.c_int, wintypes.UINT,
)
user32.SetWindowPos.restype = wintypes.BOOL
user32.IsZoomed.argtypes = (wintypes.HWND,)
user32.IsZoomed.restype = wintypes.BOOL
user32.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
user32.GetWindowRect.restype = wintypes.BOOL
user32.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
user32.GetCursorPos.restype = wintypes.BOOL
user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.ReleaseCapture.argtypes = ()
user32.ReleaseCapture.restype = wintypes.BOOL
user32.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
user32.PostMessageW.restype = wintypes.BOOL
user32.MonitorFromRect.argtypes = (ctypes.POINTER(wintypes.RECT), wintypes.DWORD)
user32.MonitorFromRect.restype = wintypes.HMONITOR
user32.GetMonitorInfoW.argtypes = (wintypes.HMONITOR, ctypes.POINTER(MonitorInfo))
user32.GetMonitorInfoW.restype = wintypes.BOOL
get_dpi = getattr(user32, "GetDpiForWindow", None)
if get_dpi is not None:
    get_dpi.argtypes = (wintypes.HWND,)
    get_dpi.restype = wintypes.UINT

controls = ctypes.WinDLL("comctl32", use_last_error=True)
controls.SetWindowSubclass.argtypes = (
    wintypes.HWND, subclass_proc, ctypes.c_size_t, ctypes.c_size_t,
)
controls.SetWindowSubclass.restype = wintypes.BOOL
controls.RemoveWindowSubclass.argtypes = (wintypes.HWND, subclass_proc, ctypes.c_size_t)
controls.RemoveWindowSubclass.restype = wintypes.BOOL
controls.DefSubclassProc.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
controls.DefSubclassProc.restype = ctypes.c_ssize_t

dwm = ctypes.WinDLL("dwmapi")
dwm.DwmSetWindowAttribute.argtypes = (
    wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
)
dwm.DwmSetWindowAttribute.restype = ctypes.c_long


def native_handle(window):
    return int(window.native.Handle.ToInt64())


def limit_to_work_area(rectangle):
    monitor = user32.MonitorFromRect(ctypes.byref(rectangle), MONITOR_DEFAULTTONEAREST)
    info = MonitorInfo(size=ctypes.sizeof(MonitorInfo))
    if monitor and user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
        # Avoid painting over the taskbar or clipping against the maximized resize margins.
        rectangle.left = max(rectangle.left, info.work.left)
        rectangle.top = max(rectangle.top, info.work.top)
        rectangle.right = min(rectangle.right, info.work.right)
        rectangle.bottom = min(rectangle.bottom, info.work.bottom)


def resize_hit_test(handle, position):
    rectangle = wintypes.RECT()
    if not user32.GetWindowRect(handle, ctypes.byref(rectangle)):
        return None

    x = ctypes.c_short(position & 0xFFFF).value
    y = ctypes.c_short((position >> 16) & 0xFFFF).value
    if not (rectangle.left <= x < rectangle.right and rectangle.top <= y < rectangle.bottom):
        return None

    dpi = (get_dpi(handle) if get_dpi else 96) or 96
    grip = (7 * dpi + 48) // 96
    horizontal = int(x >= rectangle.right - grip) - int(x < rectangle.left + grip)
    vertical = int(y >= rectangle.bottom - grip) - int(y < rectangle.top + grip)
    return RESIZE_HIT_TESTS.get((horizontal, vertical))


@subclass_proc
def window_frame_proc(handle, message, wparam, lparam, subclass_id, reference):
    if message == WM_BEGIN_WINDOW_MOVE:
        cursor = wintypes.POINT()
        if not user32.IsZoomed(handle) and user32.GetAsyncKeyState(VK_LBUTTON) < 0 and user32.GetCursorPos(ctypes.byref(cursor)):
            position = (cursor.x & 0xFFFF) | ((cursor.y & 0xFFFF) << 16)
            user32.ReleaseCapture()
            return controls.DefSubclassProc(handle, WM_NCLBUTTONDOWN, HTCAPTION, position)
        return 0
    if message == WM_NCCALCSIZE and lparam:
        if user32.IsZoomed(handle):
            # The first field of NCCALCSIZE_PARAMS is the proposed client RECT.
            rectangle = ctypes.cast(lparam, ctypes.POINTER(wintypes.RECT)).contents
            limit_to_work_area(rectangle)
        return 0
    if message == WM_NCHITTEST and not user32.IsZoomed(handle):
        direction = resize_hit_test(handle, lparam)
        if direction is not None:
            return direction
    if message == WM_NCDESTROY:
        controls.RemoveWindowSubclass(handle, window_frame_proc, subclass_id)
    return controls.DefSubclassProc(handle, message, wparam, lparam)


def prepare_window(window):
    handle = native_handle(window)
    # Keep the native sizing style, then let the client area cover its entire window.
    if not controls.SetWindowSubclass(handle, window_frame_proc, 1, 0):
        raise OSError("Unable to install the window frame handler")
    style = user32.GetWindowLongW(handle, GWL_STYLE)
    user32.SetWindowLongW(handle, GWL_STYLE, (style & ~WS_CAPTION) | WS_THICKFRAME)
    user32.SetWindowPos(
        handle, None, 0, 0, 0, 0,
        SWP_FRAMECHANGED | SWP_NOSIZE | SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE,
    )
    for attribute, value in (
        (DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND),
        (DWMWA_BORDER_COLOR, DWMWA_COLOR_NONE),
    ):
        setting = wintypes.DWORD(value)
        dwm.DwmSetWindowAttribute(handle, attribute, ctypes.byref(setting), ctypes.sizeof(setting))


def create_captionless_window(*args, **kwargs):
    kwargs.update(frameless=True, easy_drag=False, shadow=False)
    window = webview.create_window(*args, **kwargs)
    window.events.before_show += prepare_window

    def window_maximized():
        return bool(user32.IsZoomed(native_handle(window)))

    def window_action(action):
        if action == "minimize":
            window.minimize()
        elif action == "toggle-maximize":
            if window_maximized():
                window.restore()
            else:
                window.maximize()
            return window_maximized()
        elif action == "close":
            window.destroy()
        return None

    def window_begin_move():
        user32.PostMessageW(native_handle(window), WM_BEGIN_WINDOW_MOVE, 0, 0)

    window.expose(window_action, window_maximized, window_begin_move)
    return window
