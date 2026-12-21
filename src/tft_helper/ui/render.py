"""把阵容、装备、海克斯拼成小窗里显示的富文本（QLabel 支持的 HTML 子集）。不依赖 Qt，测试直接调用。

每一行是一个 <p>（段落间距比 <br> 好控制），小标题是上边距大一点的段落。
"""

from __future__ import annotations

from typing import Sequence

from tft_helper import advisor
from tft_helper.data.models import Augment, Board, Comp, CompDetail, CompItem, ItemCarrier, UnitBuild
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


# ---------------------------------------------------------------------------
# 装备：主 C 出装、装备优先级、优先给谁带（图标是另外画的，这里只是标题和小字）
# ---------------------------------------------------------------------------

BUILDS_HINT = "MetaTFT 推荐；小图是合成用的散件"
BUILDS_TIP = ("MetaTFT 给这个阵容推荐的主 C / 主坦三件装备。每件装备下面的两个小图是合成用的散件，鼠标停在图标上看名字和说明。"
              "平均名次是带这一套时的平均名次，括号里是比整个阵容的平均名次好（绿）或差（红）多少名。")
PRIORITY_HINT = "越靠前越先做；%=平均每局几件"
PRIORITY_TIP = ("按这件装备在这个阵容里的出场率排：平均每局做几件（100% = 每局一件，常做两件的会超过 100%）。"
                "百分比前面的小头像是最常带它的英雄；鼠标停在图标上看合成、平均名次和都是谁在带。")
CARRIERS_HINT = "带满 3 件越多越优先"
CARRIERS_TIP = ("按整个阵容里这个英雄带满 3 件装备的比例排，越靠前越该先给装备。"
                "常带 = 这个英雄上场时带着这件装备的比例；整套 = 它带满 3 件时最常见的几套组合，"
                "出场 = 用这一套的比例，平均 = 用这一套时的平均名次，括号里是比整个阵容的平均名次好（绿）或差（红）多少名。")


def rate_text(rate: float) -> str:
    """出场率：平均每局几件，1.08 → 108%。"""
    return f"{rate * 100:.0f}%"


def priority_tooltip(snap: Snapshot, item: CompItem) -> list[str]:
    lines = [f"出场率 {rate_text(item.rate)}（平均每局 {item.rate:.2f} 件）· 带着它平均名次 {item.avg:.2f}"]
    if item.holders:
        lines.append("谁带：" + "、".join(f"{e(snap.name(h.unit))} {pct(h.share, 0)}" for h in item.holders[:4]))
    return lines


def place_change_html(change: float) -> str:
    """比整个阵容的平均名次好多少（MetaTFT 的 place_change）：负数（更好）绿色，正数红色。"""
    color = GOOD if change <= -0.05 else WARN if change >= 0.05 else DIM
    return span(f"({change:+.2f})", color, size=10)


def recommended_build_html(build: UnitBuild) -> str:
    return p(dim("平均名次 ", 10) + f"{build.avg:.2f} " + place_change_html(build.place_change))


def build_stats_html(build: UnitBuild) -> str:
    share = pct(build.share, 0 if build.share >= 0.1 else 1)
    return p(dim("出场 ", 10) + share + dim(" · 平均 ", 10) + f"{build.avg:.2f} " + place_change_html(build.place_change))


def carrier_header_html(snap: Snapshot, carrier: ItemCarrier) -> str:
    parts = [f"<b>{e(snap.name(carrier.unit))}</b>"]
    if carrier.rate < 0.95:
        parts.append(dim(f"上场 {pct(carrier.rate, 0)}"))
    parts.append(span(f"带满 3 件 {pct(carrier.full_rate, 0)}", STAR, bold=True))
    parts.append(dim(f"平均 {carrier.avg_items:.1f} 件"))
    return p(" · ".join(parts))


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

CRAFT_EMPTY = "点上面的散件记下你手里有什么（左键 +1，右键 −1），这里会列出能合成的装备、谁用得好，以及适合的阵容。"
CRAFT_NONE = "这些散件还凑不成一件成装，再拿一个散件试试。"


def craft_title_html(target: Comp | None) -> str:
    return section("能合成", "常用的在前，小图是合成用的散件" + ("，✓=目标阵容要" if target else ""))


def craft_row_html(snap: Snapshot, craft: advisor.Craft, wanted: set[str]) -> str:
    """能合成的一件装备（图标另外画）：名字、✓、平均名次、谁用得好。"""
    mark = span(" ✓", GOOD, bold=True) if craft.item.id in wanted else ""
    avg = f"&nbsp; {dim('平均 %.2f' % craft.stat.avg, 10)}" if craft.stat else ""
    out = p(f"<b>{e(craft.item.name)}</b>{mark}{avg}")
    if craft.stat and craft.stat.units:
        out += p(dim("谁用得好：" + "、".join(snap.name(u) for u in craft.stat.units[:4]), 10))
    return out


MATCHES_TITLE = ("适合的阵容", "点名字看详情；后面是用得上的装备")


def match_html(match: advisor.CompMatch) -> str:
    link = f'<a href="comp:{match.comp.id}" style="color:{LINK}; text-decoration:none">{e(match.comp.name)}</a>'
    return p(f"{tier_badge(match.comp.tier)} {link}")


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
