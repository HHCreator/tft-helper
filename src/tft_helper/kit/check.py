"""几个阵容网站互相核对：tools/mtft.py check（总表）、tools/mtft.py check 锤石（一个阵容）。

以 MetaTFT 的阵容为准，把 tactics.tools（另一家自动统计）和 TFT Academy（高手排的档）对上去。
三家分阵容的办法不一样，名字也不一样，所以按共同英雄来对（similarity）。
公开版不打包（packaging/TftHelper.spec）。说明见 docs/METATFT-KIT.md 的“和别的网站核对”。
"""

from __future__ import annotations

import argparse
import math
import re
import sys
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol, Sequence, TypeVar

from tft_helper import advisor
from tft_helper.data import ranks as rank_filter
from tft_helper.data.metatft import MetaTftError
from tft_helper.data.models import Comp, comp_tier
from tft_helper.data.snapshot import MIN_SHARE, Snapshot
from tft_helper.kit.cli import Kit, build_label, emit_json, find_comp, pct
from tft_helper.kit.sites import ACADEMY, TACTICS, Guide, SiteClient, SiteError, StatComp, StatSite, parse_academy, parse_tactics, rank_group

# 相似度到这个数才算同一个阵容。2026-12-22 用 19.2b 的真实数据逐个看过：0.7 以上的都对，0.6~0.67 的有对有错
MATCH = 0.7
# 攻略的主角英雄正好写在 MetaTFT 的阵容名字里时加这么多（心之钢 厄斐琉斯 和 心之钢 瑟提 的英雄几乎一样，靠它分）
MAIN_BONUS = 0.2
# 选取率差一倍扣（或加）这么多：一样像时大组对大组，别让选取率 0.2% 的变体抢走 5% 的那一组
SIZE_STEP = 0.04
# 两家平均名次差这么多才算有分歧（差一档是 0.25）
GAP = 0.2
# 名次 1~8 的标准差，用来估平均名次的误差
PLACE_SD = 2.3

T = TypeVar("T")


class _Board(Protocol):
    units: tuple[str, ...]
    carries: tuple[str, ...]


# ---------------------------------------------------------------------------
# 对阵容
# ---------------------------------------------------------------------------

def similarity(a: _Board, b: _Board) -> float:
    """两个阵容有多像，0~1：共同的英雄占两边全部英雄的比例，带装备的主力算得更重（一边是主力算 2，两边都是算 3）。"""

    def weight(unit: str) -> int:
        return 1 + (unit in a.carries) + (unit in b.carries)

    either = set(a.units) | set(b.units)
    both = set(a.units) & set(b.units)
    return sum(map(weight, both)) / sum(map(weight, either)) if either else 0.0


def closest(board: _Board, options: Sequence[T]) -> tuple[T | None, float]:
    best = max(options, key=lambda o: similarity(board, o), default=None)
    return best, similarity(board, best) if best is not None else 0.0


def pair_stats(comps: Sequence[Comp], stats: Sequence[StatComp]) -> dict[str, StatComp]:
    """MetaTFT 阵容 id → tactics.tools 的那一组，一对一，像的先配。

    选取率低于 MIN_SHARE 的小组不用：样本少，而且多半是没成型就出局的局（平均名次 6 以上）。
    """
    options = []
    for comp in comps:
        for stat in stats:
            like = similarity(comp, stat)
            if stat.share >= MIN_SHARE and like >= MATCH:
                options.append((like - SIZE_STEP * abs(_doublings(comp.share, stat.share)), comp.id, stat))
    out: dict[str, StatComp] = {}
    used: set[StatComp] = set()
    for _, comp_id, stat in sorted(options, key=lambda o: -o[0]):
        if comp_id not in out and stat not in used:
            out[comp_id] = stat
            used.add(stat)
    return out


def pair_guides(comps: Sequence[Comp], found: Sequence[Guide]) -> tuple[dict[str, list[Guide]], list[Guide]]:
    """(MetaTFT 阵容 id → 讲它的攻略, 对不上任何阵容的攻略)。一个阵容可以有几篇攻略，最有代表性的在前。"""
    paired: dict[str, list[tuple[Any, Guide]]] = {}
    alone: list[Guide] = []
    for guide in found:
        options = [
            (like + MAIN_BONUS * (guide.main in comp.name_ids) + SIZE_STEP * _doublings(comp.share, MIN_SHARE), like, comp)
            for comp in comps
            if (like := similarity(comp, guide)) >= MATCH
        ]
        if not options:
            alone.append(guide)
            continue
        _, like, comp = max(options, key=lambda o: o[0])
        # 平常就能玩的在前（X 档要特定的海克斯、装备），然后是上了榜的、更像的
        paired.setdefault(comp.id, []).append(((guide.tier == "X", not guide.listed, -like), guide))
    return {cid: [g for _, g in sorted(rows, key=lambda r: r[0])] for cid, rows in paired.items()}, alone


def _doublings(a: float, b: float) -> float:
    """a 是 b 的 2 的几次方倍；太小的选取率按 0.01% 算。"""
    return math.log2(max(a, 1e-4) / max(b, 1e-4))


# ---------------------------------------------------------------------------
# 核对结果
# ---------------------------------------------------------------------------

@dataclass
class Row:
    """一个 MetaTFT 阵容，和另外两家对它的说法。"""

    comp: Comp
    stat: StatComp | None = None
    guides: list[Guide] = field(default_factory=list)

    @property
    def guide(self) -> Guide | None:
        return self.guides[0] if self.guides else None

    @property
    def avg(self) -> float:
        """综合：两家平均名次的平均；tactics.tools 没有时就是 MetaTFT 的。"""
        return (self.comp.avg + self.stat.avg) / 2 if self.stat else self.comp.avg

    @property
    def gap(self) -> float | None:
        """tactics.tools 减 MetaTFT：正数说明 MetaTFT 给得更好。"""
        return self.stat.avg - self.comp.avg if self.stat else None

    @property
    def disagree(self) -> bool:
        """两家数据差得多，而且不是样本少造成的（超过两倍误差）。"""
        if self.stat is None or not self.comp.count:
            return False
        noise = PLACE_SD * math.sqrt(1 / self.comp.count + 1 / self.stat.count)
        return abs(self.gap) >= max(GAP, 2 * noise)

    @property
    def agreed_good(self) -> bool:
        """两家数据合起来是 S、A 档，高手也排 S、A。"""
        return bool(self.stat and self.guide and comp_tier(self.avg) in "SA" and self.guide.tier in ("S", "A"))

    @property
    def verdict(self) -> str:
        good = comp_tier(self.avg) in "SA"
        if self.guide is None:
            text = "数据好，没有攻略" if good else "数据一般，没有攻略"
        elif self.guide.tier == "X":
            text = "攻略说要有特定的海克斯或装备才玩"
        elif self.guide.tier in ("S", "A"):
            text = "都看好" if good else "攻略看好，数据一般"
        else:
            text = f"数据好，攻略只排 {self.guide.tier}" if good else "都不算强"
        if self.stat is None:
            text += "（只有 MetaTFT 一家数据）"
        elif self.disagree:
            text += f"；两家数据差 {abs(self.gap):.2f}，MetaTFT 给得{'好' if self.gap > 0 else '差'}"
        return text


@dataclass
class Report:
    rows: list[Row]                                  # 全部 MetaTFT 阵容，综合名次好的在前
    lone_stats: list[tuple[StatComp, Comp | None, float]]     # tactics.tools 有、没对上的：(那一组, 最像的 MetaTFT 阵容, 相似度)
    lone_guides: list[tuple[Guide, StatComp | None]]          # TFT Academy 有、MetaTFT 没有的：(攻略, tactics.tools 里一样的那一组)

    def row(self, comp_id: str) -> Row:
        return next(r for r in self.rows if r.comp.id == comp_id)


def build_report(comps: Sequence[Comp], stats: Sequence[StatComp], found: Sequence[Guide]) -> Report:
    by_stat = pair_stats(comps, stats)
    by_guide, alone = pair_guides(comps, found)
    rows = [Row(c, by_stat.get(c.id), by_guide.get(c.id, [])) for c in comps]
    rows.sort(key=lambda r: r.avg)
    used = set(by_stat.values())
    lone_stats = [(g, *closest(g, comps)) for g in stats if g.share >= MIN_SHARE and g not in used]
    lone_guides = []
    for guide in alone:
        stat, like = closest(guide, stats)
        lone_guides.append((guide, stat if like >= MATCH else None))
    return Report(rows, lone_stats, lone_guides)


# ---------------------------------------------------------------------------
# 命令
# ---------------------------------------------------------------------------

def cmd_check(kit: Kit, a: argparse.Namespace) -> int:
    s = kit.snap
    text = " ".join(a.name)
    comp = find_comp(kit, text) if text else None
    site, found, problems = _load(s, a.fresh)
    for problem in problems:
        print(f"注意：{problem}", file=sys.stderr)
    if site is None and found is None:
        print("另外两家都连不上，没法核对", file=sys.stderr)
        return 2
    report = build_report(s.comps, site.comps if site else (), found or ())
    if text and comp is None:
        report = _with_unit(s, text, report)
        if not report.lone_stats and not report.lone_guides:
            return 1
        if a.json:
            emit_json({"rows": [], "not_in_metatft": _lone_json(report), "problems": problems})
            return 0
        print("MetaTFT 没有，别的网站有：")
        _print_lone(s, report)
        return 0
    if comp is not None:
        row = report.row(comp.id)
        try:
            levels = _metatft_levels(kit, comp)
        except MetaTftError as exc:   # 少了这一段照样能核对
            print(f"注意：{exc}", file=sys.stderr)
            levels = {}
        if a.json:
            emit_json(_row_json(row) | {"levels": _level_rows(levels, row.stat)})
            return 0
        _print_sources(kit, s, site, found)
        _print_row(s, report, row, levels, site)
        return 0
    rows = report.rows if a.all else [r for r in report.rows if r.comp.share >= MIN_SHARE and (r.stat or r.guides)]
    shown = rows[: a.top] if a.top else rows
    if a.json:
        emit_json({"rows": [_row_json(r) for r in shown], "not_in_metatft": _lone_json(report), "problems": problems})
        return 0
    _print_sources(kit, s, site, found)
    _print_table(s, report, shown, len(rows), a.all)
    return 0


def _with_unit(s: Snapshot, text: str, report: Report) -> Report:
    """MetaTFT 没有这个英雄的阵容时，只留别的网站上有它的（例如 10 级才能上的娑娜）。"""
    wanted = {api for _, api, _ in advisor.find(s, text, ("unit",))}
    return Report(
        [], [x for x in report.lone_stats if wanted & set(x[0].units)], [x for x in report.lone_guides if wanted & set(x[0].units)]
    )


def _load(s: Snapshot, fresh: bool) -> tuple[StatSite | None, tuple[Guide, ...] | None, list[str]]:
    """两家的数据；连不上的那家是 None，另一家照样用。"""
    client = SiteClient(fresh=fresh)
    problems: list[str] = []

    def attempt(load: Callable[[], T]) -> T | None:
        try:
            return load()
        except SiteError as exc:
            problems.append(str(exc))
            return None

    try:
        number = re.search(r"\d+", s.tft_set)
        site = attempt(lambda: _tactics(client, s))
        found = attempt(lambda: parse_academy(client.academy(int(number.group()) if number else 0), s))
        return site, found, problems
    finally:
        client.close()


def _tactics(client: SiteClient, s: Snapshot) -> StatSite:
    group, ranks = rank_group(s.ranks_used or s.ranks)
    return parse_tactics(client.tactics(group), ranks, s)


def place_gaps(s: Snapshot, fresh: bool = False) -> dict[str, float]:
    """阵容 id → tactics.tools 的平均名次减 MetaTFT 的，只有两家都有的阵容（开发者功能“选路”用）。连不上时抛 SiteError。"""
    client = SiteClient(fresh=fresh)
    try:
        site = _tactics(client, s)
    finally:
        client.close()
    comps = {c.id: c for c in s.comps}
    return {comp_id: stat.avg - comps[comp_id].avg for comp_id, stat in pair_stats(s.comps, site.comps).items()}


def _metatft_levels(kit: Kit, comp: Comp) -> dict[int, tuple[float, float]]:
    """MetaTFT 阵容详情里，最后停在每一级的 (比例, 平均名次)。"""
    raw = kit.client.comp_details(comp.id, kit.snap.cluster_id).get("results") or {}
    rows = [(int(r["level"]), int(r.get("count") or 0), float(r.get("avg") or 0)) for r in raw.get("final_levels") or []]
    total = sum(n for _, n, _ in rows) or 1
    return {level: (n / total, avg) for level, n, avg in rows}


def _level_rows(levels: dict[int, tuple[float, float]], stat: StatComp | None) -> list[dict[str, float]]:
    """两家都有一定局数（3% 以上）的等级，各自的比例和平均名次。"""
    if stat is None:
        return []
    return [
        {"level": lvl, "metatft_share": levels[lvl][0], "metatft_avg": levels[lvl][1], "tactics_share": share, "tactics_avg": avg}
        for lvl, share, avg in stat.levels
        if share >= 0.03 and levels.get(lvl, (0, 0))[0] >= 0.03
    ]


# ---- 文字 ----

def _names(s: Snapshot, units: Sequence[str]) -> str:
    return " ".join(s.short_name(u) for u in units)


def _print_sources(kit: Kit, s: Snapshot, site: StatSite | None, found: Sequence[Guide] | None) -> None:
    print(kit.header())
    if site:
        ranks = rank_filter.label(site.ranks)
        wanted = rank_filter.label(s.ranks_used or s.ranks)
        note = "" if ranks == wanted else f"（没有单独的“{wanted}”数据，用最接近的）"
        days = " 到 ".join(d[5:] for d in site.dates if d)
        print(f"{TACTICS} {site.patch}（排位，{ranks}{note}，{days}，{site.count:,} 个阵容样本）")
        if s.patch and site.patch != s.patch:   # 刚更新版本的那一两天
            print(f"注意：MetaTFT 是 {s.patch}，{TACTICS} 是 {site.patch}，版本不一样，名次不能直接比")
    if found is not None:
        latest = max((g.updated for g in found), default="")
        print(f"{ACADEMY}（高手排的档，{len(found)} 篇攻略，最近更新 {latest[5:]}；X=要有特定的海克斯或装备才玩，*=没上榜的变体）")


def _stat_cell(avg: float, share: float) -> str:
    return f"{comp_tier(avg)}{avg:.2f} {pct(share):>4}%"


def _guide_tier(guide: Guide | None) -> str:
    return "-" if guide is None else (guide.tier or "?") + ("" if guide.listed else "*")


def _print_table(s: Snapshot, report: Report, rows: Sequence[Row], total: int, everything: bool) -> None:
    print("综合=两家平均名次的平均（tactics.tools 没有时只有 MetaTFT）；差=tactics.tools 减 MetaTFT，!=差得多；百分数是选取率")
    good = [r.comp.name for r in report.rows if r.agreed_good]
    if good:
        print(f"【都看好】{len(good)} 个：" + "、".join(good))
    print(f"【对照】{len(rows)}/{total} 个")
    print("#  综合  MetaTFT      tactics      差     攻略 名字 | 看法")
    for i, r in enumerate(rows, 1):
        stat = _stat_cell(r.stat.avg, r.stat.share) if r.stat else "-"
        gap = f"{r.gap:+.2f}{'!' if r.disagree else ''}" if r.stat else ""
        title = f"（{r.guide.title}）" if r.guide else ""
        print(f"{i:<2} {comp_tier(r.avg)}{r.avg:.2f} {_stat_cell(r.comp.avg, r.comp.share):12} {stat:12} {gap:6} {_guide_tier(r.guide):3} "
              f"{r.comp.name} [{r.comp.id}]{title} | {r.verdict}")
    if report.lone_stats or report.lone_guides:
        print("【别的网站有、MetaTFT 没有单独列的】")
        _print_lone(s, report)
    if not everything:
        alone = [r.comp.name for r in report.rows if r.comp.share >= MIN_SHARE and not r.stat and not r.guides]
        if alone:
            print(f"只有 MetaTFT 有、没法核对的 {len(alone)} 个：" + "、".join(alone))
        print("（--all 列出全部阵容，包括冷门的；check 名字 看一个阵容的详细对照）")


def _print_row(s: Snapshot, report: Report, row: Row, levels: dict[int, tuple[float, float]], site: StatSite | None) -> None:
    comp, stat = row.comp, row.stat
    print(f"【{comp.name}】[{comp.id}] 综合 {comp_tier(row.avg)} {row.avg:.2f} —— {row.verdict}")
    print(f"MetaTFT        {comp.tier} {comp.avg:.2f}  top4 {pct(comp.top4)}%  win {pct(comp.win)}%  pick {pct(comp.share)}%  n={comp.count:,}")
    if stat:
        print(f"{TACTICS}  {comp_tier(stat.avg)} {stat.avg:.2f}  top4 {pct(stat.top4)}%  win {pct(stat.win)}%  pick {pct(stat.share)}%  "
              f"n={stat.count:,}  相似度 {similarity(comp, stat):.2f}")
    elif site:
        near, like = closest(comp, [g for g in site.comps if g.share >= MIN_SHARE])
        if near is not None:
            owner = next((r.comp.name for r in report.rows if r.stat is near), "")
            print(f"{TACTICS}  没有单独的一组，最像的是{f'对到“{owner}”的那组' if owner else ''}"
                  f"（相似度 {like:.2f}，平均 {near.avg:.2f}）：{_names(s, near.units)}")
    for g in row.guides:
        print(f"{ACADEMY}    {_guide_tier(g)} {g.title}（{g.subtitle}，{g.style}，{g.updated[5:]} 更新，相似度 {similarity(comp, g):.2f}）{g.url}")
    _print_levels(row, _level_rows(levels, stat))
    _print_units(s, row)
    _print_items(s, row)


def _print_levels(row: Row, rows: list[dict[str, float]]) -> None:
    if not rows:
        return
    print("最后停在各等级的平均名次（MetaTFT / tactics.tools，括号里是局数比例；MetaTFT 的详情不分段位）：")
    print("  " + "  ".join(
        f"{r['level']}级 {r['metatft_avg']:.2f} / {r['tactics_avg']:.2f}（{pct(r['metatft_share'], 0)}% / {pct(r['tactics_share'], 0)}%）" for r in rows
    ))
    usual = [r for r in rows if r["tactics_share"] >= 0.1]
    if row.disagree and usual and all(abs(r["metatft_avg"] - r["tactics_avg"]) < GAP / 2 for r in usual):
        print("  停在同一等级时两家差不多，差别来自各等级的局占多少（两家分阵容的办法不一样）")


def _print_units(s: Snapshot, row: Row) -> None:
    """MetaTFT 的阵容，和另外两家比少了谁、多了谁。"""
    print("英雄：")
    print(f"  MetaTFT：{_names(s, row.comp.units)}")

    def compare(name: str, units: Sequence[str], rates: dict[str, float]) -> None:
        # 最常见的棋盘里没有它，但这一组里不少局有：写上比例
        missing = [s.short_name(u) + (f"（{pct(rates[u], 0)}% 的局有）" if rates.get(u, 0) >= 0.1 else "") for u in row.comp.units if u not in units]
        extra = [s.short_name(u) for u in units if u not in row.comp.units]
        parts = [head + "、".join(who) for head, who in (("没有 ", missing), ("多了 ", extra)) if who]
        print(f"  {name}：{'；'.join(parts) or '一样'}")

    if row.stat:
        compare(TACTICS, row.stat.units, row.stat.unit_rates)
    if row.guide:
        compare(ACADEMY, row.guide.units, {})


def _print_items(s: Snapshot, row: Row) -> None:
    comp, stat, guide = row.comp, row.stat, row.guide
    print("装备：")
    for unit in dict.fromkeys([b.unit for b in comp.builds] + list(stat.carries if stat else ())):
        build = comp.best_build(unit)
        parts = []
        if build:
            parts.append("MetaTFT 推荐 " + build_label(s, build.items))
        if stat and stat.items.get(unit):
            parts.append(f"{TACTICS} 常带 " + "、".join(f"{s.name(i)} {pct(rate, 0)}%" for i, rate in stat.items[unit][:4]))
        if guide and guide.items.get(unit):
            parts.append("攻略 " + build_label(s, guide.items[unit]))
        if parts:
            print(f"  {s.short_name(unit)}：" + "；".join(parts))


def _print_lone(s: Snapshot, report: Report) -> None:
    for stat, comp, like in report.lone_stats:
        near = f"（最像 {comp.name}，相似度 {like:.2f}）" if comp else ""
        print(f"  {TACTICS} {_stat_cell(stat.avg, stat.share)}：{_names(s, stat.units)}{near}")
    for guide, stat in report.lone_guides:
        data = f"；{TACTICS} 平均 {stat.avg:.2f}，{stat.count:,} 局" if stat else ""
        print(f"  {ACADEMY} {_guide_tier(guide)} {guide.title}（{guide.subtitle}，{guide.style}）：{_names(s, guide.units)}{data} {guide.url}")


# ---- JSON ----

def _stat_json(g: StatComp) -> dict[str, Any]:
    return {
        "site": TACTICS, "avg": g.avg, "tier": comp_tier(g.avg), "top4": g.top4, "win": g.win, "share": g.share, "count": g.count,
        "units": g.units, "carries": g.carries,
    }


def _guide_json(g: Guide) -> dict[str, Any]:
    return {
        "site": ACADEMY, "title": g.title, "subtitle": g.subtitle, "tier": g.tier, "listed": g.listed, "style": g.style,
        "units": g.units, "url": g.url, "updated": g.updated,
    }


def _lone_json(report: Report) -> list[dict[str, Any]]:
    return [_stat_json(g) for g, _, _ in report.lone_stats] + [_guide_json(g) for g, _ in report.lone_guides]


def _row_json(row: Row) -> dict[str, Any]:
    c = row.comp
    return {
        "id": c.id, "name": c.name, "avg": row.avg, "tier": comp_tier(row.avg), "gap": row.gap, "disagree": row.disagree, "verdict": row.verdict,
        "metatft": {"avg": c.avg, "tier": c.tier, "top4": c.top4, "win": c.win, "share": c.share, "count": c.count, "units": c.units},
        "tactics": _stat_json(row.stat) | {"similarity": similarity(c, row.stat)} if row.stat else None,
        "academy": [_guide_json(g) | {"similarity": similarity(c, g)} for g in row.guides],
    }
