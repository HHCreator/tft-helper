"""史密奇路线（开发者功能）：首选最后常带着他的，快到 9 级时说临时换谁能凑齐羁绊、解锁他。

史密奇平时不在商店里。到了 9 级，场上激活 9 个以上的非单人羁绊就解锁，下一次商店里一定有他，原来的人再换回来。
谁换谁最省是 wide.py 算的，这里只管什么时候说、怎么说：

- 只看首选：走这条路的人里，最后带着他的不到 LEAST 成，不提；
- 差 SOON 级就先说要留哪几个人，到了 9 级说换谁。换上去的多半是一星，这一回合会弱一点：最好赶在打野怪的回合；血不多了的，只在打野怪的回合说；
- 临时主 C、主坦和首选的主要英雄不换下去；最多换上 MOST 个，再多就不是临时换一下了；
- 已经开够了的，先别叫他换别人（coach.py 会把 lineup.py 的换法收起来）；开够过一回合了，就不再提。

不联网、不碰界面。
"""

from __future__ import annotations

from typing import NamedTuple, Sequence

from tft_helper import wide
from tft_helper.dev.economy import WEAK, lives
from tft_helper.dev.follow import held
from tft_helper.dev.gear import given
from tft_helper.dev.lineup import Stand
from tft_helper.dev.routes import Planner, Route, round_text
from tft_helper.dev.tips import CREEPS
from tft_helper.vod.now import Now
from tft_helper.wide import SMEECH

LEAST = 0.1                   # 走首选这条路的人里，最后至少有这么多成带着他，才值得为他换人
SOON, MOST = 1, 3             # 差几级就开始说；最多换上几个


class Nine(NamedTuple):
    """怎么凑齐羁绊。"""

    text: str
    units: tuple[str, ...] = ()          # 要换上来的
    ready: bool = False                  # 场上已经开够了：等他解锁，先别换别人


class Smeech:
    """照一份数据算。换法算一次要几十毫秒：场上、手里没变就不重算。"""

    def __init__(self, planner: Planner) -> None:
        self.planner, self.snap, self.goal = planner, planner.snap, wide.goal_of(planner.snap)
        self._known: tuple[tuple, wide.Swap | None] = ((), None)

    def look(self, now: Now, routes: Sequence[Route], stand: Stand | None) -> Nine | None:
        """该说什么；用不着说是 None。"""
        if not self.goal or not routes or SMEECH not in now.hand.sealed:
            return None
        him, name, comp, level, at = self.snap.units[SMEECH], self.planner.name, routes[0].comp, now.level or 0, now.hand.now
        last, left = next((r.board for r in reversed(now.rounds) if r.board), None), lives(now.health, at)
        if last is None or level < him.unlock_level - SOON or self.planner.stats[comp.id].rates.get(SMEECH, 0.0) < LEAST or self._done(now):
            return None
        board, worn = tuple(u for u in last.units if u in self.snap.units), tuple(last.emblems)
        enough = len(wide.active(self.snap, board, worn)) >= self.goal
        if enough and level >= him.unlock_level:
            return Nine(f"场上开着 {self.goal} 个羁绊，够解锁 {him.name} 了：先别换人，留 {him.cost} 块，下一次商店里就有他", ready=True)
        if left is not None and left <= WEAK and (level < him.unlock_level or at[1] != CREEPS):
            return None
        if enough:
            return Nine(f"首选最后常上 {him.name}：场上已经开着 {self.goal} 个羁绊，升到 {him.unlock_level} 级就能解锁他，先别拆")
        loose = {item: trait for item in now.bench if item in self.snap.items and (trait := given(self.snap, item))}
        keep = {*self.planner.main(comp), *((stand.carry, stand.tank) if stand else ())} & set(board)
        slots = max(level, him.unlock_level) + max(0, len(board) - level)                   # 有金铲铲冠冕的多一个
        swap = self._swap(board, held(now.hand), (*worn, *loose.values()), slots, keep)
        if swap is None:
            return None
        mine = held(now.hand)
        who = "、".join(name(u) + ("（手里有）" if u in mine else "（商店里有）" if u in now.shop else f"（{self.snap.unit_cost(u)} 费）") for u in swap.add)
        text = (f"换下 {'、'.join(map(name, swap.out))}，" if swap.out else "") + f"换上 {who}"
        if len(wide.active(self.snap, swap.board, worn)) < self.goal:
            text += f"，戴上 {'、'.join(map(name, loose))}"
        if level < him.unlock_level:
            return Nine(f"首选最后常上 {him.name}：{him.unlock_level} 级时场上开 {self.goal} 个羁绊才解锁。到时候{text}，先把人留着", swap.add)
        when = "这回合打野怪，正好换" if at[1] == CREEPS else f"最好赶在打野怪的 {round_text((at[0], CREEPS))}"
        return Nine(f"{text}，场上就开 {self.goal} 个羁绊，能解锁 {him.name}。{when}；换下来的先留着，再留 {him.cost} 块买他", swap.add)

    def _done(self, now: Now) -> bool:
        """以前哪一回合已经开够了：早该解锁了，只是没看到他。"""
        need = self.snap.units[SMEECH].unlock_level
        return any(r.board and (r.level or 0) >= need and len(wide.active(self.snap, r.board.units, r.board.emblems)) >= self.goal for r in now.rounds[:-1])

    def _swap(self, *how) -> wide.Swap | None:
        """最省的一种换法。how：场上是谁、手里有谁、有哪些纹章、上几个人、谁不换下去。"""
        if self._known[0] != how:
            board, mine, emblems, slots, keep = how
            found = wide.swaps(self.snap, board, slots=slots, goal=self.goal, keep=keep, have=mine, emblems=emblems, top=1, most=MOST)
            self._known = how, next(iter(found), None)
        return self._known[1]
