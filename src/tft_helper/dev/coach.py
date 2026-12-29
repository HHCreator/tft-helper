"""看着一局打，随时说得出现在列哪三条路、首选哪条、为什么换、该提醒什么（开发者功能）。

读数一条条喂进来（feed），要看的时候 look(t)：手里有什么照现在为止的读数算（vod/now.py），三条路照选路的算法排（follow.py），
该提醒什么照 tips.py 的规矩。它们都不记得上一次的样子，这里只管“和上一次比”：

- 首选不能喊来喊去：新的那条要比原来的高出 MARGIN 分才换，刚拿到指路的纹章、原来那条已经来不及了的例外；
- 掉了散件、选完海克斯、买了一张便宜牌都不换首选，等到新的一回合、换了场上的人、来了四费五费、凑出两星时再看；
- 换了就写一句为什么：哪一样东西让新的那条追上来的。

不联网、不碰界面，也不管画面怎么来：小窗里是现截的（watch.py），考试时是录像里认好的（vod/asif.py）。
"""

from __future__ import annotations

from dataclasses import dataclass

from tft_helper.data.models import Comp
from tft_helper.dev.follow import follow, held, in_time, lines, points, same_line
from tft_helper.dev.routes import Advice, Hand, Planner, Route, round_text
from tft_helper.dev.tips import Scene, Tip, Weighing, closed, tips, weighing
from tft_helper.vod.board import TraitTable
from tft_helper.vod.game import position, star_guess
from tft_helper.vod.now import KEPT, Now, now, this_game
from tft_helper.vod.reader import Reading

MARGIN = 0.5                  # 换首选：别的路要比原来的首选高出这么多分
FROM = (2, 1)                 # 从这回合开始排路：第一阶段手里还没什么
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

    @property
    def pick(self) -> Route | None:
        return self.routes[0] if self.routes else None


@dataclass(frozen=True)
class Seen:
    """这一刻看到的，和照它排出来的路。只看读数，不管上一次说过什么。"""

    now: Now | None = None
    advice: Advice | None = None                 # 还没到排路的时候是 None
    late: tuple[Comp, ...] = ()


class Coach:
    def __init__(self, planner: Planner, table: TraitTable | None = None, *, margin: float = MARGIN, kept: int = KEPT) -> None:
        self.planner = planner
        self.table = table or TraitTable.from_snapshot(planner.snap)
        self.margin, self.kept = margin, kept
        self.readings: list[Reading] = []
        self._forget()

    def _forget(self) -> None:
        """新的一局。"""
        self._pick: Comp | None = None
        self._hand: Hand | None = None           # 上一次定首选时手里有什么
        self._cue: tuple | None = None           # 上一次看要不要换首选时的局面
        self._stage = ""
        self._why = self._since = ""

    def feed(self, reading: Reading) -> None:
        self.readings.append(reading)

    def look(self, t: float) -> View:
        """第 t 秒时该显示什么。"""
        return self.think(self.see(t))

    def see(self, t: float) -> Seen:
        """第 t 秒时的局面，照它排出来的三条路。"""
        if len(self.readings) > KEEP:
            self.readings = this_game(self.readings, t) or self.readings[-KEEP // 2:]
        found = now(self.readings, self.planner.snap, self.table, t, self.kept)
        if found is None or found.over or found.hand.now < FROM:
            return Seen(found)
        hand, comps = found.hand, self.planner.comps
        late = tuple(c for c in comps if any(u in hand.sealed and closed(self.planner, u, hand.now) for u in self.planner.main(c)))
        return Seen(found, follow(self.planner, hand, lines(self.planner, hand, [c for c in comps if c not in late]) if late else None), late)

    def think(self, seen: Seen) -> View:
        """和上一次比：首选换不换，该提醒什么。"""
        if seen.now is None or seen.now.over or (self._stage and position(seen.now.stage) < position(self._stage)):
            self._forget()
        self._stage = seen.now.stage if seen.now else ""
        if seen.advice is None:
            return View(seen.now)
        pick = self._choose(seen.advice, seen.now.hand)
        routes = tuple(sorted(seen.advice.routes, key=lambda r: r is not pick))
        scene = Scene(self.planner, seen.now, routes)
        return View(seen.now, routes, self._why, self._since, tips(scene), weighing(scene), seen.late)

    # ---- 首选 ----

    def _choose(self, advice: Advice, hand: Hand) -> Route | None:
        new, cue = advice.pick, _cue(hand)
        old = next((r for r in advice.routes if self._pick and same_line(r.comp, self._pick)), None)
        quiet = cue == self._cue                 # 没发生值得换路的事
        self._cue = cue
        if new is None:
            return old
        if old is not None and new is not old:
            led = bool(hand.led & set(new.comp.name_ids)) and not self._hand_led(new)
            if not led and (quiet or max(r.score for r in advice.routes) < old.score + self.margin):
                new = old
        if self._pick is None or not same_line(new.comp, self._pick):
            self._why = because(self.planner, self._hand, hand, self._pick, new)
            self._since = round_text(hand.now)
        self._pick, self._hand = new.comp, hand
        return new

    def _hand_led(self, route: Route) -> bool:
        """上一次看的时候就已经指着它了。"""
        return self._hand is not None and bool(self._hand.led & set(route.comp.name_ids))


def _cue(hand: Hand) -> tuple:
    """值得再看一眼要不要换首选的局面：这些没变，就只是掉了散件、选了海克斯、买了便宜牌。"""
    copies = hand.copies or {}
    stars = frozenset((u, star_guess(n)) for u, n in copies.items() if n >= 3)
    return hand.now, hand.on, stars, hand.led


def because(planner: Planner, before: Hand | None, hand: Hand, old: Comp | None, new: Route) -> str:
    """一句话：为什么首选它。old 是原来的首选，before 是上一次看时手里有什么。"""
    snap = planner.snap
    if old is not None and not in_time(planner, hand, old):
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
    if name == "解锁了":
        locked = [u for u in planner.main(old) if u in hand.sealed] if old is not None else []
        opened = [u for u in planner.main(new.comp) if u in then.sealed - hand.sealed]
        return (f"{'、'.join(map(snap.short_name, opened))} 解锁了" if opened else
                f"{'、'.join(map(snap.short_name, locked))} 还没解锁" if locked else "主要英雄已经解锁了")
    if fresh:
        return f"刚到手的 {'、'.join(map(snap.short_name, fresh[:3]))} 是它的人"
    return "场上这几个更像走这条路的人"
