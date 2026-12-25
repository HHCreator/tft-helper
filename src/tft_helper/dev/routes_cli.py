"""“选路”的命令行：tools/mtft.py route（开发者功能，公开版的 exe 里没有）。

    python tools/mtft.py route 羊刀 无尽 --have 德莱文=3 卡莎=3 --rival 德莱文=1 --round 3-5
    python tools/mtft.py route 无尽 --on 内瑟斯 卡特琳娜 莎弥拉 --aug 化痛苦为激情 --round 2-5     # 新选路：看场上有谁、选了什么海克斯
    python tools/mtft.py route --cards          # 每个强阵容一张路线卡：先合什么、起步几张、走不成换谁
    python tools/mtft.py route --odds           # 追到的概率表
    python tools/mtft.py route --check          # 算出来的和 MetaTFT 实测对一遍，换版本先跑它
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from collections.abc import Iterable
from statistics import correlation, mean

from tft_helper.advisor import unlock_text
from tft_helper.data.snapshot import Snapshot
from tft_helper.dev.follow import FACTORS, OPEN, follow, headline, held, pointers
from tft_helper.dev.routes import (
    COPIES,
    DOUBT,
    LOCK,
    RIVAL_HOLDS,
    TIE,
    Hand,
    Planner,
    Route,
    check_pairs,
    hit_chance,
    parse_round,
    round_text,
    strong_comps,
)
from tft_helper.dev.routes_load import load_planner
from tft_helper.kit.cli import Kit, emit_json

NICKNAMES = {
    "羊刀": "鬼索的狂暴之刃", "无尽": "无尽之刃", "法爆": "珠光护手", "青龙刀": "朔极之矛", "轻语": "最后的轻语",
    "正义": "正义之手", "夜刃": "夜之锋刃", "帽子": "灭世者的死亡之帽", "泰坦": "泰坦的坚决", "饮血": "饮血剑",
    "日女": "蕾欧娜", "铁男": "莫德凯撒",
}
WHO = ("没人抢", "一家在抢", "两家在抢")


class NameProblem(Exception):
    """名字找不到，或者对上好几个。"""


def find(snap: Snapshot, ids: Iterable[str], text: str) -> str:
    """ids 里名字对得上的那个：先找一模一样的，再找包含这几个字的。同名的几个取排在前面的。"""
    ids = list(ids)
    text = NICKNAMES.get(text, text)
    hits = [i for i in ids if snap.name(i) == text] or [i for i in ids if text in snap.name(i)]
    names = {snap.name(i) for i in hits}
    if not hits:
        raise NameProblem(f"找不到“{text}”")
    if len(names) > 1:
        raise NameProblem(f"“{text}”可能是：{'、'.join(sorted(names))}，写全一点")
    return hits[0]


def parse_hand(planner: Planner, items: Iterable[str], have: Iterable[str] | None, rivals: Iterable[str], now: str,
               on: Iterable[str] = (), augments: Iterable[str] = ()) -> Hand:
    """命令行里的名字 → Hand。have、rivals 的写法是 英雄=几。on 是场上有谁，augments 是依次选了的海克斯（第一个是 2-1 选的）。"""
    snap = planner.snap
    built, parts = Counter[str](), Counter[str]()
    usable = [i.id for i in snap.items.values() if i.kind in ("component", "craftable", "emblem")]
    for text in items:
        item = find(snap, usable, text)
        (parts if snap.items[item].kind == "component" else built)[item] += 1
    units = sorted(planner.usual, key=lambda u: -planner.usual[u])   # 同名的几个编号，取有人玩的那个
    fielded = dict.fromkeys([*units, *(u for stats in planner.stats.values() for board in stats.early.values() for u in board), *snap.units])

    def counts(pairs: Iterable[str]) -> dict[str, int]:
        out = {}
        for pair in pairs:
            name, _, number = pair.partition("=")
            if not number.isdigit():
                raise NameProblem(f"“{pair}”要写成 英雄=几，比如 德莱文=3")
            out[find(snap, units, name)] = int(number)
        return out

    try:
        when = parse_round(now)
    except ValueError:
        raise NameProblem(f"“{now}”要写成 阶段-回合，比如 3-5") from None
    points, picked = pointers(snap), [find(snap, snap.augments, text) for text in augments]
    early = [*picked, *built] if when < (3, 2) else picked[:1]                 # 二阶段就有的：第一个海克斯；还没到 3-2 时，手里的纹章也是
    return Hand(
        built, parts, None if have is None else counts(have), counts(rivals), when,
        on=frozenset(find(snap, fielded, text) for text in on), augments=frozenset(picked),
        toward=frozenset(t for x in (*picked, *built) for t in points.get(x, ())), led=frozenset(t for x in early for t in points.get(x, ())),
    )


def cmd_route(kit: Kit, a: argparse.Namespace) -> int:
    if a.odds:
        print(odds_text())
        return 0
    total = len(kit.snap.visible_comps())
    print(f"正在取 {total} 个阵容的详情（第一次约 10 秒）…", file=sys.stderr)
    planner, note = load_planner(kit.client, kit.snap, fresh=a.fresh)
    if note:
        print(f"注意：{note}", file=sys.stderr)
    if a.check:
        print(kit.header() + "\n" + check_text(planner))
        return 0
    if a.cards:
        print(kit.header() + "\n" + cards_text(planner))
        return 0
    if not a.items and not a.on and not a.aug:
        print("写上手里的装备，如 route 羊刀 无尽；加上 --on 场上有谁、--aug 选了的海克斯就用新选路；或者用 --cards、--odds、--check", file=sys.stderr)
        return 1
    try:
        hand = parse_hand(planner, a.items, a.have, a.rival or (), a.round, a.on or (), a.aug or ())
    except NameProblem as exc:
        print(exc, file=sys.stderr)
        return 1
    newer = bool(a.on or a.aug)
    advice = follow(planner, hand) if newer else planner.advise(hand, a.top)
    words = headline(advice) if newer else planner.headline(advice, hand)
    if a.json:
        emit_json({
            "headline": words,
            "routes": [route_json(r, picked=r is advice.pick) for r in advice.routes],
            "doubted": [c.id for c in advice.doubted],
        })
        return 0
    print(kit.header())
    print(f"{a.round}：{words}")
    if advice.doubted:
        print(f"没列 {'、'.join(c.name for c in advice.doubted)}：tactics.tools 的平均名次比 MetaTFT 差 {DOUBT} 以上，两家对不上")
    if advice.routes and newer:
        print("手里的东西最指着的在前（新选路，还在拿录像打分）；关键牌写的是 几张/别人拿走几张→从现在搜起追到的概率：")
    elif advice.routes:
        print(f"预计名次只用来排先后，差 {TIE} 名以内当一样强；关键牌写的是 几张/别人拿走几张→追到的概率：")
    for route in advice.routes:
        print(follow_line(planner, hand, route, picked=route is advice.pick) if newer else route_line(planner, route, picked=route is advice.pick))
    return 0


def _keys(planner: Planner, r: Route) -> str:
    """关键牌各几张、追到的概率，和要先解锁谁。"""
    name = planner.snap.name
    keys = " ".join(f"{name(k.key.unit)} {k.have}/{k.gone:.0f}→{k.chance:.0%}" for k in r.keys)
    return keys + "".join(f"｜{name(u)} 要先解锁{'，得攒几回合' if planner.slow(u) else ''}：{unlock_text(planner.snap, u)}" for u in planner.locked(r.comp))


def follow_line(planner: Planner, hand: Hand, r: Route, *, picked: bool) -> str:
    """新选路的一条：手里的什么指着它。"""
    name, clue = planner.snap.name, dict(zip(FACTORS, r.clues))
    stay = [name(u) for u in r.comp.units if u in held(hand)]
    why = [f"过渡 {clue['过渡']:+.1f}"] if held(hand) else []
    why += [f"手里 {len(stay)} 个留到最后（{'、'.join(stay)}）"] if stay else []
    why += ["装备 " + "、".join(name(i) for i, _ in r.items)] if r.items else []
    why += [f"海克斯、纹章指着它 {clue['海克斯和纹章']:.0f} 样"] if clue["海克斯和纹章"] else []
    return (f"{'→' if picked else ' '} {r.score:.1f} 分 {r.comp.name}（{round_text(OPEN[r.level][0])} 起{'，到了' if r.ready else ''}）平时 {r.comp.avg:.2f}，"
            f"同行 {r.crowd:+.2f}，{'，'.join(why) or '没什么指着它'} | {_keys(planner, r)}")


def route_line(planner: Planner, r: Route, *, picked: bool) -> str:
    items = "、".join(planner.snap.name(i) for i, _ in r.items)
    return (f"{'→' if picked else ' '} {r.place:.2f} {r.comp.name}（{round_text(r.lock_at)} 定{'，到了' if r.ready else ''}）平时 {r.comp.avg:.2f}，"
            f"手牌 {r.cards:+.2f}，同行 {r.crowd:+.2f}，{items} 合适 {r.fit:.0%} | {_keys(planner, r)}")


def route_json(r: Route, *, picked: bool) -> dict[str, object]:
    return {
        "comp": r.comp.id, "name": r.comp.name, "picked": picked, "place": round(r.place, 3), "usual": r.comp.avg,
        "cards": round(r.cards, 3), "crowd": round(r.crowd, 3), "fit": round(r.fit, 3), "lock_at": round_text(r.lock_at), "ready": r.ready,
        "keys": [{"unit": k.key.unit, "have": k.have, "gone": round(k.gone, 1), "chance": round(k.chance, 3)} for k in r.keys],
        **({"score": round(r.score, 2), "clues": dict(zip(FACTORS, r.clues))} if r.clues else {}),
    }


def cards_text(planner: Planner) -> str:
    """每个强阵容一张路线卡。"""
    snap, name = planner.snap, planner.snap.name
    comps = strong_comps(planner)
    lines = [f"两家网站综合名次好的 {len(comps)} 个阵容（数据对不上、选取率太低的不列）"]
    for place, comp in comps:
        level, stats = planner.level(comp), planner.stats[comp.id]
        used = [u for u, rate in stats.rates.items() if rate >= 0.6 and snap.unit_cost(u) >= 2]
        lines.append(f"\n■ {place:.2f} {comp.name}（{level} 级大搜，{round_text(LOCK[level][0])} 定）"
                     f"同桌多一家一样的 {stats.versus.get(comp.id, 0):+.2f} 名")
        lines.append("  先合 " + "、".join(name(i) for i, _ in stats.items.most_common(3))
                     + "；关键牌 " + "、".join(name(k.unit) for k in planner.keys(comp)))
        start = planner.start_copies(comp)
        if start is not None:
            lines.append(f"  {name(start[0].unit)}起步：" + start_text(start[1]))
        busy = sorted(((planner.users(u), u) for u in used), reverse=True)[:3]
        lines.append("  平时几家在用 " + "、".join(f"{name(u)} {n:.1f}" for n, u in busy)
                     + "；走不成换 " + "、".join(f"{c.name}（装备还用得上 {f:.0%}）" for f, c in planner.switch_to(comp)[:3]))
        locked = [f"{name(u)}：{snap.units[u].unlock}" for u in used if snap.units[u].unlock]
        if locked:
            lines.append("  要先解锁 " + "；".join(locked))
    return "\n".join(lines)


def start_text(counts: Iterable[int | None]) -> str:
    return "，".join(f"{who} {'追不到' if n is None else f'{n} 张'}" for who, n in zip(WHO, counts))


def odds_text() -> str:
    lines = [f"追到的概率：{' / '.join(WHO)}（一家同行二费三费按拿走 6 张、四费按 2.5 张算）"]
    for title, level, cost, star, shops, hands in (
        ("二费三星，6 级看 50 次商店", 6, 2, 3, 50, range(3, 8)),
        ("三费三星，7 级看 55 次商店", 7, 3, 3, 55, range(3, 8)),
        ("四费两星，8 级看 35 次商店", 8, 4, 2, 35, range(0, 3)),
    ):
        lines.append(title)
        for have in hands:
            chances = [hit_chance(level, cost, COPIES[star], shops, have, n * RIVAL_HOLDS[cost]) for n in range(3)]
            lines.append(f"  手里 {have} 张  " + " / ".join(f"{c:.0%}" for c in chances))
    return "\n".join(lines)


def check_text(planner: Planner) -> str:
    """模型和 MetaTFT 实测对一遍：关键牌的星级、同桌多一家同行掉几名。"""
    stars = []
    for comp in planner.comps:
        for state in planner.usual_keys(comp):
            goal = 3 if state.key.cost < 4 else 2
            stars.append((state.chance, planner.stats[comp.id].stars[state.key.unit][goal][0]))
    lines = [f"关键牌的星级：{len(stars)} 张，算的和实测平均差 {mean(abs(a - b) for a, b in stars):.0%}" if stars else "没有关键牌"]
    lines.append("同行的校准系数（实测 ÷ 算的，越接近 1 越好）：" + "，".join(f"{lv} 级 {k:.2f}" for lv, k in planner.scale.items() if lv < 9))
    pairs = check_pairs(planner)
    apart = [p for p in pairs if not p.same]
    if len(apart) > 2:
        lines.append(f"同桌多一家掉几名：{len(planner.comps)} 个阵容 {len(pairs)} 对，算的和实测相关 "
                     f"{correlation([p.ours for p in pairs], [p.real for p in pairs]):.2f}，"
                     f"去掉同一个阵容撞车的 {correlation([p.ours for p in apart], [p.real for p in apart]):.2f}")
    for low, high in ((0, .05), (.05, .2), (.2, .4), (.4, .7), (.7, 1.01)):
        group = [p for p in pairs if low <= p.overlap < high]
        weight = sum(p.boards for p in group)
        if weight:   # 盘数多的算得重
            real, ours = (sum(getattr(p, k) * p.boards for p in group) / weight for k in ("real", "ours"))
            lines.append(f"  关键牌重合 {low:.0%} 到 {min(high, 1):.0%}：{len(group)} 对，实测 {real:+.2f} 名，算的 {ours:+.2f} 名")
    return "\n".join(lines)

