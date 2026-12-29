"""很多局合起来看，压成一张小表：名次，和选路比，平时哪回合升几级、手里有什么，搜牌的钱花在几级，血量和名次，定下来早还是晚，
跟着什么定的，大变阵之前刚发生了什么。好几位选手的录像一起给时每人一行：看得出哪些是大家都这样，哪些只是一个人的习惯。

每局怎么压成几行见 digest.py。
"""

from __future__ import annotations

from collections import Counter
from statistics import mean, median, median_low
from typing import Callable, Iterable, Sequence

from tft_helper.data.models import Comp
from tft_helper.data.snapshot import Snapshot
from tft_helper.dev.follow import same_line
from tft_helper.dev.routes import LOCK, START, Planner, round_text
from tft_helper.vod.choice import SHOWN_ROUTES, Lead, said, study
from tft_helper.vod.course import coursed
from tft_helper.vod.digest import EARLY, PICKS, POINTS, Digest, hand_text
from tft_helper.vod.game import position, stage_at, stage_key
from tft_helper.vod.nudge import SORTS, followed, sorts
from tft_helper.vod.prep import prepared
from tft_helper.vod.truth import total

TIERS = "SABCD"               # 海克斯、装备的档位，从高到低
ANYTIME = ("升级", "刚选完海克斯", "刚得到装备")     # 没换人的回合也会有的事：变阵的回合比平时多见得多，才像是它引起的
DOWN = 5                      # 一回合搜这么多次以上算大搜
MIN_SPLIT = 8                 # 至少这么多局才按血量分成两半比名次；至少选过这么多次才看爱选哪一类海克斯
MIDGAME = "4-2"               # 每位选手一行时，写到这回合手里有什么
LEVELS = (6, 7, 8, 9)         # 每局一行的表里，写哪回合升到这几级
MOST_GOALS = 4                # 为解锁谁临时上过人，写次数最多的几个
FRAMES = (("3-1", "3-1 以前"), ("3-7", "3-2 到 3-7"))      # 定下来得早不早分三段，剩下的是 LATE
LATE = "4-1 以后"


def summary(digests: Sequence[Digest], snap: Snapshot, planner: Planner | None = None, *, most: int = 30) -> str:
    """很多局压成一张小表：名次、选得一样不一样、不一样的逐条列出、最后都是什么阵容、几张起步。"""
    half = [d for d in digests if d.half]
    digests = [d for d in digests if not d.half]
    cut = [f"只录到半局、没算进去的 {len(half)} 局：" + "、".join(f"{d.label}（{d.first} 到 {d.last}）" for d in half)] if half else []
    if not digests:
        return "\n".join(["还没有认过完整的局。", *cut]) if cut else "还没有认过的局。"
    comp = lambda i: snap.comp(i).name if i and snap.comp(i) else "没对上阵容"  # noqa: E731
    places = [d.place for d in digests if d.place]
    unknown = f"（{len(digests) - len(places)} 局没看到名次，不算）" if len(places) < len(digests) else ""
    lines = [f"{len(digests)} 局" + (f"，平均第 {mean(places):.2f}{unknown}" if places else "")]

    if old := [d for d in digests if d.old]:
        lines.append(f"  {len(old)} 局是 {snap.patch} 以前录的，阵容强弱变了，没和选路比")

    judged = [(d, p) for d in digests for p in d.points if p.verdict]
    if judged:
        count = Counter(p.verdict for _, p in judged)
        lines[0] += f"。定阵点 {len(judged)} 个：和选路一样 {count['same']}，差不多 {count['near']}，不一样 {count['other']}"
        lines.append(f"  他最后走的在选路前 {SHOWN_ROUTES} 条里：{sum(p.listed for _, p in judged)}/{len(judged)}；"
                     f"不看手牌、直接推荐榜单前 {SHOWN_ROUTES} 名：{sum(d.ladder for d, _ in judged)}/{len(judged)}")
        for verdict, words in (("same", "选得一样的"), ("other", "选得不一样的")):
            got = [d.place for d, p in judged if p.verdict == verdict and d.place]
            if got:
                lines.append(f"  {words}定阵点，最后平均第 {mean(got):.2f}（{len(got)} 个）")
        other = [(d, [p for p in d.points if p.verdict == "other"]) for d in digests]
        other = [(d, points) for d, points in other if points]
        if other:
            lines.append("选得不一样的局（写第一次不一样时手里有什么）：")
        for d, points in other[:most]:
            p, later = points[0], [x.stage for x in points[1:]]
            best = min(place for _, place in p.routes)
            went = f"他走的预计 {p.went:.2f}" if p.went is not None else "他走的接不上这些装备，或者那时已经来不及"
            lines.append(f"  {d.label}（第 {d.place or '?'}，走 {comp(d.comp)}{f'，{d.settled} 起' if d.settled else ''}）"
                         f"{hand_text(p, snap)}｜选路要 {comp(p.pick)} {dict(p.routes).get(p.pick, best):.2f}，{went}"
                         + (f"；{'、'.join(later)} 也不一样" if later else ""))
        if len(other) > most:
            lines.append(f"  还有 {len(other) - most} 局没列")

    lines += _players(digests, snap) + _usual(digests) + _spent(digests) + _health(digests)
    lines += _timing(digests, snap, planner) + _framed(digests, snap) + _carried(digests, snap) + _leads(digests) + _guessed(digests)
    lines += prepared(digests, snap) + coursed(digests, snap, planner) + followed(digests, snap) + _worn(digests)
    groups: dict[str, list[Digest]] = {}
    for d in digests:
        groups.setdefault(d.comp, []).append(d)
    lines.append("最后的阵容：")
    for comp_id, group in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        got = [d.place for d in group if d.place]
        since = Counter(d.settled for d in group if d.settled)
        lines.append(f"  {comp(comp_id)}：{len(group)} 局" + (f"，平均第 {mean(got):.2f}" if got else "")
                     + (f"，{'、'.join(f'{s} 起 {n} 局' if n > 1 else f'{s} 起' for s, n in since.most_common(3))}" if since else "")
                     + _pace(group, snap, planner))
    lines += _strength(digests, snap, planner) + _starts(digests, snap, planner) + _picked(digests, snap) + _sorted(digests, snap) + _reasons(digests, snap)
    seen, agreed = (sum(d.faces[k] for d in digests) for k in (0, 1))
    if seen:
        lines.append(f"自查：{seen} 回合看到了伤害统计里的英雄，和羁绊栏对得上 {agreed / seen:.0%}")
    if known := [d.checks for d in digests if d.checks]:
        lines.append(f"和 MetaTFT 的记录比了 {len(known)} 局：{total(known)}")
    bad = [d for d in digests if d.shaky]
    if bad:
        lines.append(f"没看清的地方多、先别拿来下结论的 {len(bad)} 局：" + "、".join(
            f"{d.label}（疑点 {len(d.doubts)} 处，{d.rounds} 回合里 {len(d.unsure)} 回合棋盘没把握）" for d in bad))
    return "\n".join(lines + cut)


def table(digests: Sequence[Digest], snap: Snapshot) -> str:
    """每局一行的表：挑局、画图用。只录到半局的不写。"""
    said = lambda value: "?" if value is None else str(value)  # noqa: E731
    rows = [["局", "名次", "最后的阵容", "定下来", "那回合主 C", f"升 {'/'.join(map(str, LEVELS))}", "搜牌", "大变阵", *(f"{stage} 金/血" for stage in POINTS)]]
    for d in digests:
        if d.half:
            continue
        at = {p.stage: f"{said(p.gold)}/{said(p.health)}" for p in d.points}
        rows.append([d.label, said(d.place), snap.comp(d.comp).name if d.comp else "?", d.settled or "?",
                     "{} {} 到 {} 张".format(snap.short_name(d.carry[0]), *d.carry[1:]) if d.landed and d.carry else "?",
                     "/".join(d.tempo.reached(level) or "没升" for level in LEVELS),
                     str(d.tempo.rolled), str(len(d.turns)), *(at.get(stage, "没到") for stage in POINTS)])
    return "\n".join("｜".join(row) for row in rows)


def _middle(values: Iterable[float | None]) -> str:
    """中位数，没看到的不算。"""
    got = [v for v in values if v is not None]
    return f"{median(got):g}" if got else "?"


def _when(stages: Iterable[str]) -> str:
    """中位是哪回合。空的（没升到、没定下来）不算。"""
    got = [position(stage) for stage in stages if stage]
    return stage_at(median_low(got)) if got else "?"


def _players(digests: Sequence[Digest], snap: Snapshot) -> list[str]:
    """每位选手一行：看得出哪些是大家都这样，哪些只是一个人的习惯。只有一位的不用写。"""
    groups: dict[str, list[Digest]] = {}
    for d in digests:
        groups.setdefault(d.player, []).append(d)
    if len(groups) < 2:
        return []
    out = [f"{len(groups)} 位选手（名次是平均，别的是中位数）："]
    for name, group in groups.items():
        places = [d.place for d in group if d.place]
        point = [p for d in group for p in d.points if p.stage == MIDGAME]
        count, hits, luck = _best(group, snap, "augment")
        out.append(f"  {name}：{len(group)} 局" + (f"，平均第 {mean(places):.2f}" if places else "")
                   + f"，{MIDGAME} {_middle(p.level for p in point)} 级 {_middle(p.gold for p in point)} 金 {_middle(p.health for p in point)} 血"
                   + f"，{_when(d.tempo.reached(8) for d in group)} 升 8，{_when(d.settled for d in group)} 定下来"
                   + f"，一局搜 {_middle(d.tempo.rolled for d in group)} 次、大变阵 {_middle(len(d.turns) for d in group)} 次"
                   + (f"，三选一选最高档 {hits}/{count}（随便选大约 {luck:.0f}）" if count else ""))
    return out


def _usual(digests: Sequence[Digest]) -> list[str]:
    """平时的样子：每级中位哪回合升，到每个定阵点手里有什么、场上的人有几成留到最后、最后的阵容走起来了没有。"""
    rises: dict[int, list[int]] = {}
    for d in digests:
        for level, stage in d.tempo.rises.items():
            rises.setdefault(level, []).append(position(stage))
    out = ["升级（中位数）：" + "、".join(
        f"{stage_at(median_low(when))} 升 {level}" + (f"（{len(when)} 局）" if len(when) < len(digests) else "")
        for level, when in sorted(rises.items()))] if rises else []
    for stage in POINTS:
        got = [(d, p) for d in digests for p in d.points if p.stage == stage]
        if got:
            on = sum(bool(d.settled) and position(d.settled) <= position(stage) for d, _ in got)
            stay, field = (sum(p.kept[k] for _, p in got) for k in (0, 1))
            out.append(f"  {stage} {_middle(p.level for _, p in got)} 级 {_middle(p.gold for _, p in got)} 金 {_middle(p.health for _, p in got)} 血，"
                       f"成装 {_middle(len(p.stock.built) for _, p in got)} 件、散件 {_middle(len(p.stock.parts) for _, p in got)} 件，"
                       + (f"场上的人 {stay / field:.0%} 留到最后，" if field else "") + f"最后的阵容已经在走的 {on}/{len(got)} 局")
    return out


def _spent(digests: Sequence[Digest]) -> list[str]:
    """搜牌的钱花在几级；大搜时手里有多少金币、搜到剩多少、还有多少血。"""
    rolls = [r for d in digests for r in d.tempo.rolls]
    by_level: Counter[int] = Counter()
    for r in rolls:
        if r.level:
            by_level[r.level] += r.times
    if not by_level:
        return []
    said = "搜牌花在几级：" + "、".join(f"{level} 级 {n / by_level.total():.0%}" for level, n in sorted(by_level.items()))
    downs = [r for r in rolls if r.times >= DOWN]
    if downs:
        most = "、".join(f"{stage} {n} 个" for stage, n in Counter(r.stage for r in downs).most_common(4))
        said += (f"。一回合搜 {DOWN} 次以上的有 {len(downs)} 个回合：中位从 {_middle(r.gold for r in downs)} 金搜到剩 {_middle(r.left for r in downs)} 金，"
                 f"{_middle(r.health for r in downs)} 血；{most}")
    return [said]


def _health(digests: Sequence[Digest]) -> list[str]:
    """到定阵点时血（钱）多的一半和少的一半，最后各平均第几：看得出前面掉的血要不要紧，攒下的钱值不值。"""
    lines = []
    for title, word, read in (("血量和名次", "血", lambda p: p.health), ("金币和名次", "金", lambda p: p.gold)):
        out = []
        for stage in POINTS:
            got = [(read(p), d.place) for d in digests if d.place for p in d.points if p.stage == stage and read(p) is not None]
            if len(got) < MIN_SPLIT:
                continue
            middle = median_low(value for value, _ in got)
            more, less = ([place for value, place in got if (value > middle) == side] for side in (True, False))
            if more and less:
                out.append(f"{stage} {word}比 {middle} 多的 {len(more)} 局平均第 {mean(more):.2f}，别的 {len(less)} 局第 {mean(less):.2f}")
        lines += [f"{title}：" + "；".join(out)] if out else []
    return lines


def _timing(digests: Sequence[Digest], snap: Snapshot, planner: Planner | None) -> list[str]:
    """定下来的回合和选路里这类阵容该定的回合（LOCK）比，早了、正好、晚了的最后各平均第几。"""
    if planner is None:
        return []
    found: dict[str, list[Digest]] = {"早": [], "正好": [], "晚": []}
    for d in digests:
        if d.settled and d.comp in planner.stats:
            start, last = LOCK[planner.level(snap.comp(d.comp))]
            now = stage_key(d.settled)
            found["早" if now < start else "正好" if now <= last else "晚"].append(d)
    said = [f"{word} {len(group)} 局" + (f"（平均第 {mean(got):.2f}）" if (got := [d.place for d in group if d.place]) else "")
            for word, group in found.items() if group]
    return ["定下来的回合和选路里这类阵容该定的回合比：" + "、".join(said)] if said else []


def _carried(digests: Sequence[Digest], snap: Snapshot) -> list[str]:
    """定下来那回合，主 C 手里从几张变成几张，按几费分开。"""
    seen: dict[int, list[tuple[int, int]]] = {}
    for d in digests:
        if d.landed and d.carry:
            seen.setdefault(snap.unit_cost(d.carry[0]), []).append(d.carry[1:])
    said = "、".join(f"{cost} 费 {median(a for a, _ in got):g} 张到 {median(b for _, b in got):g} 张（{len(got)} 局）"
                    for cost, got in sorted(seen.items()))
    return [f"定下来那回合，主 C 手里（中位数）：{said}"] if said else []


def _framed(digests: Sequence[Digest], snap: Snapshot) -> list[str]:
    """主 C 几费、哪回合定下来，最后各平均第几：早早搭好架子，是不是真的比到了 4-1 才换好。"""
    seen: dict[int, dict[str, list[int]]] = {}
    for d in digests:
        if d.settled and d.carry and d.place:
            now = position(d.settled)
            when = next((word for last, word in FRAMES if now <= position(last)), LATE)
            seen.setdefault(snap.unit_cost(d.carry[0]), {}).setdefault(when, []).append(d.place)
    order = [word for _, word in FRAMES] + [LATE]
    said = "；".join(f"{cost} 费 " + "、".join(f"{word} {len(got[word])} 局第 {mean(got[word]):.2f}" for word in order if word in got)
                    for cost, got in sorted(seen.items()))
    return [f"主 C 几费、哪回合定下来，最后平均第几：{said}"] if said else []


def _leads(digests: Sequence[Digest]) -> list[str]:
    """定下来以前，只看装备、只看关键牌，最后走的那条有多大机会排进前几条：比碰运气大得多的，才像是跟着它定的。"""
    seen: dict[str, dict[str, list[Lead]]] = {}
    for d in digests:
        for p in d.points:
            if not d.settled or position(p.stage) <= position(d.settled):
                for lead in p.leads:
                    seen.setdefault(lead.name, {}).setdefault(p.stage, []).append(lead)
    if not seen:
        return []
    said = "；".join(f"只看{name} " + "、".join(f"{stage} {mean(x.hit for x in got):.0%}（{len(got)} 局）" for stage, got in sorted(stages.items()))
                    for name, stages in seen.items())
    luck = mean(x.luck for stages in seen.values() for got in stages.values() for x in got)
    return [f"定下来以前，不管强弱，他最后走的能排进前 {SHOWN_ROUTES} 的机会：{said}；碰运气是 {luck:.0%}"]


def _guessed(digests: Sequence[Digest]) -> list[str]:
    """现在这个版本的录像，定下来以前每样东西能猜中几成他最后走哪条，合起来又是几成、各占多少分量，和两种选路比。
    最后一行把几个点加起来：两种选路各中几成，只有一种中的各几次，看得出新的是不是真的更准。"""
    out, asked = [], []
    for stage in (*EARLY, *POINTS):
        found = [(d.player, p) for d in digests if not d.old and d.settled and position(stage) <= position(d.settled)
                 for p in (*d.early, *d.points) if p.stage == stage and p.choice]
        report = study([p.choice for _, p in found], [player for player, _ in found])
        if report:
            points = [p for _, p in found]
            asked += points
            out += said(stage, report, 选路=(mean(p.listed for p in points), mean(p.verdict == "same" for p in points)),
                        新选路=(mean(bool(p.guided) for p in points), mean(p.guided == 1 for p in points)))
    if not out:
        return []
    old, new = [p.listed for p in asked], [bool(p.guided) for p in asked]
    return [f"他最后走的那条，早早就排得进前 {SHOWN_ROUTES} 吗（定下来以前；合起来的那个每次拿别的选手学、猜这一位；"
            "新选路是照 2026-12-25 以前认的录像定的，只有拿以后的比才算数）：", *out,
            f"  这几个点一共问了 {len(asked)} 次：选路 {mean(old):.0%}，新选路 {mean(new):.0%}；"
            f"只有新选路排进去的 {sum(b and not a for a, b in zip(old, new))} 次，只有选路排进去的 {sum(a and not b for a, b in zip(old, new))} 次"]


def _worn(digests: Sequence[Digest]) -> list[str]:
    """定阵点上已经合好的装备，最后在不在主 C 身上：看得出早合的装备是给主 C 留的，还是先打着再说。"""
    out, all_worn, on_carry = [], 0, 0
    found = [(d, Counter(i for u, _, worn in d.final if u == d.carry[0] for i in worn), Counter(i for u, _, worn in d.final if u != d.carry[0] for i in worn))
             for d in digests if d.carry and any(u == d.carry[0] and worn for u, _, worn in d.final)]
    for stage in POINTS:
        built, his, other = 0, 0, 0
        for d, carry, rest in found:
            for item, n in Counter(i for p in d.points if p.stage == stage for i in p.stock.built).items():
                mine = min(n, carry[item])
                built, his, other = built + n, his + mine, other + min(n - mine, rest[item])
        if built:
            out.append(f"{stage} 的 {built} 件里主 C {his / built:.0%}、别人 {other / built:.0%}")
    for _, carry, rest in found:
        all_worn, on_carry = all_worn + carry.total() + rest.total(), on_carry + carry.total()
    return [f"已经合好的装备最后在谁身上（{len(found)} 局）：{'；'.join(out)}；最后场上所有的装备有 {on_carry / all_worn:.0%} 在主 C 身上"] if out else []


def _picked(digests: Sequence[Digest], snap: Snapshot) -> list[str]:
    """选海克斯、选装备照不照网站的档位：选了几张里最高档的有几次，随便选大约会有几次。"""
    return [f"{word}里档位有高有低的 {count} 次，选了最高档的 {hits} 次（随便选大约 {luck:.0f} 次；档位是 MetaTFT 现在的）"
            for kind, word in PICKS.items() for count, hits, luck in [_best(digests, snap, kind)] if count]


def _sorted(digests: Sequence[Digest], snap: Snapshot) -> list[str]:
    """三选一爱选哪一类海克斯：选了几次，和从摆出来的几张里随便选大约几次比，按哪回合选的分开。"""
    sort, seen = sorts(snap), {}
    for p in (p for d in digests for p in d.picks if p.kind == "augment" and p.picked in sort):
        cards = [sort[a] for a in p.cards if a in sort]
        if len(cards) > 1:
            seen.setdefault(p.stage, []).append((sort[p.picked], cards))
    out = []
    for stage, got in sorted(seen.items(), key=lambda kv: position(kv[0])):
        if len(got) >= MIN_SPLIT:
            out.append(f"{stage} " + "、".join(f"{one} {sum(took == one for took, _ in got)}/{sum(cards.count(one) / len(cards) for _, cards in got):.0f}" for one in SORTS))
    return [f"三选一爱选哪一类（选了几次/随便选大约几次）：{'；'.join(out)}"] if out else []


def _best(digests: Sequence[Digest], snap: Snapshot, kind: str) -> tuple[int, int, float]:
    """(档位有高有低的一共几次, 选了最高档的几次, 随便选大约几次)。"""
    count, hits, luck = 0, 0, 0.0
    for p in (p for d in digests for p in d.picks if p.kind == kind and p.picked):
        ranks = {a: TIERS.index(tier) for a in p.cards if (tier := snap.tier(a)) and tier in TIERS}
        if len(ranks) < 2 or p.picked not in ranks or len(set(ranks.values())) < 2:       # 档位都一样，看不出来
            continue
        best = min(ranks.values())
        count, hits, luck = count + 1, hits + (ranks[p.picked] == best), luck + sum(r == best for r in ranks.values()) / len(ranks)
    return count, hits, luck


def _reasons(digests: Sequence[Digest], snap: Snapshot) -> list[str]:
    """大变阵、定下来都在什么时候，换之前刚发生了什么，换成了什么。一次可以有好几样起因。"""
    count = lambda found, word: "，".join(  # noqa: E731
        [f"{name} {n} {word}" for name, n in Counter(name for t in found for name in t.reasons).most_common()]
        + ([f"都没看到 {none} {word}"] if (none := sum(not t.reasons for t in found)) else []))
    turns = [t for d in digests for t in d.turns]
    calm = [t for d in digests for t in d.moves if not t.big and not t.early]
    out = []
    if turns:
        when = Counter(t.stage for t in turns).most_common(4)
        out.append(f"大变阵 {len(turns)} 次：{count(turns, '次')}；回合 " + "、".join(f"{stage} {n} 次" for stage, n in when))
    if turns and calm:
        share = lambda found, name: f"{mean(name in t.reasons for t in found):.0%}"  # noqa: E731
        out.append(f"  和没有大变阵的 {len(calm)} 回合比：" + "，".join(f"{name} {share(turns, name)} 比 {share(calm, name)}" for name in ANYTIME))
    if turns:
        out.append(_changed(digests, snap))
    if errands := [e for d in digests for e in d.errands]:
        most = Counter(e.goal for e in errands).most_common(MOST_GOALS)
        out.append(f"为解锁临时上人 {len(errands)} 次（{sum(bool(d.errands) for d in digests)} 局，一共 {sum(len(e.helpers) for e in errands)} 个），"
                   "来和走都不算进大变阵；最多的是给 " + "、".join(f"{snap.short_name(u)} {n} 次" for u, n in most))
    landed = [d.landed for d in digests if d.landed]
    if landed:
        out.append(f"定下来的那回合（{len(landed)} 局）：{count(landed, '局')}")
    return out


def _changed(digests: Sequence[Digest], snap: Snapshot) -> str:
    """大变阵换完以后是不是还走原来那条路，是不是就换成了最后的阵容。"""
    count: Counter[str] = Counter()
    turns = [(d, t) for d in digests for t in d.turns]
    for d, t in turns:
        before, after, final = (snap.comp(i) if i else None for i in (t.before, t.after, d.comp))
        count["没成型" if before is None or after is None else "原来" if same_line(before, after) else "别的"] += 1
        count["最后"] += after is not None and final is not None and same_line(after, final)
    return (f"  换成别的路 {count['别的']} 次，还是原来那条路 {count['原来']} 次，换之前或者换完还没成型 {count['没成型']} 次；换完就是最后那条路的 {count['最后']} 次。"
            f"中位上 {_middle(len(t.entered) for _, t in turns)} 个、留下 {_middle(t.stayed for _, t in turns)} 个")


def _pace(group: Sequence[Digest], snap: Snapshot, planner: Planner | None) -> str:
    """同一个阵容的几局，中位哪回合升到大搜的等级、一局搜几次。"""
    comp = snap.comp(group[0].comp) if group[0].comp else None
    if comp is None or planner is None or comp.id not in planner.stats:
        return ""
    level = planner.level(comp)
    when = [position(stage) for d in group if (stage := d.tempo.reached(level))]
    out = f"，{'中位 ' if len(when) > 1 else ''}{stage_at(median_low(when))} 升 {level}" if when else ""
    return out + f"，一局搜 {median(d.tempo.rolled for d in group):g} 次"


def _strength(digests: Sequence[Digest], snap: Snapshot, planner: Planner | None) -> list[str]:
    """最后的阵容在榜单上是哪一档、是几级大搜的，和榜单上所有人比：看得出他们是不是只挑强的走、偏爱哪种打法。旧版本的不算。"""
    found = [(d, comp) for d in digests if not d.old and d.comp and (comp := snap.comp(d.comp))]
    if not found:
        return []

    def split(kind: Callable[[Comp], str]) -> str:
        groups: dict[str, list[Digest]] = {}
        for d, comp in found:
            groups.setdefault(kind(comp), []).append(d)
        everyone: Counter[str] = Counter()
        for comp in snap.visible_comps():
            everyone[kind(comp)] += comp.share
        said = []
        for key in sorted(groups, key=lambda key: (TIERS.find(key), key)):
            places = [d.place for d in groups[key] if d.place]
            said.append(f"{key} {len(groups[key])} 局（{len(groups[key]) / len(found):.0%}，所有人里 {everyone[key] / everyone.total():.0%}"
                        + (f"；平均第 {mean(places):.2f}" if places else "") + "）")
        return "、".join(said)

    out = [f"最后的阵容在榜单上是哪一档（{len(found)} 局）：{split(lambda comp: comp.tier)}"]
    if planner is not None:
        out.append(f"  几级大搜：{split(lambda comp: f'{planner.level(comp)} 级' if comp.id in planner.stats else '没有数据')}")
    return out


def _starts(digests: Sequence[Digest], snap: Snapshot, planner: Planner | None) -> list[str]:
    """追三星的阵容，到定阵的回合主 C 手里几张：拿来校准 routes.START。"""
    if planner is None:
        return []
    seen: dict[int, list[int]] = {}
    for d in digests:
        comp = snap.comp(d.comp) if d.comp else None
        if comp is None or d.comp not in planner.stats:
            continue
        carry, start = planner.carry(comp), round_text(LOCK[planner.level(comp)][0])
        point = next((p for p in d.points if p.stage == start), None)
        if carry is not None and carry.cost < 4 and point is not None:
            seen.setdefault(carry.cost, []).append(point.stock.copies.get(carry.unit, 0))
    return [f"追{'二三'[cost - 2]}费的到定阵回合时，主 C 手里中位 {median(n):g} 张（{len(n)} 局；选路按 {START[cost]} 张算）"
            for cost, n in sorted(seen.items())]
