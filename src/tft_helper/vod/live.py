"""拿录像当游戏画面，把小窗的局内识别（海克斯三选一、选装备）跑一遍，看认得准不准、快不快，不用开游戏。

    python -m tft_helper.vod.live 录像.mp4                        # 整个录像：列出认出的每一次，最后一段是汇总
    python -m tft_helper.vod.live 录像.mp4 --start 5:00 --end 7:00
    python -m tft_helper.vod.live 录像.mp4 --height 720            # 当成游戏窗口只有 720 像素高
    python -m tft_helper.vod.live 录像.mp4 --shop                  # 改成跑购买框标记（开发者功能，dev/shop.py）
    python -m tft_helper.vod.live 录像.mp4 --advice                # 改成跑“实时”页（开发者功能，dev/watch.py）

（从源码跑，先设 PYTHONPATH=src。）用的就是小窗的 AugmentWatcher：同样隔多久看一眼、同样截那两条，只是截图换成录像里的画面，
时钟换成录像的时间，认字花掉的时间也算在里面。改了 vision/ 里的识别以后，用手上的录像跑一遍就知道有没有变差。
“停稳到认出来”是从画面不再动（卡片到位）到界面上能显示出来隔了几秒，小窗真正画出来还要再等一次重画（几十毫秒）。
"""

from __future__ import annotations

import argparse
import sys
import time
from collections import Counter, deque
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median
from typing import Callable, Iterator, Sequence

import numpy as np
from PIL import Image

from tft_helper.data.metatft import MetaTftError
from tft_helper.data.snapshot import Snapshot, build_snapshot, load_raw
from tft_helper.dev.coach import View
from tft_helper.dev.follow import same_line
from tft_helper.dev.journal import Journal
from tft_helper.dev.routes import Planner
from tft_helper.dev.routes_load import load_planner
from tft_helper.dev.shop import ShopIndex, ShopWatcher
from tft_helper.dev.watch import LiveWatcher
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
from tft_helper.vod.hud import Frame
from tft_helper.vod.icons import IconFiles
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
    reads: list[float] = field(default_factory=list)        # 每次认字（先找再认）花了几秒
    rows: list[float] = field(default_factory=list)         # 海克斯快的那条，每次只认不找花了几秒
    polls: list[float] = field(default_factory=list)        # 每看一眼一共花了几秒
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

    def __init__(self, engine: OcrEngine, reads: list[float], rows: list[float]) -> None:
        self.name = engine.name
        self._engine = engine
        self._reads = reads
        self._rows = rows

    def recognize(self, image: Image.Image):
        started = time.perf_counter()
        try:
            return self._engine.recognize(image)
        finally:
            self._reads.append(time.perf_counter() - started)

    def read_rows(self, crops):
        started = time.perf_counter()
        try:
            return self._engine.read_rows(crops)
        finally:
            self._rows.append(time.perf_counter() - started)


def replay(video: Video, snap: Snapshot, *, height: int | None = None, engine: Callable[[], OcrEngine] = create_engine,
           out: Result | None = None) -> Iterator[Shown]:
    """跑一遍，界面上每收起一次就给出来一条；数字都记在 out 里。"""
    out = out if out is not None else Result()
    augments = AugmentIndex(snap.augments.values(), snap.en_names)
    items = ItemIndex(snap.items.values(), snap.en_names)
    screen, now = _Frames(), [video.start]
    window: list[GameWindow] = []
    watcher = AugmentWatcher(lambda: augments, items=lambda: items, find_window=lambda: window[0], clock=lambda: now[0],
                             make_grabber=lambda: screen, make_engine=lambda: _Timed(engine(), out.reads, out.rows), game_mode=lambda: None)
    history: deque[tuple[float, np.ndarray, np.ndarray]] = deque()   # (时间, 选装备那条, 海克斯那条)
    open_: dict[str, tuple] = {}
    polls: deque[tuple[float, float]] = deque(maxlen=20)   # 最近几次轮询：(时间, 选装备那条差多少)
    due = video.start
    frames = video.frames()
    frame = next(frames, None)
    while frame is not None:
        image = _picture(frame, height)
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
            out.polls.append(spent)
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


def _picture(frame: Frame, height: int | None) -> Image.Image:
    image = Image.fromarray(frame.image)
    if height and height != image.height:
        image = image.resize((round(image.width * height / image.height), height), Image.BILINEAR)
    return image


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


# ---- 购买框标记 ----------------------------------------------------------------


@dataclass
class Offered:
    """商店里的一张牌：从 start 起摆在第 slot 格，end 时换了、空了。"""

    slot: int
    unit: str
    start: float
    end: float = 0.0
    collab: float | None = None      # 摆出来几秒以后标上合奏的，没标过是 None
    owned: float | None = None       # 同上，已有（买过）
    planned: bool = False            # 在阵容规划器里：标的是“买过”，不是“已有”
    dropped: int = 0                 # “已有”（“买过”）标上以后又去掉过几次


@dataclass
class ShopResult:
    seconds: float = 0.0
    visible: float = 0.0                                     # 看得见购买框的时间
    polls: list[float] = field(default_factory=list)         # 每看一眼花了几秒
    reads: int = 0                                           # 认了几次名字
    unknown: int = 0                                         # 有几眼里有没认出来的牌
    collab: list[tuple[float, tuple[str, ...], tuple[str, ...]]] = field(default_factory=list)      # 什么时候这一局的合奏棋子变成了：见过的、推出来的
    bought: list[tuple[float, str]] = field(default_factory=list)                  # 什么时候看出来买走了谁


def replay_shop(video: Video, snap: Snapshot, *, height: int | None = None, engine: Callable[[], OcrEngine] = create_engine,
                out: ShopResult | None = None) -> Iterator[Offered]:
    """拿录像跑一遍购买框标记，商店里每换掉一张牌就给出来一条；数字都记在 out 里。"""
    out = out if out is not None else ShopResult()
    index = ShopIndex(snap)
    screen, now, window = _Frames(), [video.start], [GameWindow(Rect(0, 0, 1, 1), True)]
    watcher = ShopWatcher(lambda: index, find_window=lambda: window[0], clock=lambda: now[0], make_grabber=lambda: screen, make_engine=engine)
    watcher.bought = out.bought
    on: dict[int, tuple[Offered, bool]] = {}      # 格子 → (这张牌, 现在标没标着已有)
    seen_at = None
    frames = video.frames()
    frame = next(frames, None)
    while frame is not None:
        screen.image, now[0] = _picture(frame, height), frame.t
        window[0] = GameWindow(Rect(0, 0, *screen.image.size), True)
        started = time.perf_counter()
        view = watcher.poll()
        out.polls.append(time.perf_counter() - started)
        out.seconds, out.reads = frame.t - video.start, watcher.reads
        if (view.collab, view.deduced) != (out.collab[-1][1:] if out.collab else ((), ())):
            out.collab.append((frame.t, view.collab, view.deduced))
        if view.shown:
            out.visible += frame.t - seen_at if seen_at is not None else 0.0
            cards = {c.slot: c for c in view.cards}
            for slot in [k for k, (card, _) in on.items() if k not in cards or cards[k].unit != card.unit]:
                card, _ = on.pop(slot)
                card.end = frame.t
                yield card
            for slot, seen in cards.items():
                card, marked = on.get(slot) or (Offered(slot, seen.unit, frame.t), False)
                if seen.collab and card.collab is None:
                    card.collab = frame.t - card.start
                if seen.owned and card.owned is None:
                    card.owned = frame.t - card.start
                card.planned = card.planned or seen.planned
                card.dropped += marked and not seen.owned
                on[slot] = (card, seen.owned)
            out.unknown += view.unknown > 0
        seen_at = frame.t if view.shown else None
        frame = _send(frames, view.next_poll)
    for card, _ in on.values():
        card.end = now[0]
        yield card
    watcher.close()


def offered_line(snap: Snapshot, card: Offered) -> str:
    mine = "买过" if card.planned else "已有"
    marks = [f"{what}（{late:.1f} 秒后标上）" for what, late in (("合奏", card.collab), (mine, card.owned)) if late is not None]
    lost = f"，中间去掉过 {card.dropped} 次" if card.dropped else ""
    return f"{clock_text(card.start)}–{clock_text(card.end)}  第 {card.slot + 1} 格 {snap.name(card.unit)}  {'、'.join(marks) or '没标'}{lost}"


def shop_summary(snap: Snapshot, r: ShopResult, cards: Sequence[Offered]) -> list[str]:
    owned = [c for c in cards if c.owned is not None]
    lines = [f"看了 {r.seconds / 60:.1f} 分钟，其中 {r.visible / 60:.1f} 分钟看得见购买框；看了 {len(r.polls)} 眼，"
             f"一眼中间 {median(r.polls) * 1000 if r.polls else 0:.0f} 毫秒；认了 {r.reads} 次名字，{r.unknown} 眼里有没认出来的牌",
             f"摆出来 {len(cards)} 张牌：标了已有的 {sum(not c.planned for c in owned)} 张、买过的 {sum(c.planned for c in owned)} 张"
             f"（{sum(c.dropped > 0 for c in owned)} 张中间去掉过），标了合奏的 {sum(c.collab is not None for c in cards)} 张；"
             f"看出来买走 {len(r.bought)} 张",
             "  摆出来到标上已有、买过（秒）：" + _spread([c.owned for c in owned], 1)]
    for t, seen, deduced in r.collab:
        more = f"；推出来的：{'、'.join(map(snap.name, deduced))}" if deduced else ""
        lines.append(f"{clock_text(t)}  这一局的合奏：{'、'.join(map(snap.name, seen)) or '（清空，新的一局）'}{more}")
    return lines


# ---- “实时”页 ------------------------------------------------------------------


@dataclass
class AdviceResult:
    seconds: float = 0.0
    polls: list[float] = field(default_factory=list)            # 每看一眼花了几秒
    looks: int = 0                                              # 重新排了几次
    waits: list[float] = field(default_factory=list)            # 每次重排完，最早那样新东西认出来几秒了
    notes: Counter[str] = field(default_factory=Counter)        # 看得怎么样 → 一共几秒
    after: list[tuple[str, ...]] = field(default_factory=list)  # 每局打完以后写的


def replay_advice(video: Video, planner: Planner, *, height: int | None = None, engine: Callable[[], OcrEngine] = create_engine,
                  files: IconFiles | None = None, journal: Journal | None = None, out: AdviceResult | None = None) -> Iterator[tuple[float, View]]:
    """拿录像跑一遍“实时”页，首选换了就给出来一次 (几点, 页面上的)；数字都记在 out 里。认字、排路花掉的时间也算在里面。"""
    out = out if out is not None else AdviceResult()
    screen, at, window = _Frames(), [video.start, 0.0], [GameWindow(Rect(0, 0, 1, 1), True)]      # at：录像放到几点，这一眼从什么时候开始看的
    clock = lambda: at[0] + (time.perf_counter() - at[1] if at[1] else 0.0)  # noqa: E731
    watcher = LiveWatcher(lambda: planner, find_window=lambda: window[0], make_grabber=lambda: screen, make_engine=engine, files=files,
                          journal=journal, clock=clock)
    pick, after = None, ()
    frames = video.frames()
    frame = next(frames, None)
    while frame is not None:
        screen.image, at[0] = _picture(frame, height), frame.t
        window[0] = GameWindow(Rect(0, 0, *screen.image.size), True)
        started = at[1] = time.perf_counter()
        seen = watcher.poll()
        spent, at[1] = time.perf_counter() - started, 0.0
        out.polls.append(spent)
        out.notes[seen.note] += spent + seen.next_poll
        out.seconds, out.looks, out.waits = frame.t - video.start, watcher.looks, list(watcher.waits)
        if seen.after:
            if after:                                # 还是同一局：结算页过几秒看得更清楚
                out.after.pop()
            out.after.append(seen.after)
        after = seen.after
        now = seen.view.pick.comp if seen.view.pick else None
        if now is not None and (pick is None or not same_line(now, pick)):
            yield frame.t, seen.view
        pick = now
        frame = _send(frames, spent + seen.next_poll)
    watcher.close()


def advice_line(t: float, view: View) -> str:
    others = "、".join(r.comp.name for r in view.routes[1:])
    return f"{clock_text(t)}  {view.now.stage}  首选 {view.pick.comp.name}：{view.why}" + (f"；还列着 {others}" if others else "")


def advice_summary(r: AdviceResult) -> list[str]:
    fast = sum(w <= 2 for w in r.waits) / max(1, len(r.waits))
    return [f"看了 {r.seconds / 60:.1f} 分钟，{len(r.polls)} 眼，一共花 {sum(r.polls):.0f} 秒，占一个核的 {sum(r.polls) / max(r.seconds, 1e-6):.0%}",
            f"  一眼花几毫秒：{_spread([x * 1000 for x in r.polls], 0)}",
            f"  重新排了 {r.looks} 次；新东西认出来以后，几秒写到页面上：{_spread(r.waits, 1)}；2 秒以内的 {fast:.0%}",
            "  " + "、".join(f"{note.split('…')[0]} {seconds / 60:.1f} 分钟" for note, seconds in r.notes.most_common()),
            *("  " + "；".join(lines) for lines in r.after)]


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
             f"一次中间 {median(r.reads) * 1000 if r.reads else 0:.0f} 毫秒，合计 {sum(r.reads):.0f} 秒",
             f"海克斯名字只认不找 {len(r.rows)} 次，一次中间 {median(r.rows) * 1000 if r.rows else 0:.0f} 毫秒，合计 {sum(r.rows):.0f} 秒；"
             f"看了 {len(r.polls)} 眼，一共花 {sum(r.polls):.0f} 秒，占一个核的 {sum(r.polls) / max(r.seconds, 1e-6):.1%}"]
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
    p.add_argument("--shop", action="store_true", help="跑购买框标记（开发者功能），不跑海克斯和选装备")
    p.add_argument("--advice", action="store_true", help="跑“实时”页（开发者功能）：首选换了就打印一行")
    p.add_argument("--keep", type=Path, metavar="文件夹", help="和 --advice 一起用：把认出来的读数、说过的话存到这里，和真的在打时一样")
    a = p.parse_args(argv)
    try:
        client = CachingClient()
        snap = build_snapshot(load_raw(client, "zh_cn", en_names=True), "zh_cn")
        video = Video(a.video, a.start, a.end)
        planner = load_planner(client, snap)[0] if a.advice else None
    except (MetaTftError, VideoError) as exc:
        print(exc, file=sys.stderr)
        return 1
    if planner is not None:
        told = AdviceResult()
        for t, view in replay_advice(video, planner, height=a.height, journal=Journal(a.keep), out=told):
            if not a.summary:
                print(advice_line(t, view), flush=True)
        print("\n".join(advice_summary(told)))
        return 0
    if a.shop:
        found, cards = ShopResult(), []
        for card in replay_shop(video, snap, height=a.height, out=found):
            cards.append(card)
            if not a.summary:
                print(offered_line(snap, card), flush=True)
        print("\n".join(shop_summary(snap, found, cards)))
        return 0
    result = Result()
    for shown in replay(video, snap, height=a.height, out=result):
        if not a.summary:
            print(line_of(shown), flush=True)
    print("\n".join(summary(result)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
