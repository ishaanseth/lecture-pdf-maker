"""Lecture PDF Maker: paste a lecture link, get every board as a PDF."""
import ctypes
import json
import os
import subprocess
import sys
import threading
import time

import webview

import engine

APP_NAME = "Lecture PDF Maker"


def output_dir():
    docs = os.path.join(os.path.expanduser("~"), "Documents")
    if os.name == "nt":
        try:  # the real Documents folder, even if it was moved / synced to OneDrive
            import ctypes
            from ctypes import wintypes
            buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
            if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0:
                docs = buf.value
        except Exception:
            pass
    return os.path.join(docs, "Lecture Notes")


def open_path(path):
    if os.name == "nt":
        os.startfile(path)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


def _hwnd(window):
    try:
        return int(str(window.native.Handle))
    except Exception:
        return ctypes.windll.user32.FindWindowW(None, APP_NAME) if os.name == "nt" else 0


def apply_theme(window, theme):
    """Match the title bar and the taskbar/window icon to the app's light/dark theme (Windows only)."""
    if os.name != "nt":
        return
    hwnd = _hwnd(window)
    if not hwnd:
        return
    u32 = ctypes.windll.user32
    dark = ctypes.c_int(1 if theme == "dark" else 0)
    try:  # DWMWA_USE_IMMERSIVE_DARK_MODE
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))
    except Exception:
        pass
    ico = engine.resource_path("ui", "icon-dark.ico" if theme == "dark" else "icon.ico")
    u32.LoadImageW.restype = ctypes.c_void_p
    u32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
    for which, metric in ((0, 49), (1, 11)):  # ICON_SMALL / SM_CXSMICON, ICON_BIG / SM_CXICON
        size = u32.GetSystemMetrics(metric) or (16 if which == 0 else 32)
        if which == 1:
            size = max(size, 48)  # the taskbar picks the big icon; give it a crisp source
        h = u32.LoadImageW(None, ico, 1, size, size, 0x10)  # IMAGE_ICON, LR_LOADFROMFILE
        if h:
            u32.SendMessageW(hwnd, 0x80, which, h)  # WM_SETICON


class Api:
    def __init__(self):
        self._window = None
        self.job = None
        self.thread = None
        self.pdf = None
        self.folder = None
        self._last_push = 0
        self._last_done = None

    # ---- called from the page
    def start(self, url):
        if self.thread and self.thread.is_alive():
            return {"error": "Already working on one. Wait for it to finish or cancel it."}
        cls = engine.Batch if engine.is_playlist_url(url) else engine.Job
        self.job = cls(url, output_dir(), self._on_progress)
        self.folder = None
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        return {"ok": True}

    def set_theme(self, theme):
        self.theme = theme
        # apply now, and again shortly after: on startup the window may still reset its own icon
        for delay in (0, 1.0, 3.0):
            threading.Timer(delay, self._apply_theme, args=(theme,)).start()

    def _apply_theme(self, theme):
        if theme != getattr(self, "theme", theme):
            return  # a newer choice came in meanwhile
        try:
            apply_theme(self._window, theme)
        except Exception:
            pass

    def cancel(self):
        if self.job:
            self.job.cancel()

    def open_pdf(self):
        if self.pdf and os.path.exists(self.pdf):
            open_path(self.pdf)

    def show_in_folder(self):
        if self.folder and os.path.isdir(self.folder):
            open_path(self.folder)
        elif self.pdf and os.path.exists(self.pdf):
            if os.name == "nt":
                subprocess.Popen(["explorer", "/select,", os.path.normpath(self.pdf)])
            else:
                open_path(os.path.dirname(self.pdf))

    def open_folder(self):
        d = output_dir()
        os.makedirs(d, exist_ok=True)
        open_path(d)

    # ---- worker side
    def _js(self, fn, arg):
        if self._window:
            try:
                self._window.evaluate_js(f"window.lpm && window.lpm.{fn}({json.dumps(arg)})")
            except Exception:
                pass

    def _on_progress(self, d):
        now = time.time()
        if (now - self._last_push > 0.25 or d.get("pct", 0) >= 100 or d.get("done") != self._last_done
                or d.get("stage") != getattr(self, "_last_stage", None)):
            self._last_stage = d.get("stage")
            self._last_push = now
            self._last_done = d.get("done")
            self._js("onProgress", d)

    def _run(self):
        try:
            res = self.job.run()
            self.pdf = res.get("pdf")
            self.folder = res.get("folder")
            self._js("onDone", res)
        except engine.Cancelled:
            self._js("onCancelled", None)
        except engine.FriendlyError as e:
            self._js("onError", str(e))
        except Exception as e:  # keep the app alive and say something useful
            self._js("onError", f"Something went wrong ({type(e).__name__}). Try again, or try another video.")
            try:
                with open(os.path.join(output_dir(), "error-log.txt"), "a", encoding="utf-8") as f:
                    import traceback
                    f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + self.job.url + "\n")
                    traceback.print_exc(file=f)
            except Exception:
                pass

    def on_closing(self):
        if self.thread and self.thread.is_alive():
            self.job.cancel()
            self.thread.join(timeout=8)  # let it delete its temp files


def main():
    api = Api()
    html = engine.resource_path("ui", "index.html")
    window = webview.create_window(APP_NAME, url=html, js_api=api, width=500, height=700,
                                   min_size=(440, 640), background_color="#E7F1FC")
    api._window = window
    window.events.closing += api.on_closing
    # keep the light/dark choice between launches
    storage = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), APP_NAME)
    webview.start(icon=engine.resource_path("ui", "icon.ico" if os.name == "nt" else "icon.png"),
                  private_mode=False, storage_path=storage)


if __name__ == "__main__":
    main()
