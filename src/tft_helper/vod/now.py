"""对局打到一半，只看到现在为止的画面：手里有什么、第几回合、连胜几回合。小窗实时给建议（dev/coach.py）用，考它的 asif.py 也用。

看完整局再回头算的（digest.py）知道后来的事：备战席上的后来又上了没有，结算页上有哪些成装。这里只有到现在的读数，算法却是同一套：
当成现在的样子一直留到这回合打完，后面接一个假的下一回合，照 build()、stocks() 原样算，那一回合开始时的家底就是现在手里的。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Any, Mapping, Sequence

from tft_helper.data.snapshot import Snapshot
from tft_helper.dev.routes import Hand
from tft_helper.vod.board import TraitTable
from tft_helper.vod.course import beats_of
from tft_helper.vod.game import (
    STAGE_LAG,
    SURE_AFTER,
    AugmentPick,
    Round,
    benches,
    build,
    position,
    split_rounds,
    stage_at,
    stage_key,
)
from tft_helper.vod.hand import in_hand
from tft_helper.vod.icons import UNSURE
from tft_helper.vod.reader import Reading
from tft_helper.vod.stock import Stock, stocks
from tft_helper.vod.unlock import first_seen

PLAYED = 60.0                 # 秒：一回合大约这么久。还没过这么久时，当成现在的样子一直留到这时候
AHEAD = 2 * STAGE_LAG         # 秒：后面接的那个假回合有多长
KEPT = 2                      # 没看出他卖了的，过几回合没上场、没再买就当卖了（见 stock.hands）
DEAD_S = 5.0                  # 秒：血量没了，自己的购买框这么久还没回来，才算打完了
MOST_LOST = 50                # 一下掉的血比这还多，是认错了
FROM_START = "2-1"            # 最晚从这回合开始看的，一次都没见过的英雄才当还没解锁；半路才看的说不准


@dataclass(frozen=True)
class Now:
    """现在的局面。"""

    stage: str
    since: float                                    # 这回合从第几秒开始
    hand: Hand                                      # 手里有什么
    stock: Stock
    rounds: tuple[Round, ...]                       # 到现在为止的每回合，最后一个还没打完
    picks: tuple[AugmentPick, ...]                  # 每次选海克斯、选装备
    last: Mapping[str, Any]                         # 每种读数最近一次的值：level、gold、shop、items、choice……
    streak: int = 0                                 # 这回合开打以前连着赢了几回合，负的是连着输
    bench: tuple[str, ...] = ()                     # 装备栏里现在看得见的。hand 里的散件还有带在英雄身上的，其中有的其实已经合成了，看不到
    whole: bool = True                              # 从开局就看着
    over: bool = False                              # 打完了
    unlocked: frozenset[str] = frozenset()          # 见过的要解锁的英雄：在商店里、场上出现过，就是解锁了
    opened: tuple[str, ...] = ()                    # 其中这回合、上回合才第一次见到的：刚解锁

    @property
    def board(self) -> tuple[str, ...]:
        """场上有谁。"""
        return next((r.board.units for r in reversed(self.rounds) if r.board), ())

    @property
    def level(self) -> int | None:
        return self.last.get("level") or self.rounds[-1].level

    @property
    def gold(self) -> int | None:
        return self.last.get("gold")

    @property
    def health(self) -> int | None:
        return self.rounds[-1].health

    @property
    def shop(self) -> tuple[str | None, ...]:
        return tuple(self.last.get("shop") or ())


def this_game(readings: Sequence[Reading], t: float) -> list[Reading]:
    """正在打的这一局的读数。"""
    seen = [r for r in readings if r.t <= t]
    found = split_rounds(seen, t)
    return [r for r in seen if r.t >= found[-1][0].t0 - 1] if found else []


def now(readings: Sequence[Reading], snap: Snapshot, table: TraitTable, t: float, kept: int = KEPT, quiet: bool = False) -> Now | None:
    """第 t 秒时的局面，后来的读数一个都不看。还看不出是第几回合时是 None。readings 按时间先后。

    quiet：一直在看，自己的购买框却很久没再出现。前两名打完时“第几名”的大字常常没有，只能这样看出打完了；
    隔了很久才有的读数看不出是真没出现还是没在看，所以要看着画面的人（dev/watch.py）来说。"""
    seen = this_game(readings, t)
    timeline = split_rounds(seen, t)
    if not timeline:
        return None
    current = timeline[-1][-1]
    until = max(t, current.t0 + PLAYED)
    ahead = Reading(until, "stage", stage_at(position(current.value) + 1))
    settled = _settled(_alive(seen, t), t)
    game = build(settled, snap, table, t)[-1] if quiet else None
    if game is None or not game.over:
        game = build([*settled, ahead], snap, table, until + AHEAD)[-1]
    last = {r.kind: r.value for r in seen}
    whole = position(game.rounds[0].stage) <= position(FROM_START)
    held = stocks(game, snap, kept)
    hand = in_hand(game, held, snap)[-1]
    if game.over:
        return Now(current.value, current.t0, hand, held[-1], tuple(game.rounds), tuple(game.picks), last, whole=whole, over=True)
    rounds = tuple(game.rounds[:-1])
    met = {u: k for u, k in first_seen(game).items() if u in snap.units and snap.units[u].unlockable}
    fresh = tuple(u for u, k in met.items() if k >= len(rounds) - 2) if whole else ()
    bench = next((span.value for span in reversed(benches(settled, until))), ())
    out = Now(current.value, current.t0, hand, held[-1], rounds, tuple(game.picks), last, beats_of(game)[-2].streak, bench, whole, unlocked=frozenset(met), opened=fresh)
    return replace(out, hand=replace(hand, now=stage_key(current.value), on=frozenset(out.board), sealed=hand.sealed if whole else frozenset()))


def _alive(readings: Sequence[Reading], t: float) -> list[Reading]:
    """去掉还不能当真的“血量没了”：看完整局时，后面又看见自己的购买框，就知道是认错了；现在还没有后面。

    自己的购买框没了一会儿、不是在选东西、也不是一下掉了太多血的，才当真。"""
    bar = next((r for r in reversed(readings) if r.kind == "bar"), None)
    gone = bar.t if bar is not None and not bar.value else math.inf          # 自己的购买框什么时候没的
    choosing = next((r.value for r in reversed(readings) if r.kind == "choice"), None)
    out: list[Reading] = []
    before = 0
    for r in readings:
        if r.kind == "health":
            left = r.value[0]
            if left <= 0 and (choosing or r.t < gone - DEAD_S or t < max(gone, r.t) + DEAD_S or before - left > MOST_LOST):
                continue
            before = left
        out.append(r)
    return out


def _settled(readings: Sequence[Reading], t: float) -> list[Reading]:
    """装备栏最后那一眼里没把握的图标，还没连着看到 SURE_AFTER 秒的，先当没认出来：后来的样子还不知道，不能当成一直都在。"""
    out = list(readings)
    k = next((k for k in reversed(range(len(out))) if out[k].kind == "items"), None)
    if k is None or not any(i.startswith(UNSURE) for i in out[k].value):
        return out
    since: dict[str, float] = {}
    for r in out[:k + 1]:
        if r.kind == "items":
            since = {i: since.get(i, r.t) for i in r.value}
    out[k] = replace(out[k], value=["" if i.startswith(UNSURE) and t - since[i] < SURE_AFTER else i for i in out[k].value])
    return out
