"""打包好的 TftHelper.exe 真的更新一次：打开小窗，看到“有新版本”，用鼠标点“更新”，等它下载、试运行、换文件、重新打开。

只在 GitHub Actions 的 Windows 机器上、打包以后单独跑（build.yml），TFT_HELPER_EXE 是打出来的那个 exe。GitHub 是假的
（github_fake.py 开的本机代理），“新版本”就是同一份程序改了说明、多了一个文件。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from github_fake import FakeGitHub, Proxy, make_zip
from tft_helper.vision import screen

EXE = os.environ.get("TFT_HELPER_EXE", "")
SHOTS = os.environ.get("TFT_HELPER_UPDATE_SHOTS", "")       # 屏幕截图存到哪个文件夹
MARK = "这是新版本"


def wait(what: str, ready, seconds: float):
    started = time.monotonic()
    while not (found := ready()):
        assert time.monotonic() - started < seconds, f"等了 {seconds:.0f} 秒还没等到：{what}"
        time.sleep(0.25)
    print(f"{what}：{time.monotonic() - started:.1f} 秒", flush=True)
    return found


def windows(but: int = 0) -> list[screen.WindowInfo]:
    """小窗（不算进程 but 的）。"""
    return [w for w in screen._win32().windows()
            if w.exe.lower() == "tfthelper.exe" and w.pid != but and w.visible and w.rect and w.rect.height > 500]


def dialog_on_top() -> bool:
    """更新窗口开着，而且在小窗前面（系统列窗口是从最前面的开始列的）。"""
    ours = [w.title for w in screen._win32().windows() if w.exe.lower() == "tfthelper.exe" and w.rect and w.rect.height > 200]
    return "云顶之弈助手 - 更新" in ours[:1]


def update_button() -> tuple[int, int]:
    """提示上的“更新”在小窗里的位置：照同样的代码在旁边开一个一样的，量一下。"""
    from PySide6.QtWidgets import QApplication

    from tft_helper.settings import Settings
    from tft_helper.ui.overlay import Overlay
    from tft_helper.ui.store import DataStore

    app = QApplication.instance() or QApplication([])
    window = Overlay(DataStore(), settings=Settings(None), on_quit=lambda: None)
    window.offer_update("99.0.0")
    window.show()
    app.processEvents()
    spot = window.update_button.mapTo(window, window.update_button.rect().center())
    window.close()
    app.processEvents()
    return spot.x(), spot.y()


def click(x: int, y: int) -> None:
    import ctypes

    user32 = ctypes.windll.user32
    user32.SetCursorPos(x, y)
    for event in (0x0002, 0x0004):              # 左键按下、松开
        time.sleep(0.1)
        user32.mouse_event(event, 0, 0, 0, 0)


def shoot(name: str) -> None:
    if SHOTS:
        import ctypes

        size = [ctypes.windll.user32.GetSystemMetrics(k) for k in (0, 1)]
        grabber = screen.make_grabber()
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        grabber.grab(screen.Rect(0, 0, *size)).save(Path(SHOTS, f"{name}.png"))
        grabber.close()


@pytest.mark.skipif(sys.platform != "win32" or not EXE, reason="只在打包以后、GitHub Actions 的 Windows 机器上跑")
def test_one_click_updates_the_packaged_app(tmp_path):
    spot = update_button()
    dist = Path(EXE).parent
    files = {p.relative_to(dist).as_posix(): p.read_bytes() for p in dist.rglob("*") if p.is_file()}
    github = FakeGitHub(payload=make_zip(files | {"使用说明.txt": MARK.encode(), "新版本才有.txt": b"x"}))
    proxy = Proxy(github, tmp_path)

    folder = shutil.copytree(dist, tmp_path / "云顶 助手 (旧)")        # 改的是拷出来的，不碰要发布的那份
    (folder / "我的笔记.txt").write_text("用户自己的文件", "utf-8")
    (folder / "_internal" / "只有旧版本才有.txt").write_text("x", "utf-8")
    switch = folder / "_internal" / "dev.txt"
    switch.write_text(switch.read_text("utf-8-sig").replace("=0", "=1", 1), "utf-8")
    env = {k: v for k, v in os.environ.items() if k != "QT_QPA_PLATFORM"} | proxy.env | {"TFT_HELPER_HOME": str(tmp_path / "home")}
    app = subprocess.Popen([str(folder / Path(EXE).name)], cwd=folder, env=env)
    new = None
    try:
        window = wait("小窗打开", windows, 60)[0]
        wait("自己去问了 GitHub", lambda: github.requests, 30)
        time.sleep(1.5)
        shoot("1-提示")
        assert not (folder / "_update").exists() and len(github.requests) == 1      # 没点以前什么都不下载
        click(window.rect.left + spot[0], window.rect.top + spot[1])
        wait("开始下载", lambda: (folder / "_update").exists(), 10)
        wait("更新窗口在小窗前面", dialog_on_top, 5)
        shoot("2-更新中")
        assert app.wait(120) == 0, "旧版本应该是自己退出的，不是被更新脚本关掉的"
        new = wait("新版本自己打开", lambda: windows(but=app.pid), 60)[0]
        shoot("3-更新完")
        wait("_update 删掉", lambda: not (folder / "_update").exists(), 30)
    finally:
        shoot("最后")
        for pid in {w.pid for w in windows()} | {app.pid}:
            subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
        proxy.shutdown()

    assert new is not None
    assert (folder / "使用说明.txt").read_text("utf-8") == MARK and (folder / "新版本才有.txt").exists()
    assert not (folder / "_internal" / "只有旧版本才有.txt").exists() and (folder / "我的笔记.txt").exists()
    assert switch.read_text("utf-8-sig").startswith("开发者功能=1\n")              # 开着的还开着
    assert files["_internal/dev.txt"].decode("utf-8-sig").startswith("开发者功能=0\r\n")   # 包里的还是关着的
