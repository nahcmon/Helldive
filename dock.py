"""Own Helldive's minimal, always-on-top Windows surface."""

import ctypes as C
from ctypes import wintypes as W
import json
import os
import subprocess
import sys
import threading
from time import sleep
import webbrowser

from app import existing_app
from desktop import api, close_handle, display_at, fit_on_display, focus_window, get_styles, kernel, set_styles, user
from ember import Ember, post
from engine import ROOT, RUNTIME

PORT = 19380
URL = f"http://127.0.0.1:{PORT}/"
LAYOUTS = {"idle": (68, 57), "activity": (408, 104), "compose": (532, 113), "details": (532, 505)}
gdi = C.WinDLL("gdi32", use_last_error=True)
round_rect = api(gdi, "CreateRoundRectRgn", W.HANDLE, *(C.c_int,) * 6)
combine = api(gdi, "CombineRgn", C.c_int, W.HANDLE, W.HANDLE, W.HANDLE, C.c_int)
delete_region = api(gdi, "DeleteObject", W.BOOL, W.HANDLE)
window_region = api(user, "SetWindowRgn", C.c_int, W.HWND, W.HANDLE, W.BOOL)
place_window = api(user, "SetWindowPos", W.BOOL, W.HWND, W.HWND, *(C.c_int,) * 4, W.UINT)
display_affinity = api(user, "SetWindowDisplayAffinity", W.BOOL, W.HWND, W.DWORD)
get_dpi = api(user, "GetDpiForWindow", W.UINT, W.HWND)
show_window = api(user, "ShowWindow", W.BOOL, W.HWND, C.c_int)
find_window = api(user, "FindWindowW", W.HWND, W.LPCWSTR, W.LPCWSTR)
mutex = api(kernel, "CreateMutexW", W.HANDLE, W.LPVOID, W.BOOL, W.LPCWSTR)
allow_foreground = api(user, "AllowSetForegroundWindow", W.BOOL, W.DWORD)


class Dock:
    def __init__(self):
        self._window = None
        self._closed = threading.Event()
        self._toggle = threading.Event()
        self._stop = threading.Event()
        self._move = threading.Event()
        self._lock = threading.Lock()
        self._ember = None
        self._visible = False
        self._view = ("idle", 0)

    def _handle(self):
        return int(self._window.native.Handle.ToInt64())

    def allow_input(self):
        identity = RUNTIME / f"app-{PORT}.pid"
        try:
            pid = int(identity.read_text(encoding="ascii").strip())
            return bool(allow_foreground(pid))
        except (OSError, ValueError):
            return False

    def layout(self, mode, panel_height=0):
        if mode not in LAYOUTS or self._closed.is_set():
            return
        with self._lock:
            previous_mode = self._view[0]
            self._view = (mode, panel_height)
            if mode == "idle":
                if self._visible:
                    self._window.hide()
                    self._visible = False
                return
            handle = self._handle()
            width, height = LAYOUTS[mode]
            if mode == "details" and type(panel_height) is int:
                height = 115 + max(180, min(386, panel_height))
            scale = (get_dpi(handle) or 96) / 96

            def pixels(*values):
                return tuple(round(value * scale) for value in values)

            def add_rect(shape, x, y, w, h, radius):
                other = round_rect(*pixels(x, y, x + w + 1, y + h + 1, radius, radius))
                combine(shape, shape, other, 2)
                delete_region(other)

            if mode == "activity":
                x = (width - 384) / 2
                shape = round_rect(*pixels(x, 0, x + 385, 41, 28, 28))
            else:
                shape = round_rect(*pixels(8, 0, width - 7, 49, 30, 30))
            if mode == "details":
                add_rect(shape, width - 418, 55, 410, height - 115, 28)

            real_width, real_height = pixels(width, height - 60)
            if self._ember and self._ember.position:
                left, top = self._ember.position
                size = self._ember.size
                screen = display_at(left + size // 2, top + size // 2)
                x, y = left + (size - real_width) // 2, top + size + 4
                if screen and y + real_height > screen.bounds[3]:
                    y = top - real_height - 4
                x, y = fit_on_display(x, y, real_width, real_height, screen)
            else:
                x, y = (user.GetSystemMetrics(0) - real_width) // 2, round(71 * scale)
            place_window(handle, W.HWND(-1), x, y, real_width, real_height, 0x0010)
            if not window_region(handle, shape, True):
                delete_region(shape)
            if os.environ.get("HELLDIVE_CAPTURE_DOCK") != "1":
                display_affinity(handle, 0x11)
            styles = get_styles(handle, -20)
            set_styles(handle, -20, styles | 0x08000000 if mode == "activity" else styles & ~0x08000000)
            if not self._visible:
                if mode == "activity":
                    show_window(handle, 4)
                else:
                    self._window.show()
                self._visible = True
            if mode != "activity" and mode != previous_mode:
                focus_window(handle)

    def _save_position(self, position):
        try:
            pending = RUNTIME / "ember-position.tmp"
            pending.write_text(json.dumps(list(position)), encoding="ascii")
            pending.replace(RUNTIME / "ember-position.json")
        except OSError:
            pass

    def _watch(self):
        position = None
        try:
            saved = json.loads((RUNTIME / "ember-position.json").read_text(encoding="ascii"))
            if isinstance(saved, list) and len(saved) == 2 and all(type(value) is int for value in saved):
                position = tuple(saved)
        except (OSError, ValueError):
            pass
        self._ember = Ember(ROOT / "web/ember.png", self._toggle.set,
                            capture=os.environ.get("HELLDIVE_CAPTURE_DOCK") == "1", on_stop=self._stop.set,
                            position=position, on_move=self._move.set, on_drop=self._save_position)
        try:
            self._ember.start()
        except RuntimeError as error:
            print(error, file=sys.stderr)
            self._window.destroy()
            return
        identity = RUNTIME / f"app-{PORT}.pid"
        checks = 0
        while not self._closed.wait(.065):
            if self._move.is_set():
                self._move.clear()
                if self._visible:
                    self.layout(*self._view)
            if self._stop.is_set():
                self._stop.clear()
                self._window.evaluate_js("window.helldiveStop?.()")
            if self._toggle.is_set():
                self._toggle.clear()
                if self._visible:
                    focus_window(self._handle())
                self._window.evaluate_js("window.helldiveFocus?.()")
            checks += 1
            if checks % 15 == 0 and not identity.is_file():
                self._window.destroy()
                return


def run_dock():
    backend = None
    if not existing_app(PORT):
        RUNTIME.mkdir(exist_ok=True)
        with (RUNTIME / "desktop.log").open("ab") as log:
            backend = subprocess.Popen([sys.executable, "-u", str(ROOT / "app.py")], cwd=ROOT,
                                       stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                       creationflags=subprocess.CREATE_NO_WINDOW)
        for _ in range(40):
            if existing_app(PORT):
                break
            if backend.poll() is not None:
                raise RuntimeError("Helldive could not start. See .runtime/desktop.log.")
            sleep(.12)
        else:
            backend.terminate()
            raise RuntimeError("Helldive startup timed out. See .runtime/desktop.log.")
    try:
        import webview
    except ImportError:
        webbrowser.open(URL)
        return
    bridge = Dock()
    bridge._window = webview.create_window(
        "Helldive", URL + "?dock=1", js_api=bridge, width=68, height=57,
        x=max(0, (user.GetSystemMetrics(0) - 68) // 2), y=71,
        resizable=False, min_size=(40, 36), frameless=True, easy_drag=False, hidden=True,
        shadow=False, on_top=True, background_color="#1c1818",
    )
    bridge._window.events.closed += bridge._closed.set
    try:
        webview.start(bridge._watch, gui="edgechromium", private_mode=True)
    finally:
        if bridge._ember:
            bridge._ember.close()
        if backend and backend.poll() is None:
            identity = RUNTIME / f"app-{PORT}.pid"
            if identity.is_file():
                pid = identity.read_text(encoding="ascii").strip()
                if pid.isdecimal():
                    (RUNTIME / f"stop-{PORT}-{pid}").touch()
            try:
                backend.wait(timeout=5)
            except subprocess.TimeoutExpired:
                backend.terminate()


def main():
    handle = mutex(None, False, r"Local\Helldive.Desktop")
    if not handle:
        raise C.WinError(C.get_last_error())
    try:
        if C.get_last_error() == 183:
            window = find_window("HelldiveEmberLayer", None)
            if window:
                post(window, 0x800A, 0, 0)
            return
        run_dock()
    finally:
        close_handle(handle)


if __name__ == "__main__":
    main()
