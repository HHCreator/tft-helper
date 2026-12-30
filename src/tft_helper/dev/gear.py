"""神器、光明装备、纹章给谁带（开发者功能）。

普通成装照阵容的推荐出装分（itemplan.py、tips.py 的 crafting）。这几种推荐出装里没有，照 MetaTFT 每个阵容的详情看：
走这条路的人多半给谁带，带着它比带同一种别的平均好几名（routes.py 的 Planner.holder、suits）。

- 首选有人带的，给他，合不合另说；不太合、别的列着的路正合适的，两条都说；首选没什么人带的，说别的路里谁带；
- 最后带它的人还没上场，先给场上的临时主 C 或者主坦用着：前排的装备不给输出，物理的不给法术的；
- 纹章现在戴上就能多开一档的，写上开到几。

只说合不合、给谁带，不写平均名次。不联网、不碰界面。
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Iterator, NamedTuple

from tft_helper.data.snapshot import Snapshot
from tft_helper.dev.follow import emblem_traits
from tft_helper.dev.routes import SPECIAL, Planner, Route

if TYPE_CHECKING:
    from tft_helper.dev.tips import Scene

GOOD, FINE = 0.1, -0.15       # 比带同一种别的平均好这么多名以上算正合适，差不到这么多的算也能带，再差就是不太合
MOST = 2                      # 一次最多说几件


class Wearer(NamedTuple):
    """一件特别的装备在一条路里给谁。"""

    route: Route
    unit: str
    worth: float               # 比带同一种别的平均好几名


def wearers(planner: Planner, routes: tuple[Route, ...], item: str) -> list[Wearer]:
    """首选里多半谁带它；别的路正合适的在后面，最合适的在前。首选没什么人带、别的路也都不算合适的，只留最合适的那条。"""
    found = [Wearer(r, planner.holder(r.comp, item), planner.suits(r.comp, item)) for r in routes]
    mine = [w for w in found[:1] if w.unit]
    others = sorted((w for w in found[1:] if w.unit), key=lambda w: -w.worth)
    return mine + ([w for w in others if w.worth >= GOOD] or ([] if mine else others[:1]))


def special(s: Scene) -> list[str]:
    """装备栏里还没带上的神器、光明装备、纹章。光明装备在装备栏里看着和普通的一样，刚从锻造器里选的才知道。"""
    items = s.planner.snap.items
    picked = {re.sub(r"_?Radiant$", "", p.picked): p.picked for p in s.now.picks if p.kind == "item" and p.picked}
    return [i for i in dict.fromkeys(picked.get(i, i) for i in s.now.bench) if i in items and items[i].kind in SPECIAL]


def wear(s: Scene) -> Iterator[tuple[str, str, str]]:
    """每件给谁带：(装备, 给谁, 一句话)。"""
    for item in special(s)[:MOST]:
        best, *rest = (*wearers(s.planner, s.routes, item), None)
        on = s.stand.units if s.stand else s.now.board
        if best is None:
            text = "列着的几条路都没什么人带它"
        else:
            mine, poor = best.route is s.routes[0], best.worth < FINE
            text = "" if mine else f"首选没什么人带它，{s.called((best.route,))}"
            text += f"{'' if not mine or best.unit in on else '最后'}给 {s.name(best.unit)} 带{'正合适' if best.worth >= GOOD else '，不太合' if poor else ''}"
            text += f"，{s.called((rest[0].route,))}给 {s.name(rest[0].unit)} 正合适" if mine and poor and rest[0] else ""
        keeper = "" if best and best.unit in on else for_now(s, item, best.unit if best else "")
        text += f"，先给 {s.name(keeper)} 用着" if keeper else ""
        if now := opens(s, item):
            text += f"。现在戴上就能开 {now}"
        yield item, keeper or (best.unit if best else ""), f"{s.name(item)}：{text}"


def for_now(s: Scene, item: str, last: str) -> str:
    """最后带它的人（last）还没上场，先给场上谁：照他是前排还是输出、物理还是法术，给临时主坦或者主 C。都不合适是空。"""
    if s.stand is None:
        return ""
    units, like = s.planner.snap.units, last or usual(s.planner, item)
    keeper = "" if not like else s.stand.tank if units[like].tank else s.stand.carry
    trait = given(s.planner.snap, item)
    if not keeper or (trait and trait in units[keeper].traits):
        return ""
    return keeper if units[like].tank or trait or units[like].role[:2] == units[keeper].role[:2] else ""


def usual(planner: Planner, item: str) -> str:
    """不管走哪条路，多半谁带它：带着它最合适的那个阵容里的。"""
    best = max(planner.all, key=lambda c: (bool(planner.holder(c, item)), planner.suits(c, item)), default=None)
    return planner.holder(best, item) if best else ""


def opens(s: Scene, item: str) -> str:
    """这个纹章现在戴上，场上那种羁绊能多开到几；不是纹章、多开不了的是空。"""
    snap = s.planner.snap
    trait = given(snap, item)
    if not trait:
        return ""
    on = s.stand.units if s.stand else s.now.board
    worn = next((r.board.emblems for r in reversed(s.now.rounds) if r.board), ())
    count = sum(trait in snap.units[u].traits for u in on if u in snap.units) + list(worn).count(trait) + 1
    return f"{snap.name(trait)} {count}" if count in snap.traits[trait].breakpoints else ""


def given(snap: Snapshot, item: str) -> str:
    """纹章给什么羁绊；不是纹章是空。"""
    return emblem_traits(snap).get(item, "") if snap.items[item].kind == "emblem" else ""
