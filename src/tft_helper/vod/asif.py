"""拿认过的录像当正在打的对局考一遍（只离线用，不打包）：每到一个时刻只给它当时已经有的读数，看小窗那时会列哪三条路、说什么。

    python -m tft_helper.vod.asif 放读数的文件夹 [--kept 2 4] [--margin 1 1.5] [--stay 0 0.3] [--limit 20]

打出来的是一张小表，一局一局的不写：

- 每个定阵点，他最后走的那条在不在前三条里、是不是首选；后面括号里是看完整局再回头算的，两个数差多少就是“只看到现在”亏了多少；
- 首选一局换几次、换的时候发生了什么、有几次是换回刚换掉的，前三条一局换几次：喊来喊去的话没法用；
- 说出来的话他照着做的有几成，和不说的时候、随便挑的时候比；
- 明显的错：叫人合装备栏里合不出的装备，已经解锁了还说没解锁；
- 算一次要多久。

照这张表只调和“看画面”有关的数：备战席上的留几回合（kept）、换首选要高出几分（margin）、换列着的三条要高出几分（stay）。
选路的分量不在这里动（follow.WEIGHTS）。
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
from tft_helper.dev.coach import MARGIN, STAY, Coach, Cue, Seen, View
from tft_helper.dev.follow import same_line
from tft_helper.dev.routes import Planner
from tft_helper.dev.tips import DEAR
from tft_helper.vod import cli
from tft_helper.vod.game import STAGE_LAG, Game, benches
from tft_helper.vod.now import KEPT
from tft_helper.vod.reader import Reading
from tft_helper.vod.stock import Stock, stocks
from tft_helper.vod.unlock import first_seen

SPOTS = ("2-2", "2-5", "3-2", "3-5", "4-2")
SETTLE = 0.5                  # 秒：读数变了以后等这么久再算，小窗也这样（dev/watch.py）
AFTER_PICK = 2.0              # 秒：海克斯选完这么久，棋盘边上才看得到
JUST = 0.2                    # 秒：他合装备以前这么久，小窗上写着什么
LATE = (4, 1)                 # 从这回合起钱多、牌刷得多，买牌和前面分开数


@dataclass
class Played:
    """一局：小窗会怎么说，和后来真的怎么样。"""

    spots: dict[str, tuple[int, int | None]] = field(default_factory=dict)     # 定阵点 → (那时列的第几, 看完整局算的第几)：1 首选，2 别的，0 没列
    switches: Counter[str] = field(default_factory=Counter)      # 首选换了，是因为什么
    back: int = 0                        # 其中换回刚换掉的那条
    shuffles: int = 0                    # 前三条换了几次，换先后不算
    spent: list[float] = field(default_factory=list)
    said: Counter[str] = field(default_factory=Counter)          # 哪种提醒说了几件事
    done: Counter[str] = field(default_factory=Counter)          # 其中照着做的
    luck: Counter[str] = field(default_factory=Counter)          # 随便挑一件，照着做的该有几件
    others: Counter[str] = field(default_factory=Counter)        # 没说的里面，一共几件、他做了几件
    tips: int = 0                        # 一共说了几句，同一回合里同一件事算一句
    rounds: int = 0
    wrong: list[str] = field(default_factory=list)


def moments(readings: Sequence[Reading], every: float) -> Iterator[float]:
    """小窗什么时候会重新算：读数变了，过 SETTLE 秒算一次；离上一次不到 every 秒的等一等。"""
    due: float | None = None
    last = -every
    for r in readings:
        if due is not None and r.t > due:
            yield due
            last, due = due, None
        if due is None:
            due = max(r.t + SETTLE, last + every)
    if due is not None:
        yield due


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
    k = 0
    for t in moments(readings, every):
        while k < len(readings) and readings[k].t <= t:
            coach.feed(readings[k])
            k += 1
        began = time.perf_counter()
        seen = coach.see(t)
        yield t, seen, time.perf_counter() - began


def play(game: Game, held: Sequence[Stock], comp: Comp, guided: dict[str, int | None], readings: Sequence[Reading], minds: Sequence[Coach], every: float) -> list[Played]:
    """一局从头放到尾，minds 里每个（换首选的分寸不一样）各考一份。guided：看完整局算的，每个定阵点他最后走的排第几。"""
    papers = [_Paper(coach, spot_times(game)) for coach in minds]
    for t, seen, spent in replay(readings, minds[0], every):
        for paper in papers:
            paper.look(t, seen, spent, comp, guided)
    for paper in papers:
        _judge(paper.out, game, held, readings, paper)
    return [paper.out for paper in papers]


@dataclass(frozen=True)
class _Look:
    """某一刻小窗上写着什么。"""

    t: float
    stage: str
    craft: str                           # 叫人合哪件，没说是空
    choices: int                         # 那时装备栏里一共合得出几种
    wish: tuple[str, ...]                # 选秀想要哪几种散件


class _Paper:
    """一份考卷。"""

    def __init__(self, coach: Coach, wait: dict[str, float]) -> None:
        self.coach, self.wait = coach, wait
        self.out = Played()
        self.told: dict[tuple[str, str, str], float] = {}          # (哪种提醒, 哪回合, 说的是谁) → 几点说的
        self.first: set[tuple[str, str]] = set()                   # 叫人买的里面，首选用得上的：(哪回合, 谁)
        self.locked: dict[str, str] = {}                           # 说过还没解锁的英雄 → 头一次是哪回合说的
        self.looks: list[_Look] = []
        self._pick: Comp | None = None
        self._last: Comp | None = None                             # 刚换掉的那条
        self._three: tuple[Comp, ...] = ()
        self._cue: Cue | None = None

    def look(self, t: float, seen: Seen, spent: float, comp: Comp, guided: dict[str, int | None]) -> None:
        began = time.perf_counter()
        view = self.coach.think(seen)
        self.out.spent.append(spent + time.perf_counter() - began)
        cue, self._cue = self._cue, self.coach.cue
        if view.pick is None:
            return
        for stage in [s for s, when in self.wait.items() if t >= when]:
            self.out.spots[stage] = rank(view, comp), guided.get(stage)
            del self.wait[stage]
        three, pick = tuple(r.comp for r in view.routes), view.pick.comp
        if self._pick is not None and not same_line(self._pick, pick):
            self.out.switches[_why(cue, self.coach.cue, any(same_line(self._pick, c) for c in three))] += 1
            self.out.back += self._last is not None and same_line(self._last, pick)
            self._last = self._pick
        self.out.shuffles += bool(self._three) and any(not any(same_line(a, b) for b in self._three) for a in three)
        self._pick, self._three = pick, three
        for tip in view.tips:
            for about in tip.units[:1] if tip.kind == "买" else tip.items:
                self.told.setdefault((tip.kind, view.now.stage, about), t)
                if tip.kind == "买" and about in pick.units:
                    self.first.add((view.now.stage, about))
            if tip.kind == "解锁":
                self.locked.setdefault(tip.units[0], view.now.stage)
            self.told.setdefault(("", view.now.stage, " ".join(tip.about)), t)
        items = {tip.kind: tip.items for tip in view.tips}
        self.looks.append(_Look(t, view.now.stage, next(iter(items.get("合装备", ())), ""), _choices(self.coach.planner, view.now.bench), items.get("选秀", ())))


def _why(before: Cue | None, after: Cue | None, listed: bool) -> str:
    """首选换了的这一刻，局面里什么变了。listed：原来那条还列着。"""
    if before is None or after is None:
        return "别的"
    if not listed:
        return "原来那条没列了"
    changed = [name for name, a, b in zip(("新的一回合", "凑出两星", "四费五费", "纹章"), before, after) if a != b]
    return changed[-1] if changed else "别的"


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
            which = ("首选" if (stage, about) in paper.first else "别的路") + ("早" if r.key < LATE else "晚")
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
            look = next((x for x in reversed(paper.looks) if x.t <= e.t - JUST), None)
            if look is None or not look.craft:
                out.others["没说就合的"] += 1
                continue
            out.said["合装备"] += 1
            out.done["合装备"] += look.craft == e.item
            out.luck["合装备"] += 1 / max(1, look.choices)
        for u in {u for o in r.offers for u in o.units if u and snap.unit_cost(u) >= DEAR}:
            if ("买", r.stage, u) not in paper.told and r.key >= (2, 1):
                when = "早" if r.key < LATE else "晚"
                out.others["见到" + when] += 1
                out.others["买了" + when] += any(e.unit == u for e in r.bought)
    first = first_seen(game)
    for u in {u for c in paper.coach.planner.comps for u in paper.coach.planner.main(c) if snap.units[u].unlockable}:
        told = u in paper.locked                     # 说之前就解锁了的不算：说错了，记在“明显的错”里
        if told and first.get(u, math.inf) < order[paper.locked[u]]:
            out.wrong.append(f"{paper.locked[u]} {snap.short_name(u)}还没解锁")
            continue
        out.said["解锁"] += told
        out.done["解锁"] += told and u in first
        out.others["没说解锁"] += not told
        out.others["也解锁了"] += not told and u in first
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
        why = sum((p.switches for p in found), Counter())
        out.append(f"  首选一局换 {mean(switches):.1f} 次，最多 {max(switches)} 次，5 次以内的 {share(sum(s <= 5 for s in switches), len(switches))}；"
                   + "、".join(f"{name} {n}" for name, n in why.most_common()) + f"；换回刚换掉的 {sum(p.back for p in found)}")
        out.append(f"  前三条一局换 {mean(p.shuffles for p in found):.1f} 次；一回合说 {sum(p.tips for p in found) / max(1, sum(p.rounds for p in found)):.1f} 句")
    if short:
        return out
    said, done, luck, others = (sum((getattr(p, name) for p in found), Counter()) for name in ("said", "done", "luck", "others"))
    for when, words in (("早", "三阶段以前"), ("晚", "四阶段起")):
        out.append(f"  “买”（{words}）首选用得上的他买了 {share(done['首选' + when], said['首选' + when])}，别的路用得上的 {share(done['别的路' + when], said['别的路' + when])}；"
                   f"没提醒的四费五费 {share(others['买了' + when], others['见到' + when])}")
    for kind, what, against in (
        ("合装备", "他在装备栏里合了 {n} 件时小窗写着一件，正是那件的", f"随便挑一件大约 {luck['合装备'] / max(1, said['合装备']):.0%}；小窗没写时合的 {others['没说就合的']} 件"),
        ("选秀", "列了 {n} 次，他拿的在里面的", "列三种散件，随便猜大约三成半"),
        ("解锁", "说过 {n} 个，他后来解锁了的", f"没说的 {share(others['也解锁了'], others['没说解锁'])}"),
    ):
        if said[kind]:
            out.append(f"  “{kind}”{what.format(n=said[kind])} {share(done[kind], said[kind])}；{against}")
    wrong = [x for p in found for x in p.wrong]
    out.append(f"  明显的错 {len(wrong)} 处" + ("：" + "、".join(wrong[:12]) if wrong else ""))
    spent = [x for p in found for x in p.spent]
    if spent:
        out.append(f"  算一次平均 {mean(spent) * 1000:.0f} 毫秒，中间数 {median(spent) * 1000:.0f}，最慢 {max(spent) * 1000:.0f}；一局算 {len(spent) / len(found):.0f} 次")
    return out


def exam(session: cli.Session, paths: Sequence[Path], crowd: Callable[[Planner], dict[str, Coach]], every: float = 1.0, limit: int = 0) -> tuple[dict[str, list[Played]], int]:
    """({叫什么: 每局考得怎么样}, 跳过几局)。crowd 每局重新给一批 Coach；kept 一样的一起考，局面只用看一遍。"""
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
            for kept in {c.kept for c in minds.values()}:
                same = {name: c for name, c in minds.items() if c.kept == kept}
                for name, played in zip(same, play(game, held, comp, guided, mine, list(same.values()), every)):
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
    p.add_argument("--every", type=float, default=1.0, metavar="秒", help="最快隔多少秒算一次（默认 1）")
    p.add_argument("--limit", type=int, default=0, metavar="几局", help="只考前面几局")
    args = p.parse_args(argv)

    def crowd(planner: Planner) -> dict[str, Coach]:
        return {f"备战席留 {kept} 回合，换首选高出 {margin} 分，换列着的高出 {stay} 分": Coach(planner, margin=margin, stay=stay, kept=kept)
                for kept in args.kept for margin in args.margin for stay in args.stay}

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
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
