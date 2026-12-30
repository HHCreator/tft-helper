"""运营（开发者功能）：这回合升不升级，升完搜不搜牌，打的时候手里留几块。

先照首选那条路平时怎么走，再看现在的钱、血量、连胜改：

- 平时几回合升几级，MetaTFT 每个阵容都有统计。到了那回合，升完还留得下 SPARE 块就升；没到的先不升，除非升完还剩 RICH 块以上，
  或者连着赢、花不了几块、升了马上有人可上，或者差几块就升、又不少利息。二阶段连着输的，到了也先不升，攒利息；
- 低费追三星的路，到了搜牌的等级就停在那一级：每回合只拿留下的以外的去搜，主 C、主坦齐了再往上升；
- 四费的路没到 8 级一次也不搜，到了 8 级往下搜；血多的不急着搜，钱够了先升 9；
- 留几块看还输得起几次（KEEP、DOWN）：平时每个阶段输一次掉几血是查来的（LOSS）。输不起了利息就没用了，全花；
- 选秀、打野怪的回合不掉血：50 以内的留到下回合再搜，多吃一次利息。

不联网、不碰界面。升了能上谁由 lineup.py 算好了给进来。
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property
from typing import Iterable, NamedTuple

from tft_helper.dev.lineup import Swap
from tft_helper.dev.routes import COPIES, ODDS, POOL, Planner, Round, Route, hit_chance, round_text, slot_chance
from tft_helper.dev.tips import CAROUSEL, CREEPS, DEAR, Scene
from tft_helper.vod.game import star_guess

START = (2, 1)                # 第一阶段打野怪，没什么可说
ROLL, XP = 2, 4               # 刷新一次几块；一次买几点经验（也是几块）
FREE_XP = 2                   # 每回合自己涨几点经验
FULL = 50                     # 利息最多按这么多钱算
TOP_LEVEL = 10
DOWN_AT = 8                   # 四费的路从这一级起往下搜
# S19 平时输一次大约掉几血：这个阶段的基础伤害，加上对面平时还剩几个人
LOSS = {2: 5, 3: 10, 4: 11, 5: 14, 6: 16, 7: 21}
COUNTED = 9                   # 还输得起几次，最多数到这么多
KEEP = {0: 0, 1: 0, 2: 20, 3: 40}                       # 还输得起几次 → 打的时候留几块。没写的留够吃满利息的
DOWN, DOWN_MOST = {0: 0, 1: 0, 2: 10, 3: 10, 4: 10, 5: 20}, 30         # 四费的路在 8 级以上往下搜时的
SPARE = {5: 10, 6: 20, 7: 30, 8: 10, 9: 10}             # 升到几级 → 到了平时的回合，升完至少还要剩几块
RICH = 40                     # 升完还剩这么多的，早几回合也升
STEADY = 5                    # 到了 8 级，还输得起这么多次以上的，攒钱升 9，不急着搜
WEAK = 2                      # 只输得起这么几次的，算血少
HOT, CHEAP = 3, 8             # 连赢这么多回合以上、花不了这么多块的，可以提前升
COLD = 3                      # 二阶段连输这么多回合以上的，先不升
WORTH = 1.0                   # 升了能上的人至少值这么多分（lineup.py 的分），才为他提前升
SMALL = 0.05                  # 机会比这还小的不写


@dataclass(frozen=True)
class Spend:
    """这回合的钱怎么花。"""

    up: bool                             # 这回合升一级
    xp: int                              # 升级花几块
    roll: int                            # 升完再拿几块去搜
    keep: int                            # 都花完，打的时候手里还有几块
    level_text: str
    roll_text: str
    units: tuple[str, ...] = ()          # 搜的是谁
    lives: int | None = None             # 照平时掉的血算，还输得起几次。没看清血量是 None

    @property
    def all_in(self) -> bool:
        """血不够了，该全花掉。"""
        return self.lives is not None and not KEEP.get(self.lives, FULL)


class Chase(NamedTuple):
    """要追的一张牌。"""

    unit: str
    cost: int
    have: int
    need: int
    gone: float                          # 别人拿走几张


def interest(gold: int) -> int:
    return min(gold, FULL) // 10


def lives(health: int | None, at: Round) -> int | None:
    """照平时掉的血算，还输得起几次：再多输一次就出局了。"""
    if health is None:
        return None
    (stage, number), count = at, 0
    while count < COUNTED:
        if number not in (CAROUSEL, CREEPS):
            health -= LOSS.get(stage, LOSS[7] if stage > 7 else 0)
            if health <= 0:
                break
            count += 1
        stage, number = (stage, number + 1) if number < CREEPS else (stage + 1, 1)
    return count


def xp_cost(lack: int) -> int:
    """差这么多经验，要花几块。"""
    return -(-lack // XP) * XP


def spend(s: Scene, more: Swap | None = None) -> Spend | None:
    """more：多一个位置的话上谁。还没列出路、没看清金币和等级时是 None。"""
    if not s.routes or s.now.gold is None or not s.now.level or s.at < START:
        return None
    have, need = s.now.last.get("xp") or (0, 0)
    return _Purse(s, s.routes[0], s.now.gold, s.now.level, need - have if need > have else None, lives(s.now.health, s.at), more).plan()


@dataclass(frozen=True)
class _Purse:
    s: Scene
    route: Route
    gold: int
    level: int
    lack: int | None                     # 升下一级还差几点经验。没看清是 None
    lives: int | None
    more: Swap | None

    def plan(self) -> Spend:
        up, xp, said = self._level()
        roll, text, units = self._roll(self.level + up, self.gold - xp, "升完" if up else "")
        return Spend(up, xp, roll, max(0, self.gold - xp - roll), said, text, units, self.lives)

    # ---- 局面 ----

    @property
    def planner(self) -> Planner:
        return self.s.planner

    @property
    def goal(self) -> int:
        """在几级搜。"""
        return self.route.level

    @property
    def cheap(self) -> bool:
        """低费追三星的路。"""
        return self.goal < DOWN_AT

    @property
    def calm(self) -> bool:
        """这回合不掉血。"""
        return self.s.at[1] in (CAROUSEL, CREEPS)

    @cached_property
    def missing(self) -> tuple[Chase, ...]:
        """还没凑齐的关键牌，主 C 在前。没解锁的搜不到，不算。"""
        found = (Chase(k.key.unit, k.key.cost, self.s.have(k.key.unit), k.key.need, k.gone) for k in self.route.keys)
        return tuple(x for x in found if x.have < x.need and x.unit not in self.s.hand.sealed)

    @property
    def settled(self) -> bool:
        """主 C、主坦都齐了。"""
        return bool(self.route.keys) and all(self.s.have(k.key.unit) >= k.key.need for k in self.route.keys)

    def steady(self, level: int) -> bool:
        """四费的路到了 8 级，血还多：先不搜，钱够了就升 9。"""
        return not self.cheap and level == DOWN_AT and self.lives is not None and self.lives >= STEADY

    @property
    def weak(self) -> bool:
        return self.lives is not None and self.lives <= WEAK

    @property
    def desperate(self) -> bool:
        """利息没用了。"""
        return self.lives is not None and not KEEP.get(self.lives, FULL)

    def keep(self, level: int) -> int:
        """打的时候手里留几块。"""
        if self.lives is None or self.calm:
            return FULL
        return KEEP.get(self.lives, FULL) if self.cheap or level < DOWN_AT else DOWN.get(self.lives, DOWN_MOST)

    # ---- 升级 ----

    def _level(self) -> tuple[bool, int, str]:
        """(升不升, 花几块, 一句话)。"""
        to = self.level + 1
        when = self.planner.pace(self.route.comp).get(to)
        if to > TOP_LEVEL or when is None:
            return False, 0, ""
        due, usual = self.s.at >= when, f"走这条路的人平时 {round_text(when)} 升 {to}"
        cost = None if self.lack is None else xp_cost(self.lack)
        if self.cheap and self.level >= self.goal and not self.settled:
            return self._stay(to, due, cost)
        if cost is None:
            return False, 0, f"该升 {to} 级了：{usual}" if due else f"先不升：{round_text(when)} 再升 {to} 级"
        left, streak = self.gold - cost, self.s.now.streak
        early = bool(self.more and self.more.gain >= WORTH)                         # 升了马上有人可上
        head, tail = f"升 {to} 级（{cost} 块）", self._who()
        if left >= 0 and early and cost <= XP and (self.desperate or interest(left) == interest(self.gold)):
            return True, cost, f"{head}：{'血不多了，早点多上一个人' if self.desperate else '不少利息'}{tail}"
        if self.lack <= FREE_XP:
            return False, 0, f"不用花钱：下回合自己升 {to} 级"
        if self.level >= DOWN_AT and self.missing and self.weak:
            first = self.missing[0]
            return False, 0, f"先不升 {to}：血不多了，先在 {self.level} 级把 {self.s.name(first.unit)} 凑到 {star_guess(first.need)} 星"
        done, steady = self.cheap and self.settled, self.steady(self.level)        # 三星都追到了、血多的 8 级：不用等平时那回合
        why = "关键牌齐了，往上升，多上一个人" if done else usual if due else f"血 {self.s.now.health}，够稳，早点去找五费" if steady else ""
        if left >= RICH and self.s.at[0] > 2:
            return True, cost, f"{head}：{why or f'钱够，升完还剩 {left} 块'}{tail}"
        if self.s.at[0] == 2 and streak <= -COLD:
            return False, 0, f"先不升：连输 {-streak} 回合，钱留着吃利息，三阶段再升"
        spare = RICH if done and not due else SPARE.get(to, 10)
        if why:
            if left >= (min(spare, 10) if self.weak else spare):
                return True, cost, f"{head}：{why}{tail}"
            return False, 0, f"先不升：{f'还差 {-left} 块' if left < 0 else f'升完只剩 {left} 块'}，攒到 {cost + spare} 块再升 {to} 级"
        if streak >= HOT and early and cost <= CHEAP and left >= 10:
            return True, cost, f"提前{head}：连赢 {streak} 回合{tail}"
        return False, 0, f"先不升：{round_text(when)} 再升 {to} 级"

    def _stay(self, to: int, due: bool, cost: int | None) -> tuple[bool, int, str]:
        """低费的路到了搜牌的等级，关键牌还没齐。"""
        carry = next((k.key.unit for k in self.route.keys if k.key.weight > 1), "")
        if due and not self.weak and cost is not None and self.gold - cost >= SPARE.get(to, 10) and all(x.unit != carry for x in self.missing):
            return True, cost, f"升 {to} 级（{cost} 块）：主 C 齐了，走这条路的人平时这时候也升了{self._who()}"
        here, there = ODDS.get(self.level, {}), ODDS.get(to, {})
        best = "、".join(f"{c} 费" for c in sorted({x.cost for x in self.missing}) if here.get(c, 0) >= there.get(c, 0))
        return False, 0, f"先不升，留在 {self.level} 级" + (f"：{best}在这一级最好找" if best else "") + "，主 C、主坦齐了再升"

    def _who(self) -> str:
        """升了能上谁。"""
        if self.more is None:
            return ""
        good = next((x for x in self.more.good if "多开" in x), "")
        return f"。升了能上 {self.s.names(self.more.into)}" + (f"，{good}" if good else "")

    # ---- 搜牌 ----

    def _roll(self, level: int, gold: int, after: str) -> tuple[int, str, tuple[str, ...]]:
        """(拿几块去搜, 一句话, 找谁)。level、gold 是升完以后的，after 是“升完”或者空。"""
        chase = self._chase(level)
        if not chase:
            if level < self.goal:
                why = f"到 {self.goal} 级再搜 {self._costs()}"
            else:
                why = "关键牌齐了" if self.settled else "要追的还没解锁"
            return 0, f"{after}不搜：{why}" + ("，攒利息" if gold < FULL else ""), ()
        keep, units = self.keep(level), tuple(x.unit for x in chase)
        if self.steady(level):
            return 0, f"{after}先不搜：血 {self.s.now.health}，够稳，攒钱升 9 级", units
        roll = max(0, gold - keep) // ROLL * ROLL
        if roll < ROLL:
            return 0, f"{after}先不搜：{self._why_keep(keep)}", units
        if not keep:
            head = f"全搜，再输{'一次' if not self.lives else '两次'}就出局，利息没用了"
        else:
            head = f"拿 50 以上的 {roll} 块搜 {roll // ROLL} 次" if keep == FULL else f"搜到剩 {keep} 块（{roll // ROLL} 次）"
        return roll, f"{after}{head}：{self._targets(chase, level, roll)}", units

    def _chase(self, level: int) -> tuple[Chase, ...]:
        """这一级该搜谁。没到搜牌的等级、血又不够了，先凑场上差一张就两星的稳血。"""
        if level >= self.goal:
            return self.missing or (() if self.cheap or level <= DOWN_AT else self._finish())
        return self._pairs() if self.weak and not self.calm else ()

    def _finish(self) -> tuple[Chase, ...]:
        """关键牌齐了，又到了 9 级：最后的阵容里还没两星的四费五费。更贵的商店里没有。"""
        cost, sealed = self.planner.snap.unit_cost, self.s.hand.sealed
        return self._chased(u for u in self.route.comp.units if DEAR <= cost(u) <= max(POOL) and u not in sealed and self.s.have(u) < COPIES[2])

    def _pairs(self) -> tuple[Chase, ...]:
        """场上再来一张就两星的；快出局了，还差两张的也算。"""
        least = COPIES[2] - (2 if self.desperate else 1)
        return self._chased(u for u in self.s.now.board if least <= self.s.have(u) < COPIES[2])

    def _chased(self, units: Iterable[str]) -> tuple[Chase, ...]:
        found = [Chase(u, self.planner.snap.unit_cost(u), self.s.have(u), COPIES[2], self.planner.usual[u]) for u in units]
        return tuple(sorted(found, key=lambda x: (x.need - x.have, -x.cost, x.unit)))

    def _why_keep(self, keep: int) -> str:
        if self.calm:
            return "这回合不掉血，钱留到下回合，多吃一次利息"
        if keep == FULL:
            return "留 50 块吃满利息，多出来的再搜"
        return f"留 {keep} 块，大约还输得起 {self.lives} 次"

    def _costs(self) -> str:
        """这条路追的是几费。"""
        return "、".join(f"{c} 费" for c in sorted({k.key.cost for k in self.route.keys})) or "关键牌"

    def _targets(self, chase: tuple[Chase, ...], level: int, roll: int) -> str:
        """找谁、有几张，大约几成。"""
        text = "找 " + "、".join(f"{self.s.name(x.unit)}（{x.have}/{x.need}）" for x in chase[:3])
        if level not in ODDS:
            return text
        if chase[0].need > COPIES[2]:                                               # 追三星的一次搜不齐，说平均来几张
            x = chase[0]
            each = slot_chance(level, x.cost, max(0.0, POOL[x.cost] - x.gone - x.have), self.planner.others(x.unit))
            return f"{text}。{self.s.name(x.unit)} 平均来 {roll // ROLL * 5 * each:.1f} 张"
        chance, best = max(((self._hit(x, level, roll), x) for x in chase), key=lambda found: found[0])
        return text + (f"。{self.s.name(best.unit)} 成 {star_guess(best.need)} 星大约 {chance:.0%}" if chance >= SMALL else "")

    def _hit(self, x: Chase, level: int, roll: int) -> float:
        """这些钱凑得齐的机会：找到了要花钱买，剩下的才拿去搜。"""
        shops = max(0, roll - x.cost * (x.need - x.have)) // ROLL
        return hit_chance(level, x.cost, x.need, shops, x.have, round(x.gone, 2), self.planner.others(x.unit)) if shops else 0.0
