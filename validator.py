"""LuaTools Validator, inside TokeerDRM.

Runs Devuvo.ps1 elevated for one AppID and streams its output back. The elevated
PowerShell can't pipe stdout across the UAC boundary, so it writes a transcript we
tail instead.
"""

import ctypes
import os
import re
import sys
import tempfile
import threading
import time
from ctypes import wintypes

import requests

SCRIPT_URLS = (
    "https://raw.githubusercontent.com/madoiscool/lt_api_links/main/Devuvo.ps1",
    "https://luatools.vercel.app/Devuvo.ps1",
)
SCRIPT_MARKERS = ("Devuvo validation script", "Looking for Steam installation")
# The wrapper around Devuvo lives in lt_api_links too, so changes to how the
# check is run go out with a push. _build_script below is the fallback.
WRAPPER_URLS = (
    "https://raw.githubusercontent.com/madoiscool/lt_api_links/main/TokeerDRMCheck.ps1",
    "https://luatools.vercel.app/TokeerDRMCheck.ps1",
)
WRAPPER_CONTRACT = "# TKCHECK 1"
MAX_RUN_SECONDS = 30 * 60
VERDICT_URL = "https://luastools.xyz/report/verdict/"

TICKET_RE = re.compile(r"[a-z0-9]{20,40}")
_ACTIVATION_RE = re.compile(r"[A-Z0-9]{6}")
_TICKET_RE = re.compile(r"\$LuaToolsTicket\s*=\s*['\"]?([A-Za-z0-9]{20,40})", re.I)
_APPID_RE = re.compile(r"\$AppID\s*=\s*['\"]?(\d{1,10})", re.I)

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_REPORT_RE = re.compile(r"D-Report\s+Code:\s*([A-Za-z0-9_-]*)", re.I)
_CODE_RE = re.compile(r"^[A-Za-z0-9_-]{5,24}$")
_ERR_MARK = "##LTERR## "
_SENT_MARK = "##LTSENT##"
_PROGRESS_RE = re.compile(r"^##LTPROGRESS##\s+(\d{1,3})\s*(.*)$")
CLAIM_URL = "https://luastools.xyz/report/claim"
_BOILER_RE = re.compile(
    r"^\*{5,}$|^(Windows PowerShell transcript|Start time|End time|Username|RunAs User"
    r"|Configuration Name|Machine|Host Application|Process ID|PSVersion|PSEdition"
    r"|PSCompatibleVersions|BuildVersion|CLRVersion|WSManStackVersion"
    r"|PSRemotingProtocolVersion|SerializationVersion|Transcript started|Transcript stopped"
    r"|PS>TerminatingError|>> TerminatingError|Press any key)",
    re.I)
_SAVE_RES = (
    re.compile(r"LUATOOLS_PROGRESS:(\d{1,3})", re.I),
    re.compile(r"Brute-force progress:\s*(\d{1,3})(?:[,.]\d+)?%", re.I),
    re.compile(r"Re-sign(?:ing)?\s+(?:progress|complete):\s*(\d{1,3})(?:[,.]\d+)?%", re.I),
    re.compile(r"^\s*\[(\d{1,3})(?:[,.]\d+)?%\]\s*(?:Brute|Re-?sign|Sign|Process|Output)", re.I),
)
_MILESTONES = (
    ("uploading report", 84, "Uploading the report..."),
    ("report uploaded", 92, "Report uploaded"),
    ("restarting steam", 90, "Restarting Steam..."),
    ("sending your report to your ticket", 96, "Sending it to your ticket..."),
)

_busy = threading.Lock()
flow = lambda msg: None  # tokeer_drm points this at its timing log


def parse_input(text):
    """(app_id, ticket_token) from a bare AppID or a pasted ticket command."""
    text = (text or "").strip()
    if re.fullmatch(r"\d{1,10}", text):
        return text, None
    m = _APPID_RE.search(text)
    t = _TICKET_RE.search(text)
    return (m.group(1) if m else None), (t.group(1).lower() if t else None)


def _powershell():
    root = os.environ.get("SystemRoot", r"C:\Windows")
    for sub in (r"System32\WindowsPowerShell\v1.0\powershell.exe",
                r"SysWOW64\WindowsPowerShell\v1.0\powershell.exe"):
        p = os.path.join(root, sub)
        if os.path.isfile(p):
            return p
    return "powershell.exe"


def _fetch_script():
    last = None
    for url in SCRIPT_URLS:
        try:
            r = requests.get(url, timeout=20, headers={"Cache-Control": "no-cache"})
            if r.status_code == 200 and any(m in r.text for m in SCRIPT_MARKERS):
                return r.text
            last = f"{url} answered {r.status_code}"
        except Exception as e:
            last = str(e)
    raise RuntimeError(f"Couldn't download the validator script ({last}).")


def _fetch_wrapper():
    for url in WRAPPER_URLS:
        try:
            r = requests.get(url, timeout=15, headers={"Cache-Control": "no-cache"})
            text = r.text.lstrip("\ufeff")
            if r.status_code == 200 and text.startswith(WRAPPER_CONTRACT):
                return text
        except Exception:
            pass
    return None


def _wrapped_script(wrapper, app_id, ticket, log_path, src_path):
    head = [
        f"$env:TK_APPID = {_ps_quote(app_id)}",
        f"$env:TK_TICKET = {_ps_quote(ticket or '')}",
        f"$env:TK_LOG = {_ps_quote(log_path)}",
        f"$env:TK_SCRIPT = {_ps_quote(src_path)}",
    ]
    return "\r\n".join(head) + "\r\n" + wrapper


def _ps_quote(s):
    return "'" + str(s).replace("'", "''") + "'"


def _build_script(src, app_id, ticket, log_path):
    src = re.sub(r"\$Host\.UI\.RawUI\.ReadKey\([^)]*\)", "$null", src)
    src = src.replace("function Show-LuaError {", "function Show-LuaErrorPopup {", 1)

    head = [
        "$ErrorActionPreference = 'Continue'",
        f"try {{ Start-Transcript -LiteralPath {_ps_quote(log_path)} -Force | Out-Null }} catch {{}}",
        "$env:LUATOOLS_APP_MODE = '1'",
        "$env:TOKEERDRM_APP = '1'",
        "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12",
        f"$AppID = '{app_id}'",
        "function Show-LuaError {",
        "    param([string]$Title, [string]$Message)",
        f"    Write-Host ('{_ERR_MARK}' + $Title + ' | ' + ($Message -replace '\\r?\\n', ' '))",
        "    Write-Host ''",
        "    Write-Host $Title -ForegroundColor Red",
        "    foreach ($l in ($Message -split \"`n\")) { Write-Host \"  $l\" -ForegroundColor Yellow }",
        "}",
    ]
    if ticket:
        # Devuvo's own Send-ReportToTicket waits up to 3 minutes for the bot before
        # it goes on (Steam restart etc). The app follows the ticket itself, so
        # just send the report and carry on.
        src = src.replace("function Send-ReportToTicket {", "function Send-ReportToTicketWait {", 1)
        head += [
            "function Send-ReportToTicket {",
            "    param([string]$Code)",
            "    if (-not $Code) { return }",
            "    Write-Host \"`n[*] Sending your report to your ticket...\" -ForegroundColor Cyan",
            "    try {",
            f"        $b = [Text.Encoding]::UTF8.GetBytes((@{{ ticket = '{ticket}'; code = $Code }} | ConvertTo-Json -Compress))",
            f"        $null = Invoke-RestMethod -Uri '{CLAIM_URL}' -Method Post -Body $b -ContentType 'application/json' -TimeoutSec 20",
            f"        Write-Host ('{_SENT_MARK} ' + $Code)",
            "        Write-Host '    [+] Sent to your ticket.' -ForegroundColor Green",
            "    } catch {",
            "        Write-Host \"    [-] Couldn't send it to your ticket automatically. Paste the code above in your ticket.\" -ForegroundColor Yellow",
            "    }",
            "}",
            "try {",
            "    $td = Join-Path $env:LOCALAPPDATA 'LuaToolsValidator'",
            "    New-Item -ItemType Directory -Force -Path $td | Out-Null",
            f"    [ordered]@{{ ticket = '{ticket}'; appid = '{app_id}'; "
            "created = [long]([DateTimeOffset]::UtcNow.ToUnixTimeSeconds()) } | "
            "ConvertTo-Json | Set-Content -LiteralPath (Join-Path $td 'ticket.json') -Encoding ASCII",
            "} catch { Write-Host \"[!] Couldn't link this run to your ticket, paste the code yourself.\" }",
        ]
    return "\r\n".join(head) + "\r\n\r\n" + src


class _SEI(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
        ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
        ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
        ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
        ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE),
    ]


def _start_elevated(script_path, err_path):
    # Run the script as text, the same way the ticket command runs it. A Group
    # Policy script ban (MachinePolicy Restricted) beats -ExecutionPolicy Bypass
    # and stops -File before a single line runs; text through iex isn't checked.
    # Anything that kills it before the transcript starts lands in err_path.
    p, e = _ps_quote(script_path), _ps_quote(err_path)
    command = (f"try {{ Invoke-Expression ([IO.File]::ReadAllText({p})) }} "
               f"catch {{ ($_ | Out-String) | Set-Content -LiteralPath {e} -Encoding UTF8 }}")
    sei = _SEI()
    sei.cbSize = ctypes.sizeof(sei)
    sei.fMask = 0x40  # SEE_MASK_NOCLOSEPROCESS
    sei.lpVerb = "runas"
    sei.lpFile = _powershell()
    sei.lpParameters = f'-NoProfile -ExecutionPolicy Bypass -NonInteractive -Command "{command}"'
    sei.nShow = 0
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(sei)):
        return None
    return sei.hProcess


def _read_lines(path):
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return []
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace").splitlines()
    return data.decode("utf-8-sig", "replace").splitlines()


class _Run:
    def __init__(self, ui, ticket=None):
        self.ui = ui
        self.ticket_token = ticket or ""
        self.code = None
        self.pending_code = False
        self.error = None
        self.ticket_state = None
        self.ticket_msg = ""
        self.fail_reasons = []
        self.collect_fail = False
        self.pct = 6

    def progress(self, pct, msg=""):
        if pct > self.pct or msg:
            self.pct = max(self.pct, pct)
            self.ui("__valProgress", self.pct, msg)

    def ticket(self, state, msg):
        self.ticket_state, self.ticket_msg = state, msg
        self.ui("__valTicket", state, msg)

    def line(self, raw):
        line = _ANSI_RE.sub("", raw.rstrip())
        s = line.strip()
        if not s or _BOILER_RE.match(s):
            return None
        low = s.lower()

        if s.startswith(_ERR_MARK.strip()):
            self.error = s[len(_ERR_MARK.strip()):].strip()
            return None
        m = _PROGRESS_RE.match(s)
        if m:
            self.progress(min(99, int(m.group(1))), m.group(2).strip())
            return None
        if s.startswith(_SENT_MARK):
            sent = s[len(_SENT_MARK):].strip()
            self.ticket_state = "sent"
            flow("check: report sent to ticket")
            self.ui("__valSent", self.ticket_token, sent or self.code or "")
            return None

        for rx in _SAVE_RES:
            m = rx.search(s)
            if m:
                self.progress(self.pct, f"Moving your save, {min(100, int(m.group(1)))}%")
                break
        else:
            for key, pct, msg in _MILESTONES:
                if key in low:
                    self.progress(pct, msg)
                    break
            else:
                if self.pct < 80:
                    self.progress(self.pct + 1)

        m = _REPORT_RE.search(s)
        if m:
            tok = m.group(1).strip()
            if tok.upper() == "VALIDATED":
                self.ticket("ok", "Validated. Go back to Discord, your ticket is continuing on its own.")
            elif tok.upper() == "NOT-VALIDATED":
                self.collect_fail = False
                reasons = "; ".join(self.fail_reasons) or "check the log below"
                self.ticket("fail", f"Your ticket couldn't validate this report: {reasons}")
            elif _CODE_RE.match(tok):
                self._got_code(tok)
            else:
                self.pending_code = True
        elif self.pending_code:
            tok = s.strip("|").strip()
            if _CODE_RE.match(tok):
                self._got_code(tok)
            elif tok:
                self.pending_code = False

        if "sent. waiting for your ticket" in low:
            self.ticket("wait", "Sent to your ticket. Waiting for it to check the report...")
        elif "couldn't send it to your ticket" in low:
            self.ticket("manual", "Couldn't reach your ticket. Paste the code above in your ticket.")
        elif "no answer yet" in low:
            self.ticket("manual", "No answer from your ticket yet. Check Discord, and paste the code if nothing happened.")
        elif low.startswith("validated!") and self.ticket_state == "ok":
            self.ticket("ok", s[len("validated!"):].strip() or self.ticket_msg)
        elif "your ticket couldn't validate this report" in low:
            self.collect_fail, self.fail_reasons = True, []
        elif self.collect_fail and s.startswith("- "):
            self.fail_reasons.append(s[2:].strip())
        elif self.ticket_state == "wait" and s.startswith("[-]"):
            self.ticket("closed", s[3:].strip())

        kind = ""
        if self.code and self.code in s:
            kind = "good"
        elif s.startswith("[-]") or any(w in low for w in ("error", "failed", "denied", "exception")):
            kind = "err"
        elif s.startswith("[+]"):
            kind = "good"
        return [line, kind]

    def _got_code(self, code):
        self.pending_code = False
        if self.code:
            return
        self.code = code
        self.progress(95, "D-Report ready")
        self.ui("__valCode", code)


def ticket_verdict(ticket):
    """What the bot last said about this ticket's report. For a Steam ticket the
    bot adds the activation code here once it's minted."""
    ticket = str(ticket or "").strip().lower()
    if not TICKET_RE.fullmatch(ticket):
        return {"state": "bad"}
    try:
        r = requests.get(VERDICT_URL + ticket, timeout=12,
                         headers={"Cache-Control": "no-cache", "User-Agent": "TokeerDRM"})
        d = r.json()
    except Exception:
        return {"state": "offline"}
    if not isinstance(d, dict):
        return {"state": "unknown"}
    act = d.get("activation") or {}
    code = str(act.get("code") or "").upper() if isinstance(act, dict) else ""
    return {
        "state": str(d.get("state") or "unknown"),
        "code": str(d.get("code") or "").lower(),
        "message": str(d.get("message") or ""),
        "errors": [str(e) for e in (d.get("errors") or [])][:10],
        "activation": code if _ACTIVATION_RE.fullmatch(code) else "",
        "app_id": str(act.get("app_id") or "") if isinstance(act, dict) else "",
    }


def run(text, ui, ticket=None):
    """ui(fn_name, *args) calls window.<fn_name>(*args) in the page."""
    if sys.platform != "win32":
        return {"ok": False, "error": "Validation only runs on Windows."}
    app_id, parsed_ticket = parse_input(text)
    ticket = str(ticket or "").strip().lower()
    if not TICKET_RE.fullmatch(ticket):
        ticket = parsed_ticket
    if not app_id:
        return {"ok": False, "error": "Enter the game's Steam AppID, or paste the command from your ticket."}
    if not _busy.acquire(blocking=False):
        return {"ok": False, "error": "A validation is already running."}
    try:
        return _run(app_id, ticket, ui)
    finally:
        _busy.release()


def _run(app_id, ticket, ui):
    r = _Run(ui, ticket)
    r.progress(2, "Downloading the validator...")
    try:
        src = _fetch_script()
    except Exception as e:
        return {"ok": False, "error": str(e)}

    work = os.path.join(tempfile.gettempdir(), "TokeerDRM", "validate")
    os.makedirs(work, exist_ok=True)
    stamp = f"{os.getpid()}_{int(time.time())}"
    log_path = os.path.join(work, f"run_{stamp}.log")
    script_path = os.path.join(work, f"run_{stamp}.ps1")
    err_path = os.path.join(work, f"run_{stamp}.err")
    src_path = os.path.join(work, f"run_{stamp}.src.ps1")
    wrapper = _fetch_wrapper()
    try:
        if wrapper:
            with open(src_path, "w", encoding="utf-8-sig", newline="") as f:
                f.write(src)
            body = _wrapped_script(wrapper, app_id, ticket, log_path, src_path)
        else:
            body = _build_script(src, app_id, ticket, log_path)
        with open(script_path, "w", encoding="utf-8-sig", newline="") as f:
            f.write(body)
    except OSError as e:
        return {"ok": False, "error": f"Couldn't write the validator script: {e}"}
    flow("check: " + ("online wrapper" if wrapper else "built-in wrapper"))

    r.progress(4, "Approve the Windows prompt to start")
    ui("__valLog", [[f"Validating app {app_id}" + (" for your ticket" if ticket else ""), ""]])
    handle = _start_elevated(script_path, err_path)
    if not handle:
        _cleanup(script_path)
        _cleanup(src_path)
        return {"ok": False, "error": "Validation needs administrator access. Click Yes on the Windows prompt and try again."}
    r.progress(6, "Checking your game and Steam setup...")
    flow(f"check {app_id}: started" + (" (linked)" if ticket else ""))

    k32 = ctypes.windll.kernel32
    done_lines = 0
    seen_any = False
    exit_code = None
    deadline = time.time() + MAX_RUN_SECONDS
    timed_out = False
    try:
        while True:
            exited = k32.WaitForSingleObject(handle, 400) == 0
            lines = _read_lines(log_path)
            end = len(lines) if exited else max(done_lines, len(lines) - 1)
            batch = []
            for raw in lines[done_lines:end]:
                out = r.line(raw)
                if out:
                    batch.append(out)
            done_lines = end
            seen_any = seen_any or end > 0
            if batch:
                ui("__valLog", batch)
            if exited:
                code = wintypes.DWORD()
                if k32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    exit_code = code.value
                break
            if time.time() > deadline:
                timed_out = True
                break
    finally:
        k32.CloseHandle(handle)
        _cleanup(script_path)
        _cleanup(src_path)

    flow("check: process exited" + (" (timed out)" if timed_out else "") + f" code={exit_code}")
    early = _early_failure(err_path, exit_code) if not seen_any and not timed_out else None
    if early:
        ui("__valLog", [[line, "err"] for line in early[1]])
    if timed_out:
        ui("__valLog", [["Still running after 30 minutes, stopped watching it.", "err"]])
    r.progress(100, "Done")
    if r.code:
        return {"ok": True, "code": r.code, "linked": bool(ticket), "ticket_token": ticket or "",
                "app_id": app_id, "ticket": r.ticket_state, "ticket_msg": r.ticket_msg}
    msg = r.error or (early and early[0]) or \
        "The check finished without a D-Report code. Look at the log for what went wrong."
    return {"ok": False, "error": msg}


def _early_failure(err_path, exit_code):
    """(message, log lines) when PowerShell died before the check wrote anything."""
    try:
        with open(err_path, encoding="utf-8-sig", errors="replace") as f:
            detail = [l.rstrip() for l in f.read().splitlines() if l.strip()][:8]
    except OSError:
        detail = []
    _cleanup(err_path)
    text = " ".join(detail).lower()
    folders = "Downloads\\TokeerDRM and %TEMP%\\TokeerDRM"
    if "malicious content" in text or "antivirus" in text or "could not find file" in text \
            or "cannot find" in text:
        msg = (f"Your antivirus blocked the check. Add {folders} to its exclusions, "
               "then press Run validation again.")
    elif "disabled on this system" in text or "execution polic" in text:
        msg = ("A Windows policy blocks PowerShell scripts on this PC. Ask staff in your ticket, "
               "they have a one-line fix for it.")
    elif detail:
        msg = "The check couldn't start: " + detail[0][:200]
    else:
        msg = (f"PowerShell closed before the check could start (exit code {exit_code}). "
               f"Your antivirus may have stopped it. Add {folders} to its exclusions "
               "and press Run validation again.")
    return msg, detail or [f"PowerShell exited with code {exit_code} before writing anything."]


def _cleanup(path):
    try:
        os.remove(path)
    except OSError:
        pass
