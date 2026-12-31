"""对局打到一半，只看到现在为止的画面：手里有什么、第几回合、连胜几回合。小窗实时给建议（dev/coach.py）用，考它的 asif.py 也用。

看完整局再回头算的（digest.py）知道后来的事：备战席上的后来又上了没有，结算页上有哪些成装。这里只有到现在的读数，算法却是同一套：
当成现在的样子一直留到这回合打完，后面接一个假的下一回合，照 build()、stocks() 原样算，那一回合开始时的家底就是现在手里的。
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, replace
from typing import Any, Mapping, Sequence

from tft_helper.data.snapshot import Snapshot
from tft_helper.dev.routes import Hand
from tft_helper.vod.board import TraitTable
from tft_helper.vod.course import beats_of
from tft_helper.vod.foes import Foe, foes
from tft_helper.vod.game import (
    LONG_ENOUGH,
    STAGE_LAG,
    SURE_AFTER,
    AugmentPick,
    Round,
    benches,
    build,
    healths,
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
# 秒：这几样常常变一下又变回来（血量认错一眼，正在挪棋子）。看完整局知道后来变回来了，现在还不知道，要看到这么久才算真的变了。
# 血量两秒才看一次，要两次都一样。等级、金币、商店不等：升级、买牌的时候它们一起变，等了反而对不上
LASTS = {("health",): 2.5, ("traits", "units"): 3.0}
DIVE, DIVES = 25, 60.0        # 血一下掉这么多以上：输一次掉不了这么多，多半是认错了，要看到这么久才信
NEARLY, DROPS = 1, 15.0       # 认成 1 的最多：掉到 1 以下，要看到这么久；一下掉 DIVE 以上还掉到 1 以下的，多久都不信
FALL, BLINK = 10, 1.5         # 金币一下少这么多以上、又不是刚升了级，常常是少认了一位（55 认成 5），下一眼就对了：要看到这么久才信
ON_SHELF = 3.0                # 秒：商店里的牌摆了这么久，才拿去试着换人。搜牌时一批只看一两秒，照它叫人换来换去没法看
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
    last: Mapping[str, Any]                         # 每种读数最近一次的值：level、gold、shop、items、choice……gold、health 是信得过的那次
    streak: int = 0                                 # 这回合开打以前连着赢了几回合，负的是连着输
    bench: tuple[str, ...] = ()                     # 装备栏里现在看得见的。hand 里的散件还有带在英雄身上的，其中有的其实已经合成了，看不到
    whole: bool = True                              # 从开局就看着
    over: bool = False                              # 打完了
    unlocked: frozenset[str] = frozenset()          # 见过的要解锁的英雄：在商店里、场上出现过，就是解锁了
    opened: tuple[str, ...] = ()                    # 其中这回合、上回合才第一次见到的：刚解锁
    foes: tuple[Foe, ...] = ()                      # 点开看过谁的棋盘，最近看的在前
    shelf: tuple[str, ...] = ()                     # 商店里摆了 ON_SHELF 秒以上的牌
    t: float = 0.0                                  # 现在是第几秒
    soon: float = math.inf                          # 到第几秒，还在等的那样东西就看够了：没有新的读数，那时也要再算一次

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
        """现在的血：这回合刚打完掉的也算。rounds 里记的是那回合大部分时候的。"""
        return self.last["health"][0] if "health" in self.last else self.rounds[-1].health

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

    写着第几名了才算打完，血量没了不算：选海克斯、选秀的时候血量常常认错，看完整局时后面又看见自己的购买框，就知道是认错了，
    现在还没有后面。quiet：一直在看，自己的购买框却很久没再出现。前两名打完时“第几名”的大字常常没有，只能这样看出打完了；
    光看读数分不出是真没出现还是没在看，所以要看着画面的人（dev/watch.py）来说。"""
    seen = this_game(readings, t)
    timeline = split_rounds(seen, t)
    if not timeline:
        return None
    current = timeline[-1][-1]
    until = max(t, current.t0 + PLAYED)
    ahead = Reading(until, "stage", stage_at(position(current.value) + 1))
    settled, unsure = _settled(seen, t)
    # 刚跳回去好几回合、还没看够几秒的回合号不能当真。后面接上假回合，它就成了很久，会变成又开了一局：先去掉
    settled = [r for r in settled if r.kind != "stage" or r.t <= current.t0 or r.value == current.value]
    game = build(settled, snap, table, t)[-1] if quiet else None
    if game is None or not game.over:
        settled, moving = _lasting([r for r in settled if r.kind != "health" or r.value[0] > 0], t)
        game = build([*settled, ahead], snap, table, until + AHEAD, live=t)[-1]
    last = {r.kind: r.value for r in seen}
    last["gold"], paid = _coins(seen, t)
    last["health"] = next((span.value for span in reversed(healths(settled, until))), [None, None])
    whole = position(game.rounds[0].stage) <= position(FROM_START)
    held = stocks(game, snap, kept)
    hand = in_hand(game, held, snap)[-1]
    if game.over:
        return Now(current.value, current.t0, hand, held[-1], tuple(game.rounds), tuple(game.picks), last, whole=whole, over=True, t=t)
    rounds = tuple(game.rounds[:-1])
    met = {u: k for u, k in first_seen(game).items() if u in snap.units and snap.units[u].unlockable}
    fresh = tuple(u for u, k in met.items() if k >= len(rounds) - 2) if whole else ()
    # 有格子看不清时（正开着四选一的面板），benches() 要等看清楚了才把用掉的去掉，这时叫人合就晚了：最后那一眼里还有的才算
    glance = Counter(i.removeprefix(UNSURE) for i in last.get("items", ()))
    bench = tuple((Counter(next((span.value for span in reversed(benches(settled, until, t))), ())) & glance).elements())
    shelf, dealt = _shelf(seen, t)
    out = Now(current.value, current.t0, hand, held[-1], rounds, tuple(game.picks), last, beats_of(game)[-2].streak, bench, whole,
              unlocked=frozenset(met), opened=fresh, foes=foes(seen), shelf=shelf, t=t, soon=min(unsure, moving, dealt, paid))
    return replace(out, hand=replace(hand, now=stage_key(current.value), on=frozenset(out.board), sealed=hand.sealed if whole else frozenset()))


# 下面几个都另外返回到第几秒就看够了


def _settled(readings: Sequence[Reading], t: float) -> tuple[list[Reading], float]:
    """装备栏最后那一眼里说不准的，先当没认出来：后来的样子还不知道，不能当成一直都在。说不准的是还没连着看到 SURE_AFTER 秒的两种：
    没把握的图标；本来就有、又多出来的一份（拖着一件装备经过装备栏，同一件会认出两份）。"""
    out = list(readings)
    looks = [k for k, r in enumerate(out) if r.kind == "items"]
    if not looks:
        return out, math.inf
    since: dict[tuple[str, int], float] = {}          # 哪个图标的第几份 → 从第几秒起一直在
    for r in (out[k] for k in looks):
        since = {(i, n): since.get((i, n), r.t) for i, many in Counter(r.value).items() if i for n in range(1, many + 1)}
    doubt = {key: at + SURE_AFTER for key, at in since.items() if t < at + SURE_AFTER and (key[0].startswith(UNSURE) or at > since[key[0], 1])}
    last = out[looks[-1]]
    value, seen = [], Counter()
    for i in last.value:
        seen[i] += 1
        value.append("" if (i, seen[i]) in doubt else i)
    out[looks[-1]] = replace(last, value=value)
    covered = len(looks) > 1 and last.value.count("") > out[looks[-2]].value.count("") and t < last.t + LONG_ENOUGH
    return out, min((*doubt.values(), *((last.t + LONG_ENOUGH,) if covered else ())), default=math.inf)


def _lasting(readings: Sequence[Reading], t: float) -> tuple[list[Reading], float]:
    """LASTS 里的几样，最后变的那几下还没看够久的先不算，照前面看够了的。羁绊栏和场上几个人是一起变的，两样都不再变了才算。
    血量中间没看够久的几段也去掉：刚变回来的时候，认错的那个反而停得久，healths() 会当成真的。"""
    late, soon, wrong = {}, math.inf, []              # 从第几秒起的先不算；血量哪几段是认错了
    for kinds, least in LASTS.items():
        runs: list[tuple[float, dict[str, Any]]] = []                         # 从第几秒起，一直是什么
        for r in readings:
            if r.kind in kinds:
                value = r.value[0] if r.kind == "health" else r.value         # 排第几变了，血没变
                if not runs or runs[-1][1].get(r.kind, value) != value:
                    runs.append((r.t, {**(runs[-1][1] if runs else {}), r.kind: value}))
                else:
                    runs[-1][1][r.kind] = value       # 头一次看到的不算变
        good, sure = 0, math.inf                      # 最后一段信得过的；最后那段到第几秒信得过
        for k in range(1, len(runs)):
            (since, value), known, until = runs[k], runs[good][1], runs[k + 1][0] if k + 1 < len(runs) else t
            sure = since + (_doubt(known["health"], value["health"]) if "health" in value else least)
            if value == known or until >= sure:
                good = k
            elif "health" in value:
                wrong.append((since, until))
        if good + 1 < len(runs):
            late.update(dict.fromkeys(kinds, runs[good + 1][0]))
            soon = min(soon, sure)
    return [r for r in readings if r.t < late.get(r.kind, math.inf) and not (r.kind == "health" and any(a <= r.t < b for a, b in wrong))], soon


def _doubt(before: int, health: int) -> float:
    """血从 before 变成 health，要看到多少秒才信。"""
    if before - health >= DIVE:
        return math.inf if health <= NEARLY else DIVES
    return DROPS if health <= NEARLY else LASTS[("health",)]


def _coins(readings: Sequence[Reading], t: float) -> tuple[int | None, float]:
    """手里几块。忽然少了很多、又不是刚升了级，先照原来的算。"""
    found = [r for r in readings if r.kind == "gold"]
    gold, since = (found[-1].value, found[-1].t) if found else (None, 0.0)
    if len(found) < 2 or found[-2].value - gold < FALL or t >= since + BLINK or \
            any(r.kind in ("level", "xp") and abs(r.t - since) < BLINK for r in readings):
        return gold, math.inf
    return found[-2].value, since + BLINK


def _shelf(readings: Sequence[Reading], t: float) -> tuple[tuple[str, ...], float]:
    """商店里摆了 ON_SHELF 秒以上的牌。买走几张，剩下的还算原来那些；有一眼没认出来的不算换了。"""
    shop: list[str | None] = []
    since: list[float] = []
    for r in readings:
        if r.kind == "shop":
            before, times = shop or [None] * len(r.value), since or [r.t] * len(r.value)
            shop = [was if unit is None else unit for unit, was in zip(r.value, before)]
            since = [at if unit == was else r.t for unit, was, at in zip(shop, before, times)]
    cards = [(unit, at + ON_SHELF) for unit, at in zip(shop, since) if unit]
    return tuple(unit for unit, sure in cards if t >= sure), min((sure for _, sure in cards if t < sure), default=math.inf)
