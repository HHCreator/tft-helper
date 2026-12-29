"""要解锁的英雄：哪回合解锁的，为了它临时换过谁。

画面上看不到“解锁了”，只看得到它头一次出现在商店里：解锁以后的第一张，固定来在下一批商店里。
有时候换上几个人只是为了凑它的条件，解锁了就换回来，阵容其实没变，所以这些人来和走都不算进大变阵（game.py）。
看不出他心里怎么想，只照三样认：解锁条件里写到了这个人；上来以后两回合里解锁了，那时还在场上；解锁以后三回合里下了场，最后也不在。
条件是凑人、带装备还是别的都算。碰巧三样都对上的也会认进来，所以只会多认，数出来的次数当成“最多这么多”看。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Collection, Iterable

from tft_helper.data.models import Unit
from tft_helper.data.snapshot import Snapshot

if TYPE_CHECKING:
    from tft_helper.vod.game import Game

UNLOCK_SOON = 2               # 上来以后这么多回合里解锁了谁，就算凑过它的条件
LEFT_SOON = 3                 # 解锁以后这么多回合里又换回来的，才算临时的


@dataclass(frozen=True)
class Errand:
    """为了解锁 goal 临时换的人。"""

    goal: str
    seen: str                                        # 哪回合头一次见到 goal
    helpers: tuple[tuple[str, str, str], ...]        # 临时上的：(谁, 哪回合上, 哪回合下)
    aside: tuple[tuple[str, str, str], ...] = ()     # 给他们让位置、后来又回来的：(谁, 哪回合下, 哪回合上)

    @property
    def passing(self) -> frozenset[tuple[str, str]]:
        """(谁, 哪回合)：这些来和走不算变阵。"""
        return frozenset((u, stage) for u, *when in (*self.helpers, *self.aside) for stage in when)


def first_seen(game: Game) -> dict[str, int]:
    """每个英雄第一次出现（商店里、买的、场上）是第几个回合。要解锁的英雄，解锁了才会出现。"""
    out: dict[str, int] = {}
    for k, r in enumerate(game.rounds):
        for u in (*(u for o in r.offers for u in o.units if u), *(e.unit for e in r.bought), *(r.board.units if r.board else ())):
            out.setdefault(u, k)
    return out


def unlocked(game: Game, snap: Snapshot) -> dict[str, int]:
    """解锁了的英雄 → 头一次见到是第几个回合。从来没买、没上过场的，只是碰巧凑够了条件，不算。"""
    used = {u for r in game.rounds for u in (*(e.unit for e in r.bought), *(r.board.units if r.board else ()))}
    return {u: k for u, k in first_seen(game).items() if u in used and u in snap.units and snap.units[u].unlockable}


def lately(game: Game, goal: str, k: int) -> range:
    """goal 头一次是在第 k 个回合见到的：哪几个回合上来的人可能凑过它的条件。"""
    free = next((o.kind != "roll" for o in game.rounds[k].offers if goal in o.units), False)       # 回合一开始自动刷出来的，上回合就解锁了
    return range(max(0, k - UNLOCK_SOON), k if free else k + 1)


def wanted(locked: Unit, units: Iterable[str], snap: Snapshot) -> tuple[str, ...]:
    """units 里面，谁写在 locked 的解锁条件里：点了他的名字，或者他的羁绊。“且未解锁【……】”那半句说的不是要上谁。"""
    named = set(re.findall("【(.+?)】", locked.unlock.split("，且")[0]))
    return tuple(u for u in units if u != locked.id and named & {snap.name(u), *(snap.name(t) for t in snap.units[u].traits)})


def _moved(game: Game, u: str, i: int) -> int:
    """u 在第 i 个回合上场（下场）以后，又下场（又回来）是第几个回合。再没动过的，是最后一个回合以后。"""
    rounds = game.rounds
    return next((n for n in range(i + 1, len(rounds)) if u in rounds[n].entered or u in rounds[n].left), len(rounds))


def errands(game: Game, ended: Collection[str], snap: Snapshot) -> tuple[Errand, ...]:
    """整局里为了解锁临时换过的人，按先后。ended 是最后场上的人。"""
    out, rounds = [], game.rounds
    for goal, k in sorted(unlocked(game, snap).items(), key=lambda x: x[1]):
        when, until = lately(game, goal, k), min(k + LEFT_SOON + 1, len(rounds))
        helpers: list[tuple[str, str, str]] = []
        aside: list[tuple[str, str, str]] = []
        for i in when:
            now = rounds[i].stage
            mine = [(u, now, rounds[n].stage) for u in wanted(snap.units[goal], rounds[i].entered, snap)
                    if u not in ended and when[-1] <= (n := _moved(game, u, i)) < until]       # 解锁以前就下去了的，帮不上忙
            if mine:
                helpers += mine
                aside += [(u, now, rounds[n].stage) for u in rounds[i].left if (n := _moved(game, u, i)) < until]
        if helpers:
            out.append(Errand(goal, rounds[k].stage, tuple(helpers), tuple(aside)))
    return tuple(out)


def errand_text(e: Errand, snap: Snapshot) -> str:
    """一次一句。"""
    def spell(found: Iterable[tuple[str, str, str]], a: str, b: str) -> str:
        together: dict[tuple[str, str], list[str]] = {}
        for u, *when in found:
            together.setdefault((when[0], when[1]), []).append(snap.short_name(u))
        return "，".join(f"{'、'.join(who)} {t0} {a}、{t1} {b}" for (t0, t1), who in together.items())

    return (f"为解锁 {snap.short_name(e.goal)}（{e.seen} 见到）临时上的 {spell(e.helpers, '上', '下')}"
            + (f"；让位置的 {spell(e.aside, '下', '回来')}" if e.aside else ""))
