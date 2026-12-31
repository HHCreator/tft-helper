"""拿认过的录像当正在打的对局考一遍（只离线用，不打包）：每到一个时刻只给它当时已经有的读数，看小窗那时会列哪三条路、说什么。

    python -m tft_helper.vod.asif 放读数的文件夹 [--kept 2 4] [--margin 1 1.5] [--stay 0 0.3] [--grow 0 0.5] [--trace 5] [--limit 20] [--guests]

打出来的是一张小表，一局一局的不写：

- 每个定阵点，他最后走的那条在不在前三条里、是不是首选；后面括号里是看完整局再回头算的，两个数差多少就是“只看到现在”亏了多少；
- 首选一局换几次、在哪个阶段换、换的时候发生了什么、有几次是换回刚换掉的，前三条一局换几次：喊来喊去的话没法用；
- 升不升级、搜不搜牌、手里的牌怎么组、场上换谁、最该找谁、临时主 C 主坦是谁，一局改口几次，其中几次又改回刚说过的、几次是几秒里就改回去的；
- 说出来的话他照着做的有几成，和不说的时候、随便挑的时候比；
- 明显的错：叫人合装备栏里合不出的装备，已经解锁了还说没解锁，没打完就当打完了；
- 算一次要多久。

照这张表只调和“看画面”有关的数：备战席上的留几回合（kept）、换首选要高出几分（margin）、每换过一次再多要几分（grow）、
换列着的三条要高出几分（stay）。选路的分量不在这里动（follow.WEIGHTS）。--trace 5 把首选换了 5 次以上的局每次怎么换的写出来。
--guests 打开“另外推荐开史密奇、吃合奏”再考，这几句也数改口几次。读数里没有购买框上的合奏标记，是哪几个只能从羁绊栏推。
"""

from __future__ import annotations

import argparse
import math
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from itertools import combinations
from pathlib import Path
from statistics import mean, median
from typing import Callable, Iterator, Sequence

from tft_helper.data.models import Comp
from tft_helper.dev.coach import GROW, MARGIN, STAY, Coach, Cue, Seen, View
from tft_helper.dev.collab import Met
from tft_helper.dev.follow import in_time, points, same_line
from tft_helper.dev.routes import Planner
from tft_helper.dev.tips import DEAR
from tft_helper.vod import cli
from tft_helper.vod.game import STAGE_LAG, Game, benches, stage_key
from tft_helper.vod.now import KEPT
from tft_helper.vod.reader import Reading
from tft_helper.vod.stock import Stock, stocks
from tft_helper.vod.unlock import first_seen
from tft_helper.wide import SMEECH

SPOTS = ("2-2", "2-5", "3-2", "3-5", "4-2")
SETTLE = 0.5                  # 秒：读数变了以后等这么久再算，小窗也这样（dev/watch.py）
AFTER_PICK = 2.0              # 秒：海克斯选完这么久，棋盘边上才看得到
LATE = (4, 1)                 # 从这回合起钱多、牌刷得多，买牌和前面分开数
BUYS = ("首选用得上", "别的路用得上", "只为现在能变强")       # 为什么叫人买
ENDED = 5.0                   # 秒：比真的打完早这么多就说打完了，算看错
QUICK = 5.0                   # 秒：说了还不到这么久又改回去的，人跟不上


@dataclass
class Played:
    """一局：小窗会怎么说，和后来真的怎么样。"""

    spots: dict[str, tuple[int, int | None]] = field(default_factory=dict)     # 定阵点 → (那时列的第几, 看完整局算的第几)：1 首选，2 别的，0 没列
    switches: Counter[str] = field(default_factory=Counter)      # 首选换了，是因为什么
    when: Counter[int] = field(default_factory=Counter)          # 在第几阶段换的
    back: int = 0                        # 其中换回刚换掉的那条
    log: list[str] = field(default_factory=list)                 # 每次怎么换的
    shuffles: int = 0                    # 前三条换了几次，换先后不算
    turns: Counter[str] = field(default_factory=Counter)         # 哪种话改口几次
    returns: Counter[str] = field(default_factory=Counter)       # 其中又改回刚说过的
    quick: Counter[str] = field(default_factory=Counter)         # 其中 QUICK 秒里就改回去的
    spent: list[float] = field(default_factory=list)
    said: Counter[str] = field(default_factory=Counter)          # 哪种提醒说了几件事
    done: Counter[str] = field(default_factory=Counter)          # 其中照着做的
    luck: Counter[str] = field(default_factory=Counter)          # 随便挑一件，照着做的该有几件
    others: Counter[str] = field(default_factory=Counter)        # 没说的里面，一共几件、他做了几件
    tips: int = 0                        # 一共说了几句，同一回合里同一件事算一句
    rounds: int = 0
    wrong: list[str] = field(default_factory=list)


def moments(readings: Sequence[Reading], every: float, soon: Callable[[], float] = lambda: math.inf) -> Iterator[float]:
    """小窗什么时候会重新算：读数变了，过 SETTLE 秒算一次；没有新的读数，有样东西看够了也算一次。离上一次不到 every 秒的等一等。
    soon：刚才那次算完，还在等的到第几秒就看够了（Now.soon）。"""
    due: float | None = None
    last = -math.inf                      # 上一次几点算的
    for r in [*readings, None]:
        while (when := max(soon(), last + every) if due is None else due) < (math.inf if r is None else r.t):
            yield when
            last, due = when, None
        if r is not None and due is None:
            due = max(r.t + SETTLE, last + every)


def rank(view: View, comp: Comp) -> int:
    """他最后走的在这时列的第几。"""
    if view.pick is None:
        return 0
    return 1 if same_line(view.pick.comp, comp) else 2 if any(same_line(r.comp, comp) for r in view.routes) else 0


def spot_times(game: Game) -> dict[str, float]:
    """每个定阵点几点看：回合开始、海克斯也选完了的时候。"""
    out = {}
    for r in game.rounds:
        if r.stage in SPOTS:
            chosen = [p.t1 + AFTER_PICK for p in game.picks if p.stage == r.stage and p.kind == "augment"]
            out[r.stage] = max([r.t0 + 2 * STAGE_LAG, *chosen])
    return out


def replay(readings: Sequence[Reading], coach: Coach, every: float) -> Iterator[tuple[float, Seen, float]]:
    """把读数当成现在才看到的，一条条喂。返回 (几点, 那时看到什么, 算了多久)。"""
    k, soon = 0, math.inf
    for t in moments(readings, every, lambda: soon):
        while k < len(readings) and readings[k].t <= t:
            coach.feed(readings[k])
            k += 1
        began = time.perf_counter()
        seen = coach.see(t)
        spent = time.perf_counter() - began
        soon = seen.now.soon if seen.now else math.inf
        yield t, seen, spent


def play(game: Game, held: Sequence[Stock], comp: Comp, guided: dict[str, int | None], readings: Sequence[Reading], minds: Sequence[Coach], every: float,
         full: int | None = None) -> list[Played]:
    """一局从头放到尾，minds 里每个（换首选的分寸不一样）各考一份。guided：看完整局算的，每个定阵点他最后走的排第几。
    full：前几份连提醒一起考，别的只看列哪几条、首选换几次；不给就都考。"""
    papers = [_Paper(coach, spot_times(game), full is None or k < full) for k, coach in enumerate(minds)]
    for t, seen, spent in replay(readings, minds[0], every):
        for paper in papers:
            paper.look(t, seen, spent, comp, guided)
    for paper in papers:
        if paper.full:
            _judge(paper.out, game, held, readings, paper)
    return [paper.out for paper in papers]


@dataclass(frozen=True)
class _Look:
    """某一刻小窗上写着什么。"""

    t: float
    stage: str
    crafts: tuple[str, ...]              # 说能合哪几件
    bench: tuple[str, ...]               # 那时装备栏里有什么
    wish: tuple[str, ...]                # 选秀想要哪几种散件


class _Paper:
    """一份考卷。"""

    def __init__(self, coach: Coach, wait: dict[str, float], full: bool) -> None:
        self.coach, self.wait, self.full = coach, wait, full
        self.out = Played()
        self.told: dict[tuple[str, str, str], float] = {}          # (哪种提醒, 哪回合, 说的是谁) → 几点说的
        self.whose: dict[tuple[str, str], str] = {}                # 叫人买的，(哪回合, 谁) → 为什么买：首选、别的路用得上，还是只为现在能变强
        self.locked: dict[str, tuple[str, bool]] = {}              # 说过还没解锁的英雄 → (头一次是哪回合说的, 是不是首选要的)
        self.over: list[tuple[float, str]] = []                    # 几点、哪回合说打完了
        self.looks: list[_Look] = []
        self._pick: Comp | None = None
        self._last: Comp | None = None                             # 刚换掉的那条
        self._three: tuple[Comp, ...] = ()
        self._cue: Cue | None = None
        self._words: dict[str, list[tuple[float, object]]] = {}    # 哪种话 → 最近两次几点说了什么

    def look(self, t: float, seen: Seen, spent: float, comp: Comp, guided: dict[str, int | None]) -> None:
        began = time.perf_counter()
        view = self.coach.think(seen, self.full)
        self.out.spent.append(spent + time.perf_counter() - began)
        cue, self._cue = self._cue, self.coach.cue
        if seen.now is not None and seen.now.over:
            self.over.append((t, seen.now.stage))
        if view.pick is None:
            return
        for stage in [s for s, when in self.wait.items() if t >= when]:
            self.out.spots[stage] = rank(view, comp), guided.get(stage)
            del self.wait[stage]
        three, pick = tuple(r.comp for r in view.routes), view.pick.comp
        if self._pick is not None and not same_line(self._pick, pick):
            why = _why(cue, self.coach.cue, self._pick, three, self.coach, view)
            self.out.switches[why] += 1
            self.out.when[stage_key(view.now.stage)[0]] += 1
            self.out.log.append(f"{view.now.stage} {self._pick.name} 换 {pick.name}（{why}）{_gap(self.coach.planner, view, self._pick)}")
            self.out.back += self._last is not None and same_line(self._last, pick)
            self._last = self._pick
        self.out.shuffles += bool(self._three) and any(not any(same_line(a, b) for b in self._three) for a in three)
        self._listen(t, view)
        self._pick, self._three = pick, three
        for tip in view.tips:
            for about in tip.units[:1] if tip.kind == "买" else tip.items:
                self.told.setdefault((tip.kind, view.now.stage, about), t)
                if tip.kind == "买":
                    self.whose.setdefault((view.now.stage, about), BUYS[0 if about in pick.units else 1 if any(about in c.units for c in three) else 2])
            if tip.kind == "解锁":
                self.locked.setdefault(tip.units[0], (view.now.stage, tip.units[0] in self.coach.planner.main(pick)))
            self.told.setdefault(("", view.now.stage, " ".join(tip.about)), t)
        items = {kind: tuple(i for tip in view.tips if tip.kind == kind for i in tip.items) for kind in ("合装备", "选秀")}
        self.looks.append(_Look(t, view.now.stage, items["合装备"], view.now.bench, items["选秀"]))

    def _listen(self, t: float, view: View) -> None:
        """和刚才说的不一样，就是改口。"""
        spend, stand = view.spend, view.stand
        crafts = tuple(sorted(i for tip in view.tips if tip.kind == "合装备" for i in tip.items))
        for kind, now in (("升级", spend and spend.up), ("搜牌", spend and spend.rolling), ("场上换谁", stand and stand.swap and (stand.swap.into, stand.swap.out)),
                          ("临时主 C 主坦", stand and (stand.carry, stand.tank)), ("能合什么", crafts), ("现组", stand and frozenset(stand.units)),
                          ("最该找", stand and frozenset(x.unit for x in stand.finds)), ("备战席", stand and (frozenset(stand.keep), frozenset(stand.spare))),
                          *_guests(self.coach.planner, view)):
            told = self._words.setdefault(kind, [(t, now)])
            if told[-1][1] != now:
                self.out.turns[kind] += 1
                if len(told) > 1 and told[-2][1] == now:
                    self.out.returns[kind] += 1
                    self.out.quick[kind] += t - told[-1][0] <= QUICK
                self._words[kind] = [told[-1], (t, now)]


def _guests(planner: Planner, view: View) -> Iterator[tuple[str, object]]:
    """另外推荐的那几句：合奏开不开、上谁，史密奇要哪几个，后期怎么转。留意谁跟着商店变，不算改口。"""
    if view.guests:
        smeech = planner.name(SMEECH)
        yield "合奏", next((x.text.split("留意")[0] for x in view.guests if x.kind not in (smeech, "后期")), "")
        yield smeech, next((frozenset(x.units) for x in view.guests if x.kind == smeech), None)
        yield "后期", tuple(x.text.split("。")[0] for x in view.guests if x.kind == "后期")


def _why(before: Cue | None, after: Cue | None, old: Comp, three: Sequence[Comp], coach: Coach, view: View) -> str:
    """首选换了的这一刻，局面里什么变了。old 是原来的首选，three 是现在列着的。"""
    if before is None or after is None:
        return "别的"
    if not any(same_line(old, c) for c in three):
        return "原来那条挤下去了" if old.id in coach.going or in_time(coach.planner, view.now.hand, old) else "原来那条来不及了"
    changed = [name for name, a, b in zip(("新的一回合", "凑出两星", "四费五费", "纹章", "选完海克斯", "有人抢", "神器"), before, after) if a != b]
    return changed[-1] if changed else "别的"


def _gap(planner: Planner, view: View, old: Comp) -> str:
    """新的首选比原来那条高几分，差在哪两样上。"""
    now, was = (points(planner, view.now.hand, c) for c in (view.pick.comp, old))
    more = sorted(((now[k] - was[k], k) for k in now if now[k] != was[k]), key=lambda x: -abs(x[0]))
    return f"高 {sum(now.values()) - sum(was.values()):.1f} 分" + (f"：{'、'.join(f'{k} {x:+.1f}' for x, k in more[:3])}" if more else "")


def _choices(planner: Planner, bench: Sequence[str]) -> int:
    """装备栏里的散件一共合得出几种装备。"""
    items = planner.snap.items
    pairs = {tuple(sorted(p)) for p in combinations([i for i in bench if i in items and items[i].kind == "component"], 2)}
    return len(pairs & {tuple(sorted(i.composition)) for i in items.values() if len(i.composition) == 2})


def _judge(out: Played, game: Game, held: Sequence[Stock], readings: Sequence[Reading], paper: _Paper) -> None:
    """说了的他做了没有。没说的四费五费他买不买，也数出来比。"""
    snap, order = paper.coach.planner.snap, {r.stage: k for k, r in enumerate(game.rounds)}
    bench = benches(readings, game.t1)
    out.rounds = len({look.stage for look in paper.looks})
    out.tips = sum(kind == "" for kind, _, _ in paper.told)
    for (kind, stage, about), t in paper.told.items():
        if stage not in order:
            continue
        if kind == "买":
            r = game.rounds[order[stage]]
            which = paper.whose[stage, about] + ("早" if r.key < LATE else "晚")
            out.said[which] += 1
            out.done[which] += any(e.unit == about and e.t >= t - 1 for e in r.bought)
        elif kind == "合装备":                       # 看完整局再看，那一刻装备栏里是不是真有这两个散件
            there = next((Counter(span.value) for span in reversed(bench) if span.t0 <= t), Counter())
            if Counter(snap.items[about].composition) - there:
                out.wrong.append(f"{stage} 合 {snap.name(about)}")
    for r in game.rounds:
        for e in r.items:
            if e.kind != "craft":
                continue
            # 合之前最后一眼看到的，那时两个散件都还在装备栏里：拖着散件的时候也算一次，那一次已经不写了
            look = next((x for x in reversed(paper.looks) if x.t <= e.t and not Counter(snap.items[e.item].composition) - Counter(x.bench)), None)
            if look is None or not look.crafts:
                out.others["没说就合的"] += 1
                continue
            out.said["合装备"] += 1
            out.done["合装备"] += e.item in look.crafts
            out.luck["合装备"] += min(1.0, len(look.crafts) / max(1, _choices(paper.coach.planner, look.bench)))
        for u in {u for o in r.offers for u in o.units if u and snap.unit_cost(u) >= DEAR}:
            if ("买", r.stage, u) not in paper.told and r.key >= (2, 1):
                when = "早" if r.key < LATE else "晚"
                out.others["见到" + when] += 1
                out.others["买了" + when] += any(e.unit == u for e in r.bought)
    first = first_seen(game)
    for u in {u for c in paper.coach.planner.comps for u in paper.coach.planner.main(c) if snap.units[u].unlockable}:
        if u not in paper.locked:
            out.others["没说解锁"] += 1
            out.others["也解锁了"] += u in first
            continue
        stage, mine = paper.locked[u]
        if first.get(u, math.inf) < order.get(stage, 0):            # 说之前就解锁了
            out.wrong.append(f"{stage} {snap.short_name(u)}还没解锁")
            continue
        which = "解锁首选" if mine else "解锁别的路"
        out.said[which] += 1
        out.done[which] += u in first
    early = [stage for t, stage in paper.over if t < game.t1 - ENDED]
    out.wrong += [f"{stage} 就说打完了" for stage in dict.fromkeys(early)]
    for a in (2, 3, 4):
        k = order.get(f"{a}-5")
        got = {i for i in held[k].coming if snap.items[i].kind == "component"} if k is not None else set()
        wish = next((x.wish for x in reversed(paper.looks) if x.stage in (f"{a}-3", f"{a}-4") and x.wish), ())
        if got and wish:
            out.said["选秀"] += 1
            out.done["选秀"] += bool(got & set(wish))


# ---- 一批 ----------------------------------------------------------------------


def table(found: Sequence[Played], words: str, short: bool = False) -> list[str]:
    """一批的小表。short：只写合起来中几成、换得勤不勤。"""
    def share(hits: int, total: int) -> str:
        return f"{hits / total:.0%}（{hits}/{total}）" if total else "没有"

    out = [f"== {words}：{len(found)} 局"]
    sums = Counter()
    for stage in SPOTS:
        rows = [p.spots[stage] for p in found if stage in p.spots and p.spots[stage][1] is not None]
        if not rows:
            continue
        n, live, full = len(rows), [a for a, _ in rows], [b for _, b in rows]
        for name, value in (("n", n), ("live", sum(map(bool, live))), ("full", sum(map(bool, full))), ("live1", live.count(1)), ("full1", full.count(1))):
            sums[name] += value
        if not short:
            out.append(f"  {stage} 前三 {share(sum(map(bool, live)), n)}，看完整局的 {share(sum(map(bool, full)), n)}；首选 {live.count(1) / n:.0%}，看完整局的 {full.count(1) / n:.0%}")
    if sums["n"]:
        n = sums["n"]
        out.append(f"  合起来 前三 {share(sums['live'], n)}，看完整局的 {share(sums['full'], n)}，差 {(sums['live'] - sums['full']) / n * 100:+.1f} 个百分点；"
                   f"首选 {sums['live1'] / n:.0%}，看完整局的 {sums['full1'] / n:.0%}")
    switches = [p.switches.total() for p in found]
    if switches:
        why, when = (sum((getattr(p, name) for p in found), Counter()) for name in ("switches", "when"))
        out.append(f"  首选一局换 {mean(switches):.1f} 次，最多 {max(switches)} 次，5 次以内的 {share(sum(s <= 5 for s in switches), len(switches))}；"
                   + "、".join(f"{name} {n}" for name, n in why.most_common()) + f"；换回刚换掉的 {sum(p.back for p in found)}；"
                   + "、".join(f"{a} 阶段 {n}" for a, n in sorted(when.items())))
        out.append(f"  前三条一局换 {mean(p.shuffles for p in found):.1f} 次")
    if short:
        return out
    out[-1] += f"；一回合说 {sum(p.tips for p in found) / max(1, sum(p.rounds for p in found)):.1f} 句"
    turns, returns, quick = (sum((getattr(p, name) for p in found), Counter()) for name in ("turns", "returns", "quick"))
    out.append(f"  一局改口几次（又改回刚说过的，{QUICK:.0f} 秒里就改回去的）："
               + "，".join(f"{kind} {n / len(found):.1f}（{returns[kind] / len(found):.1f}，{quick[kind] / len(found):.1f}）" for kind, n in turns.items()))
    said, done, luck, others = (sum((getattr(p, name) for p in found), Counter()) for name in ("said", "done", "luck", "others"))
    for when, words in (("早", "二、三阶段"), ("晚", "四阶段起")):
        out.append(f"  “买”（{words}）他买了：" + "，".join(f"{why}的 {share(done[why + when], said[why + when])}" for why in BUYS)
                   + f"；没提醒的四费五费 {share(others['买了' + when], others['见到' + when])}")
    for kind, what, against in (
        ("合装备", "“合装备”他在装备栏里合了 {n} 件时小窗写着，在里面的", f"随便猜大约 {luck['合装备'] / max(1, said['合装备']):.0%}；小窗没写时合的 {others['没说就合的']} 件"),
        ("选秀", "“选秀”列了 {n} 次，他拿的在里面的", "列三种散件，随便猜大约三成半"),
        ("解锁首选", "“解锁”首选要的说过 {n} 个，他后来解锁了的", f"没说的 {share(others['也解锁了'], others['没说解锁'])}"),
        ("解锁别的路", "“解锁”别的路要的说过 {n} 个，他后来解锁了的", "没说的同上"),
    ):
        if said[kind]:
            out.append(f"  {what.format(n=said[kind])} {share(done[kind], said[kind])}；{against}")
    wrong = [x for p in found for x in p.wrong]
    out.append(f"  明显的错 {len(wrong)} 处" + ("：" + "、".join(wrong[:12]) if wrong else ""))
    spent = [x for p in found for x in p.spent]
    if spent:
        out.append(f"  算一次平均 {mean(spent) * 1000:.0f} 毫秒，中间数 {median(spent) * 1000:.0f}，最慢 {max(spent) * 1000:.0f}；一局算 {len(spent) / len(found):.0f} 次")
    return out


def exam(session: cli.Session, paths: Sequence[Path], crowd: Callable[[Planner], dict[str, Coach]], every: float = 1.0, limit: int = 0) -> tuple[dict[str, list[Played]], int]:
    """({叫什么: 每局考得怎么样}, 跳过几局)。crowd 每局重新给一批 Coach；kept 一样的一起考，局面只用看一遍。第一种连提醒一起考。"""
    planner, options = session.planner(), cli.build_parser().parse_args(["-"])
    found: dict[str, list[Played]] = {name: [] for name in crowd(planner)}
    count = skipped = 0
    paths = [x for x in cli.expand(paths) if cli.saved_of(x, options).is_file()]
    for tape in cli.tapes(session, paths, options, cli.names_of(paths), []):
        for game, d in zip(*cli.games_of(session, tape)):
            comp = planner.snap.comp(d.comp) if d.comp else None
            if comp is None or d.old or d.half or (limit and count >= limit):
                skipped += 1
                continue
            guided = {x.stage: x.guided for x in (*d.early, *d.points)}
            mine = sorted((r for r in tape.readings if game.t0 - 1 <= r.t <= game.t1), key=lambda r: r.t)
            held, minds = stocks(game, planner.snap), crowd(planner)
            first = next(iter(minds))
            for kept in dict.fromkeys(c.kept for c in minds.values()):
                same = {name: c for name, c in minds.items() if c.kept == kept}
                for name, played in zip(same, play(game, held, comp, guided, mine, list(same.values()), every, full=int(first in same))):
                    found[name].append(played)
            count += 1
            print(f"考了 {count} 局…", file=sys.stderr, flush=True)
    return found, skipped


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser(prog="asif", description="拿认过的录像当正在打的对局，考一遍小窗的实时建议")
    p.add_argument("video", type=Path, nargs="+", metavar="读数", help="放录像读数（.readings.jsonl）的文件夹，或者一个个文件")
    p.add_argument("--kept", type=int, nargs="+", default=[KEPT], help=f"备战席上的留几回合（默认 {KEPT}），可以写几个一起比")
    p.add_argument("--margin", type=float, nargs="+", default=[MARGIN], help=f"换首选要高出几分（默认 {MARGIN}），可以写几个一起比")
    p.add_argument("--stay", type=float, nargs="+", default=[STAY], help=f"换列着的三条要高出几分（默认 {STAY}），可以写几个一起比")
    p.add_argument("--grow", type=float, nargs="+", default=[GROW], help=f"每换过一次首选，再换多要几分（默认 {GROW}），可以写几个一起比")
    p.add_argument("--trace", type=int, default=0, metavar="几次", help="首选换了这么多次以上的局，把每次怎么换的写出来（只写第一种）")
    p.add_argument("--every", type=float, default=1.0, metavar="秒", help="最快隔多少秒算一次（默认 1）")
    p.add_argument("--limit", type=int, default=0, metavar="几局", help="只考前面几局")
    p.add_argument("--guests", action="store_true", help="打开“另外推荐开史密奇、吃合奏”再考")
    args = p.parse_args(argv)

    def crowd(planner: Planner) -> dict[str, Coach]:
        minds = {f"备战席留 {kept} 回合，换首选高出 {margin} 分（每换一次加 {grow}），换列着的高出 {stay} 分": Coach(planner, margin=margin, stay=stay, grow=grow, kept=kept)
                 for kept in args.kept for margin in args.margin for grow in args.grow for stay in args.stay}
        for coach in minds.values():
            coach.met = Met() if args.guests else None
        return minds

    session = cli.Session(False)
    try:
        if session.planner() is None:
            print("错误：没取到阵容详情，考不了", file=sys.stderr)
            return 2
        found, skipped = exam(session, args.video, crowd, args.every, args.limit)
    finally:
        session.client.close()
    print(f"跳过 {skipped} 局：只录到半局、看不出最后走了哪条、或者是旧版本的")
    for k, (name, plays) in enumerate(found.items()):          # 几种一起比时，第一种写全，别的只写合起来的
        print("\n".join(table(plays, name, short=k > 0)))
    for k, played in enumerate(next(iter(found.values())), 1):
        if args.trace and played.switches.total() > args.trace:
            print("\n".join((f"第 {k} 局换了 {played.switches.total()} 次：", *(f"  {line}" for line in played.log))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
