"""这一局的合奏棋子是哪几个（开发者功能）。购买框里的牌怎么认在 shop.py，合奏怎么吃在 guests.py。

每局从固定的四十组里抽一组（collab_groups.py），组里的英雄多一个羁绊“合奏”。两样线索：

- 购买框里的牌上写着：见过一两个，多半就推得出整组；
- 羁绊栏写着合奏有几个，场上是谁也知道，对得上的只有几组。放录像、关掉了购买框标记的时候只有这一样。

知道了以后，“场上怎么摆”（lineup.py）、“凑几个羁绊”（smeech.py）都照多了这个羁绊的数据算（joined）。
不联网、不碰界面。
"""

from __future__ import annotations

import re
from copy import copy
from dataclasses import dataclass, replace
from typing import Collection, Iterable, Mapping, Sequence

from tft_helper.data.models import Trait
from tft_helper.data.snapshot import Snapshot
from tft_helper.dev.collab_groups import GROUPS
from tft_helper.dev.routes import Planner
from tft_helper.vision.names import normalize_name
from tft_helper.vod.game import Round

COLLAB = "DA_Collab"          # 合奏的编号这样开头，后面是赛季
AGAINST = 2                   # 羁绊栏的数字对不上一次，抵得过对上几次


@dataclass(frozen=True)
class Met:
    """购买框里看到的（shop.ShopView）：哪几个写着合奏，照它们还可能是哪几组。"""

    seen: tuple[str, ...] = ()
    groups: tuple[tuple[str, ...], ...] = ()


@dataclass(frozen=True)
class Band:
    """这一局的合奏棋子。本来就有合奏的（娑娜）不在里面。"""

    units: tuple[str, ...] = ()          # 知道的，便宜的在前
    whole: bool = False                  # 整组都知道了


def collab_trait(snap: Snapshot) -> Trait | None:
    """这个赛季的合奏羁绊。"""
    return next((t for t in snap.traits.values() if t.id.startswith(COLLAB)), None)


def groups_of(snap: Snapshot, table: Mapping[str, str] = GROUPS) -> tuple[frozenset[str], ...]:
    """这个赛季每局从哪几组里抽。有不认识的英雄的那组不算。"""
    trait = collab_trait(snap)
    # 离线的工具不下载英文名单，照编号认：DA_KSante19 是 K'Sante，DA_Nunu19 是 Nunu & Willump
    called = {normalize_name(snap.en_names.get(u.id) or re.sub(r"^DA_|\d+|_", "", u.id)): u.id for u in snap.champions()}
    find = lambda name: called.get(normalize_name(name)) or called.get(normalize_name(name.split("&")[0]), "")  # noqa: E731
    lines = [[find(name) for name in line.split(",")] for line in table.get(trait.id if trait else "", "").split("\n") if line.strip()]
    return tuple(frozenset(line) for line in lines if all(line))


def find_band(snap: Snapshot, groups: Sequence[Collection[str]], rounds: Iterable[Round], met: Met = Met()) -> Band:
    """groups：每局从哪几组里抽。"""
    trait = collab_trait(snap)
    if trait is None:
        return Band()
    if met.seen and not met.groups:                          # 见过的对不上任何一组：多半是改版以后表过时了，只认见过的
        return Band(_cheap_first(snap, met.seen))
    likely = _by_panel(snap, trait.id, met.groups or groups, rounds) or ([frozenset(g) for g in met.groups] if met.seen else [])
    known = {*met.seen, *(frozenset.intersection(*likely) if likely else ())}
    return Band(_cheap_first(snap, known), len(likely) == 1)


def _by_panel(snap: Snapshot, trait: str, groups: Iterable[Collection[str]], rounds: Iterable[Round]) -> list[frozenset[str]]:
    """和羁绊栏最对得上的几组。一次都没见过合奏、对不上的更多时是空的。"""
    looks = {}                                               # 场上是谁 → 羁绊栏写着几个合奏
    for r in rounds:
        if r.panel is None or r.board is None or not r.board.sure:
            continue
        row = next((x for x in r.panel.rows if x.trait == trait), None)
        if row is not None and row.count is not None:
            looks[r.board.units] = row.count
        elif row is None and not (r.panel.hidden or r.panel.missing or r.panel.covered):
            looks[r.board.units] = 0
    if not any(looks.values()):
        return []
    own = {u for u in snap.units if trait in snap.units[u].traits}
    scores = {}
    for group in map(frozenset, groups):
        right = sum(len(group.union(own).intersection(board)) == count for board, count in looks.items())
        scores[group] = right - AGAINST * (len(looks) - right)
    best = max(scores.values(), default=0)
    return [g for g, score in scores.items() if score == best] if best > 0 else []


def _cheap_first(snap: Snapshot, units: Iterable[str]) -> tuple[str, ...]:
    return tuple(sorted(units, key=lambda u: (snap.unit_cost(u), u)))


def joined(planner: Planner, units: Collection[str]) -> Planner:
    """别的不变，这几个英雄多一个合奏；合奏也不再当成只有一个人有的羁绊。"""
    trait = collab_trait(planner.snap)
    if trait is None or not units:
        return planner
    snap, other = planner.snap, copy(planner)
    more = {u: replace(snap.units[u], traits=(*snap.units[u].traits, trait.id)) for u in units if u in snap.units and trait.id not in snap.units[u].traits}
    other.snap = replace(snap, units={**snap.units, **more}, traits={**snap.traits, trait.id: replace(trait, unique=False)})
    return other
