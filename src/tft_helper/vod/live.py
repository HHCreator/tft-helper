"""拿录像当游戏画面，把小窗的局内识别（海克斯三选一、选装备）跑一遍，看认得准不准、快不快，不用开游戏。

    python -m tft_helper.vod.live 录像.mp4                        # 整个录像：列出认出的每一次，最后一段是汇总
    python -m tft_helper.vod.live 录像.mp4 --start 5:00 --end 7:00
    python -m tft_helper.vod.live 录像.mp4 --height 720            # 当成游戏窗口只有 720 像素高

（从源码跑，先设 PYTHONPATH=src。）用的就是小窗的 AugmentWatcher：同样隔多久看一眼、同样截那两条，只是截图换成录像里的画面，
时钟换成录像的时间，认字花掉的时间也算在里面。改了 vision/ 里的识别以后，用手上的录像跑一遍就知道有没有变差。
“停稳到认出来”是从画面不再动（卡片到位）到界面上能显示出来隔了几秒，小窗真正画出来还要再等一次重画（几十毫秒）。
"""

from __future__ import annotations

import argparse
import sys
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median
from typing import Callable, Iterator, Sequence

import numpy as np
from PIL import Image

from tft_helper.data.metatft import MetaTftError
from tft_helper.data.snapshot import Snapshot, build_snapshot, load_raw
from tft_helper.kit.cache import CachingClient
from tft_helper.vision.augments import AugmentIndex, title_band
from tft_helper.vision.items import (
    OPEN_PARTS,
    SETTLE_S,
    STRIP_CHANGE,
    STRIP_THUMB,
    ItemIndex,
    item_band,
    strip_changes,
)
from tft_helper.vision.ocr import OcrEngine, create_engine
from tft_helper.vision.screen import GameWindow, Rect, thumbnail
from tft_helper.vision.watcher import AugmentView, AugmentWatcher
from tft_helper.vod.video import Video, VideoError

STEP_S = 0.1           # 隔多久从录像里取一帧：用来看卡片什么时候停稳
STILL = STRIP_CHANGE / 2
MEMORY_S = 5.0         # 往回最多看几秒


@dataclass(frozen=True)
class Shown:
    """界面上显示的一次：从 start 到 end。"""

    kind: str                  # 海克斯 / 装备
    names: tuple[str, ...]
    missing: int
    start: float
    end: float
    settled: float | None      # 停稳到认出来几秒；往回看不到什么时候停稳的是 None
    scores: tuple[float, ...]


@dataclass
class Result:
    seconds: float = 0.0
    shown: list[Shown] = field(default_factory=list)
    reads: list[float] = field(default_factory=list)        # 每次认字花了几秒
    item_reads: int = 0
    changes: list[float] = field(default_factory=list)      # 每次轮询时，选装备那条和上次认字时差多少（第 OPEN_PARTS 多的那段）
    opened: list[float] = field(default_factory=list)       # 选装备的面板滑上来时差多少


class _Frames:
    """假的截图：从录像的当前画面里裁。"""

    def __init__(self) -> None:
        self.image: Image.Image | None = None

    def grab(self, rect: Rect) -> Image.Image:
        return self.image.crop((rect.left, rect.top, rect.left + rect.width, rect.top + rect.height))

    def close(self) -> None:
        pass


class _Timed:
    """记下每次认字花了多久。"""

    def __init__(self, engine: OcrEngine, reads: list[float]) -> None:
        self.name = engine.name
        self._engine = engine
        self._reads = reads

    def recognize(self, image: Image.Image):
        started = time.perf_counter()
        try:
            return self._engine.recognize(image)
        finally:
            self._reads.append(time.perf_counter() - started)


def replay(video: Video, snap: Snapshot, *, height: int | None = None, engine: Callable[[], OcrEngine] = create_engine,
           out: Result | None = None) -> Iterator[Shown]:
    """跑一遍，界面上每收起一次就给出来一条；数字都记在 out 里。"""
    out = out if out is not None else Result()
    augments = AugmentIndex(snap.augments.values(), snap.en_names)
    items = ItemIndex(snap.items.values(), snap.en_names)
    screen, now = _Frames(), [video.start]
    window: list[GameWindow] = []
    watcher = AugmentWatcher(lambda: augments, items=lambda: items, find_window=lambda: window[0], clock=lambda: now[0],
                             make_grabber=lambda: screen, make_engine=lambda: _Timed(engine(), out.reads), game_mode=lambda: None)
    history: deque[tuple[float, np.ndarray, np.ndarray]] = deque()   # (时间, 选装备那条, 海克斯那条)
    open_: dict[str, tuple] = {}
    polls: deque[tuple[float, float]] = deque(maxlen=20)   # 最近几次轮询：(时间, 选装备那条差多少)
    due = video.start
    frames = video.frames()
    frame = next(frames, None)
    while frame is not None:
        image = Image.fromarray(frame.image)
        if height and height != image.height:
            image = image.resize((round(image.width * height / image.height), height), Image.BILINEAR)
        if not window:
            window.append(GameWindow(Rect(0, 0, image.width, image.height), True))
            bands = [(b.left, b.top, b.left + b.width, b.top + b.height)
                     for b in (item_band(*image.size), title_band(*image.size))]
        screen.image, now[0] = image, frame.t
        out.seconds = frame.t - video.start
        history.append((frame.t, *(thumbnail(image, box, STRIP_THUMB) for box in bands)))
        while history[0][0] < frame.t - MEMORY_S:
            history.popleft()
        if frame.t >= due:
            started = time.perf_counter()
            view = watcher.poll()
            spent = time.perf_counter() - started
            out.item_reads = watcher.items.ocr_count
            out.changes.append(watcher.items.changes[OPEN_PARTS - 1])
            polls.append((frame.t, out.changes[-1]))
            for k, (kind, cards, missing) in enumerate(_showing(view)):
                old = open_.get(kind)
                if old is not None and (not cards or old[0] != tuple(c[0] for c in cards)):
                    done = open_.pop(kind)
                    yield _close(out, kind, done, frame.t + spent)
                    old = None
                if cards and old is None:
                    open_[kind] = (tuple(c[0] for c in cards), missing, frame.t + spent, _settled(history, k + 1, frame.t + spent),
                                   tuple(c[1] for c in cards))
                    if kind == "装备":
                        out.opened.append(max(change for t, change in polls if frame.t - t <= SETTLE_S))
            due = frame.t + spent + view.next_poll
        frame = _send(frames, STEP_S)
    for kind, done in open_.items():
        yield _close(out, kind, done, now[0])
    watcher.close()


def _send(frames, wait: float):
    try:
        return frames.send(wait)
    except StopIteration:
        return None


def _showing(view: AugmentView) -> list[tuple[str, list[tuple[str, float]], int]]:
    return [("装备", [(s.item.name, s.score) for s in view.pick.items], len(view.pick.missing)),
            ("海克斯", [(c.augment.name, c.score) for c in view.cards], len(view.missing))]


def _settled(history: Sequence[tuple], which: int, shown_at: float) -> float | None:
    """从最近一帧往回找：那条画面从什么时候起就没再变过。"""
    last, since = history[-1][which], history[-1][0]
    for row in reversed(history):
        if strip_changes(row[which], last)[0] > STILL:
            return shown_at - since
        since = row[0]
    return None


def _close(out: Result, kind: str, done: tuple, end: float) -> Shown:
    names, missing, start, settled, scores = done
    shown = Shown(kind, names, missing, start, end, settled, scores)
    out.shown.append(shown)
    return shown


# ---- 命令行 --------------------------------------------------------------------


def clock_text(t: float) -> str:
    return f"{int(t) // 60}:{t % 60:04.1f}"


def line_of(s: Shown) -> str:
    late = f"停稳 {s.settled:.1f} 秒后认出" if s.settled is not None else "不知道什么时候停稳的"
    lack = f"，{s.missing} 张没认出" if s.missing else ""
    low = [f"{n}（{x:.2f}）" for n, x in zip(s.names, s.scores) if x < 1]
    return (f"{clock_text(s.start)}–{clock_text(s.end)}  {s.kind} {len(s.names)}：{'、'.join(s.names)}{lack}  {late}"
            + (f"；不完全一致：{'、'.join(low)}" if low else ""))


def _spread(values: Sequence[float], digits: int = 2) -> str:
    if not values:
        return "没有"
    ordered = sorted(values)
    pick = [ordered[min(len(ordered) - 1, int(q * len(ordered)))] for q in (0, .1, .5, .9, 1)]
    return "最小 {} / 一成 {} / 中间 {} / 九成 {} / 最大 {}".format(*(f"{x:.{digits}f}" for x in pick))


def summary(r: Result) -> list[str]:
    minutes = max(r.seconds / 60, 1e-6)
    lines = [f"看了 {minutes:.1f} 分钟，一共认字 {len(r.reads)} 次（选装备那条 {r.item_reads} 次，每分钟 {r.item_reads / minutes:.1f} 次），"
             f"一次中间 {median(r.reads) * 1000 if r.reads else 0:.0f} 毫秒，合计 {sum(r.reads):.0f} 秒"]
    for kind in ("装备", "海克斯"):
        rows = [s for s in r.shown if s.kind == kind]
        cards = sum(len(s.names) for s in rows)
        exact = sum(x >= 1 for s in rows for x in s.scores)
        lines.append(f"{kind}：显示 {len(rows)} 次，{cards} 张（{exact} 张名字完全一致），{sum(s.missing for s in rows)} 张没认出")
        lines.append("  停稳到认出来（秒）：" + _spread([s.settled for s in rows if s.settled is not None], 1))
        lines.append("  显示了多久（秒）：" + _spread([s.end - s.start for s in rows], 1))
    lines.append(f"选装备那条和上次认字时差多少（第 {OPEN_PARTS} 多的那段，超过 {STRIP_CHANGE} 才认字）：平时轮询 {_spread(r.changes, 1)}；"
                 f"面板滑上来时 {_spread(r.opened, 1)}")
    return lines


def main(argv: Sequence[str] | None = None) -> int:
    from tft_helper.vod.cli import parse_time

    p = argparse.ArgumentParser(prog="python -m tft_helper.vod.live", description="拿录像当游戏画面，跑一遍小窗的局内识别")
    p.add_argument("video", type=Path)
    p.add_argument("--start", type=parse_time, default=0.0, metavar="分:秒")
    p.add_argument("--end", type=parse_time, metavar="分:秒")
    p.add_argument("--height", type=int, metavar="像素", help="把画面缩成这么高再认（试小一点的游戏窗口）")
    p.add_argument("--summary", action="store_true", help="只打印最后的汇总")
    a = p.parse_args(argv)
    try:
        snap = build_snapshot(load_raw(CachingClient(), "zh_cn", en_names=True), "zh_cn")
        video = Video(a.video, a.start, a.end)
    except (MetaTftError, VideoError) as exc:
        print(exc, file=sys.stderr)
        return 1
    result = Result()
    for shown in replay(video, snap, height=a.height, out=result):
        if not a.summary:
            print(line_of(shown), flush=True)
    print("\n".join(summary(result)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
