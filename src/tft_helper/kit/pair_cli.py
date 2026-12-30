"""棋子搭配：tools/mtft.py pair 巴德 迅击鼓手（数据和算法在 data/pairs.py，说明见 docs/METATFT-KIT.md 的“棋子搭配”）。

一到三个条件（英雄，或者羁绊加人数），列出这时还有谁、开着什么羁绊、带什么装备名次最好。
两份数据并排：tactics.tools 的全部棋盘，MetaTFT 的低人口（最后停在 5 到 7 级）棋盘。
"""

from __future__ import annotations

import argparse
import re
import sys
from typing import Any, Callable, Iterable, Mapping

from tft_helper.data import pairs as pairing
from tft_helper.data.metatft import MetaTftError
from tft_helper.data.models import ITEM_KIND_LABELS
from tft_helper.data.pairs import Around, Link, Stat, Totals, TraitAt, link
from tft_helper.data.snapshot import Snapshot
from tft_helper.data.tactics import MAX_FILTERS, SITE, SiteError, TacticsClient
from tft_helper.kit.cache import cache_dir
from tft_helper.kit.cli import Kit, emit_json, pct, pick_one, unit_label

SORTS = {"beyond": lambda x: x.beyond, "gain": lambda x: x.gain, "share": lambda x: -x.share}
TOP = 15                    # 不写 --top 时每张表列这么多
EARLY_MIN = 300             # 低人口那份局数少，至少要这么多才写
KINDS = ("artifact", "radiant", "emblem", "craftable")


def trait_label(s: Snapshot, trait: str, level: int) -> str:
    needed = s.traits[trait].needed(level)
    return f"{s.name(trait)}{needed if needed is not None else f'第{level}档'}"


def parse_conditions(kit: Kit, words: Iterable[str]) -> tuple[list[str], list[TraitAt]] | None:
    """每个词是一个英雄，或者羁绊加人数（迅击鼓手4；不写人数就是最低一档）。"""
    units: list[str] = []
    traits: list[TraitAt] = []
    for word in words:
        found = re.fullmatch(r"(.*?\D)(\d{1,2})", word)
        name, people = (found[1], int(found[2])) if found else (word, 0)
        hit = pick_one(kit, name, ("unit", "trait"))
        if hit is None:
            return None
        kind, api = hit
        if kind == "unit":
            units.append(api)
            continue
        steps = kit.snap.traits[api].breakpoints
        level = sum(people >= n for n in steps) if people else 1
        if not level:
            print(f"{kit.snap.name(api)}至少要 {steps[0]} 个人", file=sys.stderr)
            return None
        traits.append((api, level))
    return units, traits


def cmd_pair(kit: Kit, a: argparse.Namespace) -> int:
    if a.fetch:
        return _fetch(kit)
    if not 1 <= len(a.name) <= MAX_FILTERS:
        print(f"写 1 到 {MAX_FILTERS} 个英雄或羁绊，例如 pair 巴德 迅击鼓手3", file=sys.stderr)
        return 1
    conditions = parse_conditions(kit, a.name)
    if conditions is None:
        return 1
    s, (units, traits) = kit.snap, conditions
    problems: list[str] = []

    def attempt(load: Callable[[], tuple[Totals, Around]]) -> tuple[Totals, Around]:
        try:
            return load()
        except (SiteError, MetaTftError) as exc:
            problems.append(str(exc))
            return Totals(), Around((0, pairing.EVERYONE))

    with TacticsClient(fresh=a.fresh, directory=cache_dir()) as client:
        final = attempt(lambda: (pairing.tactics_totals(client, s), pairing.around_tactics(client, s, units, traits)))
    early = attempt(lambda: (pairing.metatft_totals(kit.client, s)[0], pairing.around_metatft(kit.client, s, units, traits)))
    for problem in problems:
        print(f"注意：{problem}", file=sys.stderr)
    if len(problems) == 2:
        return 2
    if not final[1].base[0] and not early[1].base[0]:
        print("没有这样的棋盘", file=sys.stderr)
        return 1
    mates = _rows(final, early, lambda x: x.mates, lambda t: t.units, a)
    others = [row for row in _rows(final, early, lambda x: x.traits, lambda t: t.traits, a) if row[0] not in traits]
    items = _items(s, *final)
    names = [s.name(u) for u in units] + [trait_label(s, *t) for t in traits]
    if a.json:
        emit_json(_json(s, names, final[1], early[1], mates, others, items))
        return 0
    _print(kit, a, names, units, final[1], early[1], mates, others, items)
    return 0


def _fetch(kit: Kit) -> int:
    def progress(done: int, total: int) -> None:
        if done % 40 == 0:
            print(f"{done}/{total}", file=sys.stderr)

    pairs, problems = pairing.fetch_pairs(kit.snap, progress=progress)
    for problem in problems:
        print(f"注意：{problem}", file=sys.stderr)
    for name, found in (("全部", pairs.final), ("5 到 7 级", pairs.early)):
        if found:
            print(f"{name}：{found.source} {found.patch}，{len(found.units)} 个英雄，{found.totals.base[0]:,} 个棋盘")
    return 0 if pairs else 2


Row = tuple[Any, Link | None, Link | None]      # (英雄或者羁绊, 全部的, 低人口的)


def _rows(
    final: tuple[Totals, Around], early: tuple[Totals, Around], pick: Callable[[Around], Mapping[Any, Stat]],
    total: Callable[[Totals], Mapping[Any, Stat]], a: argparse.Namespace,
) -> list[Row]:
    def links(found: tuple[Totals, Around]) -> dict[Any, Link]:
        totals, around = found
        out = {k: link(around, stat, total(totals).get(k), totals) for k, stat in pick(around).items()}
        return {k: x for k, x in out.items() if x is not None}

    mine, low = links(final), {k: x for k, x in links(early).items() if x.count >= EARLY_MIN}
    first = mine or low                      # tactics.tools 连不上时按低人口的排
    kept = [k for k, x in first.items() if x.share >= a.min_share / 100]
    return [(k, mine.get(k), low.get(k)) for k in sorted(kept, key=lambda k: SORTS[a.sort](first[k]))]


def _items(s: Snapshot, totals: Totals, around: Around) -> dict[str, list[tuple[str, Link]]]:
    """第一个英雄带的装备：种类 → 好的在前。"""
    out: dict[str, list[tuple[str, Link]]] = {kind: [] for kind in KINDS}
    for item, stat in around.items.items():
        kind = s.items[item].kind if item in s.items else ""
        found = link(around, stat, None, totals)
        if kind in out and found and found.count >= EARLY_MIN:
            out[kind].append((item, found))
    return {kind: sorted(rows, key=lambda r: r[1].gain) for kind, rows in out.items() if rows}


def _cell(x: Link | None) -> str:
    return f"{x.beyond:+.2f} {x.gain:+.2f} {pct(x.share, 0):>3}% {x.count:>9,}" if x else "-"


def _print(
    kit: Kit, a: argparse.Namespace, names: list[str], units: list[str], final: Around, early: Around,
    mates: list[Row], others: list[Row], items: dict[str, list[tuple[str, Link]]],
) -> None:
    s, top = kit.snap, a.top or TOP
    print(kit.header())
    print(f"【{' + '.join(names)}】", end="")
    for name, x in ((f"全部（{SITE}）", final), ("最后停在 5 到 7 级（MetaTFT）", early)):
        if x.base[0]:
            print(f" {name}平均 {x.base[1]:.2f}，{x.base[0]:,} 局", end="；" if x is final else "")
    print("\n差=一起时的平均名次减上面的平均，负数更好；合=再减去对方本身好多少，看是不是真的合得来；%=这些局里有多少这样；都是打完时的棋盘")
    for title, rows, label in (("一起上谁", mates, lambda u: unit_label(s, u)), ("开什么羁绊", others, lambda t: trait_label(s, *t))):
        print(f"【{title}】{min(top, len(rows))}/{len(rows)} 个\n   合    差    %        局 | 5 到 7 级：合 差 % 局 | 名字")
        for key, mine, low in rows[:top]:
            print(f"{_cell(mine):27} | {_cell(low):27} | {label(key)}")
    if items:
        print(f"【{s.name(units[0])} 带什么】（括号里是比上面的平均好多少，多少局）")
        for kind, found in items.items():
            print(f"  {ITEM_KIND_LABELS[kind]}：" + "、".join(f"{s.name(i)}（{x.gain:+.2f}，{x.count:,}）" for i, x in found[:top]))


def _json(s: Snapshot, names: list[str], final: Around, early: Around, mates: list[Row], others: list[Row], items: dict[str, Any]) -> dict[str, Any]:
    def side(x: Link | None) -> dict[str, Any] | None:
        return x._asdict() if x else None

    def base(x: Around) -> dict[str, Any]:
        return {"count": x.base[0], "avg": x.base[1]}

    return {
        "conditions": names, "final": base(final), "early": base(early),
        "units": [{"id": u, "name": s.name(u), "final": side(x), "early": side(y)} for u, x, y in mates],
        "traits": [{"id": t[0], "level": t[1], "name": trait_label(s, *t), "final": side(x), "early": side(y)} for t, x, y in others],
        "items": {kind: [{"id": i, "name": s.name(i), **x._asdict()} for i, x in rows] for kind, rows in items.items()},
    }
