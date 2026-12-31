"""另外推荐开史密奇、吃合奏（开发者功能，在 ⋯ 菜单里打开才有）：照手里的牌和纹章现算，过渡的时候留谁、上谁，后期怎么转过去、怎么外挂到首选上。

- 合奏：每局五六个英雄多一个羁绊，是哪几个由 collab.py 认。开着的话打着打着会送他们的牌，开得越早送得越多。手里凑得齐的，
  算开了场上弱几分（lineup.py 的 opening）：差不多强就说上谁、换下谁；弱不少的先留着，连着输、血还多的时候反正打不过，也可以开。
  凑不齐的说还差几个、留意谁。已经开着的先别拆，手里够下一档、场上又不弱的说再上谁；
- 史密奇：9 级时上哪几个正好开够羁绊，手里谁先别卖，还差谁（smeech.py）。合奏也当一个羁绊算；开够过一回合他却没来，就是不算，换成不靠合奏的办法；
- 娑娜：10 级，还要合奏开着打一阵。写已经开着打过几个玩家；
- 后期：最后停在解锁他们那一级的人里，首选带着他们的和不带的平均差几名、替下谁；首选用不上的，还走得成的路里哪条带着，它要的人手里有几个。

不联网、不碰界面。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Collection, Iterable, Iterator, Mapping, Sequence

from tft_helper.data.models import Comp
from tft_helper.dev.collab import Band, Met, collab_trait, find_band, groups_of, joined
from tft_helper.dev.economy import WEAK, lives
from tft_helper.dev.follow import held
from tft_helper.dev.lineup import LATE_FROM, Lineup, Opening, Stand
from tft_helper.dev.routes import POOL, Planner, Route, slot_chance
from tft_helper.dev.smeech import Nine, Smeech, locked
from tft_helper.dev.tips import CAROUSEL, CREEPS, Scene, Tip
from tft_helper.vod.now import Now
from tft_helper.wide import SMEECH

SONA = "DA_Sona19"            # 娑娜：本来就有合奏，合奏开着打一阵才解锁
FROM = (2, 1)                 # 从这回合起说合奏
EVEN = 1.0                    # 开合奏比最能打的那一套弱不到这么多分，算差不多强
LOSING, HEALTHY = -2, 50      # 连输这么多、血还有这么多：反正打不过，弱一点也可以开
LEVEL = 7                     # 从这一级起（或者四阶段起）说后期
RATE = {SMEECH: 0.2, SONA: 0.1}                # 最后有这么多成带着他的，算这条路用得上他
BETTER = 0.3                  # 带的人少，可是平均好这么多名以上，也算用得上
ENOUGH = 100                  # 带着的、不带的都有这么多局，才比平均名次
COMMON = 0.25                 # 有最常见的那套这么多成局数的，才算常见
SOME = (3, 1)                 # 从这回合起，手里一个合奏都没有的不提了
NEAR = 3                      # 别的路要的人，手里至少有这么多个才提它
SEEK = 3                      # 还差的、替下的最多写几个


@dataclass(frozen=True)
class Added:
    """最后停在解锁他的那一级、走同一个阵容的人里，带着他的和不带的。"""

    rate: float                          # 走这个阵容的人最后有几成带着他
    level: int
    place: float                         # 带着的平均第几；没几局的是 0
    without: float                       # 不带的
    team: tuple[str, ...] = ()           # 带着他的常见几套里，平均名次最好的
    out: tuple[str, ...] = ()            # 和不带他的最像的那套比，替下了谁

    @property
    def gain(self) -> float:
        """带着的好几名。"""
        return self.without - self.place if self.place and self.without else 0.0


def added(planner: Planner, comp: Comp, guest: str) -> Added | None:
    """走 comp 的人带不带 guest 差多少。用不上他的是 None。"""
    stats, unit = planner.stats.get(comp.id), planner.snap.units.get(guest)
    if stats is None or unit is None:
        return None
    rows, rate = stats.capped.get(unit.unlock_level, ()), stats.rates.get(guest, 0.0)
    has, others = ([r for r in rows if (guest in r.units) == there] for there in (True, False))
    many = min(sum(r.count for r in side) for side in (has, others)) >= ENOUGH
    mean = lambda side: sum(r.count * r.place for r in side) / sum(r.count for r in side) if many else 0.0  # noqa: E731
    common = lambda side: [r for r in side if r.count >= COMMON * max(x.count for x in side)]  # noqa: E731
    team = min(common(has), key=lambda r: (r.place, r.units)).units if has else ()
    base = max(common(others), key=lambda r: (len({*r.units} & {*team}), r.count)).units if others else ()
    found = Added(rate, unit.unlock_level, mean(has), mean(others), team, tuple(u for u in base if u not in team))
    return found if rate >= RATE[guest] or found.gain >= BETTER else None


class Guests:
    """一局里这几样怎么说。知道了合奏是哪几个，场上怎么摆、凑几个羁绊都照多了合奏的数据算。"""

    def __init__(self, planner: Planner, starred: Collection[str] = ()) -> None:
        self.planner, self.snap, self.starred = planner, planner.snap, starred
        self.trait, self.groups = collab_trait(planner.snap), groups_of(planner.snap)
        self._plain = Smeech(planner, starred)
        self.forget()

    def forget(self) -> None:
        """新的一局。"""
        self.band, self.joined, self._smeech, self._met = Band(), self.planner, self._plain, Met()

    def meet(self, now: Now, met: Met) -> Planner:
        """认一认这一局的合奏是哪几个。返回场上怎么摆该照哪份数据算。

        照羁绊栏推出来过的，后来有一眼对不上，不当成没推出来；购买框那边清空了的是换了一局，跟着清空。
        """
        band, before = find_band(self.snap, self.groups, now.rounds, met), self._met
        self._met = met
        if band != self.band and (band.units or before.seen):
            self.band, self.joined = band, joined(self.planner, band.units)
            self._smeech = Smeech(self.joined, self.starred)
        return self.joined

    def nine(self, now: Now, routes: Sequence[Route], stand: Stand | None) -> Nine | None:
        """史密奇怎么解锁。合奏算不算一个羁绊没有准话，先当它算；算上它开够过一回合、他却没来的，就是不算。"""
        him = self.snap.units.get(SMEECH)
        level = him.unlock_level if him else 0
        refuted = any(r.board and (r.level or 0) >= level and self._leaning({u: r.stars.get(u, 1) for u in r.board.units}, r.board.emblems) for r in now.rounds[:-1])
        return (self._plain if refuted else self._smeech).look(now, routes, stand, eager=True)

    def _leaning(self, units: Mapping[str, int], emblems: Iterable[str]) -> bool:
        """算上合奏才开够，不算就不够。"""
        counted, plain = (len(x.opener.opened(units, emblems)) for x in (self._smeech, self._plain))
        return counted >= self._plain.goal > plain

    def hold(self, now: Now, stand: Stand | None, nine: Nine | None) -> Stand | None:
        """为这几样留着的，别说用不上：凑羁绊要的，四阶段以前的合奏棋子。"""
        mine = {*(nine.team if nine else ()), *(self.band.units if now.hand.now < LATE_FROM else ())}
        keep = tuple(u for u in stand.spare if u in mine) if stand else ()
        return replace(stand, keep=(*stand.keep, *keep), spare=tuple(u for u in stand.spare if u not in keep)) if keep else stand

    # ---- 说什么 ----

    def rows(self, s: Scene, nine: Nine | None, lineup: Lineup) -> tuple[Tip, ...]:
        """另外说的几句。没几条命了的，只说已经开着的。"""
        if s.at < FROM or not s.routes:
            return ()
        left = lives(s.now.health, s.at)
        weak = left is not None and left <= WEAK
        return tuple(x for x in (self._collab(s, lineup, weak), self._unlock(s, nine), *(() if weak else self._late(s))) if x)

    # 合奏

    def _collab(self, s: Scene, lineup: Lineup, weak: bool) -> Tip | None:
        """开不开、上谁，还差谁。"""
        if self.trait is None:
            return None
        band, late, name = self.band.units, s.at >= LATE_FROM, self.trait.name
        first, on = self.trait.breakpoints[0], self._people(s.now)
        if on >= first:
            return Tip(name, self._going(s, lineup, on), band)
        if weak or late and not band:
            return None
        if not band:
            return Tip(name, "还不知道这一局是哪几个英雄：购买框里见到一两个写着合奏的，就推得出来")
        if s.stand and self._count(s.stand.units) >= first:
            return Tip(name, f"照“现组”摆就开 {first} 个：打着打着还会送他们的牌", band)
        way = lineup.opening(self.trait.id, first)
        if way is None:
            mine = [u for u in band if u in held(s.hand)]
            lack = [u for u in band if u not in mine]
            if late or len(mine) >= first or not mine and s.at >= SOME:         # 人够了，是场上没那么多位置
                return None
            who = [f"留意 {self._seek(s, lack)}"] if lack else []
            who += [] if self.band.whole else [f"另外几个还不知道是谁，购买框里写着{name}的就是"]
            return Tip(name, (f"{s.names(mine)} 先别卖，" if mine else "") + f"再来 {first - len(mine)} 个就能开：{'；'.join(who)}", band)
        change = self._change(s, way)
        if way.loss < EVEN:
            return Tip(name, f"{change}，就开 {first} 个：场上差不多强，打着打着还会送他们的牌", band)
        if late:
            return None
        if s.now.streak <= LOSING and (s.now.health or 0) >= HEALTHY:
            return Tip(name, f"{change}，就开 {first} 个：场上会弱一些，反正在连着输，打几回合换几张牌也划算", band)
        return Tip(name, f"{s.names(u for u in band if u in held(s.hand))} 先别卖：够开 {first} 个了，可是现在上去场上会弱不少，等不亏了再开", band)

    def _people(self, now: Now) -> int:
        """场上几个合奏：羁绊栏写着的，和照场上是谁数出来的，取多的。"""
        panel = next((r.panel for r in reversed(now.rounds) if r.panel), None)
        shown = next((x.count or 0 for x in panel.rows if x.trait == self.trait.id), 0) if panel else 0
        return max(shown, self._count(now.board))

    def _count(self, board: Iterable[str]) -> int:
        """这几个人里几个合奏。"""
        units = self.joined.snap.units
        return sum(self.trait.id in units[u].traits for u in board if u in units)

    def _going(self, s: Scene, lineup: Lineup, on: int) -> str:
        """已经开着：拆不拆，再上谁。"""
        first = self.trait.breakpoints[0]
        if s.stand and s.stand.swap and self._count(s.stand.units) < first:
            return f"开着 {on} 个，不过手里已经有更能打的一套：照“现组”换，拆了不亏"
        text, more = f"开着 {on} 个，打着打着会送他们的牌，先别拆", next((n for n in self.trait.breakpoints if n > on), 0)
        way = lineup.opening(self.trait.id, more) if more else None
        return text + (f"。{self._change(s, way)}，就开 {more} 个" if way and way.swap and way.loss < EVEN else "")

    def _change(self, s: Scene, way: Opening) -> str:
        """上谁、换下谁。"""
        into, out = (way.swap.into, way.swap.out) if way.swap else ((), ())
        return ("升完" if s.stand and s.stand.up else "") + f"上 {s.names(into)}" + (f"，换下 {s.names(out)}" if out else "")

    def _seek(self, s: Scene, units: Iterable[str]) -> str:
        """还差的里面，商店里正好有的，和这一级最容易见到的几个。没解锁的见不到，写在后面。"""
        level, cost, sealed, sale = s.now.level or 0, self.snap.unit_cost, s.hand.sealed, set(s.now.shop)
        seen = lambda u: slot_chance(level, cost(u), POOL[cost(u)] - self.planner.usual[u], self.planner.others(u)) if cost(u) in POOL else 0.0  # noqa: E731
        order = sorted(units, key=lambda u: (u not in sale, u in sealed, -seen(u), u))
        note = lambda u: "，商店里有" if u in sale else "，要先解锁" if u in sealed else ""  # noqa: E731
        return "、".join(f"{s.name(u)}（{cost(u)} 费{note(u)}）" for u in order[:SEEK])

    # 史密奇、娑娜

    def _unlock(self, s: Scene, nine: Nine | None) -> Tip | None:
        """史密奇怎么解锁。够解锁了的，“解锁”那句已经说了。"""
        if nine is None or nine.ready:
            return None
        return Tip(s.name(SMEECH), nine.text, nine.team or nine.units)

    def _late(self, s: Scene) -> Iterator[Tip]:
        """后期外挂他们：首选带着的和不带的差多少；首选用不上的，转去哪条。"""
        if s.at < LATE_FROM and (s.now.level or 0) < LEVEL:
            return
        mine, pick = held(s.hand), s.routes[0].comp
        for guest in (SMEECH, SONA):
            if guest not in self.snap.units or guest in mine:
                continue
            name, need = s.name(guest), self._need(s) if guest == SONA else ""
            if found := added(self.planner, pick, guest):
                yield Tip("后期", f"首选外挂 {name}：{self._worth(s, found)}{need}", found.team)
            elif near := self._near(s, guest, mine):
                comp, found, have = near
                yield Tip("后期", f"首选用不上 {name}。转 {comp.name} 的话，最后 {found.rate:.0%} 带着他，要的人手里有 {have} 个{need}", found.team or comp.units)

    def _worth(self, s: Scene, found: Added) -> str:
        """带着他好多少，替下谁。"""
        said = [f"{found.level} 级替下 {s.names(found.out)}" if 0 < len(found.out) <= SEEK else f"{found.level} 级这样摆"]
        said.append(f"平均 {found.place:.1f} 名，不带的 {found.without:.1f} 名" if found.gain > 0 else f"最后 {found.rate:.0%} 的人带着他")
        return "，".join(said)

    def _need(self, s: Scene) -> str:
        """娑娜怎么解锁，凑到哪了。"""
        if self.trait is None or not locked(self.snap, s.now, SONA):
            return ""
        first = self.trait.breakpoints[0]
        rows = [next((x.count or 0 for x in r.panel.rows if x.trait == self.trait.id), 0) for r in s.now.rounds[:-1] if r.panel and r.key[1] not in (CAROUSEL, CREEPS)]
        fought = sum(n >= first for n in rows)
        her = self.snap.units[SONA]
        return f"。她要 {her.unlock_level} 级，{her.unlock.rstrip('。')}" + (f"：已经开着合奏打过 {fought} 个玩家" if fought else "：得先开合奏")

    def _near(self, s: Scene, guest: str, mine: Collection[str]) -> tuple[Comp, Added, int] | None:
        """还走得成、用得上他的别的路里，手里现成的人最多的那条。"""
        found = [(len(mine & set(comp.units)), chance, comp) for comp, chance in s.chances if comp.id != s.routes[0].comp.id]
        for have, _, comp in sorted(found, key=lambda x: (-x[0], -x[1])):
            if have >= NEAR and (x := added(self.planner, comp, guest)):
                return comp, x, have
        return None
