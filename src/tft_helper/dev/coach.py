"""看着一局打，随时说得出现在列哪三条路、首选哪条、为什么换、该提醒什么（开发者功能）。

读数一条条喂进来（feed），要看的时候 look(t)：手里有什么照现在为止的读数算（vod/now.py），别人在用谁照看过的棋盘算（rivals.py），
三条路照选路的算法排（follow.py）；升不升级、搜不搜在 economy.py，场上怎么摆在 lineup.py，海克斯选哪张在 picks.py，别的提醒在 tips.py。
升级、搜牌和场上换谁，一回合里照刚才说的，差一点不改口（economy.py、lineup.py 里写着差多少）。别的不记得上一次的样子，这里管“和上一次比”：

- 首选不能喊来喊去：新的那条要比原来的高出 MARGIN 分才换，这一局每换过一次再多要 GROW 分；一回合最多换一次。
  刚拿到指路的纹章、原来那条已经来不及了的例外；
- 只在新的一回合、来了四费五费、凑出两星、选完海克斯、拿到指路的纹章和神器、看到有人在抢时看要不要换。买了便宜牌、掉了散件不看；
  场上换了谁，等这回合打完再看：搜牌的时候场上换来换去，还没定；
- 已经列着的路，别的要高出 STAY 分才顶得掉；
- 过了最晚的回合只列已经在走的。看到过一次在走就一直算，不会因为场上换了两个人又说来不及；
- 换了就写一句为什么：哪一样东西让新的那条追上来的。

不联网、不碰界面，也不管画面怎么来：小窗里是现截的（watch.py），考试时是录像里认好的（vod/asif.py）。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Collection, NamedTuple

from tft_helper.data.models import Comp
from tft_helper.dev.collab import Met
from tft_helper.dev.economy import Spend, spend
from tft_helper.dev.follow import ARTIFACTS, LATE, OPEN, Line, best, chances, follow, going_on, held, in_time, lean, lines, points, same_line, side, telling
from tft_helper.dev.guests import Guests
from tft_helper.dev.lineup import Lineup, Stand
from tft_helper.dev.picks import Choice, Picks
from tft_helper.dev.rivals import Rivals, Scouting
from tft_helper.dev.routes import Advice, Hand, Planner, Round, Route, round_text
from tft_helper.dev.smeech import Smeech
from tft_helper.dev.tips import DEAR, Scene, Tip, Weighing, closed, keeping, tips, weighing
from tft_helper.vod.board import TraitTable
from tft_helper.vod.game import star_guess
from tft_helper.vod.now import KEPT, Now, now, this_game
from tft_helper.vod.reader import Reading

MARGIN = 1.5                  # 换首选：别的路要比原来的首选高出这么多分
GROW = 0.5                    # 这一局每换过一次首选，再换就要多高出这么多分
STAY = 1.0                    # 列着的三条：别的路要高出这么多分才换掉一条
FROM = (2, 1)                 # 从这回合开始排路：第一阶段手里还没什么
PAID = 4.0                    # 秒：回合开始这么久以后，工资、血量都换过来了，这时说的升级、搜牌才算数，后面照着它不改口
KEEP = 4000                   # 攒了这么多条读数，就把前面几局的扔掉


@dataclass(frozen=True)
class View:
    """小窗要显示的。"""

    now: Now | None = None
    routes: tuple[Route, ...] = ()               # 首选在最前
    why: str = ""                                # 为什么首选它；刚换过的写为什么换
    since: str = ""                              # 首选从哪回合起是它
    tips: tuple[Tip, ...] = ()
    weighing: tuple[Weighing, ...] = ()          # 打完野怪的回合：几条路并排比
    late: tuple[Comp, ...] = ()                  # 主要英雄再也解锁不了、所以没列的
    spend: Spend | None = None                   # 这回合升不升级、搜不搜、留几块
    stand: Stand | None = None                   # 场上怎么摆
    guests: tuple[Tip, ...] = ()                 # 打开了选项才有：怎么开史密奇、怎么吃合奏
    choice: Choice | None = None                 # 正在三选一：每张好在哪，选哪张
    rivals: Rivals = field(default_factory=Rivals)

    @property
    def pick(self) -> Route | None:
        return self.routes[0] if self.routes else None


@dataclass(frozen=True)
class Seen:
    """这一刻看到的，和照它给每条路打的分。只看读数，不管上一次说过什么。"""

    now: Now | None = None
    found: tuple[Line, ...] | None = None        # 还没到排路的时候是 None
    late: tuple[Comp, ...] = ()
    rivals: Rivals = field(default_factory=Rivals)


class Cue(NamedTuple):
    """值得再看一眼要不要换首选的局面：这些没变，就只是掉了散件、买了便宜牌，或者场上还在换来换去。"""

    now: Round
    stars: frozenset[tuple[str, int]]            # 凑出两星、三星的
    dear: frozenset[str]                         # 手里的四费五费
    led: frozenset[str]                          # 指路的纹章、海克斯
    augments: frozenset[str]                     # 选了的海克斯
    crowded: frozenset[str]                      # 有人抢的关键牌
    special: frozenset[str]                      # 神器、光明装备


class Coach:
    def __init__(self, planner: Planner, *, margin: float = MARGIN, stay: float = STAY, grow: float = GROW, kept: int = KEPT) -> None:
        self._use(planner)
        self.margin, self.stay, self.grow, self.kept = margin, stay, grow, kept
        self.met: Met | None = None             # 另外推荐开史密奇、吃合奏的时候，购买框里见过的合奏；没打开是 None
        self.readings: list[Reading] = []
        self._began: float | None = None         # 这一局从第几秒开始的
        self._forget()

    def _use(self, planner: Planner) -> None:
        self.planner, self.table = planner, TraitTable.from_snapshot(planner.snap, quick=True)
        self.lineup, self.picks, self.scouting = Lineup(planner, self.table, planner.pairs), Picks(planner), Scouting(planner, self.table)
        self.smeech, self.guests = Smeech(planner), Guests(planner, self.table.starred)

    def _forget(self) -> None:
        """新的一局。"""
        self._pick: Comp | None = None
        self._switched = 0                       # 换过几次首选
        self._switched_at: Round | None = None   # 上一次是哪回合换的
        self._listed: tuple[Comp, ...] = ()      # 上一次列着的
        self.going: set[str] = set()             # 过了最晚的回合时看到已经在走的阵容
        self._hand: Hand | None = None           # 首选上一次真排第一时手里有什么：和它比，才说得出别的路凭什么追上来
        self.cue: Cue | None = None              # 上一次看要不要换首选时的局面
        self._spent: tuple[tuple[Round, str], Spend] | None = None       # 这回合刚才说的升级、搜牌：((哪回合, 首选), 怎么花)
        self.lineup.forget()
        self.guests.forget()
        self._why = self._since = ""

    def renew(self, planner: Planner) -> None:
        """数据更新了（每小时一次）：这一局接着看，只换数据。"""
        self._use(planner)
        comps = {c.id: c for c in planner.comps}
        self._pick = comps.get(self._pick.id) if self._pick else None
        self._listed = tuple(comps[c.id] for c in self._listed if c.id in comps)

    def feed(self, reading: Reading) -> None:
        self.readings.append(reading)

    def look(self, t: float, quiet: bool = False) -> View:
        """第 t 秒时该显示什么。quiet：一直在看，自己的购买框很久没再出现（见 vod/now.py）。"""
        return self.think(self.see(t, quiet))

    def see(self, t: float, quiet: bool = False) -> Seen:
        """第 t 秒时的局面，照它给每条路打分。"""
        if len(self.readings) > KEEP:
            self.readings = this_game(self.readings, t) or self.readings[-KEEP // 2:]
        found = now(self.readings, self.planner.snap, self.table, t, self.kept, quiet)
        if found is None or found.over or found.hand.now < FROM:
            return Seen(found)
        rivals = self.scouting.look(found.foes, found.level or len(found.board), found.stage, found.rounds, found.hand.copies)
        found = replace(found, hand=replace(found.hand, rivals=rivals.count))
        hand, comps = found.hand, self.planner.within(found.hand)
        late = tuple(c for c in comps if any(u in hand.sealed and closed(self.planner, u, hand.now) for u in self.planner.main(c)))
        return Seen(found, tuple(lines(self.planner, hand, [c for c in comps if c not in late])), late, rivals)

    def think(self, seen: Seen, talk: bool = True) -> View:
        """和上一次比：首选换不换，该提醒什么。talk：要不要写提醒（考试时只数首选换几次，写提醒最费时间）。"""
        began = seen.now.rounds[0].t0 if seen.now else None
        if began != self._began:                                 # 打完了先不忘：看错了、其实还没打完的，接着看
            self._forget()
            self._began = began
        if seen.found is None:
            return View(seen.now)
        hand, cue = seen.now.hand, _cue(self.planner, seen.now.hand)
        quiet, self.cue = cue == self.cue or hand.now == self._switched_at, cue      # quiet：没发生值得换路的事，或者这回合已经换过了
        hold = math.inf if quiet else self._more
        stay = [(c, hold if self._pick and same_line(c, self._pick) else self.stay) for c in self._listed]
        self.going |= {c.id for c in self.planner.within(hand) if hand.now > OPEN[self.planner.level(c)][1] and going_on(self.planner, hand, c)}
        advice = follow(self.planner, hand, seen.found, stay, self.going)
        pick = self._choose(advice, hand, quiet)
        routes = tuple(sorted(advice.routes, key=lambda r: r is not pick))
        self._listed = tuple(r.comp for r in routes)
        if not talk:
            return View(seen.now, routes, self._why, self._since, late=seen.late, rivals=seen.rivals)
        likely, more = chances(advice.ranked), self.met is not None
        data = self.guests.meet(seen.now, self.met) if more else self.planner
        if data is not self.lineup.planner:
            self.lineup.use(data)
        scene = Scene(self.planner, seen.now, routes, seen.rivals, chances=likely)
        of = hand.now, pick.comp.id if pick else ""
        money = spend(scene, self.lineup.more(seen.now, routes, likely), self._spent[1] if self._spent and self._spent[0] == of else None)
        if money and seen.now.t - seen.now.since >= PAID:
            self._spent = of, money
        stand = self.lineup.look(seen.now, routes, bool(money and money.up), likely)                     # 该升级的，照升完以后的位置摆
        nine = (self.guests.nine if more else self.smeech.look)(seen.now, routes, stand)
        if stand and nine and nine.ready:                                                                # 正等着解锁史密奇：先别换人
            stand = replace(stand, units=seen.now.board, swap=None, no="", heirs=(), better=())
        if more:
            stand = self.guests.hold(seen.now, stand, nine)
        scene = replace(scene, stand=stand, nine=nine if not more or nine and nine.ready else None)      # 怎么解锁，打开了选项的在另外那几句里说
        if stand:
            scene = replace(scene, stand=stand.hold(keeping(scene)))
        guests = self.guests.rows(scene, nine, self.lineup) if more else ()
        return View(seen.now, routes, self._why, self._since, tips(scene), weighing(scene), seen.late, money, scene.stand, guests, self.picks.look(scene), seen.rivals)

    # ---- 首选 ----

    @property
    def _more(self) -> float:
        """现在换首选要高出几分。"""
        return self.margin + self.grow * self._switched

    def _choose(self, advice: Advice, hand: Hand, quiet: bool) -> Route | None:
        new, old = advice.pick, next((r for r in advice.routes if self._pick and same_line(r.comp, self._pick)), None)
        if new is None:
            return old
        first = False                            # 原来的首选现在也排第一
        if old is not None and not (hand.led & set(new.comp.name_ids) and not self._hand_led(new)):
            new = best(advice.routes)            # 早就被指着的那条不再提到最前，和别的一样看高出几分
            first = new is old
            if quiet or new.score < old.score + self._more:
                new = old
        if self._pick is None or not same_line(new.comp, self._pick):
            self._why = because(self.planner, self._hand, hand, self._pick, new, self.going)
            self._since, first = round_text(hand.now), True
            if self._pick is not None:
                self._switched, self._switched_at = self._switched + 1, hand.now
        if first:
            self._hand = hand
        self._pick = new.comp
        return new

    def _hand_led(self, route: Route) -> bool:
        """原来的首选还排第一的时候，就已经指着它了。"""
        return self._hand is not None and bool(self._hand.led & set(route.comp.name_ids))


def _cue(planner: Planner, hand: Hand) -> Cue:
    copies = hand.copies or {}
    stars = frozenset((u, star_guess(n)) for u, n in copies.items() if n >= 3)
    dear = frozenset(u for u, n in copies.items() if n and planner.snap.unit_cost(u) >= DEAR)
    return Cue(hand.now, stars, dear, hand.led, hand.augments, planner.crowded(hand), frozenset(_special(planner, hand)))


def _special(planner: Planner, hand: Hand) -> list[str]:
    """手里的神器、光明装备。"""
    return [i for i, n in hand.built.items() if n and i in planner.snap.items and planner.snap.items[i].kind in ARTIFACTS]


def because(planner: Planner, before: Hand | None, hand: Hand, old: Comp | None, new: Route, going: Collection[str] = ()) -> str:
    """一句话：为什么首选它。old 是原来的首选，before 是它还排第一时手里有什么，going 是以前看到过已经在走的阵容（id）。"""
    snap = planner.snap
    gone = [u for u in planner.main(old) if u in hand.sealed and closed(planner, u, hand.now)] if old is not None else []
    if gone:
        return f"{'、'.join(map(snap.short_name, gone))} 再也解锁不了，{old.name} 不走了"
    if old is not None and old.id not in going and not in_time(planner, hand, old):
        return f"过了 {round_text(hand.now)}，{old.name} 来不及搭了"
    mine = points(planner, hand, new.comp)
    if old is not None and before is not None:
        rival, was, had = points(planner, hand, old), points(planner, before, new.comp), points(planner, before, old)
        mine = {name: (mine[name] - rival[name]) - (was[name] - had[name]) for name in mine}
    name = max(mine, key=lambda k: mine[k])
    if mine[name] <= 0:
        return "几样东西加起来它更合"
    then = before or Hand(copies={})
    fresh = [u for u in sorted(held(hand) - held(then), key=lambda u: (-snap.unit_cost(u), u)) if u in new.comp.units]
    if name == "装备":
        items = [i for i, rate in new.items if rate >= 0.3 and (old is None or i not in dict(planner.items(new.comp, then)))]
        return f"{'、'.join(map(snap.name, items or [i for i, _ in new.items]))} 正合它用" if new.items else "装备更合它用"
    if name == "关键牌":
        keys = [f"{snap.short_name(k.key.unit)} {(hand.copies or {}).get(k.key.unit, 0)} 张" for k in new.keys if (hand.copies or {}).get(k.key.unit, 0)]
        return f"关键牌到手了：{'、'.join(keys)}" if keys else "关键牌更齐"
    if name == "海克斯和纹章":
        toward = [t for t in sorted(hand.toward - then.toward) if t in new.comp.name_ids or t in {x.id for x in new.comp.traits}] or sorted(hand.toward & set(new.comp.name_ids))
        return f"海克斯、纹章指着 {'、'.join(map(snap.name, toward))}" if toward else "海克斯指着它"
    if name == "海克斯偏向":
        picked = [snap.augments[a] for a in sorted(hand.augments - then.augments or hand.augments) if a in snap.augments and lean(snap.augments[a]).value * side(planner, new.comp) > 0]
        gives = "、".join(dict.fromkeys(why for a in picked for why in lean(a).why))
        return f"选了 {'、'.join(a.name for a in picked)}{f'（{gives}）' if gives else ''}，更合{'打到后期的' if side(planner, new.comp) == LATE else '低费追三星的'}"
    if name == "神器":
        item = max(_special(planner, hand), key=lambda i: planner.lift(new.comp, i))
        who = planner.holder(new.comp, item)
        return f"有 {snap.name(item)}{f' 给 {snap.short_name(who)} 带' if who else ''}，这条路强很多"
    if name == "用不上的装备":
        fine = {i for i, _ in planner.wasted(new.comp, hand.built)}
        stuck = [i for i, _ in planner.wasted(old, hand.built) if i not in fine] if old is not None else []
        return f"合好的 {'、'.join(map(snap.name, dict.fromkeys(stuck)))} 在 {old.name} 里用不上，它用得上" if stuck else "合好的装备它都用得上"
    if name == "同行":
        taken = [k.unit for k in planner.keys(old) if k.unit in planner.crowded(hand)] if old is not None else []
        return f"{'、'.join(map(snap.short_name, taken))} 有人抢" if taken else "没什么人抢它的牌"
    if name == "解锁了":
        locked = [u for u in planner.main(old) if u in hand.sealed] if old is not None else []
        opened = [u for u in planner.main(new.comp) if u in then.sealed - hand.sealed]
        return (f"{'、'.join(map(snap.short_name, opened))} 解锁了" if opened else
                f"{'、'.join(map(snap.short_name, locked))} 还没解锁" if locked else "主要英雄已经解锁了")
    if fresh:
        return f"刚到手的 {'、'.join(map(snap.short_name, fresh[:3]))} 是它的人"
    same = telling(planner, hand, new.comp)
    return f"走这条路的人，这时手里也多是 {'、'.join(map(snap.short_name, same[:3]))}" if same else "场上这几个更像走这条路的人"
