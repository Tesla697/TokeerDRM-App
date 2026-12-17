"""
ost_setup.py — install / detect the OpenSteamTool engine.

Denuvo DRM codes only work if official OpenSteamTool (`OpenSteamTool.dll`) is the
active Steam unlock engine. Plain Steam, vanilla SteamTools and the internal
`mktl.dll` fork do NOT bridge the registry ticket, so a redeemed code fails with
Denuvo `88500000`. This module:

  • detects whether such an engine is present, and
  • installs the latest official OpenSteamTool (downloaded from GitHub) — backing
    up + disabling whatever engine is there, pointing OST at the existing
    `config\\stplug-in` library so the user keeps every game, then restarting Steam.

Usable from the app (import) and standalone (`python ost_setup.py`).
"""

import hashlib
import io
import os
import re
import sys
import stat
import json
import time
import zipfile
import subprocess
import urllib.parse
import urllib.request

OST_RELEASES_API = "https://api.github.com/repos/OpenSteam001/OpenSteamTool/releases/latest"
# The Denuvo-capable core now ships from BetterSteamTools (the merged upstream:
# structural detection, env-less tracking, eticket pinning, LegacyCDKey). Its
# public build has the on-demand eticket URL COMPILED OUT (empty), so we re-enable
# it at runtime via a seteticketurl() lua below — otherwise strict-Denuvo titles
# that need a launch-nonce-bound ticket fail with 88500012.
CUSTOM_OST_REPO   = "madoiscool/BetterSteamTools"
CUSTOM_OST_API    = f"https://api.github.com/repos/{CUSTOM_OST_REPO}/releases/latest"
# Preferred source: our own Cloudflare worker (redeem-redirect/ost-release.worker.js).
# It mirrors the release JSON (asset URLs rewritten to point back at the worker), asks
# GitHub once per cache window, and serves everyone from Cloudflare's edge, so a user
# never spends their IP's GitHub quota. api.github.com stays as the fallback for
# anyone who can't reach luastools.xyz.
# NOTE: this repo publishes the DLL inside OpenSteamTool-<tag>-Release.zip, not as a
# bare .dll asset, so there is no /releases/latest/download/OpenSteamTool.dll to fall
# back to. The asset name is remembered per tag instead (see _gh_meta).
OST_PROXY_RELEASE = "https://luastools.xyz/ost/latest"
# Same worker, one asset. Kept separately so a download can be retried through the
# mirror even when the release JSON came from api.github.com, and the other way round.
OST_PROXY_ASSET   = "https://luastools.xyz/ost/asset"
# The DLL updates itself from latest.toml on the updates branch, not from the release.
# We read it too, otherwise a DLL that just updated itself looks foreign whenever our
# cached release info is behind (rate limited, mirror blocked) and Fix puts the old
# build back, which then updates itself again.
BST_UPDATE_MIRRORS = (
    "https://raw.githubusercontent.com/madoiscool/BetterSteamTools/updates/{}",
    "https://cdn.jsdelivr.net/gh/madoiscool/BetterSteamTools@updates/{}",
    "https://git.lua.tools/luatools/BetterSteamTools/raw/branch/updates/{}",
)
# On-demand eticket mint endpoint (Cloudflare-fronted; origin IP hidden, rate
# limited). Written into a lua so the BetterSteamTools DLL enables minting.
ETICKET_URL       = "https://luastools.xyz/eticket"
_CUSTOM_MARKER    = ".tokeer_ost_custom"
OST_DLLS = ("dwmapi.dll", "xinput1_4.dll", "OpenSteamTool.dll")
ENGINE_CORES = ("OpenSteamTool.dll",)  # the only Denuvo-capable engine we support

# Competing unlock engines we neutralise so OpenSteamTool is the ONLY one active
# (this is what "switch to OST" really means, and what makes managers like LuaTools
# stop showing their own backend as active):
#   • FOREIGN_CORES   — other engines' core DLLs, disabled by name.
#   • FOREIGN_PROXIES — proxy-hijack DLLs an engine might use to inject that AREN'T
#     OST's (OST owns dwmapi.dll + xinput1_4.dll). Only disabled when their bytes tie
#     them to a known unlocker, so a legitimate Steam DLL is never touched.
# mktl.dll is an internal staff fork almost nobody runs. It used to count as a valid
# engine here, which backfired: its proxies were accepted as "OST is active", but
# install_custom_dll() always writes OpenSteamTool.dll — so on an mktl machine the
# enhanced DLL landed in a file Steam never loaded. It's now purely foreign, so those
# installs get repaired onto real OpenSteamTool instead.
FOREIGN_CORES = ("mktl.dll", "cloud_redirect.dll", "LumaCore.dll")
FOREIGN_PROXIES = ("hid.dll", "version.dll", "winhttp.dll")
# Steam never ships these, so any copy in the Steam folder was dropped there to hook
# Steam. Luma's DWrite.dll loaded ahead of OST and none of OST's hooks ever fired,
# so every game got 00 even with a good ticket.
FOREIGN_HOOKS = ("dwrite.dll",)
_OWN_MARKERS = (b"OpenSteamTool",)
# Bytes that positively identify a foreign unlocker's proxy/core. SteamTools' hid.dll
# carries NO "SteamTools"/"stplug" string, so we fingerprint it by its update hosts
# (update.steamui.com, stools.oss-cn-shanghai.aliyuncs.com) and its typo'd IPC class
# name "Vale_SteamIPC" — all verified against a real SteamTools hid.dll.
_FOREIGN_MARKERS = (
    b"cloud_redirect", b"SteamTools", b"steamtools", b"stplug", b"LuaTools", b"luatools",
    b"steamui.com", b"stools.oss", b"Vale_SteamIPC", b"LumaCore",
)

# DolinTools and Contrary leave a setup in the Steam folder that installing on top
# of never gets rid of, so Set it up kept failing for those users. When one of these
# names shows up (in a file name or inside a proxy DLL) the install can do Lark's
# reset first: wipe Steam's program files and let steam.exe download a clean copy.
RESET_NAMES = ("dolintools", "contrary", "skytools")
RESET_PROXIES = ("dwmapi.dll", "xinput1_4.dll", "version.dll", "hid.dll", "winhttp.dll", "dinput8.dll")
# What the reset leaves alone: the library, the account data and steam.exe itself.
# depotcache stays too, the manifests seeded there can't be downloaded again.
RESET_KEEP_DIRS = ("appcache", "config", "depotcache", "steam", "steamapps", "userdata")
RESET_KEEP_FILES = ("steam.exe",)
# These put their files straight back if they are left running.
RESET_PROCESSES = ("DolinTools.exe", "DolinToolsUpdater.exe", "DolinTools.Achievements.exe")

# Marker we drop in the Steam folder recording the OST release tag we installed, so
# we can tell (a) that WE set OST up here (→ a later breakage is a clobber to repair,
# not a first-time install) and (b) when a newer release is available (→ auto-update).
_VERSION_FILE = ".tokeer_ost_version"
_LATEST_TTL = 6 * 3600  # don't re-hit GitHub more than ~every 6h
_latest_cache = {"tag": None, "at": 0.0}

# Run console helpers (tasklist/taskkill/powershell) without flashing a window —
# the app is a windowed exe, so any console child would otherwise pop up.
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW

TOML = (
    "# Written by TokeerDRM — read the existing SteamTools library so every game\n"
    "# stays unlocked under OpenSteamTool.\n"
    "[manifest]\n"
    'url = "opensteamtool"\n\n'
    "[stats]\n"
    "enable_api = true\n\n"
    "[lua]\n"
    'paths = ["config/stplug-in"]\n'
)


def _noop(pct, msg):  # default progress sink
    pass


# --- cross-process progress (UAC) ------------------------------------------
# The elevated helper runs headless (no window), so it can't push progress to the
# UI directly. It writes pct/msg to this file; the un-elevated UI instance polls it
# while it waits, so the bar actually MOVES during an elevated install/uninstall
# instead of freezing at the value it had when the UAC prompt appeared.
def _progress_file():
    # Prefer %PUBLIC% (same path no matter which account UAC elevates to) so the
    # un-elevated UI and the elevated helper read/write the SAME file. Fall back to TEMP.
    base = (os.environ.get("PUBLIC") or os.environ.get("TEMP")
            or os.environ.get("TMP") or os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "tokeerdrm_engine_progress.json")


def write_progress(pct, msg):
    """Called (as a progress sink) by the elevated helper to publish its progress."""
    try:
        with open(_progress_file(), "w", encoding="utf-8") as f:
            json.dump({"pct": int(pct), "msg": str(msg)}, f)
    except Exception:
        pass


def read_progress():
    """(pct, msg) the elevated helper last published, or None."""
    try:
        with open(_progress_file(), "r", encoding="utf-8") as f:
            d = json.load(f)
        return int(d.get("pct", 0)), str(d.get("msg", ""))
    except Exception:
        return None


def clear_progress():
    try:
        os.remove(_progress_file())
    except OSError:
        pass


# The elevated helper runs headless and just sys.exit()s, so the un-elevated UI can't
# see its return value. It writes the result dict here; the UI reads it after the helper
# exits (e.g. to show the Defender -> LuaTools hint on a quarantine).
def _result_file():
    base = (os.environ.get("PUBLIC") or os.environ.get("TEMP")
            or os.environ.get("TMP") or os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "tokeerdrm_engine_result.json")


def write_result(d):
    try:
        with open(_result_file(), "w", encoding="utf-8") as f:
            json.dump(d, f)
    except Exception:
        pass


def read_result():
    try:
        with open(_result_file(), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def clear_result():
    try:
        os.remove(_result_file())
    except OSError:
        pass


# Shown when Windows Defender (Tamper Protection) quarantines the PUA-flagged official
# OpenSteamTool and our exclusion can't be added. LuaTools ships an unflagged build, so
# we route the user there to install the engine, then they redeem here.
LUATOOLS_HINT = ("Windows Defender (Tamper Protection) is blocking OpenSteamTool. "
                 "Install the engine with LuaTools instead - open LuaTools, go to Mode, "
                 "and Switch to OpenSteamTools - then come back here and redeem. "
                 "Get LuaTools at lua.tools")
LUATOOLS_URL = "https://lua.tools"


# ---------------------------------------------------------------------------
# Steam location + engine detection
# ---------------------------------------------------------------------------

def _argv_steam_path():
    """The Steam folder the app handed an elevated helper. An admin password at the
    UAC prompt runs the helper as another account whose registry points somewhere
    else (or nowhere), so it must use the folder the user's own app saw."""
    if "--steam-path" in sys.argv:
        i = sys.argv.index("--steam-path")
        if i + 1 < len(sys.argv):
            return sys.argv[i + 1]
    return None


def steam_path():
    """Resolve the Steam install dir from the registry (Windows only)."""
    p = _argv_steam_path()
    if p and os.path.exists(os.path.join(p, "steam.exe")):
        return p
    try:
        import winreg
    except ImportError:
        return None
    for root, key, val in (
        (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
    ):
        try:
            with winreg.OpenKey(root, key) as k:
                p = winreg.QueryValueEx(k, val)[0].replace("/", "\\")
                if os.path.exists(os.path.join(p, "steam.exe")):
                    return p
        except OSError:
            continue
    return None


def _process_running(name):
    try:
        out = subprocess.run(["tasklist", "/fi", f"imagename eq {name}"],
                             capture_output=True, text=True, timeout=10,
                             creationflags=_NO_WINDOW).stdout.lower()
        return name.lower() in out
    except Exception:
        return False


def _steam_running():
    return _process_running("steam.exe")


def _toml_points_at_stplugin(sp):
    """True if opensteamtool.toml exists and tells OST to read config\\stplug-in."""
    p = os.path.join(sp, "opensteamtool.toml")
    try:
        with open(p, "r", encoding="utf-8", errors="ignore") as f:
            return "stplug-in" in f.read()
    except OSError:
        return False


def missing_engine_files(sp=None):
    """Engine files that should be in the Steam folder but aren't."""
    sp = sp or steam_path()
    if not sp:
        return list(OST_DLLS)
    return [d for d in OST_DLLS if not os.path.exists(os.path.join(sp, d))]


def _proxy_is_engine(sp):
    """True only if the dwmapi/xinput1_4 hijack proxies belong to official
    OpenSteamTool — i.e. they reference OpenSteamTool.dll.

    SteamTools uses the SAME proxy names but its DLLs don't reference OpenSteamTool,
    so when SteamTools is the active engine these proxies are SteamTools' and the
    registry ticket is never bridged (Denuvo 88500000 / code 00) even though
    OpenSteamTool.dll is sitting right there. Checking the proxy bytes catches that.

    An mktl-fork proxy fails here too, on purpose: it loads mktl.dll, which never
    receives the enhanced DLL, so such installs must fall through to a full install."""
    present = [d for d in ("dwmapi.dll", "xinput1_4.dll") if os.path.exists(os.path.join(sp, d))]
    if not present:
        return False
    for d in present:
        try:
            with open(os.path.join(sp, d), "rb") as f:
                data = f.read()
        except OSError:
            return False
        if b"OpenSteamTool" not in data:
            return False  # SteamTools' / mktl's / a stock DLL — OST isn't active
    if _dwmapi_loops(sp):
        return False
    return True


def _dwmapi_loops(sp):
    """True when Steam's dwmapi.dll is the official OST 1.4.8 proxy. It forwards every
    export to DWMAPI.<name>, its own name. Steam's 2026-12-16 SteamUI.dll imports
    DwmSetWindowAttribute, the forward loops back and Steam stops at
    "Failed to load steamui.dll". The BetterSteamTools proxy calls System32 instead."""
    try:
        with open(os.path.join(sp, "dwmapi.dll"), "rb") as f:
            return b"DWMAPI.DwmSetWindowAttribute" in f.read()
    except OSError:
        return False


def _proxies_from_zip(raw):
    """dwmapi.dll + xinput1_4.dll out of a release zip, or {} if either is missing or
    the dwmapi is the looping one."""
    out = {}
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            for n in z.namelist():
                base = os.path.basename(n)
                if base in ("dwmapi.dll", "xinput1_4.dll"):
                    out[base] = z.read(n)
    except Exception:
        return {}
    if len(out) != 2 or b"DWMAPI.DwmSetWindowAttribute" in out["dwmapi.dll"]:
        return {}
    return out


def _disable_file(path):
    """Rename path → path.bak (replacing any stale .bak). Returns True if moved."""
    if not os.path.exists(path):
        return False
    try:
        bak = path + ".bak"
        if os.path.exists(bak):
            os.remove(bak)
        os.replace(path, bak)
        return True
    except Exception:
        return False


def _disable_foreign_engines(sp):
    """Neutralise every OTHER unlock engine so ONLY OpenSteamTool is active.

    Without this, installing OST's proxies makes OST *function*, but a leftover core
    like cloud_redirect.dll stays on disk — so managers such as LuaTools, which judge
    the active backend by file presence, keep showing CloudRedirect as ACTIVE and ask
    the user to switch manually. Disabling the foreign core (and any foreign proxy)
    is exactly what their "Switch to OpenSteamTool" button does. Returns names disabled."""
    disabled = []
    for core in FOREIGN_CORES:
        if _disable_file(os.path.join(sp, core)):
            disabled.append(core)
    for name in _foreign_hooks(sp):
        if _disable_file(os.path.join(sp, name)):
            disabled.append(name)
    return disabled


def _foreign_hooks(sp):
    """Another engine's DLLs that Steam itself loads from its folder. While any of
    these are there they hook Steam alongside OST and can starve it (code 00)."""
    found = [h for h in FOREIGN_HOOKS if os.path.exists(os.path.join(sp, h))]
    for proxy in FOREIGN_PROXIES:
        p = os.path.join(sp, proxy)
        if not os.path.exists(p):
            continue
        try:
            with open(p, "rb") as f:
                data = f.read()
        except OSError:
            continue
        if any(m in data for m in _OWN_MARKERS):
            continue  # it's ours — leave it
        # Only flag a proxy we can positively tie to a known unlocker, so we never
        # rename a legitimate Steam DLL out from under Steam.
        if any(s in data for s in _FOREIGN_MARKERS):
            found.append(proxy)
    return found


def reset_needed(sp=None):
    """Names of the DolinTools / Contrary leftovers in the Steam folder, [] if none."""
    sp = sp or steam_path()
    if not sp:
        return []
    try:
        entries = os.listdir(sp)
    except OSError:
        return []
    found = [e for e in entries if any(n in e.lower() for n in RESET_NAMES)]
    for entry in entries:
        if entry.lower() not in RESET_PROXIES or entry in found:
            continue
        try:
            with open(os.path.join(sp, entry), "rb") as f:
                data = f.read().lower()
        except OSError:
            continue
        if any(n.encode() in data or n.encode("utf-16le") in data for n in RESET_NAMES):
            found.append(entry)
    return found


def _restart_steam_if_hooked(sp, disabled):
    """A disabled hook DLL stays loaded in a running Steam until it restarts."""
    if any(n not in FOREIGN_CORES for n in disabled) and _steam_running():
        _shutdown_steam(sp)
        _start_steam(sp)


def engine_status():
    """Is a Denuvo-capable engine present, ACTIVE, AND configured?  Returns a status dict.

    `installed` = engine DLLs present.  `ready` additionally requires (a) the toml to
    point OST at config\\stplug-in, and (b) the hijack proxies to actually be the
    engine's — not SteamTools' (which would leave SteamTools active → code 00)."""
    sp = steam_path()
    if not sp:
        return {"steam_path": None, "engine": None, "installed": False, "proxy_ok": False,
                "toml_ok": False, "ready": False, "steam_running": False}
    # Auto-heal: strip any leftover cloud-save integration (it crashed users' Steam).
    # Runs on every launch; cheap no-op once clean.
    try:
        disable_cloud(sp)
    except Exception:
        pass
    engine = next((c for c in ENGINE_CORES if os.path.exists(os.path.join(sp, c))), None)
    # The hijack proxies must also be there for the core to load.
    hijack = all(os.path.exists(os.path.join(sp, d)) for d in ("dwmapi.dll", "xinput1_4.dll"))
    installed = bool(engine and hijack)
    # The hijack proxies must belong to OpenSteamTool, not SteamTools/mktl.
    proxy_ok = _proxy_is_engine(sp)
    toml_ok = _toml_points_at_stplugin(sp)
    foreign = _foreign_hooks(sp)
    return {
        "steam_path": sp,
        "engine": engine,
        "installed": installed,
        "proxy_ok": proxy_ok,
        "toml_ok": toml_ok,
        "foreign": foreign,
        "reset": reset_needed(sp),
        "old_proxy": _dwmapi_loops(sp),
        "ready": installed and toml_ok and proxy_ok and not foreign,
        "steam_running": _steam_running(),
    }


def latest_release_tag(timeout=15):
    """Latest BetterSteamTools release tag (our mirror first), cached ~6h. None on failure."""
    now = time.time()
    if _latest_cache["tag"] and (now - _latest_cache["at"]) < _LATEST_TTL:
        return _latest_cache["tag"]
    try:
        data, _src = _release_json(timeout=timeout)
        tag = (data or {}).get("tag_name")
        if tag:
            _latest_cache.update(tag=tag, at=now)
        return tag
    except Exception:
        return None


def installed_tag(sp=None):
    """The OST release tag we last installed here (from the marker), or None."""
    sp = sp or steam_path()
    if not sp:
        return None
    try:
        with open(os.path.join(sp, _VERSION_FILE), "r", encoding="utf-8") as f:
            return (f.read().strip() or None)
    except OSError:
        return None


def _stamp_version(sp, tag):
    if not (sp and tag):
        return
    try:
        with open(os.path.join(sp, _VERSION_FILE), "w", encoding="utf-8") as f:
            f.write(tag)
    except OSError:
        pass


def ensure_engine():
    """Decide what the engine needs — WITHOUT elevating. Returns a dict:
        {action, status, installed_tag, latest_tag}
    action is one of:
      'none'   — ready and current; nothing to do.
      'install'— never set up by us (no marker) and not ready → first-time, let the
                 user click (don't surprise them with a UAC prompt on first launch).
      'repair' — we installed OST here before (marker present) but it's now broken
                 (Steam update clobbered the DLLs/toml) → safe to auto-fix.
      'update' — ready, but a newer OST release exists → auto-update.
    The caller (app) acts on 'repair'/'update' automatically and shows the banner for
    'install'."""
    st = engine_status()
    sp = st.get("steam_path")
    seen = installed_tag(sp)
    if not st.get("ready"):
        # Leftovers that need the Steam reset are never repaired on our own: the
        # reset deletes files, so the user has to click and confirm it.
        auto = bool(seen) and not st.get("reset")
        return {"action": ("repair" if auto else "install"), "status": st,
                "installed_tag": seen, "latest_tag": None}
    latest = latest_release_tag()
    if latest and seen and latest != seen:
        return {"action": "update", "status": st, "installed_tag": seen, "latest_tag": latest}
    return {"action": "none", "status": st, "installed_tag": seen, "latest_tag": latest}


def _ensure_stplugin_dir(sp):
    """OST's toml points at config\\stplug-in (the SteamTools library). A user who never
    had SteamTools won't have that folder, so OST's lua path would be missing. Create it
    if absent (no-op if it already exists) so the redirect always resolves.

    Also drops the eticket-enable lua here, so it lands on EVERY setup path (both the
    standard install via _ensure_toml and the custom-DLL install which calls this
    directly)."""
    try:
        os.makedirs(os.path.join(sp, "config", "stplug-in"), exist_ok=True)
    except OSError:
        pass
    _ensure_eticket_lua(sp)


def _ensure_eticket_lua(sp):
    """Enable on-demand eticket minting on the BetterSteamTools DLL.

    That DLL is built with the eticket URL compiled out (empty), so minting is
    off by default. OST parses every .lua in config\\stplug-in and exposes
    seteticketurl(); dropping this one-line lua points the DLL at our backend so
    strict-Denuvo titles get a launch-nonce-bound ticket instead of 88500012.
    Idempotent — rewritten only when missing or stale so a URL change propagates."""
    try:
        d = os.path.join(sp, "config", "stplug-in")
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, "tokeer_eticket.lua")
        want = f'seteticketurl("{ETICKET_URL}")\n'
        if os.path.exists(p):
            with open(p, "r", encoding="utf-8", errors="ignore") as f:
                if f.read().strip() == want.strip():
                    return
        with open(p, "w", encoding="utf-8") as f:
            f.write(want)
    except OSError:
        pass


def _ensure_toml(sp):
    """Make sure OST reads config\\stplug-in WITHOUT clobbering an existing toml.
    Backs up any existing file, then merges the lua path. OST hot-reloads it."""
    _ensure_stplugin_dir(sp)
    p = os.path.join(sp, "opensteamtool.toml")
    if not os.path.exists(p):
        with open(p, "w", encoding="utf-8") as f:
            f.write(TOML)
        return
    with open(p, "r", encoding="utf-8", errors="ignore") as f:
        content = f.read()
    if "stplug-in" in content:
        return  # already configured
    try:
        with open(p + ".tokeer.bak", "w", encoding="utf-8") as f:
            f.write(content)
    except OSError:
        pass
    if re.search(r"(?im)^\s*\[lua\]", content):
        if re.search(r"(?im)^\s*paths\s*=\s*\[", content):
            content = re.sub(r'(?im)^(\s*paths\s*=\s*\[)',
                             r'\1"config/stplug-in", ', content, count=1)
        else:
            content = re.sub(r'(?im)^(\s*\[lua\][^\n]*\n)',
                             r'\1paths = ["config/stplug-in"]\n', content, count=1)
    else:
        content = content.rstrip() + '\n\n[lua]\npaths = ["config/stplug-in"]\n'
    with open(p, "w", encoding="utf-8") as f:
        f.write(content)


# ---------------------------------------------------------------------------
# Steam Cloud saves (CloudRedirect)
# ---------------------------------------------------------------------------
# Steam refuses Cloud RPCs for apps the account doesn't own, so unlocked games
# silently never persist their saves. OpenSteamTool can host CloudRedirect's
# cloud_redirect.dll in-process (Hooks_NetPacket → CloudRedirectHost) and answer
# those RPCs itself, which is the actual save fix.
#
# We install the DLL into <Steam>\opensteamtool\ rather than the Steam root on
# purpose: managers like LuaTools decide which backend is "active" purely by
# looking for <Steam>\cloud_redirect.dll, so a root copy makes them report
# CloudRedirect as the active engine and nag the user to switch. A subfolder copy
# (with [cloud].library pointing at it) gets the fix WITHOUT tripping that check —
# which is why cloud_redirect.dll stays in FOREIGN_CORES above.
#
# No sign-in is needed: with no %APPDATA%\CloudRedirect\config.json the DLL runs
# in local-only mode and stores saves on disk. Google Drive / OneDrive sync is an
# optional extra the user sets up in CloudRedirect's own app.
CLOUD_DLL = "cloud_redirect.dll"
CLOUD_DIR = "opensteamtool"
CLOUD_REL = CLOUD_DIR + "/" + CLOUD_DLL     # as written into the toml


def _cloud_dll_dest(sp):
    return os.path.join(sp, CLOUD_DIR, CLOUD_DLL)


def _cloud_dll_source(sp):
    """Find a cloud_redirect.dll we can install, or None.

    Ordered most-trusted first: one we already installed, then copies our own
    installer / _disable_foreign_engines set aside, then one bundled with the app."""
    bundled = os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))),
                           CLOUD_DLL)
    for c in (_cloud_dll_dest(sp),
              os.path.join(sp, CLOUD_DLL),
              os.path.join(sp, CLOUD_DLL + ".bak"),
              os.path.join(sp, "tokeer-engine-backup", CLOUD_DLL),
              bundled):
        try:
            # A truncated/placeholder file would just fail to load inside Steam, so
            # require a plausible PE before we call cloud saves "available".
            if os.path.exists(c) and os.path.getsize(c) > 200_000:
                with open(c, "rb") as f:
                    if f.read(2) == b"MZ":
                        return c
        except OSError:
            continue
    return None


def _split_cloud_section(content):
    """Split a toml into (everything except [cloud], the [cloud] body lines).

    Done line-by-line rather than with a regex: section headers are trivially
    recognisable, and a multiline/dotall regex here silently eats the newline after
    "[cloud]" (producing "[cloud]enabled = true", which OST then ignores)."""
    other, body, in_cloud = [], [], False
    for line in content.splitlines():
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            in_cloud = stripped.lower() == "[cloud]"
            if in_cloud:
                continue          # drop the header; we re-emit it ourselves
        (body if in_cloud else other).append(line)
    return other, body


def _active_core(sp):
    """Which engine core the hijack proxies actually load, or None.

    A leftover OpenSteamTool.dll often sits next to a foreign engine's proxy, but
    Steam only ever loads the core the proxy names — so "is this feature supported?"
    has to be answered against that DLL, not whichever one happens to be on disk.
    Returns None when the proxies belong to something else (SteamTools, mktl)."""
    seen_proxy = False
    for proxy in ("xinput1_4.dll", "dwmapi.dll"):
        try:
            with open(os.path.join(sp, proxy), "rb") as f:
                data = f.read()
        except OSError:
            continue
        seen_proxy = True
        for core in ENGINE_CORES:
            if core.encode() in data and os.path.exists(os.path.join(sp, core)):
                return core
    if seen_proxy:
        return None  # a proxy is installed, but it doesn't load our engine
    return next((c for c in ENGINE_CORES if os.path.exists(os.path.join(sp, c))), None)


def _toml_cloud_enabled(content):
    """True if the toml has [cloud] with enabled = true."""
    _, body = _split_cloud_section(content)
    return any(re.match(r'(?i)\s*enabled\s*=\s*true\s*$', l) for l in body)


def cloud_status():
    """Where Steam Cloud save redirection stands. Keys:
        available — we have a cloud_redirect.dll to install
        enabled   — toml says [cloud].enabled = true AND the DLL is in place
        supported — the active engine actually contains the CloudRedirect host"""
    sp = steam_path()
    if not sp:
        return {"steam_path": None, "available": False, "enabled": False,
                "supported": False}

    dll_ok = os.path.exists(_cloud_dll_dest(sp))
    try:
        with open(os.path.join(sp, "opensteamtool.toml"), "r",
                  encoding="utf-8", errors="ignore") as f:
            toml_on = _toml_cloud_enabled(f.read())
    except OSError:
        toml_on = False

    return {
        "steam_path": sp,
        # DISABLED app-wide (2026-07): the bundled cloud_redirect.dll crashes current
        # Steam builds when the engine loads it. Report unavailable/unsupported so the
        # enable prompt and the redeem gate never fire again; `enabled` stays real so
        # the auto-heal in engine_status() can detect and strip any leftover install.
        "available": False,
        "supported": False,
        "enabled": bool(dll_ok and toml_on),
    }


def _ensure_cloud_toml(sp):
    """Turn [cloud] on in opensteamtool.toml, preserving everything else."""
    p = os.path.join(sp, "opensteamtool.toml")
    try:
        with open(p, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()
    except OSError:
        content = TOML

    # Lift out any existing [cloud] section, keep whatever settings we don't own
    # (so a hand-tuned key survives), and re-emit the section fresh. Rebuilding it
    # rather than patching in place keeps this idempotent.
    other, body = _split_cloud_section(content)
    keep = [l for l in body
            if l.strip()
            and not re.match(r'(?i)\s*(enabled|library)\s*=', l)]

    block = ["[cloud]", "enabled = true", f'library = "{CLOUD_REL}"'] + keep
    content = "\n".join(other).rstrip() + "\n\n" + "\n".join(block) + "\n"

    with open(p, "w", encoding="utf-8") as f:
        f.write(content)


def enable_cloud(progress=_noop):
    """DISABLED. Loading the bundled cloud_redirect.dll crashes current Steam builds,
    so cloud saves are turned off app-wide. Kept as a stub so any lingering caller
    gets a clean refusal instead of installing the crashing DLL."""
    return {"ok": False, "message": "Cloud saves are temporarily disabled."}


_cloud_bounce_done = False  # only bounce Steam once per process to reclaim the dll


def disable_cloud(sp=None, bounce_steam=True):
    """Tear down the cloud-save integration so it can't crash Steam:
      1. Strip the [cloud] section from the toml (the engine bails out before it ever
         loads the DLL, so this alone stops the crash — and it works while Steam runs).
      2. Delete the bundled cloud_redirect.dll. If Steam has it locked, close Steam,
         delete it, and restart Steam — but at most ONCE per app run, so a stuck
         delete can't turn into a Steam-restart loop.
    Idempotent and cheap once clean. Returns {"ok", "changed"}."""
    global _cloud_bounce_done
    sp = sp or steam_path()
    if not sp:
        return {"ok": False, "changed": False}

    changed = False
    p = os.path.join(sp, "opensteamtool.toml")
    try:
        with open(p, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()
        if re.search(r'(?im)^\s*\[cloud\]\s*$', content):
            other, _ = _split_cloud_section(content)
            with open(p, "w", encoding="utf-8") as f:
                f.write("\n".join(other).rstrip() + "\n")
            changed = True
    except OSError:
        pass

    dll = _cloud_dll_dest(sp)
    if os.path.exists(dll):
        try:
            os.remove(dll)
            changed = True
        except OSError:
            # Locked by a running Steam — bounce Steam once to reclaim + delete it.
            if bounce_steam and not _cloud_bounce_done and _steam_running():
                _cloud_bounce_done = True
                _shutdown_steam(sp)
                try:
                    os.remove(dll)
                    changed = True
                except OSError:
                    pass  # [cloud] is already stripped, so it won't load regardless
                _start_steam(sp)

    return {"ok": True, "changed": changed}


# ---------------------------------------------------------------------------
# Steam process control
# ---------------------------------------------------------------------------

def _shutdown_steam(sp, progress=None, lo=0, hi=0):
    """Ask Steam to close and wait for it. If a `progress` sink + lo/hi range are given,
    tick the bar up while we wait so it doesn't freeze for the (up to 30s) close."""
    exe = os.path.join(sp, "steam.exe")
    try:
        subprocess.run([exe, "-shutdown"], timeout=20, creationflags=_NO_WINDOW)
    except Exception:
        pass
    for i in range(30):
        if not _steam_running():
            if progress and hi > lo:
                progress(hi, "Closing Steam…")
            return
        if progress and hi > lo:
            progress(min(hi, lo + i), "Closing Steam…")
        time.sleep(1)
    # hard kill anything still alive (steam + a stray SteamTools manager)
    for name in ("steam.exe", "SteamTools.exe"):
        subprocess.run(["taskkill", "/f", "/im", name], capture_output=True, creationflags=_NO_WINDOW)
    time.sleep(2)


def _start_steam(sp):
    launch_as_desktop_user(os.path.join(sp, "steam.exe"))


def _is_link(path):
    """Junction or symlink. A recursive delete must never walk into one."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or bool(
        getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _wipe(path):
    """Delete a file or a whole folder. Returns how many files stayed behind."""
    if _is_link(path):
        for remove in (os.remove, os.rmdir):
            try:
                remove(path)
                return 0
            except OSError:
                pass
        return 1
    if os.path.isdir(path):
        try:
            names = os.listdir(path)
        except OSError:
            return 1
        left = sum(_wipe(os.path.join(path, n)) for n in names)
        try:
            os.rmdir(path)
        except OSError:
            left = left or 1
        return left
    try:
        os.chmod(path, stat.S_IWRITE)   # a read-only file won't delete on Windows
        os.remove(path)
        return 0
    except OSError:
        return 1


def _reset_steam_files(sp):
    """Lark's reset: delete everything in the Steam folder except the library, the
    account data and steam.exe. Run with Steam closed. Returns how many files could
    not be removed, or -1 if the folder doesn't look like Steam (nothing is touched)."""
    root = os.path.abspath(sp).rstrip("\\/")
    if not os.path.splitdrive(root)[1].strip("\\/"):
        return -1   # a drive root
    if not (os.path.isfile(os.path.join(root, "steam.exe"))
            and os.path.isdir(os.path.join(root, "steamapps"))):
        return -1
    left = moved = 0
    for name in os.listdir(root):
        path = os.path.join(root, name)
        if _is_link(path):
            continue   # could point anywhere
        keep = RESET_KEEP_DIRS if os.path.isdir(path) else RESET_KEEP_FILES
        if name.lower() in keep:
            continue
        if os.path.isdir(os.path.join(path, "steamapps")):
            continue   # a second game library someone put inside the Steam folder
        stuck = _wipe(path)
        if stuck and os.path.isfile(path):
            # A DLL some process still has loaded can't be deleted but can be
            # renamed, and under another name nothing loads it again.
            try:
                os.replace(path, os.path.join(root, f"tokeer-removed-{int(time.time())}-{moved}.old"))
                moved += 1
                stuck = 0
            except OSError:
                pass
        left += stuck
    return left


def reset_steam(sp, progress=_noop, wait_s=900):
    """Wipe Steam's program files and wait for steam.exe to put a clean copy back.
    The engine goes with them, so the install has to run after this. Uses the first
    half of the progress bar. Returns {ok, message}."""
    progress(2, "Closing Steam…")
    _shutdown_steam(sp, progress, lo=2, hi=8)
    for name in ("steamwebhelper.exe",) + RESET_PROCESSES:
        subprocess.run(["taskkill", "/f", "/im", name], capture_output=True, creationflags=_NO_WINDOW)
    time.sleep(2)

    progress(10, "Removing the old Steam files…")
    left = _reset_steam_files(sp)
    if left < 0:
        return {"ok": False, "message": f"{sp} doesn't look like a Steam folder, so nothing was removed."}

    waiting = "Steam is downloading a clean copy of itself…"
    progress(16, waiting)
    _start_steam(sp)
    start = time.time()
    while time.time() - start < wait_s:
        # steamwebhelper only starts once the real client is unpacked and running.
        if (all(os.path.exists(os.path.join(sp, f)) for f in ("steamclient64.dll", "steamui.dll"))
                and _process_running("steamwebhelper.exe")):
            time.sleep(8)
            return {"ok": True, "left": left}
        progress(16 + min(32, int((time.time() - start) / 6)), waiting)
        time.sleep(3)
    return {"ok": False, "message": "Steam is still downloading a clean copy of itself. "
                                    "Wait until it opens, then click Set it up again."}


def is_admin():
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


# --- which Windows account Steam runs as -----------------------------------
# On a standard Windows account, approving a UAC prompt with an admin's password
# runs the program as THAT admin, with the admin's HKCU. Denuvo tickets live in
# HKCU, so a ticket written under one account is invisible to a Steam running as
# another (Denuvo 88500000, "no ticket"). Our elevated helpers used to restart
# Steam themselves, which put Steam on the admin account. These keep Steam on the
# person at the desk and send the ticket to whichever account Steam really uses.

def launch_as_desktop_user(target):
    """Open an exe or URL as the logged-in desktop user, not elevated. From an
    elevated process, Explorer (which runs as the desktop user) does the launch."""
    if is_admin():
        try:
            subprocess.Popen(["explorer.exe", target], creationflags=_NO_WINDOW)
            return
        except Exception:
            pass
    try:
        os.startfile(target)  # noqa: S606
    except Exception:
        subprocess.Popen([target], creationflags=_NO_WINDOW)


def steam_pids():
    """PIDs of every running steam.exe."""
    try:
        out = subprocess.run(["tasklist", "/fi", "imagename eq steam.exe", "/fo", "csv", "/nh"],
                             capture_output=True, text=True, creationflags=_NO_WINDOW).stdout
    except Exception:
        return set()
    pids = set()
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) > 1 and parts[0].lower() == "steam.exe" and parts[1].isdigit():
            pids.add(int(parts[1]))
    return pids


def _active_steam_pid(root, prefix=""):
    """The pid Steam recorded under <root>\\<prefix>Software\\Valve\\Steam\\ActiveProcess.
    Steam writes it into the hive of the account it runs as."""
    import winreg
    try:
        with winreg.OpenKey(root, prefix + r"Software\Valve\Steam\ActiveProcess") as k:
            return int(winreg.QueryValueEx(k, "pid")[0])
    except Exception:
        return 0


def loaded_steam_hives():
    """SIDs of loaded user hives (HKEY_USERS) that have Steam settings in them."""
    import winreg
    sids = []
    try:
        with winreg.OpenKey(winreg.HKEY_USERS, "") as users:
            i = 0
            while True:
                try:
                    sid = winreg.EnumKey(users, i)
                except OSError:
                    break
                i += 1
                if not sid.startswith("S-1-5-21-") or sid.endswith("_Classes"):
                    continue
                try:
                    winreg.OpenKey(winreg.HKEY_USERS, sid + r"\Software\Valve\Steam").Close()
                    sids.append(sid)
                except OSError:
                    pass
    except OSError:
        pass
    return sids


def steam_on_other_account():
    """True when Steam is running but NOT as this process's account (it never
    recorded its pid in our HKCU). Only meaningful when we aren't admin."""
    import winreg
    running = steam_pids()
    return bool(running) and _active_steam_pid(winreg.HKEY_CURRENT_USER) not in running


def ticket_hives():
    """User hives (SIDs) a ticket must also go into, besides our own HKCU. Needs
    admin to write them. Steam running: the hive Steam recorded its pid in. Steam
    not running (or unmatched): every loaded hive with Steam in it, since we can't
    tell which account will start it."""
    import winreg
    hives = loaded_steam_hives()
    running = steam_pids()
    if running:
        owners = [s for s in hives if _active_steam_pid(winreg.HKEY_USERS, s + "\\") in running]
        if owners:
            return owners
    return hives


def _packaged() -> bool:
    """True when running as a built app, under EITHER packager: PyInstaller sets
    sys.frozen, Nuitka sets the module global __compiled__."""
    return bool(getattr(sys, "frozen", False)) or ("__compiled__" in globals())


def _self_exe() -> str:
    """Absolute path to the real launched executable.

    PyInstaller points sys.executable at the app exe. Nuitka onefile points
    sys.executable at a throwaway python.exe inside its extraction temp dir (which
    is what caused "Windows cannot find ...python.exe" on relaunch) and instead
    exports the true onefile exe path in NUITKA_ONEFILE_BINARY."""
    onefile = os.environ.get("NUITKA_ONEFILE_BINARY")
    if onefile:
        return onefile
    # Nuitka but the env var is missing (version drift / standalone): sys.argv[0]
    # is the launched exe, whereas sys.executable is the temp python.exe.
    if "__compiled__" in globals():
        return os.path.abspath(sys.argv[0])
    return sys.executable


def relaunch_elevated(flag="--install-engine", timeout_s=240, on_progress=None):
    """Relaunch this program elevated (UAC prompt) with `flag`, and block until it
    finishes. Raises if the prompt is declined. The elevated instance handles the
    flag in the app's __main__ (install/uninstall) headless and exits.

    on_progress(): if given, called every ~250ms while we wait for the elevated
    helper, so the caller can pump cross-process progress to the UI."""
    import ctypes
    from ctypes import wintypes

    if _packaged():
        target, params = _self_exe(), flag
    else:
        target = sys.executable  # python.exe
        params = f'"{os.path.abspath(__file__).replace("ost_setup.py", "tokeer_drm.py")}" {flag}'
    sp = steam_path()
    if sp:
        params += f' --steam-path "{sp.rstrip(chr(92))}"'

    class SHELLEXECUTEINFOW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
            ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
            ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
            ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
            ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE),
        ]
    SEE_MASK_NOCLOSEPROCESS = 0x00000040
    sei = SHELLEXECUTEINFOW()
    sei.cbSize = ctypes.sizeof(sei)
    sei.fMask = SEE_MASK_NOCLOSEPROCESS
    sei.lpVerb = "runas"
    sei.lpFile = target
    sei.lpParameters = params
    sei.nShow = 1
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(sei)):
        raise RuntimeError("Administrator approval was declined.")
    if sei.hProcess:
        # Poll-wait so we can pump the elevated helper's progress to the UI instead of
        # blocking opaquely. WAIT_TIMEOUT (0x102) = still running.
        deadline = time.time() + timeout_s
        while True:
            r = ctypes.windll.kernel32.WaitForSingleObject(sei.hProcess, 250)
            if r != 0x102:  # signalled / failed → done
                break
            if on_progress:
                try:
                    on_progress()
                except Exception:
                    pass
            if time.time() > deadline:
                break
        ctypes.windll.kernel32.CloseHandle(sei.hProcess)


def _add_defender_exclusion(path):
    """Best-effort: exclude the Steam folder from Defender so the OpenSteamTool
    DLLs aren't quarantined as PUA. Needs admin; silently no-ops otherwise."""
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             f"Add-MpPreference -ExclusionPath '{path}' -ErrorAction SilentlyContinue"],
            capture_output=True, timeout=40, creationflags=_NO_WINDOW,
        )
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Download + install
# ---------------------------------------------------------------------------

def _download_release_zip(progress):
    # Every engine file (dwmapi.dll, xinput1_4.dll, OpenSteamTool.dll) comes from the
    # latest BetterSteamTools release, our mirror first. The old OpenSteam001 zip is
    # never used: its dwmapi.dll loops and stops the current Steam from starting.
    progress(10, "Finding latest OpenSteamTool release…")
    rel, _src = _release_json(timeout=30)
    if not rel:
        raise RuntimeError("couldn't reach the release server, try again in a minute")
    asset = next((a for a in rel.get("assets", []) or []
                  if "release" in a.get("name", "").lower() and a.get("name", "").lower().endswith(".zip")),
                 None)
    if not asset:
        raise RuntimeError("the BetterSteamTools release zip wasn't found")
    progress(20, f"Downloading {asset.get('name')}…")
    raw, err = _download_dll_asset(asset.get("browser_download_url") or "",
                                   rel.get("tag_name") or "", asset.get("name") or "",
                                   lambda p, m: progress(20 + max(0, p - 15) * 18 // 45, m),
                                   _asset_digest(asset))
    if not raw:
        raise RuntimeError(err or "the download didn't finish, try again in a minute")
    if not _proxies_from_zip(raw):
        raise RuntimeError("the BetterSteamTools zip is missing its engine files")
    return raw


def install_ost(progress=_noop, fallback_zip=None, force=False):
    """Install official OpenSteamTool. Returns {ok, message}.

    fallback_zip: optional path to a bundled OpenSteamTool-Release.zip used if the
    GitHub download fails (offline).
    force: re-download and replace the engine DLLs even if they're already present —
    used for updates (the config-only shortcut would otherwise skip the new build)."""
    sp = steam_path()
    if not sp:
        return {"ok": False, "message": "Steam not found. Install/run Steam first."}

    # Config-only path: OST is already installed (e.g. the user set it up
    # manually) but the toml isn't pointing at config\stplug-in. Don't re-download
    # or restart Steam — just allow it in Defender and merge the lua path (OST
    # hot-reloads the toml). Skipped on force (updates must replace the DLLs).
    dlls_present = (next((c for c in ENGINE_CORES if os.path.exists(os.path.join(sp, c))), None)
                    and all(os.path.exists(os.path.join(sp, d)) for d in ("dwmapi.dll", "xinput1_4.dll")))
    # Only take the fast config-only path when the proxies are genuinely OST's.
    # If SteamTools owns them, fall through to a full install so OST's proxies
    # OVERWRITE SteamTools' — that's the "switch to OpenSteamTool" fix.
    if dlls_present and not force and _proxy_is_engine(sp):
        progress(50, "OpenSteamTool found — finishing setup…")
        _add_defender_exclusion(sp)
        # A previous engine's core (e.g. cloud_redirect.dll) may still be sitting
        # here, so other managers keep showing it as active — clear it. A foreign
        # hook DLL is loaded though, so Steam restarts to drop it.
        _restart_steam_if_hooked(sp, _disable_foreign_engines(sp))
        progress(80, "Letting it read your existing library…")
        try:
            _ensure_toml(sp)
        except PermissionError:
            return {"ok": False, "message": "Permission denied writing the OST config. Run as Administrator."}
        _stamp_version(sp, latest_release_tag())
        progress(100, "OpenSteamTool is ready.")
        return {"ok": True, "message": "OpenSteamTool configured — redeem your code."}

    try:
        raw = _download_release_zip(progress)
    except Exception as e:
        return {"ok": False, "message": f"Couldn't download OpenSteamTool: {e}"}

    # Extract just the 3 runtime DLLs into memory.
    progress(40, "Extracting engine…")
    files = {}
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        for name in z.namelist():
            base = os.path.basename(name)
            if base in OST_DLLS:
                files[base] = z.read(name)
    if not all(d in files for d in OST_DLLS):
        return {"ok": False, "message": "OpenSteamTool zip was missing expected DLLs."}

    progress(55, "Closing Steam…")
    _shutdown_steam(sp, progress, lo=55, hi=64)

    # Back up the current engine so nothing is lost.
    progress(65, "Backing up current engine…")
    backup = os.path.join(sp, "tokeer-engine-backup")
    os.makedirs(backup, exist_ok=True)
    for f in ("dwmapi.dll", "xinput1_4.dll", "mktl.dll", "cloud_redirect.dll",
              "hid.dll", "OpenSteamTool.dll", "opensteamtool.toml"):
        src = os.path.join(sp, f)
        if os.path.exists(src):
            try:
                with open(src, "rb") as a, open(os.path.join(backup, f), "wb") as b:
                    b.write(a.read())
            except Exception:
                pass

    # Stop Defender quarantining the (PUA-flagged) engine DLLs.
    progress(70, "Allowing OpenSteamTool in Windows Security…")
    _add_defender_exclusion(sp)

    # Install OST DLLs.
    progress(75, "Installing OpenSteamTool…")
    try:
        for f, blob in files.items():
            with open(os.path.join(sp, f), "wb") as out:
                out.write(blob)
    except PermissionError:
        _start_steam(sp)
        return {"ok": False, "message": "Permission denied writing to Steam folder. "
                                        "Run TokeerDRM as Administrator and retry."}
    except OSError as e:
        # WinError 225 = "the file contains a virus or potentially unwanted software":
        # Defender quarantined the PUA-flagged official OST and Tamper Protection blocked
        # our exclusion. LuaTools ships an unflagged build — route the user there.
        _start_steam(sp)
        if getattr(e, "winerror", None) == 225 or "virus" in str(e).lower() or "unwanted" in str(e).lower():
            return {"ok": False, "defender": True, "message": LUATOOLS_HINT, "url": LUATOOLS_URL}
        return {"ok": False, "message": f"Couldn't install OpenSteamTool: {e}"}

    # Disable every competing engine (mktl fork, CloudRedirect, a SteamTools proxy…)
    # so the hijack DLLs only load OpenSteamTool.dll AND managers like LuaTools stop
    # showing another backend as active. This is the actual "switch to OST".
    _disable_foreign_engines(sp)

    # Point OST at the stplug-in library, creating it first if the user never had one.
    progress(85, "Configuring…")
    _ensure_stplugin_dir(sp)
    # Write a clean toml with NO [cloud] section — cloud saves are disabled (they
    # crashed Steam), so a repair/install must never carry the section back.
    try:
        with open(os.path.join(sp, "opensteamtool.toml"), "w", encoding="utf-8") as f:
            f.write(TOML)
    except Exception:
        pass

    progress(92, "Restarting Steam…")
    _start_steam(sp)
    # give Steam a moment to map the hijack DLLs
    for _ in range(20):
        time.sleep(1)
        if os.path.exists(os.path.join(sp, "OpenSteamTool.dll")):
            break

    _stamp_version(sp, latest_release_tag())
    progress(100, "OpenSteamTool installed.")
    return {"ok": True, "message": "OpenSteamTool installed. Sign in to Steam, then redeem your code."}


def uninstall_ost(progress=_noop):
    """Remove OpenSteamTool. If we have a backup from our own install, restore the
    user's previous engine; otherwise just strip the OST files (→ plain Steam)."""
    sp = steam_path()
    if not sp:
        return {"ok": False, "message": "Steam not found."}

    progress(20, "Closing Steam…")
    _shutdown_steam(sp, progress, lo=20, hi=49)

    progress(50, "Removing OpenSteamTool…")
    try:
        for f in ("OpenSteamTool.dll", "opensteamtool.toml", "opensteamtool.toml.tokeer.bak",
                  "dwmapi.dll", "xinput1_4.dll", _VERSION_FILE,
                  os.path.join(CLOUD_DIR, CLOUD_DLL)):
            try:
                os.remove(os.path.join(sp, f))
            except OSError:
                pass
    except PermissionError:
        _start_steam(sp)
        return {"ok": False, "message": "Permission denied removing files. Run as Administrator."}

    # Restore whatever we backed up at install time (their previous engine).
    restored = False
    backup = os.path.join(sp, "tokeer-engine-backup")
    if os.path.isdir(backup):
        progress(70, "Restoring your previous setup…")
        for f in os.listdir(backup):
            try:
                with open(os.path.join(backup, f), "rb") as a, open(os.path.join(sp, f), "wb") as b:
                    b.write(a.read())
                restored = True
            except OSError:
                pass

    # Un-orphan any engine core/proxy we disabled when switching to OST (mktl fork,
    # CloudRedirect, a SteamTools proxy…) so the user's previous backend comes back.
    for name in ("mktl.dll", "cloud_redirect.dll", "hid.dll", "version.dll", "winhttp.dll"):
        bak = os.path.join(sp, name + ".bak")
        live = os.path.join(sp, name)
        if os.path.exists(bak) and not os.path.exists(live):
            try:
                os.replace(bak, live)
                restored = True
            except OSError:
                pass

    progress(90, "Restarting Steam…")
    _start_steam(sp)
    progress(100, "Done.")
    return {"ok": True,
            "message": ("OpenSteamTool removed and your previous setup restored."
                        if restored else "OpenSteamTool removed.")}


def install_ost_custom(progress=_noop, fallback_zip=None, force=False, reset=False):
    """Full OST install using our custom OpenSteamTool.dll as the core.
    Proxy DLLs (dwmapi.dll, xinput1_4.dll) and the core (OpenSteamTool.dll) all come
    from the latest BetterSteamTools release. Writes the custom marker.
    Replaces install_ost() so the very first install already uses our DLL.

    reset: if DolinTools / Contrary leftovers are in the Steam folder, reset Steam
    first (see reset_steam). Only passed once the user has confirmed it."""
    sp = steam_path()
    if not sp:
        return {"ok": False, "message": "Steam not found. Install/run Steam first."}

    if reset and reset_needed(sp):
        res = reset_steam(sp, progress)
        if not res.get("ok"):
            return res
        whole = progress
        progress = lambda pct, msg: whole(50 + pct // 2, msg)

    dlls_present = (next((c for c in ENGINE_CORES if os.path.exists(os.path.join(sp, c))), None)
                    and all(os.path.exists(os.path.join(sp, d)) for d in ("dwmapi.dll", "xinput1_4.dll")))
    if dlls_present and not force and _proxy_is_engine(sp) and custom_dll_installed(sp):
        progress(50, "Custom OpenSteamTool found — finishing setup…")
        _add_defender_exclusion(sp)
        _restart_steam_if_hooked(sp, _disable_foreign_engines(sp))
        progress(80, "Letting it read your existing library…")
        try:
            _ensure_toml(sp)
        except PermissionError:
            return {"ok": False, "message": "Permission denied writing the OST config. Run as Administrator."}
        _stamp_version(sp, latest_release_tag())
        progress(100, "Ready.")
        return {"ok": True, "message": "Custom OpenSteamTool configured — redeem your code."}

    # Proxy DLLs are already present and belong to the engine — skip the official
    # OST download and only fetch our custom core DLL. This avoids hitting the
    # GitHub rate limit on the official repo when the user already has OST installed
    # (e.g. via LuaTools) and just needs our DLL swapped in.
    # NOTE: we defer Steam restart until AFTER _ensure_toml() so OST doesn't start
    # and overwrite the toml before we configure the stplug-in path (race condition).
    if dlls_present and not force and _proxy_is_engine(sp):
        progress(5, "Proxy DLLs already present — downloading custom core only…")
        result = install_custom_dll(progress, restart_steam=False)
        if not result.get("ok"):
            return result
        progress(80, "Finishing setup…")
        _add_defender_exclusion(sp)
        _disable_foreign_engines(sp)
        try:
            _ensure_toml(sp)
        except PermissionError:
            return {"ok": False, "message": "Permission denied writing the OST config. Run as Administrator."}
        _stamp_version(sp, latest_release_tag())
        progress(92, "Starting Steam…")
        _start_steam(sp)
        return {"ok": True, "message": "Custom OpenSteamTool installed — redeem your code."}

    # Full install: proxy DLLs from the latest BetterSteamTools release zip.
    progress(5, "Downloading OpenSteamTool…")
    try:
        raw_official = _download_release_zip(progress)   # ticks progress 10→38
    except Exception as e:
        return {"ok": False, "message": f"Couldn't download OpenSteamTool: {e}"}

    progress(38, "Extracting proxy DLLs…")
    proxy_files = {}
    with zipfile.ZipFile(io.BytesIO(raw_official)) as z:
        for name in z.namelist():
            base = os.path.basename(name)
            if base in ("dwmapi.dll", "xinput1_4.dll"):
                proxy_files[base] = z.read(name)
    if not all(d in proxy_files for d in ("dwmapi.dll", "xinput1_4.dll")):
        return {"ok": False, "message": "OpenSteamTool zip was missing expected proxy DLLs."}

    # Step 2: our custom core DLL.
    progress(42, "Downloading custom OpenSteamTool.dll…")
    # Same path as the DLL updater: our mirror first, then GitHub, with retries and a
    # checksum, so one broken connection doesn't fail the whole install.
    rel_data, _src = _release_json(timeout=30)
    if rel_data is None:
        return {"ok": False, "message": "Couldn't reach the custom DLL release. Try again shortly."}
    asset, is_zip = _pick_dll_asset(rel_data)
    if not asset:
        return {"ok": False, "message": "Custom DLL not found in the release assets."}
    custom_raw, err = _download_dll_asset(asset.get("browser_download_url") or "",
                                          rel_data.get("tag_name") or "", asset.get("name") or "",
                                          lambda p, m: progress(42 + (p - 15) * 13 // 45, m),
                                          _asset_digest(asset))
    if not custom_raw:
        return {"ok": False, "message": _download_failed_message(err)}

    if is_zip:
        try:
            with zipfile.ZipFile(io.BytesIO(custom_raw)) as z:
                entry = next((n for n in z.namelist()
                              if os.path.basename(n).lower() == "opensteamtool.dll"), None)
                if not entry:
                    return {"ok": False, "message": "OpenSteamTool.dll not found in the release zip."}
                custom_raw = z.read(entry)
        except Exception as e:
            return {"ok": False, "message": f"Couldn't extract custom DLL from zip: {e}"}

    progress(57, "Closing Steam…")
    _shutdown_steam(sp, progress, lo=57, hi=66)

    progress(67, "Backing up current engine…")
    backup = os.path.join(sp, "tokeer-engine-backup")
    os.makedirs(backup, exist_ok=True)
    for f in ("dwmapi.dll", "xinput1_4.dll", "mktl.dll", "cloud_redirect.dll",
              "hid.dll", "OpenSteamTool.dll", "opensteamtool.toml"):
        src = os.path.join(sp, f)
        if os.path.exists(src):
            try:
                with open(src, "rb") as a, open(os.path.join(backup, f), "wb") as b:
                    b.write(a.read())
            except Exception:
                pass

    progress(70, "Allowing OpenSteamTool in Windows Security…")
    _add_defender_exclusion(sp)

    progress(75, "Installing custom OpenSteamTool…")
    try:
        for fname, blob in proxy_files.items():
            with open(os.path.join(sp, fname), "wb") as out:
                out.write(blob)
        with open(os.path.join(sp, "OpenSteamTool.dll"), "wb") as out:
            out.write(custom_raw)
        with open(os.path.join(sp, _CUSTOM_MARKER), "w", encoding="utf-8") as f:
            f.write(_marker_content(custom_raw, rel_data.get("tag_name", "")))
    except PermissionError:
        _start_steam(sp)
        return {"ok": False, "message": "Permission denied writing to Steam folder. Run as Administrator."}
    except OSError as e:
        _start_steam(sp)
        if getattr(e, "winerror", None) == 225 or "virus" in str(e).lower():
            return {"ok": False, "defender": True, "message": LUATOOLS_HINT, "url": LUATOOLS_URL}
        return {"ok": False, "message": f"Couldn't install: {e}"}

    _disable_foreign_engines(sp)
    progress(85, "Configuring…")
    _ensure_stplugin_dir(sp)
    try:
        with open(os.path.join(sp, "opensteamtool.toml"), "w", encoding="utf-8") as f:
            f.write(TOML)
    except Exception:
        pass

    progress(92, "Restarting Steam…")
    _start_steam(sp)
    _stamp_version(sp, latest_release_tag())
    progress(100, "Custom OpenSteamTool installed.")
    return {"ok": True, "message": "Custom OpenSteamTool installed. Sign in to Steam, then redeem your code."}


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _marker_content(raw: bytes, tag: str = "") -> str:
    return f"{_sha256_bytes(raw)}:{len(raw)}:{tag}"


def _write_marker(sp, raw, tag):
    try:
        with open(os.path.join(sp, _CUSTOM_MARKER), "w", encoding="utf-8") as f:
            f.write(_marker_content(raw, tag))
    except Exception:
        pass


def _hash_cache_file():
    base = (os.environ.get("PUBLIC") or os.environ.get("TEMP")
            or os.environ.get("TMP") or os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "tokeerdrm_dll_hashes.json")


def _read_hash_cache():
    try:
        with open(_hash_cache_file(), "r", encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _write_hash_cache(cache):
    try:
        with open(_hash_cache_file(), "w", encoding="utf-8") as f:
            json.dump(cache, f)
    except Exception:
        pass


# How long the on-disk copy of the latest-release lookup counts as fresh, chosen by
# whichever source answered last:
#   mirror -> short. Asking our worker costs the user nothing (it's edge-cached and
#     has no per-IP limit), so there's no reason to sit on a stale tag. This plus the
#     worker's own 15 min window is how quickly a new release reaches people.
#   github -> long. Only reached when the mirror is down, and every lookup there
#     spends from the 60/hour the whole ISP shares, so conserve it.
_META_TTL_MIRROR = 900        # 15 min
_META_TTL_GITHUB = 6 * 3600   # 6 h


def _gh_meta_file():
    base = (os.environ.get("PUBLIC") or os.environ.get("TEMP")
            or os.environ.get("TMP") or os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "tokeerdrm_gh_meta.json")


def _read_gh_meta():
    try:
        with open(_gh_meta_file(), "r", encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _write_gh_meta(meta):
    try:
        with open(_gh_meta_file(), "w", encoding="utf-8") as f:
            json.dump(meta, f)
    except Exception:
        pass


def _rate_limit_reset(err, default_backoff=900):
    """Epoch seconds until GitHub's per-IP API limit lifts, or 0 when `err` isn't a
    rate-limit rejection. Unauthenticated callers get 60 requests an hour, counted per
    source IP, so users sharing a CGNAT address hit this without doing anything wrong.
    GitHub answers 403 (sometimes 429) with X-RateLimit-Remaining: 0 and the reset
    time; fall back to a fixed backoff when the headers aren't readable."""
    if getattr(err, "code", None) not in (403, 429):
        return 0
    try:
        hdrs = getattr(err, "headers", None)
        if hdrs is not None and (hdrs.get("X-RateLimit-Remaining") or "").strip() == "0":
            reset = float((hdrs.get("X-RateLimit-Reset") or "").strip() or 0)
            if reset > time.time():
                return reset
    except Exception:
        pass
    return time.time() + default_backoff


def _note_rate_limit(reset_at):
    """Remember that GitHub is rate-limiting this machine, so the next check serves
    the cached answer instead of spending another request on a guaranteed 403."""
    if not reset_at:
        return
    meta = _read_gh_meta()
    meta["rl_until"] = reset_at
    _write_gh_meta(meta)


def _release_dll_hashes(rel_data):
    """sha256 hex of every OpenSteamTool.dll in a release — taken from each asset's
    `digest` field so NOTHING is downloaded. Returns a set (empty if GitHub didn't
    populate digests for this release)."""
    hashes = set()
    for a in rel_data.get("assets", []):
        if not a.get("name", "").lower().endswith(".dll"):
            continue
        dg = (a.get("digest") or "")
        if dg.lower().startswith("sha256:"):
            hashes.add(dg.split(":", 1)[1].strip().lower())
    return hashes


def _download_dll_hashes(rel_data):
    """Fallback when a release has no digests: download each DLL (or the inner DLL of a
    Release zip) once and hash it. Used only to seed the on-disk per-tag hash cache."""
    hashes = set()
    for a in rel_data.get("assets", []):
        name = a.get("name", "").lower()
        is_dll = name.endswith(".dll")
        is_zip = name.endswith(".zip") and "release" in name
        if not (is_dll or is_zip):
            continue
        try:
            req = urllib.request.Request(a["browser_download_url"], headers={"User-Agent": "TokeerDRM"})
            raw = urllib.request.urlopen(req, timeout=120).read()
        except Exception:
            continue
        if is_zip:
            inner = _dll_from_zip(raw)
            if inner:
                hashes.add(_sha256_bytes(inner))
        else:
            hashes.add(_sha256_bytes(raw))
    return hashes


def _release_json(timeout=15):
    """The latest custom release, shaped exactly like GitHub's API response
    (tag_name + assets[] with browser_download_url), so every caller below works the
    same whichever source answered.

    Our worker first: it can't rate-limit an individual user, and the asset URLs it
    hands back are proxied too, so the download avoids GitHub as well. Falls through
    to api.github.com if the mirror is unreachable or answers with anything unusable.

    Returns (release_dict, source) where source is "mirror" or "github", or
    (None, "") when neither could be read."""
    try:
        req = urllib.request.Request(OST_PROXY_RELEASE, headers={"User-Agent": "TokeerDRM"})
        data = json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode())
        if isinstance(data, dict) and data.get("ok") and data.get("tag_name") and data.get("assets"):
            return data, "mirror"
    except Exception:
        pass

    try:
        req = urllib.request.Request(CUSTOM_OST_API, headers={"User-Agent": "TokeerDRM"})
        return json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode()), "github"
    except Exception as e:
        _note_rate_limit(_rate_limit_reset(e))
        return None, ""


def _pick_dll_asset(rel_data):
    """The asset carrying OpenSteamTool.dll: a bare .dll when one is published, else
    the Release zip (which is what this repo actually ships). Returns (asset, is_zip)."""
    assets = (rel_data or {}).get("assets", []) or []
    dll = next((a for a in assets if (a.get("name", "").lower() == "opensteamtool.dll")), None)
    if dll:
        return dll, False
    zip_asset = next(
        (a for a in assets
         if "release" in a.get("name", "").lower() and a.get("name", "").lower().endswith(".zip")),
        None,
    )
    return zip_asset, bool(zip_asset)


def _dll_from_zip(raw):
    """OpenSteamTool.dll out of a release zip, or b"" if it isn't in there."""
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            entry = next((n for n in z.namelist()
                          if os.path.basename(n).lower() == "opensteamtool.dll"), None)
            return z.read(entry) if entry else b""
    except Exception:
        return b""


_latest_custom_cache = {"at": 0.0, "tag": "", "hashes": frozenset()}


def _latest_custom_dll(timeout=10):
    """(latest_tag, frozenset of sha256 hex) for OUR custom OpenSteamTool.dll release.
    Hashes come from the GitHub asset `digest` field (no download). If GitHub didn't
    populate digests, we download each DLL once and cache the hashes on disk by tag.
    Cached ~10 min in-process. Returns ("", frozenset()) on total failure."""
    now = time.time()
    if _latest_custom_cache["tag"] and (now - _latest_custom_cache["at"]) < 600:
        return _latest_custom_cache["tag"], _latest_custom_cache["hashes"]

    # The in-process cache dies with the app, so a user who reopens TokeerDRM a few
    # times used to spend a GitHub request on every launch. Keep the answer on disk
    # too, and while GitHub is rate-limiting this IP serve it regardless of age
    # rather than burning more requests on certain 403s.
    meta = _read_gh_meta()
    disk_tag = meta.get("tag") or ""
    disk_hashes = frozenset(meta.get("hashes") or ())
    rate_limited = now < float(meta.get("rl_until") or 0)
    ttl = _META_TTL_MIRROR if meta.get("src") == "mirror" else _META_TTL_GITHUB
    if disk_tag and (rate_limited or (now - float(meta.get("at") or 0)) < ttl):
        _latest_custom_cache.update(at=now, tag=disk_tag, hashes=disk_hashes)
        return disk_tag, disk_hashes

    data, src = _release_json(timeout)
    if data is None:
        if disk_tag:
            _latest_custom_cache.update(at=now, tag=disk_tag, hashes=disk_hashes)
            return disk_tag, disk_hashes
        return _latest_custom_cache["tag"], _latest_custom_cache["hashes"]  # stale or empty

    tag = data.get("tag_name", "") or ""
    hashes = _release_dll_hashes(data)
    if not hashes and tag:  # no digests — fall back to download+disk-cache (once per tag)
        cache = _read_hash_cache()
        if tag in cache:
            hashes = set(cache[tag])
        else:
            hashes = _download_dll_hashes(data)
            if hashes:
                cache[tag] = sorted(hashes)
                _write_hash_cache(cache)
    if tag:
        _latest_custom_cache.update(at=now, tag=tag, hashes=frozenset(hashes))
        # Remember the asset too, so a rate-limited install can still build a direct
        # download URL (this repo's zip name carries the version, so it isn't guessable).
        asset, _ = _pick_dll_asset(data)
        # Fresh answer, so drop any rate-limit note along with it. `src` decides how
        # long this stays fresh (see _META_TTL_*).
        _write_gh_meta({"tag": tag, "hashes": sorted(hashes), "at": now,
                        "asset": (asset or {}).get("name", ""), "src": src})
    return tag, frozenset(hashes)


_bst_pointer_cache = {"at": 0.0, "val": None}


def _bst_pointer(timeout=8):
    """(version, path, sha256) from the self-updater's latest.toml, or None."""
    now = time.time()
    if _bst_pointer_cache["at"] and now - _bst_pointer_cache["at"] < 600:
        return _bst_pointer_cache["val"]
    val = None
    for base in BST_UPDATE_MIRRORS:
        try:
            req = urllib.request.Request(base.format("opensteamtool/latest.toml"),
                                         headers={"User-Agent": "TokeerDRM"})
            text = urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "replace")
        except Exception:
            continue
        kv = dict(re.findall(r'^\s*(\w+)\s*=\s*"([^"]*)"', text, re.M))
        ver, path, sha = kv.get("version"), kv.get("path"), (kv.get("sha256") or "").lower()
        if ver and path and len(sha) == 64:
            val = (ver, path, sha)
            break
    _bst_pointer_cache.update(at=now, val=val)
    return val


def _download_pointer_dll(ptr, progress=_noop):
    """The DLL latest.toml points at, checked against its sha256. b"" on failure."""
    ver, path, sha = ptr
    for base in BST_UPDATE_MIRRORS:
        raw, _ = _download_bytes(base.format(path), progress, lo=15, hi=60)
        if raw and _sha256_bytes(raw) == sha:
            return raw
    return b""


def _installed_dll_hash(sp):
    dll_path = os.path.join(sp, "OpenSteamTool.dll")
    if not os.path.exists(dll_path):
        return None, None
    try:
        with open(dll_path, "rb") as f:
            data = f.read()
        return data, _sha256_bytes(data)
    except OSError:
        return None, None


def custom_dll_installed(sp=None):
    """True if the installed OpenSteamTool.dll is one of OUR custom builds — decided by
    EXACT sha256, never by file size. Order:
      1. marker records this exact DLL          → fast, no network
      2. DLL hash ∈ latest release's DLL hashes  → yes (and refresh the marker)
      3. DLL hash ∈ the marker's stored-tag release hashes → yes (an older custom build;
         the UI will offer an Update)
    Anything else (incl. a swapped/foreign DLL whose marker no longer matches) → False,
    so the user is taken through Fix and ends up on the exact latest modified DLL."""
    sp = sp or steam_path()
    if not sp:
        return False
    dll_data, dll_hash = _installed_dll_hash(sp)
    if not dll_hash:
        return False

    stored_hash, stored_tag = "", ""
    marker_path = os.path.join(sp, _CUSTOM_MARKER)
    if os.path.exists(marker_path):
        try:
            with open(marker_path, "r", encoding="utf-8") as f:
                parts = f.read().strip().split(":")
            stored_hash = parts[0] if parts else ""
            stored_tag  = parts[2] if len(parts) >= 3 else ""
        except OSError:
            pass

    # 1) Marker matches THIS exact DLL (offline-safe fast path).
    if len(stored_hash) == 64 and dll_hash == stored_hash:
        return True

    # 2) Is it byte-identical to the current latest release DLL?
    latest_tag, latest_hashes = _latest_custom_dll()
    if dll_hash in latest_hashes:
        _write_marker(sp, dll_data, latest_tag)  # keep the marker honest
        return True

    # 2b) Is it what the DLL's own updater installs? Can be ahead of latest_tag.
    ptr = _bst_pointer()
    if ptr and dll_hash == ptr[2]:
        _write_marker(sp, dll_data, ptr[0])
        return True

    # 3) Is it an older-but-still-ours build (matches the stored tag's release)?
    if not stored_tag or stored_tag == latest_tag:
        return False

    # The hash cache is already keyed by tag, so a machine that has seen this build
    # before answers offline. Only an unknown tag needs the network.
    cached = _read_hash_cache().get(stored_tag)
    if cached:
        return dll_hash in set(cached)

    # This lookup is for one specific older tag, which the mirror doesn't serve
    # (it only publishes the latest release), so it goes straight to GitHub.
    # Skipped while we're being rate-limited: the request would 403 anyway, and
    # spending it here just keeps the window alive for the checks that matter.
    if time.time() < float(_read_gh_meta().get("rl_until") or 0):
        return False
    try:
        tag_api = f"https://api.github.com/repos/{CUSTOM_OST_REPO}/releases/tags/{stored_tag}"
        req = urllib.request.Request(tag_api, headers={"User-Agent": "TokeerDRM"})
        rel = json.loads(urllib.request.urlopen(req, timeout=10).read().decode())
        hashes = _release_dll_hashes(rel) or _download_dll_hashes(rel)
        if hashes:
            # Remember it so this tag never costs another request on this machine.
            cache = _read_hash_cache()
            cache[stored_tag] = sorted(hashes)
            _write_hash_cache(cache)
        return dll_hash in hashes
    except Exception as e:
        _note_rate_limit(_rate_limit_reset(e))

    return False


def custom_dll_needs_update(sp=None):
    """True unless the installed DLL is byte-identical to the latest custom release DLL.
    Hash-exact: ANY DLL that isn't the current modified build → update, so everyone
    converges on the exact same DLL. If we can't reach GitHub (no latest hashes), we
    don't nag."""
    sp = sp or steam_path()
    if not sp:
        return False
    _, dll_hash = _installed_dll_hash(sp)
    if not dll_hash:
        return False
    latest_tag, latest_hashes = _latest_custom_dll()
    if not latest_hashes:
        return False  # offline / API down → can't tell, don't nag
    if dll_hash in latest_hashes:
        return False
    ptr = _bst_pointer()
    if ptr and dll_hash == ptr[2] and _tag_key(ptr[0]) >= _tag_key(latest_tag):
        return False
    # The cached "latest" can lag behind for hours (6h when GitHub answered), while
    # the installer always looks it up fresh. If the marker says this exact DLL came
    # from a release at least as new as the cached one, it's current, otherwise the
    # Update button loops forever on a release that's already installed.
    stored_hash, stored_tag = _read_marker(sp)
    if stored_hash == dll_hash and _tag_key(stored_tag) >= _tag_key(latest_tag):
        return False
    return True


def _read_marker(sp):
    """(hash, tag) recorded in the custom-DLL marker, ("", "") if there isn't one."""
    try:
        with open(os.path.join(sp, _CUSTOM_MARKER), "r", encoding="utf-8") as f:
            parts = f.read().strip().split(":")
    except OSError:
        return "", ""
    return (parts[0] if parts else ""), (parts[2] if len(parts) >= 3 else "")


def _tag_key(tag):
    """v1.0.7 -> (1, 0, 7). Anything unparseable sorts lowest."""
    try:
        return tuple(int(p) for p in (tag or "").lstrip("vV").split("."))
    except ValueError:
        return ()


def _download_bytes(url, progress=_noop, lo=15, hi=60, timeout=120):
    """Fetch a URL with progress between lo% and hi%. Returns (bytes, error): the
    error text is kept so a failed install can say WHY instead of just "couldn't
    download", which tells nobody anything when it's antivirus or an ISP block."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "TokeerDRM"})
        resp = urllib.request.urlopen(req, timeout=timeout)
        total = int(resp.headers.get("Content-Length") or 0)
        buf = io.BytesIO()
        got = 0
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            buf.write(chunk)
            got += len(chunk)
            if total:
                progress(lo + int(got * (hi - lo) / total), "Downloading…")
        raw = buf.getvalue()
        if total and len(raw) < total:
            return b"", f"connection closed after {len(raw)} of {total} bytes"
        if not raw:
            return b"", "server returned an empty file"
        return raw, ""
    except Exception as e:
        return b"", f"{type(e).__name__}: {e}"


def _download_failed_message(err):
    """One message that actually helps. Every source is on Cloudflare, so a failure
    here is almost always local: antivirus killing the connection, an ISP block, or a
    TLS-inspecting proxy the bundled cert store doesn't know."""
    base = "Couldn't download the enhanced DLL."
    low = (err or "").lower()
    if "certificate" in low or "ssl" in low:
        tail = ("Your antivirus or network is intercepting HTTPS. Turn off its HTTPS "
                "scanning, or try a different network.")
    elif "403" in low or "404" in low or "502" in low:
        tail = "The release server refused the request. Try again in a few minutes."
    elif ("closed" in low or "timed out" in low or "timeout" in low
          or "reset" in low or "incomplete" in low):
        tail = ("The download kept getting cut off. Antivirus scanning or an unstable "
                "connection usually does this - pause real-time protection, or try a VPN.")
    elif "name or service" in low or "getaddrinfo" in low or "urlerror" in low:
        tail = ("luastools.xyz and github.com couldn't be reached. Check your DNS or "
                "try a VPN.")
    else:
        tail = "Antivirus or your network may be blocking it. Try a VPN, then retry."
    return f"{base} {tail}" + (f" ({err})" if err else "")


def _dll_download_urls(url, tag, name):
    """Every place the same asset can be fetched from, best first. The mirror and
    github.com serve identical bytes, so whichever one a user's network or AV is
    breaking on, the other still finishes the install."""
    urls = [u for u in (url,) if u]
    if tag and name:
        direct = (f"https://github.com/{CUSTOM_OST_REPO}/releases/download/"
                  f"{urllib.parse.quote(tag)}/{urllib.parse.quote(name)}")
        mirror = (f"{OST_PROXY_ASSET}?tag={urllib.parse.quote(tag)}"
                  f"&name={urllib.parse.quote(name)}")
        for u in (mirror, direct):
            if u not in urls:
                urls.append(u)
    return urls


def _asset_digest(asset):
    """sha256 hex from an asset's `digest` field, "" when the release has none."""
    dg = ((asset or {}).get("digest") or "").strip().lower()
    return dg.split(":", 1)[1] if dg.startswith("sha256:") else ""


def _download_dll_asset(url, tag, name, progress=_noop, digest=""):
    """Walk the sources until one hands over the file intact. A download that arrives
    truncated or rewritten (AV in the middle) fails the digest and we move on to the
    next source instead of installing a broken DLL. Returns (bytes, error)."""
    # Each source gets a second go: a dropped TLS record ("bad record mac") is usually
    # a one-off, and the retry goes through fine.
    urls = [u for u in _dll_download_urls(url, tag, name) for _ in range(2)]
    err = "no download URL"
    for i, u in enumerate(urls):
        if i:
            progress(15, "Retrying the download…")
            time.sleep(1)
        raw, err = _download_bytes(u, progress, lo=15, hi=60)
        if raw and digest and _sha256_bytes(raw) != digest:
            err = "the file arrived corrupted (checksum mismatch)"
            continue
        if raw:
            return raw, ""
    return b"", err


def _write_custom_dll(sp, raw, tag, progress=_noop, restart_steam=True, proxies=None):
    """Shut Steam down, drop the DLL + marker in place, and bring Steam back.
    Shared by every source we can get the DLL from (worker mirror or GitHub).
    proxies: fixed dwmapi/xinput1_4 to write as well, when the installed ones loop."""
    if not raw:
        return {"ok": False, "message": _download_failed_message("")}

    progress(62, "Closing Steam…")
    _shutdown_steam(sp, progress, lo=62, hi=74)

    progress(75, "Installing custom OpenSteamTool.dll…")
    try:
        _add_defender_exclusion(sp)
        for fname, blob in (proxies or {}).items():
            with open(os.path.join(sp, fname), "wb") as f:
                f.write(blob)
        with open(os.path.join(sp, "OpenSteamTool.dll"), "wb") as f:
            f.write(raw)
        with open(os.path.join(sp, _CUSTOM_MARKER), "w", encoding="utf-8") as f:
            f.write(_marker_content(raw, tag or ""))
    except PermissionError:
        _start_steam(sp)
        return {"ok": False, "message": "Permission denied writing to Steam folder. Run as Administrator."}
    except OSError as e:
        if getattr(e, "winerror", None) == 225 or "virus" in str(e).lower():
            _start_steam(sp)
            return {"ok": False, "defender": True, "message": LUATOOLS_HINT, "url": LUATOOLS_URL}
        _start_steam(sp)
        return {"ok": False, "message": f"Couldn't install custom DLL: {e}"}

    # The BetterSteamTools DLL ships with eticket minting compiled out; enable it
    # via the seteticketurl lua so strict-Denuvo redeems keep working after a
    # core-only swap (this path doesn't go through _ensure_toml).
    _ensure_stplugin_dir(sp)

    if restart_steam:
        progress(90, "Restarting Steam…")
        _start_steam(sp)
    progress(100, "Custom DLL installed.")
    return {"ok": True, "message": "Enhanced DLL installed. Sign in to Steam, then launch your game."}


def install_custom_dll(progress=_noop, restart_steam=True):
    """Download our fork's OpenSteamTool.dll and replace the official one.
    Assumes the engine (proxy DLLs) is already installed — only swaps the core.
    restart_steam=False skips the post-install Steam launch (caller handles it)."""
    sp = steam_path()
    if not sp:
        return {"ok": False, "message": "Steam not found."}

    progress(8, "Finding latest custom OpenSteamTool release…")
    # _release_json prefers our Cloudflare mirror, whose asset URLs are proxied too,
    # so both the lookup and the download stay off the user's GitHub quota.
    data, _src = _release_json(timeout=30)

    # Prefer latest.toml when the release lookup failed or is behind it, so we never
    # install a build the DLL will immediately replace.
    ptr = _bst_pointer()
    if ptr and (data is None or _tag_key(ptr[0]) > _tag_key((data or {}).get("tag_name", ""))):
        progress(15, "Downloading custom OpenSteamTool.dll…")
        raw = _download_pointer_dll(ptr, progress)
        if raw:
            return _write_custom_dll(sp, raw, ptr[0], progress, restart_steam)

    tag = ""
    url = ""
    name = ""
    digest = ""
    is_zip = False
    if data is not None:
        tag = data.get("tag_name", "") or ""
        asset, is_zip = _pick_dll_asset(data)
        if not asset:
            return {"ok": False, "message": "Custom DLL not found in the release assets."}
        url = asset.get("browser_download_url") or ""
        name = asset.get("name") or ""
        digest = _asset_digest(asset)
    else:
        # Both sources are unreachable (usually a rate limit with nothing cached yet).
        # We can still install if a previous run recorded which asset to fetch, since
        # the file itself lives on github.com and isn't covered by the API quota.
        meta = _read_gh_meta()
        tag = meta.get("tag") or ""
        name = meta.get("asset") or ""
        if not tag or not name:
            return {"ok": False, "message": "Couldn't reach GitHub or the mirror. Try again shortly."}
        url = f"https://github.com/{CUSTOM_OST_REPO}/releases/download/{urllib.parse.quote(tag)}/{urllib.parse.quote(name)}"
        is_zip = name.lower().endswith(".zip")
        progress(12, "Using the last known release link…")

    progress(15, "Downloading custom OpenSteamTool.dll…")
    raw, err = _download_dll_asset(url, tag, name, progress, digest)
    if not raw:
        return {"ok": False, "message": _download_failed_message(err)}

    proxies = {}
    if is_zip:
        if _dwmapi_loops(sp):
            proxies = _proxies_from_zip(raw)
        raw = _dll_from_zip(raw)
        if not raw:
            return {"ok": False, "message": "opensteamtool.dll not found in the release zip."}

    return _write_custom_dll(sp, raw, tag, progress, restart_steam, proxies)


if __name__ == "__main__":
    st = engine_status()
    print("engine status:", st)
    if st["installed"]:
        print("A Denuvo-capable engine is already active:", st["engine"])
        sys.exit(0)
    print("Installing official OpenSteamTool…")
    r = install_ost(progress=lambda p, m: print(f"  [{p:3d}%] {m}"))
    print(r["message"])
    sys.exit(0 if r["ok"] else 1)
