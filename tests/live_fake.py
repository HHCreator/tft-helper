"""把一段假录像（vod_fake.py）当成正在打的游戏窗口：截图、时间、图标都是假的，文字识别是真的。"""

from __future__ import annotations

from dataclasses import replace
from typing import Iterable

import numpy as np
from PIL import Image

from vod_fake import FakeVideo, Painter, english, pattern
from tft_helper.dev.routes import Planner
from tft_helper.dev.watch import LiveView, LiveWatcher
from tft_helper.vision.screen import CLIENT_TFT, GameWindow, Rect

GAME = Rect(100, 40, 1920, 1080)


def bilingual(planner: Planner, details: dict) -> Planner:
    """同一份数据，加上假画面里用的英文名：认英文客户端要用。"""
    plain = english(planner.snap)
    names = {k: v.name for table in ("units", "traits", "items", "augments") for k, v in getattr(plain, table).items()}
    return Planner(replace(planner.snap, en_names=names), details)


class Pictures:
    """假的图标文件：和画面上画的一样。"""

    def __init__(self) -> None:
        self.asked: list[str] = []

    def load(self, kind: str, idents: Iterable[str]) -> dict[str, np.ndarray]:
        self.asked.append(kind)
        return {i: pattern(i, kind == "augments") for i in idents}


class Desk:
    """屏幕：游戏窗口里放着假录像，上面可能盖着我们自己的小窗。时间只在 watch() 里往前走。"""

    def __init__(self, video: FakeVideo, game: Rect = GAME) -> None:
        self.video, self.t = video, 0.0
        self.window: GameWindow | None = GameWindow(game, True, CLIENT_TFT)
        self.ours: list[tuple[Rect, Image.Image]] = []        # 我们自己的窗口：在哪、画着什么
        self.broken = self.dark = False
        self.grabs = self.closed = 0

    def clock(self) -> float:
        return self.t

    def find(self) -> GameWindow | None:
        return self.window

    def covers(self) -> list[Rect]:
        return [rect for rect, _ in self.ours]

    def grab(self, rect: Rect) -> Image.Image:
        if self.broken:
            raise OSError("锁屏了")
        self.grabs += 1
        image = Image.fromarray(self.video.frame(min(self.t, self.video.duration - .01)).image)
        if image.size != (rect.width, rect.height):
            image = image.resize((rect.width, rect.height), Image.BICUBIC)
        for where, picture in self.ours:
            image.paste(picture, (where.left - rect.left, where.top - rect.top))
        return image.point(lambda _v: 0) if self.dark else image

    def close(self) -> None:
        self.closed += 1

    def watcher(self, planner, engine, **more) -> LiveWatcher:
        return LiveWatcher(planner if callable(planner) else lambda: planner, covers=self.covers, find_window=self.find, make_grabber=lambda: self,
                           make_engine=engine, clock=self.clock, **{"files": Pictures(), **more})

    def watch(self, watcher: LiveWatcher, until: float) -> list[tuple[float, LiveView]]:
        """看到第 until 秒，返回每一眼：(几点, 看到什么)。"""
        seen = []
        while self.t < until:
            view = watcher.poll()
            seen.append((self.t, view))
            self.t += view.next_poll
        return seen


def painter(planner: Planner, bar_dx: int = 67, width: int = 1920) -> Painter:
    return Painter(english(planner.snap), bar_dx, width)
