"""拿到了指着某个羁绊的东西以后，最后的阵容跟着它走了没有。

指路的东西有两样：说明里点了羁绊、英雄名字的海克斯，和得到的纹章。光数“最后用上了几次”看不出什么，有的羁绊谁都会带两个。
所以同时看别的局：这时候场上一样有它（或者一样没有）、又没拿到指着它的东西的，最后有几成用上了。
比他们多得多，才像是跟着它走的。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from statistics import mean
from typing import TYPE_CHECKING, Iterable, Sequence

from tft_helper.data.snapshot import Snapshot
from tft_helper.vod.game import Game, Round, emblem_traits, position
from tft_helper.vod.stock import Stock

if TYPE_CHECKING:
    from tft_helper.vod.digest import Digest

KINDS = {"augment": "海克斯", "emblem": "纹章"}
MIN_OTHERS = 5                # 至少有这么多局情况一样、没拿到的，才拿来比
SORTS = ("装备", "钱和牌", "战斗", "羁绊")     # 海克斯分成几类。单张的样本太少，只能一类一类看
GIVES = "(?:获得|提供|选择)[^。；]{0,16}?"        # 送的才算，“每有一件装备就多多少生命值”不算
GEAR = re.compile(GIVES + r"(?:基础装备|成装|神器|光明|锻造器|宝箱|纹章|件装备|窃贼手套)|[从在]\d件[^。]{0,8}中选择")
MONEY = re.compile(r"经验|刷新|利息|(?<!\d)金币|(?:[4-9]|\d\d)金币|英雄复制器|复制体|" + GIVES + "(?:费弈子|随机弈子|组弈子)")


@dataclass(frozen=True)
class Nudge:
    """拿到了一样指路的东西。"""

    stage: str
    source: str                         # 海克斯或者纹章
    toward: tuple[str, ...]             # 它指着的羁绊；说明里没提到羁绊的，指着的英雄
    kind: str = "augment"               # augment / emblem


def pointers(snap: Snapshot) -> dict[str, tuple[str, ...]]:
    """海克斯、纹章 → 它指着的羁绊；说明里没提到羁绊的，指着的英雄。

    只认【】里的名字：“真实伤害”不括起来时是伤害的一种。训练假人这些没有羁绊的不是英雄，不算。"""
    emblems = emblem_traits(snap)
    traits = {t.name: t.id for t in snap.traits.values()} | {snap.name(i): t for i, t in emblems.items()}
    units: dict[str, list[str]] = {}
    for u in snap.units.values():
        for name in {u.name, u.short_name} if u.traits else ():
            units.setdefault(name, []).append(u.id)
    out = {i: (t,) for i, t in emblems.items()}
    for a in snap.augments.values():
        said = re.findall("【(.+?)】", a.desc)
        toward = [traits[x] for x in said if x in traits] or [u for x in said for u in units.get(x, ())]
        if toward:
            out[a.id] = tuple(dict.fromkeys(toward))
    return out


def sorts(snap: Snapshot) -> dict[str, str]:
    """每张海克斯是哪一类：指着一个羁绊、英雄的，送装备的，送钱、经验、刷新、牌的，剩下的直接让队伍更能打。先像哪个算哪个。"""
    points = pointers(snap)
    gear = {i.name for i in snap.items.values() if i.kind in ("component", "craftable", "radiant", "artifact")}
    out = {}
    for a in snap.augments.values():
        given = set(re.findall(GIVES + "【(.+?)】", a.desc))
        out[a.id] = "羁绊" if a.id in points else "装备" if given & gear or GEAR.search(a.desc) else "钱和牌" if MONEY.search(a.desc) else "战斗"
    return out


def nudges(game: Game, held: Sequence[Stock], snap: Snapshot) -> tuple[Nudge, ...]:
    """依次拿到了哪些指路的东西。指着同一个羁绊的只算第一次：后面的多半是顺着第一次挑的。"""
    points = pointers(snap)
    order = {r.stage: k for k, r in enumerate(game.rounds)}
    found = [(order.get(p.stage, 0), Nudge(p.stage, p.picked, points[p.picked]))
             for p in game.picks if p.kind == "augment" and p.picked in points]
    found += [(k, Nudge(r.stage, i, points[i], "emblem")) for k, (r, s) in enumerate(zip(game.rounds, held)) for i in s.coming if i in points]
    out: list[Nudge] = []
    for _, n in sorted(found, key=lambda x: x[0]):
        if not any(set(n.toward) & set(m.toward) for m in out):
            out.append(n)
    return tuple(out)


def fields(rounds: Iterable[Round], snap: Snapshot) -> tuple[tuple[str, frozenset[str]], ...]:
    """每个推出来了棋盘的回合，场上有谁、激活了哪些羁绊。羁绊栏里有一行没认出来时，数人数补上。"""
    out = []
    for r in rounds:
        if r.board is None:
            continue
        count = Counter(t for u in r.board.units for t in snap.units[u].traits)
        on = {t for t, n in count.items() if t in snap.traits and n >= snap.traits[t].breakpoints[0]}
        on |= {row.trait for row in r.panel.rows if row.active} if r.panel else set()
        out.append((r.stage, frozenset(on | set(r.board.units))))
    return tuple(out)


def seen_at(d: Digest, toward: Iterable[str], stage: str = "") -> bool:
    """这一局到 stage 以前（不给就是最后），场上有没有它。"""
    past = [on for when, on in d.fields if not stage or position(when) < position(stage)]
    return bool(past) and bool(past[-1] & set(toward))


def used_from(d: Digest, n: Nudge) -> str:
    """拿到以后，哪回合起场上有它。一直没有是空。"""
    return next((stage for stage, on in d.fields if position(stage) >= position(n.stage) and on & set(n.toward)), "")


def nudge_text(d: Digest, snap: Snapshot) -> str:
    """一局一行：拿到了什么，用没用上。"""
    said = []
    for n in d.nudges:
        since, end = used_from(d, n), seen_at(d, n.toward)
        how = "本来就有" if seen_at(d, n.toward, n.stage) else f"{since} 起用上" if since else ""
        said.append(f"{n.stage} {snap.name(n.source)}（" + (f"{how}，{'最后还在用' if end else '最后没用'}" if how else "一直没用上") + "）")
    return "、".join(said)


def followed(digests: Sequence[Digest], snap: Snapshot) -> list[str]:
    """拿到指路的东西以后，最后用上了没有、最后的阵容是不是围着它的，和情况一样、没拿到的局比。"""
    out = []
    for kind, word in KINDS.items():
        got = [(d, n) for d in digests for n in d.nudges if n.kind == kind and d.fields]
        if not got:
            continue
        said = []
        for had, words, then in ((False, "那时场上还没有的", "最后用上了"), (True, "那时场上已经有的", "最后还在用")):
            mine = [(d, n) for d, n in got if seen_at(d, n.toward, n.stage) == had]
            if mine:
                hits = sum(seen_at(d, n.toward) for d, n in mine)
                said.append(f"{words} {len(mine)} 次，{then} {hits} 次{_luck(mine, digests, had, seen_at)}")
        core = sum(named_after(d, n.toward, snap) for d, n in got)
        rate = _luck(got, digests, None, lambda d, toward: named_after(d, toward, snap))
        out.append(f"拿到指着一个羁绊、英雄的{word} {len(got)} 次：{'；'.join(said)}；最后的阵容就是围着它的 {core} 次{rate}")
    return out


def named_after(d: Digest, toward: Iterable[str], snap: Snapshot) -> bool:
    """最后的阵容是不是围着它的：阵容名字里有它（“迅击鼓手 泽丽”）。"""
    comp = snap.comp(d.comp) if d.comp else None
    return comp is not None and bool(set(comp.name_ids) & set(toward))


def _luck(got: Sequence[tuple[Digest, Nudge]], digests: Sequence[Digest], had: bool | None, test) -> str:
    """换成没拿到的局大约会有几次：每一次都找这时候场上一样有（一样没有）它、又从来没拿到指着它的东西的局，看他们最后有几成。"""
    rates = []
    for d, n in got:
        others = [o for o in digests if o is not d and o.fields and position(o.last) >= position(n.stage)
                  and not any(set(m.toward) & set(n.toward) for m in o.nudges) and (had is None or seen_at(o, n.toward, n.stage) == had)]
        if len(others) >= MIN_OTHERS:
            rates.append(mean(test(o, n.toward) for o in others))
    return f"（没拿到的局大约 {mean(rates) * len(got):.1f} 次）" if rates else ""
