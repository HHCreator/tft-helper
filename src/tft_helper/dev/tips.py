"""对局里什么时候提醒什么（开发者功能）：看现在的局面和选路列的几条路，每条规矩出一两句话。

只管“现在该说什么”，上一次说过什么、换没换首选是 coach.py 的事；升级、搜牌、留多少钱在 economy.py，场上换谁在 lineup.py。
不联网、不碰界面。规矩和为什么这样定，写在模型计划书里（只有自己看得到）；这里只有规矩本身：

- 商店里来了前三条用得上的四费五费、首选的关键牌，马上说；四阶段起多半定下来了，只说首选用得上的；
- 场上的人（换下去的不算）商店里正好凑得齐升一星的，也说：临时主 C、主坦升星最快见效；买了上场，手里这一套马上能强不少的，也说。
  几条路都用不上的新人，只说一批里最强的那一张，买了少拿利息的不说；三阶段的钱要留着升级，强得多才说（FRESH）。
  正要换下来的人，买了升星就不用换的说不用换，还是要换的说先放备战席；正要卖掉、把装备交出去的不叫人买；
- 选秀前一回合（几-3）和选秀时，列最想要的散件和英雄，各给哪条路；
- 首选的主要英雄还没解锁的，写条件、凑到多少、谁凑得上，赶在打野怪的几-7；别的路要的，手里的人已经够凑齐条件时才说。
  解锁了，只为凑条件上的可以换下来；
- 装备栏里合得出、值得合的装备才说（forge.py）：走哪条路都用得上的在前，路还没定时，合了哪条路就用不上的写出来，挑哪件自己定；
  二阶段连着输的时候不说，连赢三回合以上时说能多拿几块；
- 走这些路的人大多带一件破甲、重伤，到了三阶段（重伤是四阶段）还没有的，提醒补一件；已经有了的不再叫人合；
- 掉了散件、选完海克斯，只说合什么，不催换路；
- 装备栏里的神器、光明装备、纹章，说给谁带（gear.py）；
- 首选最后常带史密奇的，快到 9 级时说临时换谁解锁他（smeech.py）；
- 快到定阵的回合，最近没怎么看过别人的，提醒看一圈有没有人在用首选的主 C、主坦：抢的人多了要换路，定了再看就晚了。
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field, replace
from functools import cached_property
from typing import TYPE_CHECKING, Collection, Iterable, Iterator, Sequence

from tft_helper import itemplan
from tft_helper.advisor import unlock_text
from tft_helper.data.models import Comp
from tft_helper.dev import gear
from tft_helper.dev.follow import OPEN, REROLL, chances, fillers, held, side
from tft_helper.dev.forge import Forge, Worth
from tft_helper.dev.lineup import Find, Stand
from tft_helper.dev.rivals import Rivals
from tft_helper.dev.routes import COPIES, LOCK, Hand, Planner, Round, Route, round_text
from tft_helper.vod.game import position, star_guess
from tft_helper.vod.now import Now
from tft_helper.vod.unlock import wanted
from tft_helper.wide import SMEECH

if TYPE_CHECKING:
    from tft_helper.dev.smeech import Nine

DEAR = 4                      # 四费五费：不多见，来了就说
PAIR = 3                      # 四费五费凑到两星就够了
SETTLED = (4, 1)              # 从这回合起，只有别的路用得上的牌不喊买了
FRESH = {2: 1.0, 3: 2.5}      # 第几阶段：几条路都用不上的新人，来了强这么多分才说买。四阶段起不说
CRAFTS = 3                    # 能合的装备最多列几件
WORTHY = 0.35                 # 一件成装值这么多分才叫人合
SURE = 0.8                    # 用得上的机会有这么大，就不用管路定没定
HALF, HARDLY = 0.5, 0.25      # 一条路用得上几成以上算它要，几成以下算它用不上
NAG, NAGS = (3, 2), {itemplan.ANTI_HEAL: (4, 1)}         # 从这回合起，少了破甲的提醒；重伤不急，晚一点
CAROUSEL, CREEPS = 4, 7       # 每阶段第几回合选秀、打野怪
WISHES, HEROES = 3, 3         # 选秀的愿望单列几件散件、几个英雄
STREAK = ((6, 3), (5, 2), (3, 1))        # 连着赢（输）这么多回合以上，每回合多给几块。S19 和以前一样
FULL = 50                     # 利息最多按这么多钱算
HOT = 3                       # 连赢这么多回合以上，值得为它早点合装备
LOCKED = 2                    # 没解锁的最多说几个
LEVEL_SOON = 1                # 解锁条件要几级起才算的，差这么多级以内才说
BEFORE_CAROUSEL = re.compile(r"第\s*(\d)\s*阶段选秀前")       # 过了就再也解锁不了
COUNTED = re.compile(r"(\d+)(个不同的|独特星级总数的)((?:【.+?】或?)+)")      # 要几个不同的人、几颗星加起来
AROUND, ENOUGH = 1, 4         # 开始定阵的前后这么多回合提醒看一圈别人；最近看过这么多家就不用再说
MOST = 5                      # 一次最多说几句


@dataclass(frozen=True)
class Tip:
    """一句提醒。"""

    kind: str                            # 买 / 换下 / 解锁 / 选秀 / 合装备 / 缺 / 给谁带 / 同行
    text: str
    units: tuple[str, ...] = ()          # 说的是哪几个英雄、装备：画图标用，也看得出是不是同一件事
    items: tuple[str, ...] = ()

    @property
    def about(self) -> tuple[str, ...]:
        return (self.kind, *self.units, *self.items)


@dataclass(frozen=True)
class Scene:
    """现在的局面和列出来的几条路，首选在最前。"""

    planner: Planner
    now: Now
    routes: tuple[Route, ...]
    rivals: Rivals = field(default_factory=Rivals)       # 同桌别人多半在用谁
    stand: Stand | None = None                           # 场上的临时主 C、主坦，和该换成谁
    nine: Nine | None = None                             # 史密奇怎么解锁
    chances: tuple[tuple[Comp, float], ...] = ()         # 最后走成每条路的机会，没列出来的也在；没给的照列出来的几条算

    @property
    def hand(self) -> Hand:
        return self.now.hand

    @property
    def at(self) -> Round:
        return self.hand.now

    def have(self, unit: str) -> int:
        """手里几张。"""
        return (self.hand.copies or {}).get(unit, 0)

    @cached_property
    def mine(self) -> frozenset[str]:
        """手里有谁。正叫人卖掉、把装备交出去的不算。"""
        return held(self.hand) - (self.stand.sold if self.stand else frozenset())

    def star(self, unit: str) -> int:
        """现在几星：照买过几张估的，打的时候看到更高的照看到的。"""
        seen = next((r.stars for r in reversed(self.now.rounds) if r.board), {})
        return max(star_guess(self.have(unit)), seen.get(unit, 1))

    def name(self, ident: str) -> str:
        return self.planner.name(ident)

    def names(self, idents: Iterable[str]) -> str:
        return "、".join(self.name(i) for i in idents)

    def using(self, unit: str) -> tuple[Route, ...]:
        """哪几条路最后用得上他。"""
        return tuple(r for r in self.routes if unit in r.comp.units)

    def called(self, routes: Sequence[Route]) -> str:
        """这几条路怎么叫：首选就叫首选，别的叫主要英雄那条，列出来的都是就说“几条路都”。"""
        if len(routes) == len(self.routes) > 1:
            return "几条路都"
        return "、".join("首选" if r is self.routes[0] else f"{self.titles[r.comp.id]}那条" for r in routes)

    @cached_property
    def titles(self) -> dict[str, str]:
        """每条路的短名字：只写主要英雄，两条重了就写全名。"""
        short = {r.comp.id: r.comp.name.split()[-1] for r in self.routes}
        return {r.comp.id: short[r.comp.id] if Counter(short.values())[short[r.comp.id]] == 1 else r.comp.name for r in self.routes}

    @cached_property
    def plans(self) -> tuple[itemplan.CompPlan, ...]:
        """每条路里散件怎么分，带在英雄身上的也算。"""
        planner, hand = self.planner, self.hand
        return tuple(itemplan.plan_comp(planner.snap, r.comp, hand.parts, hand.built, planner.generic, planner.effects) for r in self.routes)

    @cached_property
    def loose(self) -> Counter[str]:
        """装备栏里的散件。叫人合什么只看这些：带到英雄身上的多半已经和别的合成了，画面上看不到。"""
        items = self.planner.snap.items
        return Counter(i for i in self.now.bench if i in items and items[i].kind == "component")

    @cached_property
    def forge(self) -> Forge:
        """散件怎么用。"""
        likely = self.chances or chances([(r.comp, r.score) for r in self.routes])
        return Forge(self.planner, likely, self.hand.built, self.hand.parts, self.loose, self.at)

    @cached_property
    def crafts(self) -> tuple[Worth, ...]:
        """装备栏里合得出、值得合的，最值的在前。二阶段连着输的时候不急着合。"""
        if not self.routes or self.at[0] == 2 and self.now.streak < 0:
            return ()
        return tuple(w for w in self.forge.best(self.loose) if w.value >= WORTHY)[:CRAFTS]

    def wanting(self, item: str) -> tuple[Route, ...]:
        """哪几条路要这件装备。"""
        return tuple(r for r in self.routes if self.forge.use(r.comp, item) >= HALF)


def streak_gold(streak: int) -> int:
    """连着赢（输）了这么多回合，每回合多给几块。"""
    return next((gold for least, gold in STREAK if abs(streak) >= least), 0)


def interest(gold: int) -> int:
    """手里留着这么多钱，下回合多给几块。"""
    return min(gold, FULL) // 10


def closed(planner: Planner, unit: str, now: Round) -> bool:
    """解锁的时机已经过了：再也不会出现在商店里。"""
    found = BEFORE_CAROUSEL.search(planner.snap.units[unit].unlock)
    return bool(found) and now >= (int(found[1]), CAROUSEL)


# ---- 规矩 ----------------------------------------------------------------------


def buying(s: Scene) -> Iterator[Tip]:
    """商店里来了用得上的四费五费、首选的关键牌，场上的人升一星还差的那几张，或者上场就能强不少的。"""
    on, sale = s.stand.units if s.stand else s.now.board, Counter(u for u in s.now.shop if u and not (s.stand and u in s.stand.sold))
    better, soon = _better(s, sale), lambda u: "就不用换下他" if u in s.now.board else "升完就能上" if s.stand and s.stand.up else "现在就能上"
    for unit in sorted(sale, key=lambda u: (s.routes[0] not in s.using(u), -better[u].gain if u in better else 0)):
        routes, have, cost = s.using(unit), s.have(unit), s.planner.snap.unit_cost(unit)
        useful = have < enough(s, unit)
        star = star_guess(have + sale[unit])
        lack = COPIES[star] - have if (useful or unit in on) and have and star > s.star(unit) else 0
        broke = s.now.gold is not None and s.now.gold < max(1, lack) * cost
        lack, find = (0, None) if broke else (lack, better.get(unit))
        if not useful and not lack and not find:
            continue
        if find and find.star > 1 and not lack:          # 备战席上的，升了星就轮到他上场
            lack, star = 1, find.star
        said = [f"{s.called(routes)}用得上" if useful else _role(s, unit) if unit in on else "", f"手里 {have} 张" if have and useful else "",
                f"买{'了' if lack == 1 else f' {lack} 张'}就 {star} 星" if lack else "",
                f"{soon(unit)}{'，' * bool(find.why)}{find.why}" if find and find.star == 1 else soon(unit) if find and unit not in on else
                "先放备战席" if unit in s.now.board and unit not in on else "",
                "" if s.now.gold is None or s.now.gold >= cost else f"还差 {cost - s.now.gold} 块"]
        yield Tip("买", f"{s.name(unit)}（{cost} 费）：{'，'.join(filter(None, said))}", units=(unit,))


def enough(s: Scene, unit: str) -> int:
    """列着的路用得上、来了就喊买的，几张才够；别的是 0。四费五费凑到两星，首选的关键牌照它要的。多半定下来以后，只算首选。"""
    routes = s.using(unit)
    if not routes or s.at >= SETTLED and s.routes[0] not in routes:
        return 0
    return max(PAIR if s.planner.snap.unit_cost(unit) >= DEAR else 0, *(k.key.need for k in s.routes[0].keys if k.key.unit == unit), 0)


def keeping(s: Scene) -> frozenset[str]:
    """备战席上的，别的提醒还要用的：再来一张会喊买的，凑得上解锁条件的，还没定下来时哪条路的关键牌。别说他用不上。"""
    helping = {u for tip in (*unlocking(s), *widening(s)) for u in tip.units[1:]}
    keys = {k.key.unit for r in s.routes for k in r.keys} if s.at < SETTLED else set()
    return frozenset(u for u in (s.stand.spare if s.stand else ()) if u in helping | keys or enough(s, u))


def _better(s: Scene, sale: Collection[str]) -> dict[str, Find]:
    """买了手里这一套马上能强不少的。几条路都用不上的新人只留最强的一张：要强得够多，买了又不少拿利息。"""
    found, gold = {x.unit: x for x in s.stand.better if x.unit in sale} if s.stand else {}, s.now.gold
    fresh = [u for u, x in found.items() if x.star == 1 and not s.using(u)]
    dips = lambda u: gold is not None and interest(max(0, gold - s.planner.snap.unit_cost(u))) < interest(gold)  # noqa: E731
    fine = [u for u in fresh if found[u].gain >= FRESH.get(s.at[0], math.inf) and not dips(u)]
    return {u: x for u, x in found.items() if u not in fresh or u in fine[:1]}


def _role(s: Scene, unit: str) -> str:
    """他现在在场上做什么。"""
    leads = {s.stand.carry: "场上的临时主 C", s.stand.tank: "场上的临时主坦"} if s.stand else {}
    return leads.get(unit, "场上有他")


def wishes(s: Scene) -> Iterator[Tip]:
    """选秀想要什么：哪种散件最后用得上、现在又能合出值钱的，哪种消化不了别去拿；哪几个英雄最缺。"""
    choosing = s.at[1] == CAROUSEL and not s.now.last.get("bar")          # 正在选：自己的购买框看不见。选完回来就不说了
    if s.at[0] < 2 or not (s.at[1] == CAROUSEL - 1 or choosing):
        return
    parts, heroes = wanted_parts(s)[:WISHES], wanted_heroes(s)
    if parts:
        poor = s.forge.poor[:WISHES - 1]
        yield Tip("选秀", "散件想要 " + "、".join(f"{s.name(part)}（合 {s.name(item)}{_whose(s, routes)}）" for part, item, routes in parts)
                  + (f"；别拿 {s.names(poor)}，{too_many(s, poor)}" if poor else ""), items=tuple(p for p, _, _ in parts))
    if heroes:
        yield Tip("选秀", "英雄想要 " + "、".join(s.name(u) + (f"（有 {s.have(u)} 张）" if s.have(u) else "") for u in heroes[:HEROES]), units=tuple(heroes[:HEROES]))


def _whose(s: Scene, routes: Sequence[Route]) -> str:
    """首选要的不用说；几条路都要的、首选不要的才写。"""
    return "" if not routes or s.routes[0] in routes and len(routes) < max(2, len(s.routes)) else f"，{s.called(routes)}要"


def too_many(s: Scene, parts: Sequence[str]) -> str:
    """为什么别拿这几种散件。"""
    whose = "这几条路" if len(s.routes) > 1 else "首选"
    return f"{'合掉的也算，已经够多了' if all(s.forge.got[p] for p in parts) else f'{whose}用不上几个'}，后面还会再掉"


def wanted_parts(s: Scene) -> list[tuple[str, str, tuple[Route, ...]]]:
    """[(散件, 拿它合什么, 哪几条路要)]：最想要的在前，消化不了的不算（forge.py）。拿了马上合得出的说合哪件，合不出的说最值的那件。"""
    return [(w.part, w.item, s.wanting(w.item)) for w in s.forge.wants if w.item and w.part not in s.forge.poor] if s.routes else []


def wanted_heroes(s: Scene) -> list[str]:
    """最缺的英雄：首选的主 C、主要英雄在前，然后是几条路都用得上的四费五费。凑够了的、还没解锁的不算。多半定下来以后，只算首选。"""
    score: Counter[str] = Counter()
    for k, route in enumerate(s.routes[:1] if s.at >= SETTLED else s.routes):
        needs = {key.key.unit: (key.key.need, key.key.weight) for key in route.keys}
        for unit in route.comp.units:
            need, weight = needs.get(unit, (PAIR if s.planner.snap.unit_cost(unit) >= DEAR else 0, 0.5))
            if s.have(unit) < need and unit in s.planner.snap.units and unit not in s.hand.sealed:
                score[unit] += (weight + (unit in s.planner.main(route.comp))) * (2 if k == 0 else 1)
    return [u for u, _ in sorted(score.items(), key=lambda x: (-x[1], x[0]))]


def unlocking(s: Scene) -> Iterator[Tip]:
    """主要英雄还没解锁：条件、现在凑到多少，备战席上和商店里谁凑得上。首选的都说，别的路要的，手里的人够凑齐了才说。最多说 LOCKED 个。"""
    level, snap = s.now.level or 0, s.planner.snap
    locked = [u for r in s.routes for u in s.planner.locked(r.comp) if u in s.hand.sealed and u in s.planner.main(r.comp) and level >= snap.units[u].unlock_level - LEVEL_SOON]
    told = 0
    for unit in dict.fromkeys(locked):
        info, counted = snap.units[unit], progress(s, snap.units[unit].unlock)
        others = () if unit in s.planner.main(s.routes[0].comp) else tuple(r for r in s.routes if unit in s.planner.main(r.comp))
        if told == LOCKED or (others and (counted is None or counted[1] < counted[2])):
            continue
        others = () if any(s.name(unit) in s.titles[r.comp.id] for r in others) else others          # “薇恩那条”要薇恩，不用说
        mine = wanted(info, sorted(held(s.hand) - (set() if counted is None else set(s.now.board))), snap)
        shop = wanted(info, [u for u in dict.fromkeys(s.now.shop) if u and u not in held(s.hand)], snap)
        text = f"{s.name(unit)}还没解锁" + (f"（{s.called(others)}要）" if others else "") + f"：{unlock_text(snap, unit).rstrip('。')}"
        text += "" if counted is None else f"，场上现在 {counted[0]}"
        text += (f"；{'手里' if counted is None else '备战席上'}能凑的有 {s.names(mine)}" if mine else "") + (f"；商店里有 {s.names(shop)}" if shop else "")
        told += 1
        yield Tip("解锁", f"{text}。最好赶在 {round_text((s.at[0], CREEPS))}", units=(unit, *mine, *shop))


def widening(s: Scene) -> Iterator[Tip]:
    """临时换谁能凑齐羁绊、解锁史密奇。和别的解锁一样，要解锁的人放在第一个。"""
    if s.nine:
        yield Tip("解锁", s.nine.text, units=(SMEECH, *s.nine.units))


def progress(s: Scene, condition: str) -> tuple[int, int, int] | None:
    """解锁条件要的是几个不同的人、加起来几颗星时，(场上现在凑到多少, 加上备战席上的有多少, 要多少)。别的条件数不出来，是 None。"""
    found = COUNTED.match(condition)
    if not found:
        return None
    snap, named = s.planner.snap, set(re.findall("【(.+?)】", found[3]))

    def count(units: Iterable[str]) -> int:
        mine = {u for u in units if u in snap.units and named & {snap.name(t) for t in snap.units[u].traits}}
        return len(mine) if found[2].startswith("个") else sum(star_guess(max(1, s.have(u))) for u in mine)

    return count(s.now.board), count({*s.now.board, *held(s.hand)}), int(found[1])


def swapping(s: Scene) -> Iterator[Tip]:
    """刚解锁了的：场上只为凑它的条件、首选又用不上的，可以换下来了。手里最能打的一套里还有他的，先不说。"""
    if not s.routes:
        return
    snap, pick = s.planner.snap, s.routes[0]
    staying = {*pick.comp.units, *fillers(s.planner, s.hand, pick.comp)}
    for unit in s.now.opened:
        if unit in s.planner.main(pick.comp):
            passing = [u for u in wanted(snap.units[unit], s.now.board, snap) if u not in staying and not (s.stand and u in s.stand.units)]
            if passing:
                yield Tip("换下", f"{s.name(unit)}解锁了，场上的 {s.names(passing)} 首选用不上，可以换下来", units=(unit, *passing))


def crafting(s: Scene) -> Iterator[Tip]:
    """装备栏里合得出的，哪几件值得合、先给谁带。"""
    made, streak = s.crafts, s.now.streak
    if not made:
        return
    text = "能合 " + "、".join(_craft(s, w) for w in made)
    solid = [w for w in made if w.fits >= SURE]
    if len(solid) < len(made):
        text += f"。路还没定，{f'先合 {s.name(solid[0].item)}' if solid else '不缺战力就先等等'}"
    if streak >= HOT:
        text = f"连赢 {streak} 回合，" + text
        if s.at[1] not in (CAROUSEL, CREEPS):            # 选秀不打，打野怪不算连胜
            text += f"。这回合再赢，下回合多拿 {streak_gold(streak + 1)} 块"
    yield Tip("合装备", text, items=tuple(w.item for w in made))


def _craft(s: Scene, w: Worth) -> str:
    """一件装备：为什么合它，给谁带，合了哪条路用不上。"""
    users = s.wanting(w.item)
    final = next((n.unit for r in users for n in s.planner.needs(r.comp) if n.item == w.item and n.unit), "")
    who = bearer(s, w.item, final)
    lost = tuple(r for r in s.routes if s.forge.use(r.comp, w.item) < HARDLY) if w.fits < SURE else ()
    said = [f"还没有{w.lacks}" if w.lacks else f"{s.called(users)}要" if users else "", f"{'' if who == final else '先'}给 {s.name(who)} 带" if who else "",
            f"{s.called(lost)}用不上" if lost and len(lost) < len(s.routes) else ""]
    return s.name(w.item) + (f"（{'，'.join(filter(None, said))}）" if any(said) else "")


def lacking(s: Scene) -> Iterator[Tip]:
    """走这些路的人大多带一件破甲（破魔抗）、重伤，还没有、装备栏里也合不出的：差什么散件。三种都只要一件。"""
    if not s.routes or s.at < NAG:
        return
    found = [(effect, *s.forge.short(effect)) for effect in s.forge.missing if s.at >= NAGS.get(effect, NAG)]
    found = [x for x in found if x[2] and (len(x[2]) == 1 or s.at >= SETTLED)]            # 合得出的 crafting 会说；还差两个散件的，晚一点再说
    if found:
        yield Tip("缺", "；".join(f"还没有{effect}：{'再来' if len(lack) == 1 else '差'} {s.names(lack)} 就能合 {s.name(item)}{_clash(s, item, lack)}" for effect, item, lack in found),
                  items=tuple(item for _, item, _ in found))


def _clash(s: Scene, item: str, lack: Iterable[str]) -> str:
    """装备栏里那个散件，叫人合的那几件也要用：写出来，合了那件就不止差这些了。"""
    parts = lambda i: Counter(s.planner.snap.items[i].composition)  # noqa: E731
    left = s.loose - sum((parts(w.item) for w in s.crafts), Counter())
    short = parts(item) - Counter(lack) - left
    return f"（和 {s.names(w.item for w in s.crafts if parts(w.item) & short)} 抢 {s.names(short)}）" if short else ""


def bearer(s: Scene, item: str, final: str = "") -> str:
    """场上谁先带这件：最后就归他带的（final）在场上就给他，不在就给临时主 C、主坦里平时也带它的，再是平时最常带它的。
    该换下去的不算；都不常带是空。"""
    snap, on = s.planner.snap, s.stand.units if s.stand else s.now.board
    if final in on:
        return final
    often = {u: snap.unit_stats[u].items.index(item) for u in on if u in snap.unit_stats and item in snap.unit_stats[u].items}
    if leads := [u for u in (s.stand.carry, s.stand.tank) if u in often] if s.stand else []:
        return min(leads, key=often.__getitem__)
    usual = snap.item_stats[item].units if item in snap.item_stats else ()
    return next((u for u in usual if u in on), min(often, key=often.__getitem__, default=""))


def wearing(s: Scene) -> Iterator[Tip]:
    """装备栏里的神器、光明装备、纹章给谁带。"""
    for item, unit, text in gear.wear(s) if s.routes else ():
        yield Tip("给谁带", text, units=(unit,) if unit else (), items=(item,))


def scouting(s: Scene) -> Iterator[Tip]:
    """快定阵了，最近没怎么看过别人的：看一圈首选的主 C、主坦有没有人在用。"""
    if not s.routes or s.rivals.fresh >= ENOUGH:
        return
    pick = s.routes[0]
    leads, since = contested_units(s.planner, pick), LOCK[pick.level][0]
    if not leads or abs(position(round_text(s.at)) - position(round_text(since))) > AROUND:
        return
    using, fresh, seen = f"{s.names(leads)} 有没有人在用", s.rivals.fresh, len(s.rivals.guesses)
    if fresh:
        text = f"{'只有' if seen > fresh else '只看过'} {fresh} 家{'是最近看的' if seen > fresh else ''}，再点几个头像看看"
    else:
        text = f"有几回合没看别人了，再点几个头像看看：{using}" if seen else f"点右边的头像看一圈别人：{using}，看过的会自己记下来"
    yield Tip("同行", text + ("。追三星的最怕有人抢" if side(s.planner, pick.comp) == REROLL else ""), units=leads)


def contested_units(planner: Planner, route: Route) -> tuple[str, ...]:
    """这条路最怕被抢的：关键牌里的主 C、主坦。"""
    tank, keys = planner.tank(route.comp), [k.key for k in route.keys]
    return tuple(k.unit for k in keys if k.weight > 1 or k.unit == tank)


RULES = (buying, swapping, unlocking, widening, wishes, crafting, lacking, wearing, scouting)      # 急的在前


def tips(scene: Scene) -> tuple[Tip, ...]:
    """现在该说的，急的在前。"""
    return tuple(t for rule in RULES for t in rule(scene))[:MOST]


# ---- 打完野怪：留还是换 ----------------------------------------------------------


@dataclass(frozen=True)
class Weighing:
    """留和换并排比的一条路。"""

    route: Route
    items: tuple[str, ...]        # 核心装备：合好的和现在能合的
    stay: tuple[str, ...]         # 场上留得下哪几个
    on: int                       # 场上一共几个
    carry: str = ""               # 主 C；不用追的是空
    have: int = 0
    need: int = 0
    chance: float | None = None   # 照平时搜的次数，主 C 凑得齐的机会
    latest: Round = (9, 9)        # 最晚哪回合转
    sealed: tuple[str, ...] = ()  # 主要英雄里还没解锁的


def weighing(s: Scene) -> tuple[Weighing, ...]:
    """打完野怪以后的几-1：每条路比四样，能合的核心装备、场上留得下几个、主 C 还差几张、来不来得及。别的回合是空。"""
    if s.at[1] != 1 or s.at[0] < 2:
        return ()
    out = []
    for route, plan in zip(s.routes, s.plans):
        key = s.planner.carry(route.comp)
        state = next((k for k in route.keys if key and k.key.unit == key.unit), None)
        out.append(Weighing(
            route, tuple(dict.fromkeys(n.item for n in plan.got if n.core or n.key)),
            tuple(u for u in s.now.board if u in route.comp.units), len(s.now.board),
            latest=OPEN[route.level][1], sealed=tuple(u for u in s.planner.main(route.comp) if u in s.hand.sealed),
        ))
        if key and state:
            out[-1] = replace(out[-1], carry=key.unit, have=s.have(key.unit), need=key.need, chance=state.chance)
    return tuple(out)
