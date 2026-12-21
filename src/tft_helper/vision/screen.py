"""找游戏窗口、截取画面（和大乱斗助手的 aram_helper/vision/screen.py 一样，两个软件互不依赖，各放一份）。

只读：只调用查询窗口位置的系统函数和截图，不向游戏发送任何消息。云顶之弈也是在
“League of Legends (TM) Client”这个游戏窗口里玩的。游戏需要设置为“无边框”或“窗口”模式，
强度档才能盖在游戏上面。

截图用 GDI 从屏幕上复制一块区域（和截图工具一样读的是屏幕，不是游戏窗口），
而且不带 CAPTUREBLT 标志：这样截到的画面里没有半透明的分层窗口（本程序画的强度档就是），
文字识别不会读到我们自己画上去的东西；频繁截图时鼠标指针也不会闪。
"""

from __future__ import annotations

import logging
import sys
from dataclasses import dataclass
from typing import Protocol

from PIL import Image


logger = logging.getLogger(__name__)

GAME_WINDOW_CLASS = "RiotWindowClass"
GAME_WINDOW_TITLE = "League of Legends (TM) Client"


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


@dataclass(frozen=True)
class GameWindow:
    rect: Rect          # 客户区（不含标题栏）
    foreground: bool    # 是否是当前前台窗口（切出去时不识别）


def find_game_window() -> GameWindow | None:
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    hwnd = user32.FindWindowW(GAME_WINDOW_CLASS, GAME_WINDOW_TITLE) or user32.FindWindowW(None, GAME_WINDOW_TITLE)
    if not hwnd or user32.IsIconic(hwnd):
        return None
    client = wintypes.RECT()
    if not user32.GetClientRect(hwnd, ctypes.byref(client)):
        return None
    origin = wintypes.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(origin))
    width, height = client.right - client.left, client.bottom - client.top
    if width <= 0 or height <= 0:
        return None
    return GameWindow(Rect(origin.x, origin.y, width, height), user32.GetForegroundWindow() == hwnd)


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
    """备用：mss 截图（它会带上 CAPTUREBLT，截图里有悬浮层）。"""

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
