"""Watches a game the app just started for a Denuvo error box.

Denuvo reports a failed activation in a message box from the game process, with
an 885xxxxx code in its text. 88500006 means the account behind the code is out
of activations, which the ticket can fix by itself.
"""

import ctypes
import os
import re
import sys
import time
from ctypes import wintypes

import save_watchdog as sw

CODE_RE = re.compile(r"\b(885\d{5})\b")
WM_GETTEXT, WM_GETTEXTLENGTH, WM_CLOSE = 0x000D, 0x000E, 0x0010
SMTO_ABORTIFHUNG = 0x0002


def install_dir(app_id) -> str:
    steam = sw.steam_path()
    return sw._install_dir(steam, str(app_id)) if steam else ""


def _text(user32, hwnd) -> str:
    n = ctypes.c_size_t()
    if not user32.SendMessageTimeoutW(hwnd, WM_GETTEXTLENGTH, 0, 0, SMTO_ABORTIFHUNG, 500, ctypes.byref(n)):
        return ""
    if not n.value:
        return ""
    buf = ctypes.create_unicode_buffer(n.value + 1)
    got = ctypes.c_size_t()
    user32.SendMessageTimeoutW(hwnd, WM_GETTEXT, n.value + 1, buf, SMTO_ABORTIFHUNG, 500, ctypes.byref(got))
    return buf.value


def scan(game_dir: str) -> dict | None:
    """{code, hwnds} for a visible window of the game showing an 885xxxxx code."""
    if sys.platform != "win32" or not game_dir:
        return None
    prefix = os.path.normcase(os.path.abspath(game_dir)).rstrip("\\/") + os.sep
    try:
        game_pids = {pid for pid, path in sw._process_paths()
                     if os.path.normcase(path).startswith(prefix)}
    except Exception:
        return None
    if not game_pids:
        return None

    user32 = ctypes.windll.user32
    user32.SendMessageTimeoutW.argtypes = (wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_void_p,
                                           wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t))
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    found = {"code": "", "hwnds": []}
    current = {"code": ""}

    def read(hwnd):
        m = CODE_RE.search(_text(user32, hwnd))
        if m and not current["code"]:
            current["code"] = m.group(1)

    def child(hwnd, _):
        read(hwnd)
        return True

    child_cb = proc(child)

    def top(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value not in game_pids:
            return True
        current["code"] = ""
        read(hwnd)
        user32.EnumChildWindows(hwnd, child_cb, 0)
        if current["code"]:
            found["hwnds"].append(hwnd)
            found["code"] = found["code"] or current["code"]
        return True

    user32.EnumWindows(proc(top), 0)
    return found if found["code"] else None


def watch(app_id, seconds: float = 300, every: float = 1.0) -> dict:
    """Waits for the game to start and then for a Denuvo error box. Stops early
    once the game has run and closed again."""
    game_dir = install_dir(app_id)
    if not game_dir:
        return {"found": False, "reason": "no_install_dir"}
    deadline = time.time() + seconds
    seen_running = False
    while time.time() < deadline:
        hit = scan(game_dir)
        if hit:
            return {"found": True, "code": hit["code"]}
        running = bool(sw._game_procs(game_dir))
        if running:
            seen_running = True
        elif seen_running:
            return {"found": False, "reason": "game_closed"}
        time.sleep(every)
    return {"found": False, "reason": "timeout"}


def close_game(app_id) -> bool:
    """Closes the error box and the game so the new code can be applied."""
    game_dir = install_dir(app_id)
    if not game_dir:
        return False
    hit = scan(game_dir)
    if hit:
        for hwnd in hit["hwnds"]:
            ctypes.windll.user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
    for _ in range(10):
        if not sw._game_running(game_dir):
            return True
        time.sleep(0.5)
    sw._kill_game(game_dir)
    for _ in range(10):
        if not sw._game_running(game_dir):
            return True
        time.sleep(0.5)
    return False
