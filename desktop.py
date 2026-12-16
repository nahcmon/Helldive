"""Windows screen capture and desktop actions. Coordinates are physical pixels."""

import ctypes as C
from ctypes import wintypes as W
from dataclasses import dataclass
from io import BytesIO
import os
import queue
import subprocess
import threading
from time import sleep

from PIL import Image, ImageChops, ImageGrab, ImageStat
from annotations import paint

user = C.WinDLL("user32", use_last_error=True)
kernel = C.WinDLL("kernel32", use_last_error=True)
user.SetProcessDpiAwarenessContext(C.c_void_p(-4))


def api(dll, name, result, *args):
    func = getattr(dll, name)
    func.restype = result
    func.argtypes = args
    return func


get_foreground = api(user, "GetForegroundWindow", W.HWND)
get_ancestor = api(user, "GetAncestor", W.HWND, W.HWND, W.UINT)
window_at_point = api(user, "WindowFromPoint", W.HWND, W.POINT)
get_window_rect = api(user, "GetWindowRect", W.BOOL, W.HWND, C.POINTER(W.RECT))
get_window_pid = api(user, "GetWindowThreadProcessId", W.DWORD, W.HWND, C.POINTER(W.DWORD))
get_title = api(user, "GetWindowTextW", C.c_int, W.HWND, W.LPWSTR, C.c_int)
is_visible = api(user, "IsWindowVisible", W.BOOL, W.HWND)
is_minimized = api(user, "IsIconic", W.BOOL, W.HWND)
restore_window = api(user, "ShowWindowAsync", W.BOOL, W.HWND, C.c_int)
focus_window = api(user, "SetForegroundWindow", W.BOOL, W.HWND)
set_cursor = api(user, "SetCursorPos", W.BOOL, C.c_int, C.c_int)
get_cursor = api(user, "GetCursorPos", W.BOOL, C.POINTER(W.POINT))
get_state = api(user, "GetAsyncKeyState", W.SHORT, C.c_int)
get_styles = api(user, "GetWindowLongW", W.LONG, W.HWND, C.c_int)
set_styles = api(user, "SetWindowLongW", W.LONG, W.HWND, C.c_int, W.LONG)
open_process = api(kernel, "OpenProcess", W.HANDLE, W.DWORD, W.BOOL, W.DWORD)
close_handle = api(kernel, "CloseHandle", W.BOOL, W.HANDLE)
process_name = api(kernel, "QueryFullProcessImageNameW", W.BOOL, W.HANDLE, W.DWORD, W.LPWSTR, C.POINTER(W.DWORD))
get_class_name = api(user, "GetClassNameW", C.c_int, W.HWND, W.LPWSTR, C.c_int)
send_message = api(user, "SendMessageTimeoutW", W.LPARAM, W.HWND, W.UINT, W.WPARAM,
                   W.LPARAM, W.UINT, W.UINT, C.POINTER(C.c_size_t))

MonitorCallback = C.WINFUNCTYPE(W.BOOL, W.HANDLE, W.HDC, C.POINTER(W.RECT), W.LPARAM)
WindowCallback = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
enum_monitors = api(user, "EnumDisplayMonitors", W.BOOL, W.HDC, C.POINTER(W.RECT), MonitorCallback, W.LPARAM)
enum_windows = api(user, "EnumWindows", W.BOOL, WindowCallback, W.LPARAM)


@dataclass(frozen=True)
class Monitor:
    id: str
    bounds: tuple[int, int, int, int]

    def point(self, x, y):
        l, t, r, b = self.bounds
        return l + round(x * (r - l - 1) / 1000), t + round(y * (b - t - 1) / 1000)


def monitors():
    displays = {}

    @MonitorCallback
    def add(handle, _dc, rect, _data):
        box = rect.contents
        key = str(handle)
        displays[key] = Monitor(key, (box.left, box.top, box.right, box.bottom))
        return True

    enum_monitors(None, None, add, 0)
    return displays


def display_at(x, y):
    displays = list(monitors().values())
    return min(displays, key=lambda screen: (
        max(screen.bounds[0] - x, 0, x - screen.bounds[2] + 1) ** 2
        + max(screen.bounds[1] - y, 0, y - screen.bounds[3] + 1) ** 2
    ), default=None)


def fit_on_display(x, y, width, height, monitor=None):
    monitor = monitor or display_at(x + width // 2, y + height // 2)
    if monitor:
        left, top, right, bottom = monitor.bounds
        return max(left, min(x, right - width)), max(top, min(y, bottom - height))
    return x, y


def window_info(handle):
    title = C.create_unicode_buffer(256)
    get_title(handle, title, len(title))
    pid = W.DWORD()
    get_window_pid(handle, C.byref(pid))
    if not pid.value:
        raise ValueError("The target window has closed.")
    path = C.create_unicode_buffer(1024)
    size = W.DWORD(len(path))
    process = open_process(0x1000, False, pid.value)
    if process:
        try:
            process_name(process, 0, path, C.byref(size))
        finally:
            close_handle(process)
    return {"id": str(handle), "title": title.value, "pid": pid.value, "app": os.path.basename(path.value).lower()}


def windows():
    result = []

    @WindowCallback
    def add(handle, _):
        if not is_visible(handle):
            return True
        try:
            info = window_info(handle)
        except ValueError:
            return True
        if info["title"] and info["app"] and not get_styles(handle, -20) & 0x80:
            result.append(info)
        return True

    enum_windows(add, 0)
    return result


def capture(monitor, max_width=1440):
    frame = ImageGrab.grab(bbox=monitor.bounds, all_screens=True).convert("RGB")
    return encode_frame(frame, max_width)


def encode_frame(frame, max_width):
    frame.thumbnail((max_width, 1000), Image.Resampling.BILINEAR)
    buf = BytesIO()
    frame.save(buf, format="JPEG", quality=78)
    return buf.getvalue()


def scene_preview(data):
    with Image.open(BytesIO(data)) as frame:
        return encode_frame(frame, 864)

def frame_changed(previous, current):
    if not previous:
        return True
    with Image.open(BytesIO(previous)) as a, Image.open(BytesIO(current)) as b:
        left = a.resize((96, 54)).convert("RGB")
        right = b.resize((96, 54)).convert("RGB")
        diff = ImageChops.difference(left, right).convert("L")
        return ImageStat.Stat(diff).mean[0] > 4 or sum(diff.histogram()[70:]) > 75


def fresh_point(monitor, frame, x, y):
    """Compare the clicked region with the frame that informed the proposal."""
    dx, dy = monitor.point(x, y)
    left, top, right, bottom = monitor.bounds
    box = (max(dx - 55, left), max(dy - 36, top), min(dx + 56, right), min(dy + 37, bottom))
    with Image.open(BytesIO(frame)) as image:
        sx, sy = image.width / (right - left), image.height / (bottom - top)
        crop = image.crop(((box[0] - left) * sx, (box[1] - top) * sy,
                           (box[2] - left) * sx, (box[3] - top) * sy))
        current = ImageGrab.grab(bbox=box, all_screens=True).convert("RGB")
        resampled = current.resize(crop.size, Image.Resampling.BILINEAR)
        difference = ImageStat.Stat(ImageChops.difference(crop.convert("RGB"), resampled)).mean
    if sum(difference) / 3 > 28:
        raise ValueError("That part of the screen changed. Ask again for a fresh action.")
    return dx, dy


class Mouse(C.Structure):
    _fields_ = [("dx", W.LONG), ("dy", W.LONG), ("data", W.DWORD),
                ("flags", W.DWORD), ("time", W.DWORD), ("extra", C.c_size_t)]


class Keyboard(C.Structure):
    _fields_ = [("vk", W.WORD), ("scan", W.WORD), ("flags", W.DWORD),
                ("time", W.DWORD), ("extra", C.c_size_t)]


class InputData(C.Union):
    _fields_ = [("mouse", Mouse), ("key", Keyboard)]


class Input(C.Structure):
    _fields_ = [("kind", W.DWORD), ("data", InputData)]


class ThreadInfo(C.Structure):
    _fields_ = [("size", W.DWORD), ("flags", W.DWORD), ("active", W.HWND), ("focus", W.HWND),
                ("capture", W.HWND), ("menu", W.HWND), ("move", W.HWND), ("caret", W.HWND), ("rect", W.RECT)]


send_input = api(user, "SendInput", W.UINT, W.UINT, C.POINTER(Input), C.c_int)
map_key = api(user, "MapVirtualKeyW", W.UINT, W.UINT, W.UINT)
get_thread_info = api(user, "GetGUIThreadInfo", W.BOOL, W.DWORD, C.POINTER(ThreadInfo))
APPS = {"notepad": "notepad.exe", "calculator": "calc.exe", "paint": "mspaint.exe"}
QUICK_APPS = {"notepad.exe", "calculatorapp.exe", "calculator.exe", "mspaint.exe", "paintapp.exe"}
KEYS = {"enter": 0x0D, "tab": 0x09, "escape": 0x1B, "backspace": 0x08,
        "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
        "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
        "space": 0x20, "delete": 0x2E, "insert": 0x2D, "menu": 0x5D}
KEYS.update({f"f{number}": 0x6F + number for number in range(1, 25)})
KEYS.update({character.lower(): ord(character) for character in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"})
MODIFIERS = {"ctrl": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B}
# Windows can map these virtual keys to the same scan codes as the numeric keypad.
NAVIGATION_KEYS = {"left", "right", "up", "down", "home", "end", "pageup", "pagedown", "insert", "delete"}
MOUSE_BUTTONS = {"left": (2, 4), "right": (8, 16), "middle": (32, 64)}


def key_pair(vk=0, scan=0, flags=0):
    return [Input(1, InputData(key=Keyboard(vk, scan, flags | extra, 0, 0))) for extra in (0, 2)]


def physical_key(vk, extended=False):
    scan = map_key(vk, 4)
    if not scan:
        return key_pair(vk=vk, flags=int(extended))
    return key_pair(scan=scan & 0xff, flags=0x08 | int(extended or scan >> 8 == 0xe0))


def emit(events):
    if not events:
        return
    array = (Input * len(events))(*events)
    if send_input(len(array), array, C.sizeof(Input)) != len(array):
        raise ValueError("Windows did not accept the input. Check foreground and elevation.")


def key_events(chord):
    parts = chord.lower().replace(" ", "").split("+")
    key = parts.pop().removeprefix("arrow")
    if key not in KEYS or len(set(parts)) != len(parts) or any(part not in MODIFIERS for part in parts):
        raise ValueError("Use a key or shortcut such as F5, Ctrl+R, Alt+Left, or Ctrl+Shift+Tab.")
    mods = [physical_key(MODIFIERS[part]) for part in parts]
    return [pair[0] for pair in mods] + physical_key(KEYS[key], extended=key in NAVIGATION_KEYS) + [
        pair[1] for pair in reversed(mods)
    ]


def mouse_packet(flag, data=0):
    return Input(0, InputData(mouse=Mouse(0, 0, data, flag, 0, 0)))


def click_caption(handle, cancelled):
    rect, previous = W.RECT(), W.POINT()
    if get_state(1) & 0x8000 or not get_window_rect(handle, C.byref(rect)) or not get_cursor(C.byref(previous)):
        return
    for offset in (8, 16, 24, 32):
        y = rect.top + offset
        if y >= rect.bottom:
            break
        for column in (6, 5, 7, 4, 8, 3, 9, 2, 1):
            if cancelled() or get_foreground() == handle:
                return
            x = rect.left + (rect.right - rect.left) * column // 10
            if get_ancestor(window_at_point(W.POINT(x, y)), 2) != handle:
                continue
            hit = C.c_size_t()
            packed = (x & 0xffff) | ((y & 0xffff) << 16)
            send_message(handle, 0x0084, 0, packed, 2, 30, C.byref(hit))
            if hit.value != 2 or cancelled() or not set_cursor(x, y):
                continue
            try:
                if not cancelled() and get_ancestor(window_at_point(W.POINT(x, y)), 2) == handle:
                    emit([mouse_packet(2), mouse_packet(4)])
                    sleep(.035)
            finally:
                point = W.POINT()
                if get_cursor(C.byref(point)) and (point.x, point.y) == (x, y):
                    set_cursor(previous.x, previous.y)
            return


def activate(handle, cancelled):
    if cancelled():
        raise ValueError("The action was interrupted.")
    if is_minimized(handle):
        restore_window(handle, 9)
    if get_foreground() != handle:
        focus_window(handle)
        if get_foreground() != handle:
            click_caption(handle, cancelled)
        for _ in range(5):
            if get_foreground() == handle or cancelled():
                break
            sleep(.018)
    if get_foreground() != handle:
        raise ValueError("Bring the selected window to the foreground and try again.")
    if cancelled():
        raise ValueError("The action was interrupted.")


def click_point(target, x, y, cancelled):
    handle = checked_target(target)
    activate(handle, cancelled)
    if get_ancestor(window_at_point(W.POINT(x, y)), 2) != handle:
        raise ValueError("Another window covers that point.")
    if not cancelled() and set_cursor(x, y) and not cancelled():
        emit([mouse_packet(2), mouse_packet(4)])


def type_into(handle, text, cancelled):
    gui = ThreadInfo(size=C.sizeof(ThreadInfo))
    thread_id = get_window_pid(handle, None)
    if get_thread_info(thread_id, C.byref(gui)) and gui.focus and get_ancestor(gui.focus, 2) == handle:
        class_name = C.create_unicode_buffer(128)
        get_class_name(gui.focus, class_name, len(class_name))
        if class_name.value.lower().startswith(("richedit", "edit")):
            for start in range(0, len(text), 32):
                current = ThreadInfo(size=C.sizeof(ThreadInfo))
                if (cancelled() or get_foreground() != handle or
                        not get_thread_info(thread_id, C.byref(current)) or current.focus != gui.focus):
                    raise ValueError("Typing stopped when the session or focused control changed.")
                literal = C.create_unicode_buffer(text[start:start + 32])
                result = C.c_size_t()
                sent = send_message(gui.focus, 0x00C2, 1, C.cast(literal, C.c_void_p).value, 2, 150, C.byref(result))
                if not sent:
                    raise ValueError("The selected text control did not respond.")
                if start + 32 < len(text):
                    sleep(.012)
            return
    # Let the target finish handling the focus change before the first key packet.
    sleep(.045)
    content = text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-16-le")
    for i in range(0, len(content), 2):
        if cancelled() or get_foreground() != handle:
            raise ValueError("Typing stopped when the session or foreground window changed.")
        unit = int.from_bytes(content[i:i + 2], "little")
        flags = key_pair(vk=9 if unit == 9 else 13) if unit in (9, 10) else key_pair(scan=unit, flags=4)
        emit(flags)
        sleep(.008)


def checked_target(target):
    if not target:
        raise ValueError("Choose the desktop window to control first.")
    handle = int(target["id"])
    info = window_info(handle)
    if info["pid"] != target["pid"] or info["app"] != target["app"] or not is_visible(handle):
        raise ValueError("The selected Windows window changed. Pick it again.")
    return handle


def window_center(monitor, target):
    handle = checked_target(target)
    if is_minimized(handle):
        raise ValueError("The selected window is minimized.")
    rect = W.RECT()
    if not get_window_rect(handle, C.byref(rect)):
        raise ValueError("The selected window has no screen rectangle.")
    left, top, right, bottom = monitor.bounds
    x1, y1 = max(left, rect.left), max(top, rect.top)
    x2, y2 = min(right, rect.right), min(bottom, rect.bottom)
    if x1 >= x2 or y1 >= y2:
        raise ValueError("The selected window is outside the shared screen.")
    return {
        "x": round(1000 * ((x1 + x2 - 1) / 2 - left) / max(1, right - left - 1)),
        "y": round(1000 * ((y1 + y2 - 1) / 2 - top) / max(1, bottom - top - 1)),
    }


def execute(name, args, monitor, frame, target, cancelled=lambda: False):
    if cancelled():
        raise ValueError("The action was interrupted.")
    if name == "open_app":
        exe = APPS[args["app"]]
        subprocess.Popen([os.path.join(os.environ["SystemRoot"], "System32", exe)])
        return f"Opened {args['app']}."
    handle = checked_target(target)
    if name in {"click", "scroll", "mouse", "drag"}:
        if monitor is None or frame is None:
            raise ValueError("Start sharing the selected screen before using the pointer.")
        activate(handle, cancelled)
        x, y = fresh_point(monitor, frame, args["x"], args["y"])
        if get_ancestor(window_at_point(W.POINT(x, y)), 2) != handle:
            raise ValueError("That point is outside the selected window or another window covers it.")
        if cancelled() or not set_cursor(x, y):
            raise ValueError("Windows blocked the pointer movement.")
        if name == "drag":
            end_x, end_y = monitor.point(args["to_x"], args["to_y"])
            if get_ancestor(window_at_point(W.POINT(end_x, end_y)), 2) != handle:
                raise ValueError("The drop point is outside the selected window.")
            if cancelled():
                return None
            emit([mouse_packet(2)])
            try:
                for step in range(1, 13):
                    if cancelled() or get_foreground() != handle:
                        raise ValueError("Drag interrupted.")
                    set_cursor(round(x + (end_x - x) * step / 12), round(y + (end_y - y) * step / 12))
                    sleep(.015)
            finally:
                emit([mouse_packet(4)])
        elif name == "scroll":
            emit([mouse_packet(0x1000 if args.get("axis") == "horizontal" else 0x0800, args["lines"] * 120)])
        else:
            button = args.get("button", "left")
            count = args.get("count", 1)
            if button != "move":
                for index in range(count):
                    if cancelled():
                        return None
                    if index:
                        sleep(.045)
                    if cancelled():
                        return None
                    emit([mouse_packet(flag) for flag in MOUSE_BUTTONS[button]])
    else:
        activate(handle, cancelled)
        if name == "key":
            emit(key_events(args["key"]))
            return f"Pressed {args['key']} in {target['title']}."
        elif name == "type_text":
            type_into(handle, args["text"], cancelled)
    return f"{name.replace('_', ' ').capitalize()} applied in {target['title']}."


class Overlay:
    def __init__(self):
        self.messages = queue.SimpleQueue()
        self.annotation_updates = queue.SimpleQueue()
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        import tkinter as tk

        root = tk.Tk()
        root.withdraw()
        root.overrideredirect(True)
        root.attributes("-topmost", True, "-transparentcolor", "#010203")
        canvas = tk.Canvas(root, width=76, height=76, bg="#010203", highlightthickness=0)
        canvas.pack()
        canvas.create_oval(5, 5, 71, 71, outline="#111414", width=8)
        canvas.create_oval(5, 5, 71, 71, outline="#ff7759", width=4)
        hide = None
        layers = {}
        place = api(user, "SetWindowPos", W.BOOL, W.HWND, W.HWND,
                    C.c_int, C.c_int, C.c_int, C.c_int, W.UINT)

        def place_overlay(window, x, y, width, height):
            window.update_idletasks()
            handle = get_ancestor(window.winfo_id(), 2)
            set_styles(handle, -20, get_styles(handle, -20) | 0x080000A0)
            window.deiconify()
            place(handle, W.HWND(-1), x, y, width, height, 0x0010 | 0x0040)

        def render_annotations(snapshot):
            current = monitors()
            grouped = {}
            for mark in snapshot:
                if current.get(mark.monitor.id) == mark.monitor:
                    grouped.setdefault(mark.monitor, []).append(mark)
            for monitor in layers.keys() - grouped.keys():
                window, _ = layers.pop(monitor)
                window.destroy()
            for monitor, marks in grouped.items():
                left, top, right, bottom = monitor.bounds
                width, height = right - left, bottom - top
                if monitor not in layers:
                    window = tk.Toplevel(root)
                    window.withdraw()
                    window.title("Helldive Annotations")
                    window.overrideredirect(True)
                    window.attributes("-topmost", True, "-transparentcolor", "#010203")
                    surface = tk.Canvas(window, width=width, height=height, bg="#010203", highlightthickness=0)
                    surface.pack(fill="both", expand=True)
                    layers[monitor] = window, surface
                    paint(surface, marks, width, height)
                    place_overlay(window, left, top, width, height)
                else:
                    _, surface = layers[monitor]
                    paint(surface, marks, width, height)

        def poll():
            nonlocal hide
            snapshot = None
            while not self.annotation_updates.empty():
                snapshot = self.annotation_updates.get_nowait()
            if snapshot is not None:
                render_annotations(snapshot)
            while not self.messages.empty():
                position = self.messages.get_nowait()
                if hide:
                    root.after_cancel(hide)
                    hide = None
                if position is None:
                    root.withdraw()
                    continue
                x, y = position
                place_overlay(root, x - 38, y - 38, 76, 76)
                hide = root.after(3500, root.withdraw)
            root.after(35, poll)

        root.after(35, poll)
        root.mainloop()
