"""打包好的 TftHelper.exe 真跑一遍：打开开发者功能，认正在打的对局，排出几条路，记在自己的文件夹里。

只在 GitHub Actions 的 Windows 机器上、打包以后单独跑（build.yml），TFT_HELPER_EXE 是打出来的那个 exe；用真的 MetaTFT 数据，
连不上就跳过。游戏是假的：把 python.exe 复制成 TFTClient-Win64-Shipping.exe，用它全屏放几张照真实数据画出来的画面（vod_fake.py）。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from PIL import Image

from tft_helper.data import MetaTftClient, MetaTftError
from tft_helper.data.snapshot import Snapshot, build_snapshot, load_raw
from tft_helper.dev.watch import in_english
from tft_helper.vision import screen
from tft_helper.vod.board import TraitTable
from tft_helper.vod.store import READINGS, load_readings
from vod_fake import HEIGHT, Painter, Screen, trait_panel

EXE = os.environ.get("TFT_HELPER_EXE", "")
SHOT = os.environ.get("TFT_HELPER_EXE_SHOT", "")        # 屏幕截图存到哪（没通过时 build.yml 会传上去，看看小窗上写了什么）
STAGES = ("2-1", "2-2", "2-3")

GAME = r"""
import sys, threading
from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QWidget


class Game(QWidget):
    said = Signal(str)
    picture = None

    def show_picture(self, path):
        self.picture = QPixmap(path)
        self.repaint()

    def paintEvent(self, event):
        if self.picture:
            QPainter(self).drawPixmap(self.rect(), self.picture)


app = QApplication([])
w = Game()
w.said.connect(w.show_picture)
w.setWindowTitle("Teamfight Tactics")
w.showFullScreen()
threading.Thread(target=lambda: [w.said.emit(line.strip()) for line in sys.stdin], daemon=True).start()
QTimer.singleShot(800, lambda: print("ready", flush=True))
app.exec()
"""


def scenes(snap: Snapshot) -> list[Screen]:
    """二阶段开头的三个回合：场上是一套好阵容里最便宜的四个，商店里也是它要的。换赛季也不用改。"""
    comps = sorted((c for c in snap.visible_comps() if len(c.units) >= 8), key=lambda c: c.avg)
    cheap = sorted(comps[0].units, key=lambda u: snap.units[u].cost)
    board, wanted = cheap[:4], cheap[4:7]
    others = list(dict.fromkeys(u for c in comps for u in c.units if snap.units[u].cost in (1, 2) and u not in cheap))[:2]
    table = TraitTable.from_snapshot(snap)
    panel = trait_panel(board, snap, table)
    first = Screen(stage=STAGES[0], level=4, xp=(2, 6), gold=20, shop=(*wanted, *others), panel=panel, count=(4, 4), health=(100, 1))
    return [
        first,
        Screen(**{**vars(first), "shop": ("", *first.shop[1:]), "gold": 20 - snap.units[wanted[0]].cost}),
        Screen(**{**vars(first), "stage": STAGES[1], "gold": 27, "shop": tuple(reversed(first.shop))}),
        Screen(**{**vars(first), "stage": STAGES[2], "gold": 34}),
    ]


def full_hd() -> tuple[int, int]:
    """把显示器调成 1920×1080（GitHub 的机器平时是 1024×768），调不了就用现在的。返回现在多大。"""
    import ctypes
    from ctypes import wintypes

    class Mode(ctypes.Structure):               # DEVMODEW，只用得到大小
        _fields_ = [("name", ctypes.c_wchar * 32), ("versions", wintypes.WORD * 2), ("size", wintypes.WORD), ("extra", wintypes.WORD),
                    ("fields", wintypes.DWORD), ("position", ctypes.c_byte * 16), ("printer", ctypes.c_short * 5), ("form", ctypes.c_wchar * 32),
                    ("logpixels", wintypes.WORD), ("bits", wintypes.DWORD), ("width", wintypes.DWORD), ("height", wintypes.DWORD),
                    ("rest", wintypes.DWORD * 10)]

    mode = Mode(size=ctypes.sizeof(Mode), fields=0x80000 | 0x100000, width=1920, height=1080)      # DM_PELSWIDTH | DM_PELSHEIGHT
    user32 = ctypes.windll.user32
    print("改分辨率：", user32.ChangeDisplaySettingsW(ctypes.byref(mode), 0))
    time.sleep(2)
    return user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


def click(x: float, y: float) -> None:
    """真的鼠标点一下（屏幕物理像素）。"""
    import ctypes

    user32 = ctypes.windll.user32
    user32.SetCursorPos(round(x), round(y))
    for event in (0x0002, 0x0004):              # 左键按下、松开
        time.sleep(0.05)
        user32.mouse_event(event, 0, 0, 0, 0)


def wait(what: str, ready, seconds: float) -> None:
    started = time.monotonic()
    while not ready():
        assert time.monotonic() - started < seconds, f"等了 {seconds:.0f} 秒还没等到：{what}"
        time.sleep(0.5)
    print(f"{what}：{time.monotonic() - started:.0f} 秒")


def live_tab() -> tuple[float, float]:
    """“实时”标签在小窗里的位置：照同样的代码在旁边开一个一样的，量一下。"""
    from PySide6.QtWidgets import QApplication

    from tft_helper.dev.features import DevFeatures
    from tft_helper.settings import Settings
    from tft_helper.ui.overlay import Overlay
    from tft_helper.ui.store import DataStore

    app = QApplication.instance() or QApplication([])
    window = Overlay(DataStore(), settings=Settings(None), on_quit=lambda: None)
    dev = DevFeatures(window)
    window.show()
    app.processEvents()
    button = window.tab_buttons[-1]
    spot = button.mapTo(window, button.rect().center())
    dev.close()
    window.close()
    app.processEvents()
    return spot.x(), spot.y()


@pytest.mark.skipif(sys.platform != "win32" or not EXE, reason="只在打包以后、GitHub Actions 的 Windows 机器上跑（会改分辨率）")
def test_the_packaged_app_follows_a_game(tmp_path):
    try:
        with MetaTftClient() as client:
            snap = build_snapshot(load_raw(client, "zh_cn", en_names=True), "zh_cn")
    except MetaTftError as exc:
        pytest.skip(f"连不上 MetaTFT：{exc}")
    snap = in_english(snap)
    steps = scenes(snap)
    width, height = full_hd()
    painter = Painter(snap, width=round(HEIGHT * width / height))
    pictures = [tmp_path / f"{k}.png" for k in range(len(steps))]
    for step, picture in zip(steps, pictures):
        Image.fromarray(painter(step)).resize((width, height), Image.LANCZOS).save(picture)
    tab = live_tab()

    folder = shutil.copytree(Path(EXE).parent, tmp_path / "云顶 助手")           # 改的是拷出来的，不碰要发布的那份
    switch = folder / "_internal" / "dev.txt"
    text = switch.read_text("utf-8-sig")
    assert text.startswith("开发者功能=0\n")
    switch.write_text(text.replace("=0", "=1", 1), "utf-8")
    home = tmp_path / "home"
    icons, live = home / "dev" / "cache" / "icons", home / "dev" / "live"

    fake_exe = Path(sys.executable).with_name("TFTClient-Win64-Shipping.exe")
    shutil.copy2(sys.executable, fake_exe)
    script = tmp_path / "game.py"
    script.write_text(GAME, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k != "QT_QPA_PLATFORM"}       # 要真的窗口
    game = subprocess.Popen([str(fake_exe), str(script)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env, text=True, encoding="utf-8")
    app = None

    def show(k: int, seconds: float) -> None:
        game.stdin.write(f"{pictures[k]}\n")
        game.stdin.flush()
        time.sleep(seconds)

    def shoot() -> None:
        if SHOT and not Path(SHOT).exists():
            grabber = screen.make_grabber()
            grabber.grab(screen.Rect(0, 0, width, height)).save(SHOT)
            grabber.close()

    def ours() -> list[screen.WindowInfo]:
        return [w for w in screen._win32().windows() if w.pid == app.pid and w.rect and w.rect.height > 300]

    try:
        assert game.stdout.readline().strip() == "ready"
        show(0, 1)
        app = subprocess.Popen([str(folder / Path(EXE).name)], cwd=folder, env=env | {"TFT_HELPER_HOME": str(home)})
        wait("小窗打开", ours, 60)
        rect = ours()[0].rect
        click(width / 2, height * 0.4)                                          # 游戏在前台才看
        have = [0, 0.0]

        def settled() -> bool:                                                  # 图标下载完了：几秒没再多
            count = sum(1 for _ in icons.rglob("*.png"))
            if count != have[0]:
                have[:] = count, time.monotonic()
            return count > 100 and time.monotonic() - have[1] > 5

        wait("阵容详情和图标下载好", settled, 240)
        click(rect.left + tab[0], rect.top + tab[1])
        show(0, 12)
        show(1, 3)
        show(2, 12)
        shoot()
        show(3, 5)
        game.kill()
        closed = time.time()
        wait("游戏关掉以后存下这一局", lambda: any(f.stat().st_mtime > closed + 5 for f in live.glob("*.json")), 60)     # 打的时候隔一分钟也存一次
    finally:
        shoot()                                                                 # 前面就没通过时，看看停在哪
        for process in (game, app):
            if process is not None:
                process.kill()
                process.wait(10)
        for _ in range(20):
            try:
                fake_exe.unlink()
                break
            except PermissionError:
                time.sleep(0.25)

    path, = live.glob(f"*{READINGS}")
    readings, meta = load_readings(path)
    assert [r.value for r in readings if r.kind == "stage"] == list(STAGES) and meta["size"] == [width, height]
    said = json.loads(path.with_name(path.name.replace(READINGS, ".json")).read_text("utf-8"))["said"]
    print("列的路：", [(s["stage"], [r["name"] for r in s["routes"]]) for s in said])
    assert [s["stage"] for s in said] == list(STAGES[:2]) and all(len(s["routes"]) == 3 for s in said)
    assert steps[0].shop[0] in said[1]["copies"] and len(said[1]["board"]) == 4          # 在 2-1 买的那张
    assert not (home / "live").exists() and not (home / "captures").exists()
