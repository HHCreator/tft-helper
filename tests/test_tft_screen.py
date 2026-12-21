"""找云顶之弈的游戏窗口：按进程名挑窗口、诊断信息里列哪些窗口、全黑截图。

挑窗口的规则不需要 Windows（窗口信息是假的）。最后一个测试只在 Windows 上、设置了 TFT_HELPER_WINDOWS_E2E=1 时跑
（GitHub Actions 的 Windows 机器）：把 python.exe 复制成 TFTClient-Win64-Shipping.exe，用它开一个窗口，
看 find_game_window() 能不能找到、截到的颜色对不对。它会往 Python 的安装目录里复制一个文件，所以平时不跑。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from PIL import Image

from tft_helper.vision import screen
from tft_helper.vision.screen import (
    CLIENT_LEAGUE,
    CLIENT_TFT,
    Rect,
    WindowInfo,
    game_client,
    is_blank,
    is_related,
    pick_game_window,
)


def win(exe: str, title: str = "", cls: str = "", rect: Rect | None = Rect(0, 0, 1920, 1080), *,
        pid: int = 7, visible: bool = True, minimized: bool = False, hwnd: int = 1) -> WindowInfo:
    return WindowInfo(hwnd, pid, exe, title, cls, rect, visible, minimized)


def test_recognizes_the_new_tft_client_and_the_old_league_window():
    assert game_client(win("TFTClient-Win64-Shipping.exe")) == CLIENT_TFT
    assert game_client(win("tftclient-win64-shipping.EXE")) == CLIENT_TFT
    assert game_client(win("TFTGame-Win64-Shipping.exe")) == CLIENT_TFT          # 以后改名也大概这样
    assert game_client(win("League of Legends.exe", "League of Legends (TM) Client", "RiotWindowClass")) == CLIENT_LEAGUE
    # 拿不到进程名时看窗口类和标题
    assert game_client(win("", "League of Legends (TM) Client", "RiotWindowClass")) == CLIENT_LEAGUE
    assert game_client(win("", "云顶之弈", "UnrealWindow")) == CLIENT_TFT
    # 别的虚幻引擎游戏、浏览器里的 MetaTFT、本程序自己都不算
    assert game_client(win("FortniteClient-Win64-Shipping.exe", "Fortnite", "UnrealWindow")) is None
    assert game_client(win("chrome.exe", "TFT Comps - MetaTFT", "Chrome_WidgetWin_1")) is None
    assert game_client(win("TftHelper.exe", "云顶之弈助手", "Qt6QWindowIcon", pid=99), own_pid=99) is None


def test_picks_the_largest_visible_tft_window():
    splash = win("TFTClient-Win64-Shipping.exe", "", "UnrealWindow", Rect(700, 400, 520, 280), hwnd=1)
    game = win("TFTClient-Win64-Shipping.exe", "Teamfight Tactics", "UnrealWindow", Rect(0, 0, 1920, 1080), hwnd=2)
    league = win("League of Legends.exe", "League of Legends (TM) Client", "RiotWindowClass",
                 Rect(0, 0, 2560, 1440), hwnd=3, pid=8)
    browser = win("chrome.exe", "MetaTFT", "Chrome_WidgetWin_1", Rect(0, 0, 3840, 2160), hwnd=4, pid=9)
    info, client = pick_game_window([splash, browser, game, league])
    assert info is game and client == CLIENT_TFT          # 云顶之弈自己的客户端优先，其次挑最大的
    info, client = pick_game_window([league, browser])
    assert info is league and client == CLIENT_LEAGUE
    hidden = win("TFTClient-Win64-Shipping.exe", rect=Rect(0, 0, 1920, 1080), visible=False)
    minimized = win("TFTClient-Win64-Shipping.exe", rect=None, minimized=True)
    tiny = win("TFTClient-Win64-Shipping.exe", rect=Rect(0, 0, 160, 90))
    assert pick_game_window([hidden, minimized, tiny, browser]) is None


def test_diagnosis_lists_game_related_windows():
    assert is_related(win("TFTClient-Win64-Shipping.exe"))
    assert is_related(win("RiotClientServices.exe", "Riot Client"))
    assert is_related(win("SomeGame.exe", "", "UnrealWindow"))
    assert is_related(win("wegame.exe", "英雄联盟"))
    assert not is_related(win("chat.exe", "私聊", "ChatWindow"))
    text = win("chat.exe", "私聊", "ChatWindow").describe(with_title=False)
    assert "chat.exe" in text and "私聊" not in text
    assert "最小化" in win("a.exe", rect=None, minimized=True).describe()


def test_black_screenshots_are_blank():
    assert is_blank(Image.new("RGB", (64, 32), (0, 0, 0)))
    assert is_blank(Image.new("RGB", (64, 32), (6, 8, 10)))
    assert not is_blank(Image.new("RGB", (64, 32), (20, 20, 30)))
    dark = Image.new("RGB", (64, 32), (0, 0, 0))
    dark.putpixel((3, 3), (200, 200, 200))           # 一点亮光（文字）也不算全黑
    assert not is_blank(dark)


def test_find_game_window_is_none_off_windows():
    if sys.platform == "win32":
        pytest.skip("只在别的系统上检查")
    assert screen.find_game_window() is None
    assert screen.diagnose().error


CHILD = r"""
from PySide6.QtCore import QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QApplication, QWidget


class Box(QWidget):
    def paintEvent(self, event):
        QPainter(self).fillRect(self.rect(), QColor(230, 120, 30))


app = QApplication([])
w = Box()
w.setWindowTitle("Teamfight Tactics 测试窗口")
w.resize(640, 400)
w.move(120, 120)
w.show()
w.raise_()
w.activateWindow()
# 事件循环跑起来、窗口画好以后再说准备好了
QTimer.singleShot(800, lambda: print("ready", flush=True))
app.exec()
"""

ORANGE = (230, 120, 30)


def close_to(color, expected, tolerance=20):
    return all(abs(a - b) < tolerance for a, b in zip(color, expected))


@pytest.mark.skipif(sys.platform != "win32" or os.environ.get("TFT_HELPER_WINDOWS_E2E") != "1",
                    reason="只在 GitHub Actions 的 Windows 机器上跑（会往 Python 目录里复制文件）")
def test_finds_a_window_of_the_tft_client_process(tmp_path):
    fake_exe = Path(sys.executable).with_name("TFTClient-Win64-Shipping.exe")
    shutil.copy2(sys.executable, fake_exe)
    script = tmp_path / "child.py"
    script.write_text(CHILD, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k != "QT_QPA_PLATFORM"}   # 要真的窗口
    child = subprocess.Popen([str(fake_exe), str(script)], stdout=subprocess.PIPE, env=env, text=True)
    try:
        assert child.stdout.readline().strip() == "ready"
        window = None
        deadline = time.monotonic() + 15
        while window is None and time.monotonic() < deadline:
            window = screen.find_game_window()
            if window is None:
                time.sleep(0.3)
        assert window is not None, f"没找到：{[w for w in screen.diagnose().related]}"
        assert window.client == CLIENT_TFT and window.exe.lower() == "tftclient-win64-shipping.exe"
        assert window.title == "Teamfight Tactics 测试窗口"
        assert (window.rect.width, window.rect.height) == (640, 400)
        diag = screen.diagnose()
        assert any(w.pid == child.pid for w in diag.related) and diag.monitor is not None
        # 窗口刚显示时可能还没画完：等它画好（最多 10 秒）
        grabber = screen.make_grabber()
        try:
            deadline = time.monotonic() + 10
            while True:
                image = grabber.grab(window.rect.sub(0.25, 0.25, 0.75, 0.75))
                color = image.getpixel((image.width // 2, image.height // 2))
                if close_to(color, ORANGE) or time.monotonic() > deadline:
                    break
                time.sleep(0.3)
        finally:
            grabber.close()
        print("截到的颜色：", color, "前台：", window.foreground)
        assert not is_blank(image) and close_to(color, ORANGE)
    finally:
        child.kill()
        child.wait(10)
        for _ in range(20):
            try:
                fake_exe.unlink()
                break
            except PermissionError:
                time.sleep(0.25)
