"""Composites the idle Helldive mark with real per-pixel Windows alpha."""

import ctypes as C
from ctypes import wintypes as W
from pathlib import Path
import threading

from PIL import Image

from desktop import api, fit_on_display, get_state, kernel, user

GDI = C.WinDLL("gdi32", use_last_error=True)
PROC = C.WINFUNCTYPE(W.LPARAM, W.HWND, W.UINT, W.WPARAM, W.LPARAM)


class WindowClass(C.Structure):
    _fields_ = [
        ("style", W.UINT), ("proc", PROC), ("class_extra", C.c_int), ("window_extra", C.c_int),
        ("instance", W.HINSTANCE), ("icon", W.HANDLE), ("cursor", W.HANDLE), ("brush", W.HANDLE),
        ("menu", W.LPCWSTR), ("name", W.LPCWSTR),
    ]


class Bitmap(C.Structure):
    _fields_ = [
        ("size", W.DWORD), ("width", W.LONG), ("height", W.LONG),
        ("planes", W.WORD), ("depth", W.WORD), ("compression", W.DWORD),
        ("image_size", W.DWORD), ("x_per_meter", W.LONG), ("y_per_meter", W.LONG),
        ("used_colors", W.DWORD), ("important_colors", W.DWORD),
    ]


class Blend(C.Structure):
    _fields_ = [("operation", W.BYTE), ("flags", W.BYTE), ("opacity", W.BYTE), ("format", W.BYTE)]


register = api(user, "RegisterClassW", W.ATOM, C.POINTER(WindowClass))
create = api(user, "CreateWindowExW", W.HWND, W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD,
             *(C.c_int,) * 4, W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID)
default_message = api(user, "DefWindowProcW", W.LPARAM, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
get_message = api(user, "GetMessageW", W.BOOL, C.POINTER(W.MSG), W.HWND, W.UINT, W.UINT)
dispatch = api(user, "DispatchMessageW", W.LPARAM, C.POINTER(W.MSG))
post = api(user, "PostMessageW", W.BOOL, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
quit_loop = api(user, "PostQuitMessage", None, C.c_int)
show = api(user, "ShowWindow", W.BOOL, W.HWND, C.c_int)
load_cursor = api(user, "LoadCursorW", W.HANDLE, W.HINSTANCE, C.c_void_p)
get_module = api(kernel, "GetModuleHandleW", W.HMODULE, W.LPCWSTR)
screen_dc = api(user, "GetDC", W.HDC, W.HWND)
release_dc = api(user, "ReleaseDC", C.c_int, W.HWND, W.HDC)
memory_dc = api(GDI, "CreateCompatibleDC", W.HDC, W.HDC)
bitmap = api(GDI, "CreateDIBSection", W.HANDLE, W.HDC, C.POINTER(Bitmap), W.UINT,
             C.POINTER(C.c_void_p), W.HANDLE, W.DWORD)
select_object = api(GDI, "SelectObject", W.HANDLE, W.HDC, W.HANDLE)
delete_object = api(GDI, "DeleteObject", W.BOOL, W.HANDLE)
delete_dc = api(GDI, "DeleteDC", W.BOOL, W.HDC)
system_dpi = api(user, "GetDpiForSystem", W.UINT)
update_layer = api(user, "UpdateLayeredWindow", W.BOOL, W.HWND, W.HDC, C.POINTER(W.POINT),
                   C.POINTER(W.SIZE), W.HDC, C.POINTER(W.POINT), W.DWORD, C.POINTER(Blend), W.DWORD)
affinity = api(user, "SetWindowDisplayAffinity", W.BOOL, W.HWND, W.DWORD)
register_hotkey = api(user, "RegisterHotKey", W.BOOL, W.HWND, C.c_int, W.UINT, W.UINT)
unregister_hotkey = api(user, "UnregisterHotKey", W.BOOL, W.HWND, C.c_int)
cursor_pos = api(user, "GetCursorPos", W.BOOL, C.POINTER(W.POINT))
place = api(user, "SetWindowPos", W.BOOL, W.HWND, W.HWND, *(C.c_int,) * 4, W.UINT)
timer = api(user, "SetTimer", C.c_size_t, W.HWND, C.c_size_t, W.UINT, C.c_void_p)
kill_timer = api(user, "KillTimer", W.BOOL, W.HWND, C.c_size_t)


class Ember:
    def __init__(self, path: Path, on_click, *, capture=False, on_stop=None,
                 position=None, on_move=None, on_drop=None):
        self.path = path
        self.on_click = on_click
        self.capture = capture
        self.on_stop = on_stop
        self.on_move = on_move
        self.on_drop = on_drop
        self.position = position
        self.size = 60
        self.drag_origin = None
        self.dragged = False
        self.handle = None
        self.error = None
        self.ready = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.thread.start()
        if not self.ready.wait(3) or self.error or not self.handle:
            raise RuntimeError(f"Unable to render the Helldive emblem: {self.error or 'timeout'}")

    def close(self):
        if self.handle:
            post(self.handle, 0x0010, 0, 0)
            self.thread.join(timeout=1)

    def _render(self):
        dpi = (system_dpi() or 96) / 96
        size = round(60 * dpi)
        with Image.open(self.path) as source:
            image = source.convert("RGBA")
            image = image.resize((size, size), Image.Resampling.LANCZOS)
        image.putalpha(image.getchannel("A").point(lambda value: 255 if value >= 236 else value))
        r, g, b, a = image.convert("RGBa").split()
        pixels = Image.merge("RGBA", (b, g, r, a)).tobytes()
        display = screen_dc(None)
        memory = memory_dc(display)
        pointer = C.c_void_p()
        header = Bitmap(C.sizeof(Bitmap), size, -size, 1, 32, 0)
        surface = bitmap(memory, C.byref(header), 0, C.byref(pointer), None, 0)
        if not surface:
            delete_dc(memory)
            release_dc(None, display)
            raise C.WinError(C.get_last_error())
        old = select_object(memory, surface)
        try:
            C.memmove(pointer, pixels, len(pixels))
            default = (user.GetSystemMetrics(0) - size) // 2, round(7 * dpi)
            self.size = size
            self.position = fit_on_display(*(self.position or default), size, size)
            position = W.POINT(*self.position)
            extent = W.SIZE(size, size)
            origin = W.POINT(0, 0)
            blend = Blend(0, 0, 255, 1)
            if not update_layer(self.handle, display, C.byref(position), C.byref(extent), memory,
                                C.byref(origin), 0, C.byref(blend), 2):
                raise C.WinError(C.get_last_error())
        finally:
            select_object(memory, old)
            delete_object(surface)
            delete_dc(memory)
            release_dc(None, display)

    def _drag_step(self, done=False):
        if self.drag_origin is None:
            return
        point = W.POINT()
        cursor_pos(C.byref(point))
        mouse_x, mouse_y, start_x, start_y = self.drag_origin
        dx, dy = point.x - mouse_x, point.y - mouse_y
        self.dragged = self.dragged or abs(dx) + abs(dy) >= 6
        if self.dragged:
            position = fit_on_display(start_x + dx, start_y + dy, self.size, self.size)
            if position != self.position:
                self.position = position
                place(self.handle, None, *position, 0, 0, 0x0015)
                if self.on_move:
                    self.on_move()
        if done:
            self.drag_origin = None
            kill_timer(self.handle, 1)
            if self.dragged:
                if self.on_drop:
                    self.on_drop(self.position)
            else:
                self.on_click()

    def _run(self):
        @PROC
        def procedure(handle, message, wp, lp):
            if message == 0x0201:
                point = W.POINT()
                if cursor_pos(C.byref(point)):
                    self.drag_origin = (point.x, point.y, *self.position)
                    self.dragged = False
                    timer(handle, 1, 16, None)
                return 0
            if message in {0x0202, 0x0113}:
                self._drag_step(done=message == 0x0202 or not (get_state(1) & 0x8000))
                return 0
            if message == 0x800A or (message == 0x0312 and wp == 1):
                self.on_click()
                return 0
            if message == 0x0312 and wp == 2 and self.on_stop:
                self.on_stop()
                return 0
            if message == 0x0002:
                unregister_hotkey(handle, 1)
                unregister_hotkey(handle, 2)
                quit_loop(0)
                return 0
            return default_message(handle, message, wp, lp)

        try:
            module = get_module(None)
            name = "HelldiveEmberLayer"
            style = WindowClass(0, procedure, 0, 0, module, None, load_cursor(None, C.c_void_p(32649)),
                                None, None, name)
            if not register(C.byref(style)):
                raise C.WinError(C.get_last_error())
            self.handle = create(0x08080088, name, "Open Helldive", 0x80000000, 0, 0, 60, 60,
                                 None, None, module, None)
            if not self.handle:
                raise C.WinError(C.get_last_error())
            self._render()
            if not self.capture:
                affinity(self.handle, 0x11)
            register_hotkey(self.handle, 1, 0x4006, 0x20)
            if self.on_stop:
                register_hotkey(self.handle, 2, 0x4003, 0x20)
            show(self.handle, 4)
        except (OSError, ValueError) as error:
            self.error = error
            self.ready.set()
            return
        self.ready.set()
        message = W.MSG()
        while get_message(C.byref(message), None, 0, 0) > 0:
            dispatch(C.byref(message))
