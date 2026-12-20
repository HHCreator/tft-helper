"""把阵容、装备、海克斯拼成小窗里显示的富文本（QLabel 支持的 HTML 子集）。不依赖 Qt，测试直接调用。

每一行是一个 <p>（段落间距比 <br> 好控制），小标题是上边距大一点的段落。
"""

from __future__ import annotations

from typing import Mapping, Sequence

from tft_helper import advisor
from tft_helper.data.models import Augment, Comp, CompDetail, UnitBuild
from tft_helper.data.snapshot import Snapshot
from tft_helper.ui.theme import (
    DIM,
    GOOD,
    LINK,
    RARITY_COLORS,
    STAR,
    TIER_COLORS,
    WARN,
    dim,
    e,
    keep,
    p,
    pct,
    span,
    tier_badge,
    unit_html,
)


def count_text(n: int) -> str:
    return f"{n / 10000:.1f} 万" if n >= 10000 else f"{n} "


def section(title: str, hint: str = "") -> str:
    return p(f"<b>{e(title)}</b>" + (f"&nbsp; {dim(hint, 10)}" if hint else ""), top=9)


def units_line(snap: Snapshot, comp: Comp, units: Sequence[str] | None = None) -> str:
    return " ".join(
        unit_html(snap, u, star=u in comp.three_stars, bold=u in comp.carries)
        for u in (units if units is not None else comp.units)
    )


def item_with_recipe(snap: Snapshot, item_id: str) -> str:
    item = snap.items.get(item_id)
    name = e(snap.name(item_id))
    if item and len(item.composition) == 2:
        return name + dim(" " + "+".join(snap.name(c) for c in item.composition), 10)
    return name


def builds_table(snap: Snapshot, comp: Comp, builds: Sequence[UnitBuild]) -> str:
    rows = []
    for b in builds:
        items = "<br>".join(item_with_recipe(snap, i) for i in b.items)
        rows.append(
            f"<tr><td style='padding:3px 8px 3px 0'>{unit_html(snap, b.unit, star=b.unit in comp.three_stars, bold=True)}</td>"
            f"<td style='padding:3px 0'>{items}</td></tr>"
        )
    return "<table cellspacing='0' cellpadding='0' style='margin-top:2px'>" + "".join(rows) + "</table>"


def _first_board_per_level(detail: CompDetail):
    seen: set[int] = set()
    for b in detail.early_boards:
        if b.level not in seen:
            seen.add(b.level)
            yield b


def level_steps(detail: CompDetail) -> str:
    return " → ".join(f"<b>{lvl}</b>{dim('级 ' + stage, 10)}" for lvl, stage in detail.level_timings if lvl <= 10)


# ---------------------------------------------------------------------------
# 阵容
# ---------------------------------------------------------------------------

def comp_row_html(snap: Snapshot, comp: Comp, hits: Sequence[str] = ()) -> str:
    short, _ = advisor.levelling_info(comp.levelling)
    head = (
        f"{tier_badge(comp.tier)}&nbsp; <b>{e(comp.name)}</b>&nbsp; {span(short, STAR, size=11)}"
        f"&nbsp; {dim('平均')} {span(f'{comp.avg:.2f}', TIER_COLORS.get(comp.tier, DIM))}"
        f"&nbsp; {dim('前四 ' + pct(comp.top4, 0))}"
    )
    out = p(head) + p(units_line(snap, comp), top=2)
    if hits:
        out += p(dim("命中：" + "、".join(snap.name(h) for h in hits), 10))
    return out


def comp_summary_html(snap: Snapshot, comp: Comp) -> str:
    short, long = advisor.levelling_info(comp.levelling)
    parts = [
        p(f'{tier_badge(comp.tier)}&nbsp; <span style="font-size:14px; font-weight:bold">{e(comp.name)}</span>'),
        p(dim(
            f"平均名次 {comp.avg:.2f} · 前四 {pct(comp.top4)} · 吃鸡 {pct(comp.win)} · "
            f"选取率 {pct(comp.share)} · {count_text(comp.count)}盘"
        ), top=3),
        p(f"{span(short, STAR, bold=True)}&nbsp; {e(long)}", top=3),
        section("最终阵容", "粗体=主 C / 主坦，★=常追三星，颜色=费用"),
        p(units_line(snap, comp), top=2),
    ]
    if comp.traits:
        traits = " ".join(f"{e(keep(snap.name(t.id)))}{dim(str(t.needed or ''), 10)}" for t in comp.traits)
        parts += [section("羁绊", "数字=这一档要几个人"), p(traits, top=2)]
    if comp.builds:
        parts += [section("主 C 出装", "小字是合成用的散件"), builds_table(snap, comp, comp.builds)]
    if comp.augments:
        augs = "、".join(f"{e(snap.name(a.id))}{dim(a.tier, 10)}" for a in comp.augments)
        parts += [section("推荐海克斯"), p(augs, top=2)]
    return "".join(parts)


def detail_html(snap: Snapshot, comp: Comp, detail: CompDetail | None, error: str = "") -> str:
    if error:
        return section("升级节奏 / 前期过渡") + p(span("没下载到：" + error, WARN))
    if detail is None:
        return section("升级节奏 / 前期过渡") + p(dim("正在从 MetaTFT 下载这个阵容的详情…"))
    parts: list[str] = []
    if detail.level_timings:
        parts += [section("升级节奏", "大家一般在这个阶段升到这一级"), p(level_steps(detail), top=2)]
    if detail.final_levels:
        parts.append(p(dim("最后停在：" + "、".join(f"{lvl} 级 {pct(share, 0)}" for lvl, share in detail.final_levels[:3]), 10), top=2))
    early = list(_first_board_per_level(detail))
    if early:
        parts.append(section("前期过渡", "每个等级最常见的阵容"))
        parts += [p(f"{dim(str(b.level) + '级')} " + " ".join(unit_html(snap, u) for u in b.units), top=2) for b in early]
    boards = [b for b in detail.boards if b.count >= 200 and b.level <= 10]
    if boards:
        parts.append(section("各等级成型", "最终停在这一级时最常见的阵容"))
        parts += [p(f"{dim(str(b.level) + '级')} " + units_line(snap, comp, b.units), top=2) for b in boards]
    stars = sorted(((u, r) for u, r in detail.three_star_rates.items() if r >= 0.15), key=lambda x: -x[1])
    if stars:
        parts += [section("三星率"), p("、".join(f"{unit_html(snap, u)} {dim(pct(r, 0))}" for u, r in stars), top=2)]
    return "".join(parts) if parts else p(dim("MetaTFT 没有这个阵容的详情"))


# ---------------------------------------------------------------------------
# 目标阵容（局内一直看的要点）
# ---------------------------------------------------------------------------

def target_html(snap: Snapshot, comp: Comp, detail: CompDetail | None) -> str:
    short, long = advisor.levelling_info(comp.levelling)
    parts = [
        p(f'{tier_badge(comp.tier)}&nbsp; <span style="font-size:14px; font-weight:bold">{e(comp.name)}</span>'
          f"&nbsp; {span(short, STAR, bold=True)}"),
        p(dim(long), top=2),
        section("要凑的英雄", "粗体=主 C / 主坦，★=追三星"),
        p(units_line(snap, comp), top=2),
    ]
    if comp.builds:
        parts += [section("装备怎么合"), builds_table(snap, comp, comp.builds)]
    if detail and detail.level_timings:
        parts += [section("升级节奏"), p(level_steps(detail), top=2)]
    early = list(_first_board_per_level(detail)) if detail else []
    if early:
        parts.append(section("前期过渡"))
        parts += [p(f"{dim(str(b.level) + '级')} " + " ".join(unit_html(snap, u) for u in b.units), top=2) for b in early]
    if comp.augments:
        parts += [section("海克斯优先"), p("、".join(e(snap.name(a.id)) for a in comp.augments), top=2)]
    return "".join(parts)


# ---------------------------------------------------------------------------
# 装备
# ---------------------------------------------------------------------------

def craft_html(snap: Snapshot, have: Mapping[str, int], target: Comp | None = None) -> str:
    if not any(v > 0 for v in have.values()):
        return p(dim("点上面的散件记下你手里有什么（左键 +1，右键 −1），这里会列出能合成的装备、谁用得好，以及适合的阵容。"))
    crafts = advisor.craftable(snap, have)
    if not crafts:
        return p(dim("这些散件还凑不成一件成装，再拿一个散件试试。"))
    wanted = set(target.wanted_items()) if target else set()
    parts = [section("能合成", "常用的在前" + ("，✓=目标阵容要" if target else ""))]
    for c in crafts:
        mark = span(" ✓", GOOD, bold=True) if c.item.id in wanted else ""
        recipe = dim(" " + "+".join(snap.name(x) for x in c.recipe), 10)
        avg = f"&nbsp; {dim('平均 %.2f' % c.stat.avg, 10)}" if c.stat else ""
        parts.append(p(f"<b>{e(c.item.name)}</b>{mark}{recipe}{avg}", top=4))
        if c.stat and c.stat.units:
            parts.append(p(dim("　谁用得好：" + "、".join(snap.name(u) for u in c.stat.units[:4]), 10)))
    matches = advisor.comps_for_items(snap, [c.item.id for c in crafts], top=5)
    if matches:
        parts.append(section("适合的阵容", "点名字看详情"))
        for m in matches:
            link = f'<a href="comp:{m.comp.id}" style="color:{LINK}; text-decoration:none">{e(m.comp.name)}</a>'
            parts.append(p(f"{tier_badge(m.comp.tier)} {link}&nbsp; {dim('用得上：' + '、'.join(snap.name(i) for i in m.hits), 10)}", top=3))
    return "".join(parts)


# ---------------------------------------------------------------------------
# 海克斯
# ---------------------------------------------------------------------------

def augment_row_html(aug: Augment, *, comp_tier: str = "") -> str:
    color = RARITY_COLORS.get(aug.rarity, DIM)
    head = f'{tier_badge(aug.tier) if aug.tier else dim("未上榜", 10)}&nbsp; {span(aug.name, color, bold=True)}'
    if aug.rarity_label:
        head += f" {dim(aug.rarity_label, 10)}"
    if comp_tier:
        head += f"&nbsp; {span('目标阵容推荐', GOOD, size=10)}"
    desc = aug.desc.replace("\n", " ")
    if len(desc) > 60:
        desc = desc[:59] + "…"
    return p(head) + p(dim(desc, 10), top=1)
