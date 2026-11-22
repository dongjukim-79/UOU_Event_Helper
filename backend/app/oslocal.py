"""이 PC의 운영체제 창 열기: 폴더 선택 창(pick_folder)과 폴더 열기(open_folder).

앱은 127.0.0.1에만 열리므로 창은 언제나 사용자 본인 PC에 뜬다. 명령은 늘 인자 배열로 넘기고(셸 문자열 조립 없음),
사용자 값(처음 보일 폴더·창 제목)은 인자나 환경 변수로만 넘긴다. 실제로 프로그램을 띄우는 곳은 run_command 하나라
시험에서는 이것만 가짜로 바꾼다(oslocal.run_command = fake). 운영체제 판정도 platform_name()을 바꿔 시험한다.
"""
from __future__ import annotations

import base64
import os
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Literal

Purpose = Literal["events_root", "font", "retro_share", "other"]

PICK_TIMEOUT_S = 300.0          # 창을 5분 넘게 띄워 두면 닫는다
OPEN_TIMEOUT_S = 15.0

PROMPTS: dict[str, str] = {
    "events_root": "행사 자료를 모아 둘 폴더를 고르세요",
    "font": "글꼴 파일이 든 폴더를 고르세요",
    "retro_share": "회고를 함께 볼 공유 폴더를 고르세요",
    "other": "폴더를 고르세요",
}

MSG_BUSY = "폴더 선택 창이 이미 열려 있습니다. 열린 창에서 고르거나 닫은 뒤 다시 눌러 주세요."
MSG_TIMEOUT = "폴더 선택 창이 너무 오래 열려 있어 닫았습니다. 다시 눌러 주세요."
MSG_UNSUPPORTED = "이 컴퓨터에서는 폴더 선택 창을 열 수 없습니다. 아래 칸에 폴더 위치를 적어 주세요."
MSG_FAILED = "폴더 선택 창을 열지 못했습니다. 다시 눌러 보거나 아래 칸에 폴더 위치를 적어 주세요."
MSG_NOT_FOLDER = "고른 것이 폴더가 아닙니다. 폴더를 다시 골라 주세요."
MSG_OPEN_MISSING = "폴더를 찾을 수 없습니다. 옮겨졌거나 지워졌는지 확인해 주세요."
MSG_OPEN_DENIED = "행사 폴더나 앱 설정 폴더 안의 폴더만 열 수 있습니다."
MSG_OPEN_FAILED = "폴더를 열지 못했습니다. 파일 탐색기(Finder)에서 직접 열어 주세요."


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str
    stderr: str


@dataclass(frozen=True)
class PickResult:
    path: str | None
    cancelled: bool
    error: str | None = None


@dataclass(frozen=True)
class OpenResult:
    ok: bool
    error: str | None = None


# ---- 실행부(시험에서 바꾼다) -----------------------------------------------------

def run_command(argv: list[str], *, timeout: float, env: dict[str, str] | None = None) -> CommandResult:
    """프로그램 하나를 띄우고 끝나기를 기다린다. 시간이 지나면 subprocess.TimeoutExpired를 낸다."""
    full_env = None
    if env:
        full_env = dict(os.environ)
        full_env.update(env)
    kwargs: dict = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    p = subprocess.run(argv, capture_output=True, timeout=timeout, env=full_env, check=False,
                       stdin=subprocess.DEVNULL, **kwargs)
    return CommandResult(p.returncode, _decode(p.stdout), _decode(p.stderr))


def platform_name() -> str:
    """'mac' | 'windows' | 'linux'."""
    if sys.platform == "darwin":
        return "mac"
    if sys.platform == "win32":
        return "windows"
    return "linux"


def which(name: str) -> str | None:
    return shutil.which(name)


def _decode(b: bytes | str | None) -> str:
    if b is None:
        return ""
    if isinstance(b, str):
        return b
    for enc in ("utf-8", "cp949"):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            continue
    return b.decode("utf-8", errors="replace")


# ---- 폴더 선택 창 ---------------------------------------------------------------

_pick_lock = threading.Lock()

# 맥: System Events를 부르지 않는다(자동화 권한 창이 뜨지 않게). 'tell me to activate'로 osascript 자신을
# 앞으로 올린 뒤 choose folder를 띄운다. 제목·처음 폴더는 argv로만 받는다.
_MAC_SCRIPT = [
    "on run argv",
    "tell me to activate",
    "set p to item 1 of argv",
    "if (count of argv) > 1 then",
    "set f to choose folder with prompt p default location (POSIX file (item 2 of argv))",
    "else",
    "set f to choose folder with prompt p",
    "end if",
    "return POSIX path of f",
    "end run",
]

# 윈도우: 새 탐색기 모양의 IFileOpenDialog(FOS_PICKFOLDERS)가 1순위, 안 되면 FolderBrowserDialog.
# 제목·처음 폴더는 환경 변수(UEH_PICK_TITLE·UEH_PICK_INITIAL)로 받는다. 맨 위에 뜨는 보이지 않는 창을 부모로 둬
# 브라우저 뒤에 숨지 않게 한다. 취소면 '::CANCEL::'을, 고르면 경로를 출력한다.
_WIN_CS = r"""
using System;
using System.Runtime.InteropServices;
public static class UehFolderPicker {
  [ComImport, Guid("DC1C5A9C-E88A-4dde-A5A1-60F82A20AEF7")] class FileOpenDialogRCW {}
  [ComImport, Guid("42f85136-db7e-439c-85f1-e4075d135fc8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IFileDialog {
    [PreserveSig] int Show(IntPtr parent);
    void SetFileTypes(uint c, IntPtr f);
    void SetFileTypeIndex(uint i);
    void GetFileTypeIndex(out uint i);
    void Advise(IntPtr p, out uint c);
    void Unadvise(uint c);
    void SetOptions(uint fos);
    void GetOptions(out uint fos);
    void SetDefaultFolder(IShellItem si);
    void SetFolder(IShellItem si);
    void GetFolder(out IShellItem si);
    void GetCurrentSelection(out IShellItem si);
    void SetFileName([MarshalAs(UnmanagedType.LPWStr)] string n);
    void GetFileName([MarshalAs(UnmanagedType.LPWStr)] out string n);
    void SetTitle([MarshalAs(UnmanagedType.LPWStr)] string t);
    void SetOkButtonLabel([MarshalAs(UnmanagedType.LPWStr)] string t);
    void SetFileNameLabel([MarshalAs(UnmanagedType.LPWStr)] string t);
    void GetResult(out IShellItem si);
  }
  [ComImport, Guid("43826D1E-E718-42EE-BC55-A1E261C37BFE"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IShellItem {
    void BindToHandler(IntPtr pbc, ref Guid bhid, ref Guid riid, out IntPtr ppv);
    void GetParent(out IShellItem si);
    void GetDisplayName(uint sigdn, [MarshalAs(UnmanagedType.LPWStr)] out string name);
    void GetAttributes(uint mask, out uint attrs);
    void Compare(IShellItem si, uint hint, out int order);
  }
  [DllImport("shell32.dll", CharSet = CharSet.Unicode, PreserveSig = false)]
  static extern void SHCreateItemFromParsingName(string path, IntPtr pbc, ref Guid riid, out IShellItem item);
  public static string Pick(IntPtr owner, string title, string initial) {
    IFileDialog d = (IFileDialog)new FileOpenDialogRCW();
    uint opts; d.GetOptions(out opts);
    d.SetOptions(opts | 0x20u | 0x40u);
    if (!String.IsNullOrEmpty(title)) d.SetTitle(title);
    if (!String.IsNullOrEmpty(initial)) {
      try {
        Guid g = typeof(IShellItem).GUID; IShellItem it;
        SHCreateItemFromParsingName(initial, IntPtr.Zero, ref g, out it);
        d.SetFolder(it);
      } catch { }
    }
    int hr = d.Show(owner);
    if (hr == unchecked((int)0x800704C7)) return null;
    if (hr != 0) Marshal.ThrowExceptionForHR(hr);
    IShellItem res; d.GetResult(out res);
    string path; res.GetDisplayName(0x80058000u, out path);
    return path;
  }
}
"""

_WIN_PS = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Windows.Forms
$title = $env:UEH_PICK_TITLE
$initial = $env:UEH_PICK_INITIAL
$owner = New-Object System.Windows.Forms.Form
$owner.TopMost = $true
$owner.ShowInTaskbar = $false
$owner.Opacity = 0
$owner.StartPosition = 'CenterScreen'
$owner.Show()
$owner.Activate()
$picked = $null
$done = $false
try {
  Add-Type -TypeDefinition @'
__CS__
'@
  $picked = [UehFolderPicker]::Pick($owner.Handle, $title, $initial)
  $done = $true
} catch { $done = $false }
if (-not $done) {
  $fb = New-Object System.Windows.Forms.FolderBrowserDialog
  $fb.Description = $title
  if ($initial) { $fb.SelectedPath = $initial }
  if ($fb.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) { $picked = $fb.SelectedPath }
}
$owner.Close()
if ($picked) { [Console]::Out.Write($picked) } else { [Console]::Out.Write('::CANCEL::') }
""".replace("__CS__", _WIN_CS.strip("\n"))

WIN_CANCEL = "::CANCEL::"


_PACKAGE_SUFFIXES = {".app", ".pkg", ".mpkg", ".bundle", ".framework", ".plugin", ".kext", ".prefpane", ".appex", ".xpc", ".saver", ".qlgenerator"}


def _is_unc(raw: str) -> bool:
    """윈도우 네트워크 경로(역슬래시 두 개나 슬래시 두 개로 시작)는 폴더인지 확인하기 전에 거부한다(접속 시도 자체를 막음)."""
    return raw.startswith("\\\\") or raw.startswith("//") or raw.startswith("\\/") or raw.startswith("/\\")


def _is_mac_package(p: Path) -> bool:
    """맥에서 'open 폴더'가 폴더 대신 앱·설치기를 실행하는 꾸러미 폴더인지."""
    if p.suffix.lower() in _PACKAGE_SUFFIXES:
        return True
    try:
        return (p / "Contents" / "Info.plist").is_file()
    except OSError:
        return True


def _valid_initial(initial: str | None) -> str | None:
    """처음 보일 폴더: 이미 있는 폴더의 전체 경로일 때만 넘긴다. 아니면 조용히 버린다."""
    if not initial or not isinstance(initial, str):
        return None
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in initial) or _is_unc(initial):
        return None
    try:
        p = Path(initial).expanduser()
    except RuntimeError:
        return None
    if not p.is_absolute():
        return None
    try:
        return str(p) if p.is_dir() else None
    except OSError:
        return None


def _pick_command(plat: str, prompt: str, initial: str | None) -> tuple[list[str], dict[str, str] | None] | None:
    """운영체제별 폴더 선택 명령(인자 배열, 덧붙일 환경 변수). 열 수 있는 프로그램이 없으면 None."""
    if plat == "mac":
        argv = ["osascript"]
        for line in _MAC_SCRIPT:
            argv += ["-e", line]
        argv.append(prompt)
        if initial:
            argv.append(initial)
        return argv, None
    if plat == "windows":
        encoded = base64.b64encode(_WIN_PS.encode("utf-16-le")).decode("ascii")
        env = {"UEH_PICK_TITLE": prompt, "UEH_PICK_INITIAL": initial or ""}
        exe = which("powershell") or "powershell"
        return [exe, "-NoProfile", "-NonInteractive", "-STA", "-ExecutionPolicy", "Bypass",
                "-EncodedCommand", encoded], env
    # 리눅스
    if which("zenity"):
        argv = ["zenity", "--file-selection", "--directory", f"--title={prompt}"]
        if initial:
            argv.append(f"--filename={initial.rstrip('/')}/")
        return argv, None
    if which("kdialog"):
        return ["kdialog", "--title", prompt, "--getexistingdirectory", initial or str(Path.home())], None
    return None


def _is_cancel(plat: str, r: CommandResult) -> bool:
    if plat == "mac":
        return r.returncode != 0 and ("-128" in r.stderr or "User canceled" in r.stderr
                                      or "사용자가 취소" in r.stderr)
    if plat == "windows":
        return r.returncode == 0 and r.stdout.strip() == WIN_CANCEL
    return r.returncode == 1 and not r.stdout.strip()    # zenity·kdialog는 취소면 1


def _clean_picked(raw: str) -> str:
    s = raw.strip().strip("\r\n")
    if len(s) > 1:
        s = s.rstrip("/\\") or s[:1]
        if len(s) == 2 and s[1] == ":":    # 'C:' → 'C:\'
            s += "\\"
    return s


def pick_folder(purpose: str, initial: str | None = None) -> PickResult:
    """폴더 선택 창을 띄우고 고른 폴더의 전체 경로를 돌려준다. 취소면 cancelled=True. 동시에 하나만 띄운다."""
    if not _pick_lock.acquire(blocking=False):
        return PickResult(None, False, MSG_BUSY)
    try:
        plat = platform_name()
        prompt = PROMPTS.get(purpose, PROMPTS["other"])
        cmd = _pick_command(plat, prompt, _valid_initial(initial))
        if cmd is None:
            return PickResult(None, False, MSG_UNSUPPORTED)
        argv, env = cmd
        try:
            r = run_command(argv, timeout=PICK_TIMEOUT_S, env=env)
        except subprocess.TimeoutExpired:
            return PickResult(None, False, MSG_TIMEOUT)
        except OSError:
            return PickResult(None, False, MSG_UNSUPPORTED)
        if _is_cancel(plat, r):
            return PickResult(None, True)
        if r.returncode != 0 or not r.stdout.strip():
            return PickResult(None, False, MSG_FAILED)
        path = _clean_picked(r.stdout)
        try:
            if not Path(path).is_absolute() or not Path(path).is_dir():
                return PickResult(None, False, MSG_NOT_FOLDER)
        except OSError:
            return PickResult(None, False, MSG_NOT_FOLDER)
        return PickResult(path, False)
    finally:
        _pick_lock.release()


# ---- 폴더 열기 -----------------------------------------------------------------

def _inside(p: Path, roots: Iterable[Path]) -> bool:
    for root in roots:
        try:
            r = root.resolve()
        except OSError:
            continue
        if p == r or p.is_relative_to(r):
            return True
    return False


def open_folder(path: str | Path, allowed_roots: Iterable[Path]) -> OpenResult:
    """이미 있는 폴더를 파일 탐색기(Finder)로 연다. allowed_roots(행사 루트·앱 설정 폴더) 안만 연다."""
    raw = str(path)
    if not raw or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw):
        return OpenResult(False, MSG_OPEN_MISSING)
    if _is_unc(raw):
        return OpenResult(False, MSG_OPEN_DENIED)
    try:
        p = Path(raw).expanduser()
        if not p.is_absolute() or not p.is_dir():
            return OpenResult(False, MSG_OPEN_MISSING)
        p = p.resolve()
    except (OSError, RuntimeError):
        return OpenResult(False, MSG_OPEN_MISSING)
    if not _inside(p, [Path(r) for r in allowed_roots if r]):
        return OpenResult(False, MSG_OPEN_DENIED)
    plat = platform_name()
    if plat == "mac":
        # 꾸러미 폴더(X.app 등)는 'open'이 실행해 버리므로 Finder에서 위치만 보여 준다
        argv = ["open", "-R", str(p)] if _is_mac_package(p) else ["open", str(p)]
    elif plat == "windows":
        argv = ["explorer", str(p)]
    else:
        if not which("xdg-open"):
            return OpenResult(False, MSG_OPEN_FAILED)
        argv = ["xdg-open", str(p)]
    try:
        r = run_command(argv, timeout=OPEN_TIMEOUT_S)
    except (subprocess.TimeoutExpired, OSError):
        return OpenResult(False, MSG_OPEN_FAILED)
    # 탐색기(explorer)는 잘 열어도 1을 돌려준다
    if plat != "windows" and r.returncode != 0:
        return OpenResult(False, MSG_OPEN_FAILED)
    return OpenResult(True)
