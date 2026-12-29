"""找云顶之弈的游戏窗口、截取画面。

只读：只列出窗口和进程的名字、查询窗口位置，再从屏幕上截图；不向游戏发送任何消息，也不打开游戏进程。

云顶之弈从 2026 年 8 月（第 18 赛季）起换成了虚幻引擎，11 月 4 日（18.6）起有自己的 PC 客户端，
游戏程序是 TFTClient-Win64-Shipping.exe，窗口不再是英雄联盟的“League of Legends (TM) Client”。
所以按进程名找窗口（TFT_EXES），以前英雄联盟的游戏窗口也认（那时要问游戏的只读接口是不是云顶之弈模式，
见 watcher.py）。游戏要用“窗口化”：全屏时别的程序可能截不到画面（截到全黑，见 is_blank），
强度档也可能盖不到游戏上面。

截图用 GDI 从屏幕上复制一块区域（和截图工具一样读的是屏幕，不是游戏窗口），不带 CAPTUREBLT 标志：频繁截图时鼠标指针不会闪。
盖在游戏上的窗口也会截进来，包括我们自己的小窗和标签：以前以为不带 CAPTUREBLT 就截不到半透明的窗口，2026-12-29 在
Windows Server 2025 上试过，截得到（tests/test_tft_covered.py）。所以小窗盖住卡片时要让开。另外两种办法不用：
PrintWindow 能直接截游戏窗口，但每次都会给游戏发消息、让它停几十毫秒；SetWindowDisplayAffinity 能让小窗不被截到，
但“对截图隐身”正是外挂常用的手法，反作弊可能误会，玩家自己录像、截图时小窗也会不见。
"""

from __future__ import annotations

import logging
import sys
import threading
import time
from dataclasses import dataclass
from typing import Iterable, Protocol

import numpy as np
from PIL import Image

logger = logging.getLogger(__name__)

# 云顶之弈自己的客户端（虚幻引擎）。以后改名也大概还是 TFT 开头、-Shipping.exe 结尾，见 game_client
TFT_EXES = ("tftclient-win64-shipping.exe",)
UNREAL_WINDOW_CLASS = "UnrealWindow"
TFT_WORDS = ("teamfight tactics", "云顶之弈", "tft")
# 以前：云顶之弈在英雄联盟的游戏窗口里玩
LEAGUE_EXE = "league of legends.exe"
LEAGUE_WINDOW_CLASS = "RiotWindowClass"
LEAGUE_WINDOW_TITLE = "League of Legends (TM) Client"
CLIENT_TFT = "tft"
CLIENT_LEAGUE = "league"
# 比这还小的窗口不是游戏画面（启动画面、隐藏的小窗口）
MIN_GAME_SIDE = 200
# “保存识别截图”的诊断信息里列出哪些窗口：进程名、窗口标题里有这些字，或者是虚幻引擎、英雄联盟的窗口
RELATED_WORDS = ("tft", "teamfight", "云顶", "league", "英雄联盟", "riot", "lol")
# 没找到游戏窗口时多久重新列一次窗口；找到以后也每隔一会儿重新列一次（游戏可能开了更大的窗口）
RESCAN_MISSING_S = 1.0
RESCAN_FOUND_S = 5.0
# 截图里最亮的像素不超过这个值（0~255）就算全黑
BLANK_MAX = 12


@dataclass(frozen=True)
class Rect:
    """屏幕物理像素坐标。"""

    left: int
    top: int
    width: int
    height: int

    def sub(self, x0: float, y0: float, x1: float, y1: float) -> "Rect":
        """按比例取一块子区域，例如 sub(0.1, 0.3, 0.9, 0.5)。"""
        return Rect(
            self.left + round(self.width * x0),
            self.top + round(self.height * y0),
            round(self.width * (x1 - x0)),
            round(self.height * (y1 - y0)),
        )


def overlaps(a: Rect, b: Rect) -> bool:
    return a.left < b.left + b.width and b.left < a.left + a.width and a.top < b.top + b.height and b.top < a.top + a.height


@dataclass(frozen=True)
class GameWindow:
    rect: Rect          # 客户区（不含标题栏）
    foreground: bool    # 是不是在前台（切出去时不识别），点了我们自己的小窗不算切出去，见 in_front
    client: str = CLIENT_TFT   # CLIENT_TFT：云顶之弈自己的客户端；CLIENT_LEAGUE：英雄联盟的游戏窗口（要问模式）
    title: str = ""
    class_name: str = ""
    exe: str = ""


@dataclass(frozen=True)
class WindowInfo:
    """一个顶层窗口：挑游戏窗口、写诊断信息用。"""

    hwnd: int
    pid: int
    exe: str            # 进程的文件名，拿不到时是空的
    title: str
    class_name: str
    rect: Rect | None   # 客户区在屏幕上的位置；最小化、拿不到时是 None
    visible: bool
    minimized: bool

    def describe(self, *, with_title: bool = True) -> str:
        where = f"{self.rect.width}×{self.rect.height} 在 ({self.rect.left}, {self.rect.top})" if self.rect else "没有大小"
        state = "最小化" if self.minimized else ("显示" if self.visible else "隐藏")
        title = f"，标题 {self.title!r}" if with_title else ""
        return f"进程 {self.exe or '（不知道）'}，窗口类 {self.class_name!r}{title}，{where}，{state}"


def game_client(info: WindowInfo, own_pid: int | None = None) -> str | None:
    """这个窗口是不是云顶之弈的游戏窗口：CLIENT_TFT、CLIENT_LEAGUE，不是返回 None。本程序自己的窗口不算。"""
    if own_pid is not None and info.pid == own_pid:
        return None
    exe = info.exe.lower()
    if exe in TFT_EXES or (exe.startswith("tft") and exe.endswith("-shipping.exe")):
        return CLIENT_TFT
    if exe == LEAGUE_EXE or (info.class_name == LEAGUE_WINDOW_CLASS and info.title == LEAGUE_WINDOW_TITLE):
        return CLIENT_LEAGUE
    if info.class_name == UNREAL_WINDOW_CLASS and ("tft" in exe or any(w in info.title.lower() for w in TFT_WORDS)):
        return CLIENT_TFT
    return None


def is_related(info: WindowInfo) -> bool:
    """诊断信息里要不要列出这个窗口（比 game_client 宽：游戏改了进程名、窗口类也能看出来）。"""
    if info.class_name in (UNREAL_WINDOW_CLASS, LEAGUE_WINDOW_CLASS):
        return True
    text = f"{info.exe} {info.title}".lower()
    return any(w in text for w in RELATED_WORDS)


def pick_game_window(windows: Iterable[WindowInfo], own_pid: int | None = None) -> tuple[WindowInfo, str] | None:
    """从所有顶层窗口里挑出游戏画面：云顶之弈自己的客户端优先，其次英雄联盟的游戏窗口；同类里挑最大的。
    最小化、隐藏、太小的窗口不算。"""
    best: tuple[tuple[bool, int], WindowInfo, str] | None = None
    for info in windows:
        client = game_client(info, own_pid)
        if client is None or not info.visible or info.minimized or info.rect is None:
            continue
        if info.rect.width < MIN_GAME_SIDE or info.rect.height < MIN_GAME_SIDE:
            continue
        key = (client == CLIENT_TFT, info.rect.width * info.rect.height)
        if best is None or key > best[0]:
            best = (key, info, client)
    return (best[1], best[2]) if best else None


def is_blank(image: Image.Image) -> bool:
    """截图是不是（几乎）全黑：游戏用全屏时，GDI 截到的常常是这样。"""
    if image.width == 0 or image.height == 0:
        return True
    return image.convert("L").getextrema()[1] <= BLANK_MAX


def thumbnail(image: Image.Image, box: tuple[int, int, int, int], size: tuple[int, int]) -> np.ndarray:
    """图里的一块缩成很小的黑白图：两次截图里的同一块变没变，比这个很便宜。"""
    x0, y0, x1, y1 = box
    if x1 <= x0 or y1 <= y0:
        return np.zeros((size[1], size[0]), dtype=np.float32)
    small = image.crop(box).convert("L").resize(size, Image.BILINEAR)
    return np.asarray(small, dtype=np.float32)


# ---------------------------------------------------------------------------
# Windows 系统函数
# ---------------------------------------------------------------------------

class _Win32:
    """列窗口、列进程、查窗口位置用到的系统函数。只在 Windows 上创建。"""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                ("szExeFile", ctypes.c_wchar * 260),
            ]

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                        ("dwFlags", wintypes.DWORD)]

        self._ctypes, self._wintypes = ctypes, wintypes
        self._entry_type, self._monitor_info_type = PROCESSENTRY32W, MONITORINFO
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.enum_proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        user32.EnumWindows.argtypes = [self.enum_proc_type, wintypes.LPARAM]
        user32.EnumWindows.restype = wintypes.BOOL
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        for name in ("IsWindow", "IsWindowVisible", "IsIconic"):
            getattr(user32, name).argtypes = [wintypes.HWND]
            getattr(user32, name).restype = wintypes.BOOL
        user32.GetForegroundWindow.argtypes = []
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetClassNameW.restype = ctypes.c_int
        user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user32.GetClientRect.restype = wintypes.BOOL
        user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user32.GetWindowRect.restype = wintypes.BOOL
        user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
        user32.ClientToScreen.restype = wintypes.BOOL
        user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        user32.MonitorFromWindow.restype = wintypes.HMONITOR
        user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
        user32.GetMonitorInfoW.restype = wintypes.BOOL
        kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
        kernel32.Process32FirstW.restype = wintypes.BOOL
        kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
        kernel32.Process32NextW.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.GetCurrentProcessId.argtypes = []
        kernel32.GetCurrentProcessId.restype = wintypes.DWORD
        self.user32, self.kernel32 = user32, kernel32
        self.own_pid = int(kernel32.GetCurrentProcessId())
        _set_dpi_aware()

    def process_names(self) -> dict[int, str]:
        """所有进程的 进程号 → 文件名（系统的进程快照，和任务管理器一样，不打开任何进程）。失败时返回空。"""
        ctypes = self._ctypes
        snapshot = self.kernel32.CreateToolhelp32Snapshot(0x2, 0)   # TH32CS_SNAPPROCESS
        if not snapshot or snapshot == ctypes.c_void_p(-1).value:
            return {}
        names: dict[int, str] = {}
        try:
            entry = self._entry_type()
            entry.dwSize = ctypes.sizeof(self._entry_type)
            ok = self.kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
            while ok:
                names[int(entry.th32ProcessID)] = entry.szExeFile
                ok = self.kernel32.Process32NextW(snapshot, ctypes.byref(entry))
        finally:
            self.kernel32.CloseHandle(snapshot)
        return names

    def top_windows(self) -> list[int]:
        found: list[int] = []

        def collect(hwnd, _lparam):
            if hwnd:
                found.append(int(hwnd))
            return True

        self.user32.EnumWindows(self.enum_proc_type(collect), 0)
        return found

    def pid_of(self, hwnd: int) -> int:
        pid = self._wintypes.DWORD(0)
        self.user32.GetWindowThreadProcessId(hwnd, self._ctypes.byref(pid))
        return int(pid.value)

    def is_window(self, hwnd: int) -> bool:
        return bool(self.user32.IsWindow(hwnd))

    def text(self, hwnd: int) -> str:
        # 别的程序的窗口：GetWindowTextW 直接读系统记下的标题，不给那个窗口发消息（系统文档写明的行为）。
        # 本程序自己的窗口不要问（会给界面线程发消息），windows() 已经跳过了
        buffer = self._ctypes.create_unicode_buffer(512)
        self.user32.GetWindowTextW(hwnd, buffer, len(buffer))
        return buffer.value

    def class_name(self, hwnd: int) -> str:
        buffer = self._ctypes.create_unicode_buffer(256)
        self.user32.GetClassNameW(hwnd, buffer, len(buffer))
        return buffer.value

    def client_rect(self, hwnd: int) -> Rect | None:
        client = self._wintypes.RECT()
        if not self.user32.GetClientRect(hwnd, self._ctypes.byref(client)):
            return None
        origin = self._wintypes.POINT(0, 0)
        if not self.user32.ClientToScreen(hwnd, self._ctypes.byref(origin)):
            return None
        width, height = client.right - client.left, client.bottom - client.top
        if width <= 0 or height <= 0:
            return None
        return Rect(origin.x, origin.y, width, height)

    def window_rect(self, hwnd: int) -> Rect | None:
        """整个窗口（含边框）在屏幕上的位置，隐藏、最小化时是 None。"""
        rect = self._wintypes.RECT()
        if (not self.user32.IsWindowVisible(hwnd) or self.user32.IsIconic(hwnd)
                or not self.user32.GetWindowRect(hwnd, self._ctypes.byref(rect))):
            return None
        return Rect(rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)

    def info(self, hwnd: int, pid: int, exe: str) -> WindowInfo:
        minimized = bool(self.user32.IsIconic(hwnd))
        return WindowInfo(hwnd, pid, exe, self.text(hwnd), self.class_name(hwnd),
                          None if minimized else self.client_rect(hwnd),
                          bool(self.user32.IsWindowVisible(hwnd)), minimized)

    def windows(self, *, visible_only: bool = True) -> list[WindowInfo]:
        """所有顶层窗口（不含本程序自己的）。"""
        names = self.process_names()
        result = []
        for hwnd in self.top_windows():
            if visible_only and not self.user32.IsWindowVisible(hwnd):
                continue
            pid = self.pid_of(hwnd)
            if pid == self.own_pid:
                continue
            result.append(self.info(hwnd, pid, names.get(pid, "")))
        return result

    def foreground(self) -> int:
        return int(self.user32.GetForegroundWindow() or 0)

    def monitor_rect(self, hwnd: int) -> Rect | None:
        """这个窗口所在的显示器（没有窗口时是主显示器）。"""
        monitor = self.user32.MonitorFromWindow(hwnd or None, 1)   # MONITOR_DEFAULTTOPRIMARY
        if not monitor:
            return None
        info = self._monitor_info_type()
        info.cbSize = self._ctypes.sizeof(self._monitor_info_type)
        if not self.user32.GetMonitorInfoW(monitor, self._ctypes.byref(info)):
            return None
        r = info.rcMonitor
        return Rect(r.left, r.top, r.right - r.left, r.bottom - r.top)


_win32_api: _Win32 | None = None
_win32_lock = threading.Lock()


def _win32() -> _Win32:
    global _win32_api
    with _win32_lock:
        if _win32_api is None:
            _win32_api = _Win32()
        return _win32_api


def in_front(before: bool, foreground_pid: int, game_pid: int, own_pid: int) -> bool:
    """游戏算不算在前台。点一下我们自己的小窗，前台就变成小窗了，但游戏还露在后面、玩家还在玩，不能停下识别：
    这时照点之前的算（从别的程序点过来的不算）。正在切换窗口、暂时没有前台窗口（0）时也一样。"""
    return before if foreground_pid in (0, own_pid) else foreground_pid == game_pid


class _Finder:
    """记住上次找到的游戏窗口，不用每次都列一遍所有窗口（识别每半秒问一次）。"""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.hwnd = 0
        self.pid = 0
        self.exe = ""
        self.client = ""
        self.front = False           # 游戏是不是在前台；点了我们自己的小窗时，照点之前的算
        self.scanned_at = float("-inf")

    def find(self) -> GameWindow | None:
        api = _win32()
        with self.lock:
            now = time.monotonic()
            if self.hwnd and (not api.is_window(self.hwnd) or api.pid_of(self.hwnd) != self.pid):
                self.hwnd = 0
            if now - self.scanned_at >= (RESCAN_FOUND_S if self.hwnd else RESCAN_MISSING_S):
                self.scanned_at = now
                picked = pick_game_window(api.windows(), own_pid=api.own_pid)
                if picked is None:
                    self.hwnd = 0
                else:
                    info, self.client = picked
                    self.hwnd, self.pid, self.exe = info.hwnd, info.pid, info.exe
            if not self.hwnd:
                return None
            info = api.info(self.hwnd, self.pid, self.exe)
            if not info.visible or info.minimized or info.rect is None:
                return None
            foreground = api.foreground()
            self.front = in_front(self.front, api.pid_of(foreground) if foreground else 0, self.pid, api.own_pid)
            return GameWindow(info.rect, self.front,
                              client=self.client, title=info.title, class_name=info.class_name, exe=self.exe)


_finder = _Finder()


def window_rect(hwnd: int) -> Rect | None:
    """我们自己的一个窗口盖着屏幕上哪一块（物理像素），藏起来了、不是 Windows 时是 None。可以在任何线程里调用。"""
    if sys.platform != "win32" or not hwnd:
        return None
    return _win32().window_rect(hwnd)


def find_game_window() -> GameWindow | None:
    """云顶之弈的游戏窗口（没开游戏、最小化了、不是 Windows 时返回 None）。可以在任何线程里调用。"""
    if sys.platform != "win32":
        return None
    try:
        return _finder.find()
    except OSError as exc:   # 系统函数调用失败：当作没找到，下次再试
        logger.warning("找游戏窗口失败：%s", exc)
        return None


@dataclass(frozen=True)
class Diagnosis:
    """“保存识别截图”写进 txt 的窗口信息。"""

    related: tuple[WindowInfo, ...] = ()     # 和游戏有关的窗口
    foreground: WindowInfo | None = None     # 现在的前台窗口
    monitor: Rect | None = None              # 前台窗口所在的显示器
    error: str = ""


def diagnose() -> Diagnosis:
    """列出和游戏有关的窗口（is_related）、前台窗口和它所在的显示器。不是 Windows 时返回空的。"""
    if sys.platform != "win32":
        return Diagnosis(error="不是 Windows")
    try:
        api = _win32()
        windows = api.windows(visible_only=False)
        foreground = api.foreground()
        front = next((w for w in windows if w.hwnd == foreground), None)   # 是本程序自己时没有
        related = tuple(w for w in windows if is_related(w))
        return Diagnosis(related, front, api.monitor_rect(foreground))
    except Exception as exc:  # noqa: BLE001 — 诊断信息拿不到也要能存截图
        return Diagnosis(error=f"{type(exc).__name__}: {exc}")


# ---------------------------------------------------------------------------
# 截图
# ---------------------------------------------------------------------------

class ScreenGrabber(Protocol):
    def grab(self, rect: Rect) -> Image.Image: ...

    def close(self) -> None: ...


def make_grabber() -> ScreenGrabber:
    if sys.platform == "win32":
        try:
            return GdiGrabber()
        except Exception as exc:
            logger.warning("GDI 截图不可用，改用 mss：%s", exc)
    return MssGrabber()


class MssGrabber:
    """备用：mss 截图（它会带上 CAPTUREBLT，鼠标指针会闪）。"""

    def __init__(self) -> None:
        import mss

        self._mss = mss.mss()

    def grab(self, rect: Rect) -> Image.Image:
        shot = self._mss.grab({"left": rect.left, "top": rect.top, "width": rect.width, "height": rect.height})
        return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

    def close(self) -> None:
        self._mss.close()


_SRCCOPY = 0x00CC0020
_BI_RGB = 0
_DIB_RGB_COLORS = 0


def _set_dpi_aware() -> None:
    """窗口位置和截图都要用物理像素。界面程序启动时 Qt 已经设置过（再设会失败，没关系）。"""
    import ctypes

    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
    except Exception:
        pass


class GdiGrabber:
    """GDI BitBlt 截屏（Windows）。同样大小的截图复用同一块内存。只在创建它的线程里使用。"""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [
                ("biSize", wintypes.DWORD), ("biWidth", ctypes.c_int32), ("biHeight", ctypes.c_int32),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", ctypes.c_int32),
                ("biYPelsPerMeter", ctypes.c_int32), ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD),
            ]

        class BITMAPINFO(ctypes.Structure):
            _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]

        self._ctypes = ctypes
        self._header_type, self._info_type = BITMAPINFOHEADER, BITMAPINFO
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        user32.GetDC.argtypes = [wintypes.HWND]
        user32.GetDC.restype = wintypes.HDC
        user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        user32.ReleaseDC.restype = ctypes.c_int
        gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
        gdi32.CreateCompatibleDC.restype = wintypes.HDC
        gdi32.DeleteDC.argtypes = [wintypes.HDC]
        gdi32.DeleteDC.restype = wintypes.BOOL
        gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.c_void_p, wintypes.UINT,
                                           ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
        gdi32.CreateDIBSection.restype = wintypes.HBITMAP
        gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
        gdi32.SelectObject.restype = wintypes.HGDIOBJ
        gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        gdi32.DeleteObject.restype = wintypes.BOOL
        gdi32.BitBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                 wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
        gdi32.BitBlt.restype = wintypes.BOOL
        gdi32.GdiFlush.argtypes = []
        gdi32.GdiFlush.restype = wintypes.BOOL
        self._user32, self._gdi32 = user32, gdi32

        _set_dpi_aware()
        self._bitmap = None
        self._previous = None
        self._bits = ctypes.c_void_p()
        self._size = (0, 0)
        self._memdc = None
        self._screen = user32.GetDC(None)
        if not self._screen:
            raise OSError(ctypes.get_last_error(), "GetDC 失败")
        self._memdc = gdi32.CreateCompatibleDC(self._screen)
        if not self._memdc:
            error = ctypes.get_last_error()
            self.close()
            raise OSError(error, "CreateCompatibleDC 失败")

    def _make_bitmap(self, width: int, height: int) -> None:
        ctypes = self._ctypes
        self._free_bitmap()
        info = self._info_type()
        info.bmiHeader.biSize = ctypes.sizeof(self._header_type)
        info.bmiHeader.biWidth = width
        info.bmiHeader.biHeight = -height  # 负数：第一行在最上面
        info.bmiHeader.biPlanes = 1
        info.bmiHeader.biBitCount = 32
        info.bmiHeader.biCompression = _BI_RGB
        bits = ctypes.c_void_p()
        bitmap = self._gdi32.CreateDIBSection(self._memdc, ctypes.byref(info), _DIB_RGB_COLORS,
                                              ctypes.byref(bits), None, 0)
        if not bitmap or not bits.value:
            raise OSError(ctypes.get_last_error(), "CreateDIBSection 失败")
        self._previous = self._gdi32.SelectObject(self._memdc, bitmap)
        self._bitmap, self._bits, self._size = bitmap, bits, (width, height)

    def _free_bitmap(self) -> None:
        if self._bitmap:
            self._gdi32.SelectObject(self._memdc, self._previous)
            self._gdi32.DeleteObject(self._bitmap)
        self._bitmap, self._previous, self._size = None, None, (0, 0)

    def grab(self, rect: Rect) -> Image.Image:
        width, height = rect.width, rect.height
        if width <= 0 or height <= 0:
            raise ValueError(f"截图区域是空的：{rect}")
        if not self._memdc:
            raise OSError("截图器已经关闭")
        if (width, height) != self._size:
            self._make_bitmap(width, height)
        if not self._gdi32.BitBlt(self._memdc, 0, 0, width, height, self._screen, rect.left, rect.top, _SRCCOPY):
            raise OSError(self._ctypes.get_last_error(), "BitBlt 失败")
        self._gdi32.GdiFlush()
        data = self._ctypes.string_at(self._bits.value, width * height * 4)
        return Image.frombytes("RGB", (width, height), data, "raw", "BGRX")

    def close(self) -> None:
        if self._memdc:
            self._free_bitmap()
            self._gdi32.DeleteDC(self._memdc)
            self._memdc = None
        if self._screen:
            self._user32.ReleaseDC(None, self._screen)
            self._screen = None
