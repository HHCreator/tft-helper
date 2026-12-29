"""拿认过的录像当正在打的对局考一遍（只离线用，不打包）：每到一个时刻只给它当时已经有的读数，看小窗那时会列哪三条路、说什么。

    python -m tft_helper.vod.asif 放读数的文件夹 [--kept 2 4] [--margin 0 0.5] [--limit 20]

打出来的是一张小表，一局一局的不写：

- 每个定阵点，他最后走的那条在不在前三条里、是不是首选；后面括号里是看完整局再回头算的，两个数差多少就是“只看到现在”亏了多少；
- 首选一局换几次、前三条一局换几次：喊来喊去的话没法用；
- 说出来的话他照着做的有几成，和不说的时候比；
- 明显的错：叫人合手里合不出的装备；
- 算一次要多久。

照这张表只调和“看画面”有关的数：备战席上的留几回合（kept）、换首选要高出几分（margin）。选路的分量不在这里动（follow.WEIGHTS）。
"""

from __future__ import annotations

import argparse
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from statistics import mean, median
from typing import Iterator, Sequence

from tft_helper.data.models import Comp
from tft_helper.dev.coach import MARGIN, Coach, View
from tft_helper.dev.follow import same_line
from tft_helper.dev.routes import Planner
from tft_helper.dev.tips import DEAR
from tft_helper.vod import cli
from tft_helper.vod.game import STAGE_LAG, Game, stage_key
from tft_helper.vod.now import KEPT
from tft_helper.vod.reader import Reading
from tft_helper.vod.stock import Stock, stocks

SPOTS = ("2-2", "2-5", "3-2", "3-5", "4-2")
SETTLE = 0.5                  # 秒：读数变了以后等这么久再算，小窗也这样（dev/watch.py）
AFTER_PICK = 2.0              # 秒：海克斯选完这么久，棋盘边上才看得到
SOON = 2                      # 叫他合的装备，这么多回合里合了就算照着做了


@dataclass
class Played:
    """一局：小窗会怎么说，和后来真的怎么样。"""

    spots: dict[str, tuple[int, int | None]] = field(default_factory=dict)     # 定阵点 → (那时列的第几, 看完整局算的第几)：1 首选，2 别的，0 没列
    switches: int = 0                    # 首选换了几次
    shuffles: int = 0                    # 前三条换了几次，换先后不算
    spent: list[float] = field(default_factory=list)
    said: Counter[str] = field(default_factory=Counter)          # 哪种提醒说了几件事
    done: Counter[str] = field(default_factory=Counter)          # 其中照着做的
    others: Counter[str] = field(default_factory=Counter)        # 没说的里面，一共几件、他做了几件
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


def replay(readings: Sequence[Reading], coach: Coach, every: float) -> Iterator[tuple[float, View, float]]:
    """把读数当成现在才看到的，一条条喂。返回 (几点, 那时显示什么, 算了多久)。"""
    k = 0
    for t in moments(readings, every):
        while k < len(readings) and readings[k].t <= t:
            coach.feed(readings[k])
            k += 1
        began = time.perf_counter()
        view = coach.look(t)
        yield t, view, time.perf_counter() - began


def play(game: Game, held: Sequence[Stock], comp: Comp, guided: dict[str, int | None], readings: Sequence[Reading], coach: Coach, every: float) -> Played:
    """一局从头放到尾。guided：看完整局算的，每个定阵点他最后走的排第几。"""
    out, wait = Played(), spot_times(game)
    stage_of = {r.stage: k for k, r in enumerate(game.rounds)}
    pick, three = None, frozenset()
    told: dict[tuple, tuple[str, float]] = {}
    for t, view, spent in replay(readings, coach, every):
        out.spent.append(spent)
        if view.pick is None:
            continue
        for stage in [s for s, when in wait.items() if t >= when]:
            out.spots[stage] = rank(view, comp), guided.get(stage)
            del wait[stage]
        if pick is not None and not same_line(pick, view.pick.comp):
            out.switches += 1
        now = frozenset(r.comp.id for r in view.routes)
        if three and any(not any(same_line(coach.planner.snap.comp(a), coach.planner.snap.comp(b)) for b in three) for a in now):
            out.shuffles += 1
        pick, three = view.pick.comp, now
        for tip in view.tips:
            for about in tip.units[:1] if tip.kind == "买" else tip.items:
                told.setdefault((tip.kind, view.now.stage, about), (about, t))
    _judge(out, game, held, told, stage_of, coach.planner)
    return out


def _judge(out: Played, game: Game, held: Sequence[Stock], told: dict, stage_of: dict[str, int], planner: Planner) -> None:
    """说了的他做了没有。没说的四费五费他买不买、随便挑三种散件碰不碰得上，也数出来比。"""
    snap = planner.snap
    for (kind, stage, about), (_, t) in told.items():
        k = stage_of.get(stage)
        if k is None:
            continue
        r = game.rounds[k]
        if kind == "买":
            out.said[kind] += 1
            out.done[kind] += any(e.unit == about and e.t >= t - 1 for e in r.bought)
        elif kind == "合装备":
            out.said[kind] += 1
            later = held[min(k + SOON, len(held) - 1)].built
            out.done[kind] += Counter(later)[about] > Counter(held[k].built)[about]
            recipe = Counter(snap.items[about].composition)
            mine = Counter(held[k].parts) + Counter(e.item for e in r.items if e.kind == "gain")
            if recipe - mine:
                out.wrong.append(f"{stage} 合 {snap.name(about)}")
    for r in game.rounds:
        for u in {u for o in r.offers for u in o.units if u and snap.unit_cost(u) >= DEAR}:
            if ("买", r.stage, u) not in told and r.key >= (2, 1):
                out.others["见到"] += 1
                out.others["买了"] += any(e.unit == u for e in r.bought)
    for a in (2, 3, 4):
        k = stage_of.get(f"{a}-5")
        got = [i for i in held[k].coming if snap.items[i].kind == "component"] if k is not None else []
        wish = {about for (kind, stage, about) in told if kind == "选秀" and stage_key(stage)[0] == a}
        if got and wish:
            out.said["选秀"] += 1
            out.done["选秀"] += bool(set(got) & wish)


# ---- 一批 ----------------------------------------------------------------------


def table(found: Sequence[Played], words: str) -> list[str]:
    """一批的小表。"""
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
        out.append(f"  {stage} 前三 {share(sum(map(bool, live)), n)}，看完整局的 {share(sum(map(bool, full)), n)}；首选 {live.count(1) / n:.0%}，看完整局的 {full.count(1) / n:.0%}")
    if sums["n"]:
        n = sums["n"]
        out.append(f"  合起来 前三 {share(sums['live'], n)}，看完整局的 {share(sums['full'], n)}，差 {(sums['live'] - sums['full']) / n * 100:+.1f} 个百分点；"
                   f"首选 {sums['live1'] / n:.0%}，看完整局的 {sums['full1'] / n:.0%}")
    switches = [p.switches for p in found]
    if switches:
        out.append(f"  首选一局换 {mean(switches):.1f} 次，最多 {max(switches)} 次，5 次以内的 {share(sum(s <= 5 for s in switches), len(switches))}；前三条一局换 {mean(p.shuffles for p in found):.1f} 次")
    said, done, others = (sum((getattr(p, name) for p in found), Counter()) for name in ("said", "done", "others"))
    for kind, against in (("买", f"没提醒的四费五费他买了 {share(others['买了'], others['见到'])}"), ("合装备", ""), ("选秀", "列三种散件，随便猜大约三成半")):
        if said[kind]:
            out.append(f"  “{kind}”说了 {said[kind]} 件，他照着做的 {share(done[kind], said[kind])}" + (f"；{against}" if against else ""))
    wrong = [x for p in found for x in p.wrong]
    out.append(f"  明显的错 {len(wrong)} 处" + ("：" + "、".join(wrong[:12]) if wrong else ""))
    spent = [x for p in found for x in p.spent]
    if spent:
        out.append(f"  算一次平均 {mean(spent) * 1000:.0f} 毫秒，中间数 {median(spent) * 1000:.0f}，最慢 {max(spent) * 1000:.0f}；一局算 {len(spent) / len(found):.0f} 次")
    return out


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
    p.add_argument("--every", type=float, default=1.0, metavar="秒", help="最快隔多少秒算一次（默认 1）")
    p.add_argument("--limit", type=int, default=0, metavar="几局", help="只考前面几局")
    args = p.parse_args(argv)
    options = cli.build_parser().parse_args(["-"])
    session = cli.Session(False)
    try:
        planner = session.planner()
        if planner is None:
            print("错误：没取到阵容详情，考不了", file=sys.stderr)
            return 2
        paths = [x for x in cli.expand(args.video) if cli.saved_of(x, options).is_file()]
        ways = [(kept, margin) for kept in args.kept for margin in args.margin]
        found: dict[tuple[int, float], list[Played]] = {way: [] for way in ways}
        skipped = 0
        for tape in cli.tapes(session, paths, options, cli.names_of(paths), []):
            for game, d in zip(*cli.games_of(session, tape)):
                comp = planner.snap.comp(d.comp) if d.comp else None
                if comp is None or d.old or d.half or (args.limit and len(found[ways[0]]) >= args.limit):
                    skipped += 1
                    continue
                guided = {x.stage: x.guided for x in (*d.early, *d.points)}
                mine = sorted((r for r in tape.readings if game.t0 - 1 <= r.t <= game.t1), key=lambda r: r.t)
                held = stocks(game, planner.snap)
                for kept, margin in ways:
                    found[kept, margin].append(play(game, held, comp, guided, mine, Coach(planner, margin=margin, kept=kept), args.every))
                print(f"考了 {len(found[ways[0]])} 局…", file=sys.stderr, flush=True)
    finally:
        session.client.close()
    print(f"跳过 {skipped} 局：只录到半局、看不出最后走了哪条、或者是旧版本的")
    for (kept, margin), plays in found.items():
        print("\n".join(table(plays, f"备战席留 {kept} 回合，换首选高出 {margin} 分")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
