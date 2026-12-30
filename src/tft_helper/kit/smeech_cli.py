"""史密奇路线：tools/mtft.py smeech [阵容]（怎么换在 wide.py，上了他好多少来自 tactics.tools 的 Explorer）。"""

from __future__ import annotations

import argparse
import sys
from typing import Any

from tft_helper import wide
from tft_helper.data import pairs as pairing
from tft_helper.data.models import Comp
from tft_helper.data.pairs import Around, Link, Totals, link
from tft_helper.data.snapshot import Snapshot
from tft_helper.data.tactics import SITE, SiteError, TacticsClient
from tft_helper.kit.cache import cache_dir
from tft_helper.kit.cli import Kit, emit_json, find_comp, pct, pick_one, unit_label

RARE = 0.05            # 主 C 在场的局里，不到这么多有史密奇的，总表里不列


def cmd_smeech(kit: Kit, a: argparse.Namespace) -> int:
    s, goal = kit.snap, wide.goal_of(kit.snap)
    if not goal:
        print("这个版本没有史密奇，或者他的解锁条件不是几个羁绊了", file=sys.stderr)
        return 1
    have, emblems = _ids(kit, a.have, "unit"), _ids(kit, a.emblem, "trait")
    if have is None or emblems is None:
        return 1
    comps = s.visible_comps()
    if a.name:
        comp = find_comp(kit, " ".join(a.name))
        if comp is None:
            return 1
        comps = [comp]
    try:
        with TacticsClient(fresh=a.fresh, directory=cache_dir()) as client:
            found = pairing.tactics_totals(client, s), pairing.around_tactics(client, s, [wide.SMEECH])
    except SiteError as exc:
        print(f"注意：{exc}", file=sys.stderr)
        found = None
    ways = [(c, _worth(c, found), wide.for_comp(s, c, have=have, emblems=emblems, top=a.top or 5 if a.name else 1)) for c in comps]
    if not a.name:
        ways = [w for w in ways if a.all or w[2] and (wide.SMEECH in w[0].units or w[1] and w[1].share >= RARE)]
        ways = sorted(ways, key=lambda w: (wide.SMEECH not in w[0].units, w[0].avg))[: a.top or None]
    if a.json:
        emit_json({"goal": goal, "comps": [_json(s, *w) for w in ways]})
        return 0
    print(kit.header())
    print(f"史密奇：到 {wide.LEVEL} 级，场上开着 {goal} 个非单人羁绊就解锁。换上去的一星就行，解锁以后换回来")
    (_one if a.name else _table)(s, ways)
    return 0


def _ids(kit: Kit, names: list[str] | None, kind: str) -> list[str] | None:
    out = []
    for name in names or ():
        hit = pick_one(kit, name, (kind,))
        if hit is None:
            return None
        out.append(hit[1])
    return out


def _worth(comp: Comp, found: tuple[Totals, Around] | None) -> Link | None:
    """这套的主 C 和史密奇一起上时，比主 C 平时好多少。"""
    if found is None:
        return None
    totals, around = found
    carry = next((u for u in comp.carries if u != wide.SMEECH), "")
    base = totals.units.get(carry)
    return link(Around(base), around.mates.get(carry), totals.units.get(wide.SMEECH), totals) if base else None


def _swap(s: Snapshot, x: wide.Swap) -> str:
    out = f"换下 {'、'.join(unit_label(s, u) for u in x.out)}，" if x.out else ""
    return f"{out}换上 {'、'.join(unit_label(s, u) for u in x.add)}" if x.add else "不用换，已经够了"


def _started(s: Snapshot, comp: Comp) -> int:
    return len(wide.active(s, (u for u in comp.units if u != wide.SMEECH)))


Way = tuple[Comp, Link | None, list[wide.Swap]]


def _table(s: Snapshot, ways: list[Way]) -> None:
    print("*=最终阵容里就有他；好多少=主 C 有他时比平时好几名，括号里再减去他本身好多少；常上=主 C 在场的局里多少有他\n"
          "档 平均   好多少        常上  已开 补几个 | 阵容 [id] | 最省的换法")
    for comp, worth, swaps in ways:
        gain = f"{worth.gain:+.2f}（{worth.beyond:+.2f}） {pct(worth.share, 0):>3}%" if worth else f"{'-':>18}"
        mark = "*" if wide.SMEECH in comp.units else " "
        plan = f"{len(swaps[0].add)}   | {comp.name} [{comp.id}] | {_swap(s, swaps[0])}" if swaps else f"-   | {comp.name} [{comp.id}] | 换 {wide.MOST} 个也凑不出"
        print(f"{comp.tier}{mark} {comp.avg:.2f}  {gain}   {_started(s, comp)}    {plan}")


def _one(s: Snapshot, ways: list[Way]) -> None:
    comp, worth, swaps = ways[0]
    print(f"{comp.name} [{comp.id}]：{' '.join(unit_label(s, u, comp) for u in comp.units)}")
    if worth:
        print(f"主 C 有史密奇时平均 {worth.avg:.2f}，比平时 {worth.gain:+.2f}（再减去史密奇本身好多少是 {worth.beyond:+.2f}），"
              f"{pct(worth.share, 0)}% 的局有他（{SITE}，{worth.count:,} 局）")
    opened = wide.active(s, (u for u in comp.units if u != wide.SMEECH))
    print(f"不算他已经开着 {len(opened)} 个：{'、'.join(s.name(t) for t in opened)}")
    if not swaps:
        print(f"换 {wide.MOST} 个也凑不出来")
    for i, x in enumerate(swaps, 1):
        new = [s.name(t) for t in x.traits if t not in opened]
        gone = [s.name(t) for t in opened if t not in x.traits]
        print(f"{i}. {_swap(s, x)}（{x.gold} 块）：多开 {'、'.join(new)}" + (f"；断了 {'、'.join(gone)}" if gone else ""))


def _json(s: Snapshot, comp: Comp, worth: Link | None, swaps: list[wide.Swap]) -> dict[str, Any]:
    def named(ids: tuple[str, ...]) -> list[dict[str, str]]:
        return [{"id": i, "name": s.name(i)} for i in ids]

    return {
        "id": comp.id, "name": comp.name, "avg": comp.avg, "has_smeech": wide.SMEECH in comp.units, "with_smeech": worth._asdict() if worth else None,
        "active": _started(s, comp),
        "swaps": [{"out": named(x.out), "add": named(x.add), "traits": named(x.traits), "gold": x.gold, "lost": x.lost} for x in swaps],
    }
