"""多开羁绊：史密奇要“激活 9 个以上的非单人羁绊”才解锁，一套阵容临时换哪几个人最省。

只看羁绊人数，不看名次：凑齐那一刻换上去的人一星就行，解锁以后再换回来（MetaTFT 里最后有史密奇的棋盘，多半开着不到 9 个）。
换得越少越好；一样多时，先换手里有的、少丢原来羁绊的档、花钱少的。要先解锁的英雄（锤石、薇恩……）除非手里有，不拿来换上。

给命令行 `mtft.py smeech`、小窗的阵容详情和开发者功能用；不联网，不碰界面。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from itertools import combinations
from typing import Collection, Iterable, Sequence

from tft_helper.data.models import Comp
from tft_helper.data.snapshot import Snapshot

SMEECH = "DA_Smeech19"
GOAL = 9               # 要几个羁绊
LEVEL = 9              # 到几级才算，也是场上能上几个人
MOST = 4               # 最多换上几个；再多就不是临时换一下了
ENOUGH = 4000          # 找到这么多种换法就够挑了


@dataclass(frozen=True)
class Swap:
    """一种换法。"""

    board: tuple[str, ...]          # 换完场上是谁
    out: tuple[str, ...]            # 换下去的
    add: tuple[str, ...]            # 换上来的（空着的位置补的也算）
    traits: tuple[str, ...]         # 开着哪些非单人羁绊
    paid: int                       # 换上来的人里，手里没有的几个
    gold: int                       # 买他们要多少钱（一星）
    lost: int                       # 原来的羁绊一共掉几档


def goal_of(snap: Snapshot) -> int:
    """这个版本史密奇要几个羁绊；没有他、或者解锁条件改了认不出来，返回 0。"""
    unit = snap.units.get(SMEECH)
    if unit is None:
        return 0
    said = re.search(r"\d+", unit.unlock)
    return int(said[0]) if said else 0


def trait_counts(snap: Snapshot, units: Iterable[str], emblems: Iterable[str] = ()) -> Counter[str]:
    """每种非单人羁绊几个人。同一个英雄（换了样子的也算）只算一次；emblems 是戴着的纹章给的羁绊。"""
    one_each = {snap.name(u): u for u in units if u in snap.units}
    found = Counter(t for u in one_each.values() for t in snap.units[u].traits)
    found.update(emblems)
    return Counter({t: n for t, n in found.items() if t in snap.traits and not snap.traits[t].unique})


def active(snap: Snapshot, units: Iterable[str], emblems: Iterable[str] = ()) -> tuple[str, ...]:
    """开着的非单人羁绊，人数多的在前。"""
    return tuple(t for t, n in trait_counts(snap, units, emblems).most_common() if n >= snap.traits[t].breakpoints[0])


def _levels(snap: Snapshot, counts: Counter[str]) -> dict[str, int]:
    return {t: sum(n >= p for p in snap.traits[t].breakpoints) for t, n in counts.items()}


def swaps(
    snap: Snapshot, board: Sequence[str], *, slots: int = LEVEL, goal: int = GOAL, keep: Collection[str] = (),
    have: Collection[str] = (), emblems: Sequence[str] = (), top: int = 3, most: int = MOST,
) -> list[Swap]:
    """board 这几个人，场上最多 slots 个，怎么换能开到 goal 个羁绊，最省的在前。

    keep 不换下去（主 C、主坦）；have 是手里还有的英雄，换上来不花钱；emblems 是手里纹章给的羁绊；most 是最多换上几个。凑不出来返回空。
    """
    board = tuple(u for u in dict.fromkeys(board) if u in snap.units and u != SMEECH)
    names = {snap.name(u) for u in board}
    pool = [
        u.id for u in snap.units.values()
        if u.id != SMEECH and u.cost and u.traits and snap.name(u.id) not in names and (u.id in have or not u.unlock)
    ]
    owned = [u for u in pool if u in have]
    found = _search(snap, board, pool, slots, goal, keep, emblems, most)
    if owned:                                    # 多换一两个，但都是手里有的，可能更省
        found += _search(snap, board, owned, slots, goal, keep, emblems, most)
    before = _levels(snap, trait_counts(snap, board, emblems))

    def judge(out: tuple[str, ...], add: tuple[str, ...]) -> Swap:
        left = tuple(u for u in board if u not in out) + add
        counts = trait_counts(snap, left, emblems)
        after, buy = _levels(snap, counts), [u for u in add if u not in have]
        lost = sum(max(0, n - after.get(t, 0)) for t, n in before.items())
        return Swap(left, out, add, active(snap, left, emblems), len(buy), sum(snap.unit_cost(u) for u in buy), lost)

    ranked = sorted({judge(*x) for x in set(found)}, key=lambda s: (s.paid, len(s.add), s.lost, s.gold, s.board))
    return _varied(ranked, top)


def _varied(ranked: list[Swap], top: int) -> list[Swap]:
    """换上来的一样、只是换下去的不同的，留最好的一种。"""
    out: dict[frozenset[str], Swap] = {}
    for s in ranked:
        out.setdefault(frozenset(s.add), s)
        if len(out) >= top:
            break
    return list(out.values())


def _search(
    snap: Snapshot, board: tuple[str, ...], pool: Sequence[str], slots: int, goal: int, keep: Collection[str], emblems: Sequence[str], most: int,
) -> list[tuple[tuple[str, ...], tuple[str, ...]]]:
    """换得最少的那些换法：(换下去的, 换上来的)。羁绊写成二进制的一位，差一个人就开的单独记一份，最后一个人不用一个个试。"""
    bits = {t: 1 << i for i, t in enumerate(t for t, x in snap.traits.items() if not x.unique)}
    first = {t: snap.traits[t].breakpoints[0] for t in bits}
    mine = {u: [t for t in snap.units[u].traits if t in bits] for u in pool}
    mask = {u: sum(bits[t] for t in mine[u]) for u in pool}
    widest = max((len(x) for x in mine.values()), default=0)
    movable = [u for u in board if u not in keep]
    found: list[tuple[tuple[str, ...], tuple[str, ...]]] = []

    def fill(out: tuple[str, ...], add: tuple[str, ...], counts: Counter[str], opened: int, start: int, left: int) -> None:
        need = goal - opened
        if not left:
            if need <= 0:
                found.append((out, add))
            return
        if need > widest * left or len(found) >= ENOUGH:
            return
        if left == 1:
            short = sum(bits[t] for t in bits if counts[t] == first[t] - 1)
            found.extend((out, (*add, u)) for u in pool[start:] if (mask[u] & short).bit_count() >= need and distinct(add, u))
            return
        for i in range(start, len(pool)):
            u = pool[i]
            if not distinct(add, u):
                continue
            gained = 0
            for t in mine[u]:
                counts[t] += 1
                gained += counts[t] == first[t]
            fill(out, (*add, u), counts, opened + gained, i + 1, left - 1)
            for t in mine[u]:
                counts[t] -= 1

    def distinct(add: tuple[str, ...], unit: str) -> bool:
        return all(snap.name(unit) != snap.name(u) for u in add)      # 奈德丽这类有两种样子的，只能上一个

    for size in range(most + 1):
        drop = max(0, len(board) + size - slots)
        for out in combinations(movable, drop) if drop <= len(movable) else ():
            counts = trait_counts(snap, (u for u in board if u not in out), emblems)
            fill(out, (), counts, sum(counts[t] >= first[t] for t in bits), 0, size)
        if found:
            break
    return found


def for_comp(snap: Snapshot, comp: Comp, *, have: Collection[str] = (), emblems: Sequence[str] = (), top: int = 3) -> list[Swap]:
    """这套阵容解锁史密奇怎么换。先不动带装备的主力；实在凑不出来，才只留头两个。"""
    goal, board = goal_of(snap), [u for u in comp.units if u != SMEECH]
    if not goal:
        return []
    for keep in (comp.carries, comp.carries[:2]):
        if found := swaps(snap, board, goal=goal, keep=keep, have=have, emblems=emblems, top=top):
            return found
    return []
