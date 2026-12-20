"""把阵容、装备、海克斯拼成小窗里显示的富文本（QLabel 支持的 HTML 子集）。不依赖 Qt，测试直接调用。

每一行是一个 <p>（段落间距比 <br> 好控制），小标题是上边距大一点的段落。
"""

from __future__ import annotations

from typing import Mapping, Sequence

from tft_helper import advisor
from tft_helper.data.models import Augment, Board, Comp, CompDetail, UnitBuild
from tft_helper.data.snapshot import Snapshot
from tft_helper.ui.theme import (
    DIM,
    GOOD,
    LINK,
    RARITY_COLORS,
    STAR,
    TIER_COLORS,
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


def lock_badge() -> str:
    return '<span style="background:#2c3170; color:#dfe3ff; font-size:10px">&nbsp;锁&nbsp;</span>'


# ---------------------------------------------------------------------------
# 阵容
# ---------------------------------------------------------------------------

def comp_row_html(snap: Snapshot, comp: Comp, hits: Sequence[str] = ()) -> str:
    """阵容榜的一行（头像另外画）：档位、名字、节奏、平均名次、前四率。"""
    short, _ = advisor.levelling_info(comp.levelling)
    head = (
        f"{tier_badge(comp.tier)}&nbsp; <b>{e(comp.name)}</b>&nbsp; {span(short, STAR, size=11)}"
        f"&nbsp; {dim('平均')} {span(f'{comp.avg:.2f}', TIER_COLORS.get(comp.tier, DIM))}"
        f"&nbsp; {dim('前四 ' + pct(comp.top4, 0))}"
    )
    out = p(head)
    if hits:
        out += p(dim("命中：" + "、".join(snap.name(h) for h in hits), 10))
    return out


def comp_summary_html(snap: Snapshot, comp: Comp, *, stats: bool = True) -> str:
    short, long = advisor.levelling_info(comp.levelling)
    parts = [p(f'{tier_badge(comp.tier)}&nbsp; <span style="font-size:14px; font-weight:bold">{e(comp.name)}</span>'
               + ("" if stats else f"&nbsp; {span(short, STAR, bold=True)}"))]
    if stats:
        parts.append(p(dim(
            f"平均名次 {comp.avg:.2f} · 前四 {pct(comp.top4)} · 吃鸡 {pct(comp.win)} · "
            f"选取率 {pct(comp.share)} · {count_text(comp.count)}盘"
        ), top=3))
        parts.append(p(f"{span(short, STAR, bold=True)}&nbsp; {e(long)}", top=3))
    else:
        parts.append(p(dim(long), top=2))
    return "".join(parts)


FINAL_HINT = "边框颜色=费用，★★★=常追三星，左上角锁=要先解锁，橙色名字=主 C / 主坦"


def unlock_html(snap: Snapshot, units: Sequence[str]) -> str:
    """阵容里要解锁的英雄和条件（新手不知道为什么商店里刷不到）。"""
    notes = advisor.unlockables(snap, units)
    if not notes:
        return ""
    lines = [p(f"{lock_badge()} {span(snap.name(u), '#c9d0ff', bold=True)} {dim(text, 11)}", top=3) for u, text in notes]
    return p(dim("这些英雄要先在本局达成条件才会出现在商店：", 10), top=4) + "".join(lines)


def builds_html(snap: Snapshot, comp: Comp, title: str = "主 C 出装") -> str:
    if not comp.builds:
        return ""
    return section(title, "小字是合成用的散件") + builds_table(snap, comp, comp.builds)


def traits_html(snap: Snapshot, comp: Comp) -> str:
    if not comp.traits:
        return ""
    traits = " ".join(f"{e(keep(snap.name(t.id)))}{dim(str(t.needed or ''), 10)}" for t in comp.traits)
    return section("羁绊", "数字=这一档要几个人") + p(traits, top=2)


def augments_html(snap: Snapshot, comp: Comp, title: str = "推荐海克斯") -> str:
    if not comp.augments:
        return ""
    augs = "、".join(f"{e(snap.name(a.id))}{dim(a.tier, 10)}" for a in comp.augments)
    return section(title) + p(augs, top=2)


def stars_html(snap: Snapshot, detail: CompDetail) -> str:
    stars = sorted(((u, r) for u, r in detail.three_star_rates.items() if r >= 0.15), key=lambda x: -x[1])
    if not stars:
        return ""
    return section("三星率", "最终阵容里这个英雄是三星的比例") + p(
        "、".join(f"{unit_html(snap, u)} {dim(pct(r, 0))}" for u, r in stars), top=2
    )


# ---------------------------------------------------------------------------
# 每个等级：升级时间、搜牌次数、阵容
# ---------------------------------------------------------------------------

LEVELS_HINT = "点等级看那一级的阵容和站位"
ROLLS_NOTE = "↻ = 在这一级平均搜几次牌（D 牌），橙色是主要 D 牌的等级"


def level_card_text(detail: CompDetail, level: int) -> str:
    """等级按钮上的三行：8级 / 4-2 / ↻19.3（搜牌不到 1 次不写，和网页一样）。"""
    stage = dict(detail.level_timings).get(level, "-")
    rolls = detail.rolls_at(level)
    return f"{level}级\n{stage}\n" + (f"↻{rolls:.1f}" if rolls >= 1 else " ")


def level_info_html(detail: CompDetail, level: int) -> str:
    parts = [f"<b>{level} 级</b>"]
    stage = dict(detail.level_timings).get(level)
    if stage:
        parts.append(f"一般 {e(stage)} 升到")
    rolls = detail.rolls_at(level)
    if rolls >= 1:
        main = level == detail.roll_level()
        parts.append(span(f"平均搜牌 {rolls:.1f} 次", STAR if main else DIM, bold=main) + (dim("（主要在这一级 D 牌）", 10) if main else ""))
    share = dict(detail.final_levels).get(level)
    if share and share >= 0.01:
        parts.append(dim(f"{pct(share, 0)} 的人最后停在 {level} 级"))
    return p(" · ".join(parts))


def board_header_html(board: Board) -> str:
    if board.early:
        rate = f"回合胜率 {pct(board.win, 0)}" if board.win is not None else f"平均名次 {board.avg:.2f}"
        return span("前期过渡", GOOD, size=11) + "&nbsp; " + dim(f"{rate} · {count_text(board.count)}盘", 11)
    return span(f"停在 {board.level} 级", STAR, size=11) + "&nbsp; " + dim(f"平均名次 {board.avg:.2f} · {count_text(board.count)}盘", 11)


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
