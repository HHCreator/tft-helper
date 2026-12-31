"""史密奇路线（开发者功能）：手里的牌怎么凑齐羁绊解锁他，什么时候说、怎么说。怎么凑最省是 nine.py 算的。

史密奇平时不在商店里。到了 9 级，场上激活 9 个以上的非单人羁绊就解锁，下一次商店里一定有他，原来的人再换回来。

- 平时只看首选：走这条路的人里，最后带着他的不到 LEAST 成，不提；差 SOON 级就先说要留哪几个人，到了 9 级说换谁；
- 打开了“另外推荐开史密奇、吃合奏”的（eager，见 guests.py），不管首选带不带他，从 EAGER 那回合起就说：9 级时上哪几个，手里谁先别卖，
  还差谁、换成谁也行，散件合个纹章能省几个人。四阶段起，首选是追三星的路，停在低等级搜牌，到不了 9 级，不说；
- 换上去的多半是一星，这一回合会弱一点：最好赶在打野怪的回合；血不多了的，只在打野怪的回合说；
- 临时主 C、主坦和首选的主要英雄不换下去；要买的太多，就还早，不说（MOST、LESS）；
- 已经开够了的，先别叫他换别人（coach.py 会把 lineup.py 的换法收起来）；开够过一回合了，就不再提。

不联网、不碰界面。
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from itertools import combinations
from typing import Collection, Iterable, Mapping, NamedTuple, Sequence

from tft_helper import wide
from tft_helper.data.models import Comp
from tft_helper.data.snapshot import Snapshot
from tft_helper.dev.collab import COLLAB
from tft_helper.dev.economy import WEAK, lives
from tft_helper.dev.follow import REROLL, held, side
from tft_helper.dev.gear import given
from tft_helper.dev.lineup import LATE_FROM, Stand
from tft_helper.dev.nine import Opener, Team
from tft_helper.dev.routes import POOL, SHOP, Planner, Route, round_text, slot_chance
from tft_helper.dev.tips import CREEPS
from tft_helper.vod.board import TraitTable
from tft_helper.vod.game import star_guess
from tft_helper.vod.now import Now
from tft_helper.wide import SMEECH

LEAST = 0.1                   # 走首选这条路的人里，最后至少有这么多成带着他，才值得为他换人
SOON = 1                      # 差几级就开始说
EAGER = (3, 1)                # 打开了选项的，从这回合起说
MOST, LESS = 3, 2             # 还差的人最多几个才说：首选常带他的、已经 9 级的、升上去还会多出 MOST 个位置的，算 MOST；别的算 LESS
SHOPS = 5                     # 每一级大约看几批商店：算还没到手的见不见得到
DEAR = 5                      # 这么贵的，还差 SOON 级以上时商店里几乎见不到：不指望
OTHERS = 2                    # 还差的人换成谁也行，最多写几个
# 手里的谁更该留在场上：正在场上的、升了星的、首选最后要的、刚才就这么说的；还没到手的，越难见到越不好
ON, STAR, ENDS, TOLD, RARE = 0.4, 0.3, 0.3, 0.5, 2.0


class Nine(NamedTuple):
    """怎么凑齐羁绊。"""

    text: str
    units: tuple[str, ...] = ()          # 要换上来的
    ready: bool = False                  # 场上已经开够了：等他解锁，先别换别人
    team: tuple[str, ...] = ()           # 凑齐了场上是哪几个


@dataclass(frozen=True)
class _Found:
    """凑得齐的一种办法。"""

    team: Team
    mine: Mapping[str, int]              # 手里有谁、各几星
    worn: tuple[str, ...]                # 已经戴着的纹章给的羁绊
    emblems: tuple[str, ...]             # 加上装备栏里的、要合的
    craft: str = ""                      # 要合哪个纹章

    def stars_of(self, units: Iterable[str]) -> dict[str, int]:
        return {u: self.mine.get(u, 1) for u in units}

    @property
    def stars(self) -> dict[str, int]:
        return self.stars_of(self.team.units)


class Smeech:
    """照一份数据算。手里没变就不重算。"""

    def __init__(self, planner: Planner, starred: Collection[str] | None = None) -> None:
        self.planner, self.snap, self.goal = planner, planner.snap, wide.goal_of(planner.snap)
        self.opener = Opener(planner.snap, TraitTable.from_snapshot(planner.snap, quick=True).starred if starred is None else starred)
        self._known: tuple[tuple, _Found | None] = ((), None)

    def look(self, now: Now, routes: Sequence[Route], stand: Stand | None, eager: bool = False) -> Nine | None:
        """该说什么；用不着说是 None。"""
        if not self.goal or not routes or not locked(self.snap, now, SMEECH):
            return None
        him, comp, level, at = self.snap.units[SMEECH], routes[0].comp, now.level or 0, now.hand.now
        last, need = next((r.board for r in reversed(now.rounds) if r.board), None), him.unlock_level
        often, left = self.planner.stats[comp.id].rates.get(SMEECH, 0.0) >= LEAST, lives(now.health, at)
        near = level >= need - SOON
        if last is None or self._done(now) or not (at >= EAGER and (near or at < LATE_FROM or side(self.planner, comp) != REROLL) if eager else often and near):
            return None
        board = {u: last_star(now, u) for u in last.units if u in self.snap.units}
        why, opened = f"首选最后常上 {him.name}：" if often and not eager else "", self.opener.opened(board, last.emblems)
        enough = len(opened) >= self.goal
        if enough and level >= need:
            return Nine(f"场上开着 {self._many(opened)}，够解锁 {him.name} 了：先别换人，留 {him.cost} 块，下一次商店里就有他", ready=True)
        if left is not None and left <= WEAK and (level < need or at[1] != CREEPS):
            return None
        if enough:
            return Nine(f"{why}场上已经开着 {self._many(opened)}，升到 {need} 级就能解锁他，先别拆", team=tuple(board))
        found = self._team(now, comp, board, last.emblems, stand, eager, MOST if often or not 0 < need - level < MOST else LESS)
        if found is None:
            return None
        found = self._on_sale(now, found)
        return self._later(now, found, why, need) if eager and level < need else self._swap(now, found, board, why)

    # ---- 写成话 ----

    def _swap(self, now: Now, found: _Found, board: Collection[str], why: str) -> Nine:
        """换谁：到了等级就换，差一级的先把人留着。"""
        him, level, at, team = self.snap.units[SMEECH], now.level or 0, now.hand.now, found.team
        into, out = tuple(u for u in team.units if u not in board), [u for u in board if u not in team.units]
        text = "临时" + (f"换下 {self._names(out)}，" if out else "") + "换上 " + "、".join(self._whence(now, team, u) for u in into) + self._wear(now, found)
        if level < him.unlock_level:
            return Nine(f"{why}{him.unlock_level} 级时场上开 {self._many(team.traits)}才解锁。到时候{text}，先把人留着", into, team=team.units)
        when = "这回合打野怪，正好换" if at[1] == CREEPS else f"最好赶在打野怪的 {round_text((at[0], CREEPS))}"
        return Nine(f"{text}，场上就开 {self._many(team.traits)}，能解锁 {him.name}。{when}；换下来的先留着，再留 {him.cost} 块买他", into, team=team.units)

    def _later(self, now: Now, found: _Found, why: str, need: int) -> Nine:
        """离 9 级还早：到时候上哪几个，还差谁，手里谁先别卖。"""
        team, bench = found.team, [u for u in found.team.units if u in found.mine and u not in now.board]
        text = f"{why}到 {need} 级先临时上这 {len(team.units)} 个，开 {self._many(team.traits)}解锁他，再换回来："
        text += f"还差 {'、'.join(self._whence(now, team, u) for u in team.buy)}" if team.buy else "人都齐了"
        return Nine(text + self._wear(now, found) + (f"。{self._names(bench)} 先别卖" if bench else ""), team.buy, team=team.units)

    def _many(self, traits: Collection[str]) -> str:
        """开着几个羁绊。靠合奏才够的写明：它算不算一个，没有准话。"""
        collab = next((self.snap.traits[t].name for t in traits if t.startswith(COLLAB)), "")
        return f"{max(self.goal, len(traits))} 个羁绊" + (f"（算上{collab}）" if collab and len(traits) <= self.goal else "")

    def _names(self, units: Iterable[str]) -> str:
        return "、".join(map(self.planner.name, units))

    def _whence(self, now: Now, team: Team, unit: str) -> str:
        """他从哪来：手里有、商店里有，都没有的写几费、换成谁也行。"""
        if unit not in team.buy:
            return f"{self._names([unit])}（手里有）"
        if unit in now.shop:
            return f"{self._names([unit])}（商店里有）"
        others = self._others(now, team)[unit]
        return f"{self._names([unit])}（{self.snap.unit_cost(unit)} 费{f'，也可以是 {self._names(others)}' if others else ''}）"

    def _others(self, now: Now, team: Team) -> dict[str, list[str]]:
        """还差的人换成谁也行。换得了好几个的，只写在最贵的那个后面：写两遍像是一个顶两个。"""
        out, told = {}, set()
        for unit in sorted((u for u in team.buy if u not in now.shop), key=lambda u: (-self.snap.unit_cost(u), u)):
            out[unit] = [u for u in team.instead.get(unit, ()) if u not in told][:OTHERS]
            told.update(out[unit])
        return out

    def _wear(self, now: Now, found: _Found) -> str:
        """还要戴上哪个纹章才够。"""
        if len(self.opener.opened(found.stars, found.worn)) >= self.goal:
            return ""
        loose = [i for i in now.bench if i in self.snap.items and given(self.snap, i)]
        return (f"，合 {self.planner.name(found.craft)}" if found.craft else "") + (f"，戴上 {self._names(loose)}" if loose else "")

    # ---- 怎么凑 ----

    def _done(self, now: Now) -> bool:
        """以前哪一回合已经开够了：早该解锁了，只是没看到他。"""
        need = self.snap.units[SMEECH].unlock_level
        return any(r.board and (r.level or 0) >= need and len(wide.active(self.snap, r.board.units, r.board.emblems)) >= self.goal for r in now.rounds[:-1])

    def _team(self, now: Now, comp: Comp, board: Mapping[str, int], worn: Sequence[str], stand: Stand | None, eager: bool, most: int) -> _Found | None:
        """上哪几个、要不要合个纹章，最多买 most 个。先不动首选的主要英雄，实在凑不出来只留临时主 C、主坦。"""
        need, level, copies = self.snap.units[SMEECH].unlock_level, now.level or 0, now.hand.copies or {}
        sold = stand.sold if stand else frozenset()                              # 正叫人卖掉的，不能指望他
        mine = {u: board.get(u) or star_guess(copies.get(u, 1)) for u in sorted(held(now.hand) - sold) if u in self.snap.units and self.snap.units[u].traits and u != SMEECH}
        loose = tuple(sorted(t for i in now.bench if i in self.snap.items and (t := given(self.snap, i))))
        leads = frozenset(u for u in ((stand.carry, stand.tank) if stand else ()) if u in mine)
        slots = max(level, need) + max(0, len(board) - level)                   # 有金铲铲冠冕的多一个
        crafts = self._emblems(now) if eager else {}
        how = tuple(sorted(mine.items())), tuple(board), (*worn, *loose), slots, leads, comp.id, tuple(crafts.items()), min(level, need), most
        if self._known[0] != how:
            worth = {u: x for u, x in self._worth(mine, board, comp, level, self._known[1]).items() if u not in sold}
            best, craft, given_by = None, "", (*worn, *loose)
            for must in dict.fromkeys((leads.union(u for u in self.planner.main(comp) if u in board), leads)):
                best = best or self.opener.team(mine, worth, slots=slots, goal=self.goal, must=must, emblems=given_by, most=most)
            for item, trait in crafts.items():                                  # 合个纹章，省得下人才合
                if fewer := self.opener.team(mine, worth, slots=slots, goal=self.goal, must=leads, emblems=(*worn, *loose, trait), most=len(best.buy) - 1 if best else most):
                    best, craft, given_by = fewer, item, (*worn, *loose, trait)
            self._known = how, _Found(best, mine, tuple(worn), given_by, craft) if best else None
        return self._known[1]

    def _on_sale(self, now: Now, found: _Found) -> _Found:
        """还差的人商店里没有、换成谁也行的那几个里有：就换成他。"""
        for unit in found.team.buy:
            for other in found.team.instead.get(unit, ()) if unit not in now.shop else ():
                units, buy = (tuple(other if u == unit else u for u in side) for side in (found.team.units, found.team.buy))
                if other in now.shop and other not in found.team.units and len(self.opener.opened(found.stars_of(units), found.emblems)) >= self.goal:
                    found = replace(found, team=replace(found.team, units=units, buy=buy))
                    break
        return found

    def _emblems(self, now: Now) -> dict[str, str]:
        """装备栏里的散件现在合得出哪几个纹章 → 给什么羁绊。"""
        parts = Counter(i for i in now.bench if i in self.snap.items and self.snap.items[i].kind == "component")
        made = {self.planner.recipes.get(tuple(sorted(pair)), "") for pair in combinations(sorted(parts.elements()), 2)}
        return {i: trait for i in sorted(made) if i and (trait := given(self.snap, i))}

    def _worth(self, mine: Mapping[str, int], board: Collection[str], comp: Comp, level: int, told: _Found | None) -> dict[str, float]:
        """手里的谁更该留在场上；没有的多容易见到：还没解锁的、等级还低时的 5 费见不到，不写。"""
        said, dear = told.team.units if told else (), level >= self.snap.units[SMEECH].unlock_level - SOON
        out = {u: ON * (u in board) + STAR * (star - 1) + ENDS * (u in comp.units) + TOLD * (u in said) for u, star in mine.items()}
        for u in self.snap.champions():
            if u.id not in mine and u.id != SMEECH and u.cost in POOL and not u.unlockable and (dear or u.cost < DEAR):
                out[u.id] = RARE * (self._seen(u.id, u.cost, level) - 1) + ENDS * (u.id in comp.units) + TOLD * (u.id in said)
        return out

    def _seen(self, unit: str, cost: int, level: int) -> float:
        """从现在到能解锁他的那一级，商店里见得到这个人的机会。"""
        need, missed = self.snap.units[SMEECH].unlock_level, 1.0
        for lv in range(max(min(SHOP), min(level, need)), need + 1):
            missed *= (1 - slot_chance(lv, cost, POOL[cost] - self.planner.usual[unit], self.planner.others(unit))) ** (5 * SHOPS)
        return 1 - missed


def locked(snap: Snapshot, now: Now, unit: str) -> bool:
    """知道他还没解锁。从半路看起的不知道以前见没见过谁，不过等级还不够的一定没有。"""
    return unit in now.hand.sealed or bool(now.level) and now.level < snap.units[unit].unlock_level and unit not in now.unlocked


def last_star(now: Now, unit: str) -> int:
    """场上的他几星：打的时候看到的和照买过几张估的，取高的。"""
    seen = next((r.stars for r in reversed(now.rounds) if r.board), {})
    return max(star_guess((now.hand.copies or {}).get(unit, 1)), seen.get(unit, 1))
