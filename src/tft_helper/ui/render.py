"""把阵容、装备、海克斯拼成小窗里显示的富文本（QLabel 支持的 HTML 子集）。不依赖 Qt，测试直接调用。

每一行是一个 <p>（段落间距比 <br> 好控制），小标题是上边距大一点的段落。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Sequence

from tft_helper import advisor, itemplan, wide
from tft_helper.data.augtags import DETAILS, KINDS
from tft_helper.data.models import (
    ITEM_KIND_LABELS,
    Augment,
    Board,
    Comp,
    CompDetail,
    CompItem,
    Item,
    ItemCarrier,
    UnitBuild,
    comp_tier,
)
from tft_helper.data.pairs import Link, Partners
from tft_helper.data.snapshot import Snapshot
from tft_helper.data.tactics import SITE, StatComp, disagree
from tft_helper.ui.theme import (
    DIM,
    GOOD,
    LINK,
    RARITY_COLORS,
    STAR,
    TEXT,
    TIER_COLORS,
    WARN,
    dim,
    e,
    keep,
    kind_badge,
    p,
    pct,
    span,
    tier_badge,
    unit_html,
)

if TYPE_CHECKING:   # 只用来标注类型：拼文字不需要截图、文字识别那些库
    from tft_helper.vision.watcher import AugmentView


def count_text(n: int) -> str:
    return f"{n / 10000:.1f} 万" if n >= 10000 else f"{n} "


def section(title: str, hint: str = "") -> str:
    return p(f"<b>{e(title)}</b>" + (f"&nbsp; {dim(hint, 10)}" if hint else ""), top=9)


def lock_badge() -> str:
    return '<span style="background:#2c3170; color:#dfe3ff; font-size:10px">&nbsp;锁&nbsp;</span>'


# ---------------------------------------------------------------------------
# 阵容
# ---------------------------------------------------------------------------

def avg_html(avg: float) -> str:
    return span(f"{avg:.2f}", TIER_COLORS.get(comp_tier(avg), DIM))


def comp_row_html(snap: Snapshot, comp: Comp, hits: Sequence[str] = (), stat: StatComp | None = None) -> str:
    """阵容榜的一行（头像另外画）：档位、名字、节奏、平均名次（MetaTFT / tactics.tools）、前四率。"""
    short, _ = advisor.levelling_info(comp.levelling)
    second = f"{dim(' / ')}{avg_html(stat.avg)}{span('!', WARN, bold=True) if disagree(comp, stat) else ''}" if stat else ""
    head = (
        f"{tier_badge(comp.tier)}&nbsp; <b>{e(comp.name)}</b>&nbsp; {span(short, STAR, size=11)}"
        f"&nbsp; {dim('平均')} {avg_html(comp.avg)}{second}"
        f"&nbsp; {dim('前四 ' + pct(comp.top4, 0))}"
    )
    out = p(head)
    if hits:
        out += p(dim("命中：" + "、".join(snap.name(h) for h in hits), 10))
    return out


SECOND_TIP = f"两个数是 MetaTFT / {SITE} 的平均名次；! = 两家差 0.2 名以上，那一套别太信档位"


def second_opinion_html(comp: Comp, stat: StatComp) -> str:
    """tactics.tools 怎么看这个阵容。"""
    out = dim(f"{SITE}：平均名次 {stat.avg:.2f} · 前四 {pct(stat.top4)} · 吃鸡 {pct(stat.win)} · 选取率 {pct(stat.share)}")
    if disagree(comp, stat):
        both, better = (comp.avg + stat.avg) / 2, "MetaTFT" if comp.avg < stat.avg else SITE
        out += "<br>" + span(f"两家差 {abs(stat.avg - comp.avg):.2f}，{better} 给得高。稳妥点按两家平均 {both:.2f}（{comp_tier(both)} 档）看", WARN, size=11)
    return p(out, top=2)


def comp_summary_html(snap: Snapshot, comp: Comp, *, stats: bool = True, stat: StatComp | None = None) -> str:
    short, long = advisor.levelling_info(comp.levelling)
    parts = [p(f'{tier_badge(comp.tier)}&nbsp; <span style="font-size:14px; font-weight:bold">{e(comp.name)}</span>'
               + ("" if stats else f"&nbsp; {span(short, STAR, bold=True)}"))]
    if stats:
        parts.append(p(dim(
            f"平均名次 {comp.avg:.2f} · 前四 {pct(comp.top4)} · 吃鸡 {pct(comp.win)} · "
            f"选取率 {pct(comp.share)} · {count_text(comp.count)}盘"
        ), top=3))
        if stat is not None:
            parts.append(second_opinion_html(comp, stat))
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


def smeech_html(snap: Snapshot, comp: Comp, swaps: Sequence[wide.Swap]) -> str:
    """怎么临时换几个人，凑够羁绊解锁史密奇。"""
    if not swaps:
        return ""
    others = [u for u in comp.units if u != wide.SMEECH]
    opened = wide.active(snap, others)

    def named(units: Sequence[str]) -> str:
        return "、".join(e(snap.name(u)) for u in units)

    lines = []
    for swap in swaps:
        out = f"换下 {named(swap.out)}，" if swap.out else ""
        new = "、".join(snap.name(t) for t in swap.traits if t not in opened)
        lines.append(p(f"· {out}换上 <b>{named(swap.add)}</b> {dim(f'多开 {new}', 10)}", top=2))
    title = f"解锁{snap.name(wide.SMEECH)}：{wide.LEVEL} 级时凑 {wide.goal_of(snap)} 个羁绊（这套不算他有 {len(opened)} 个）"
    return section(title, "一星就行，解锁以后换回来") + "".join(lines)


FITS = -0.05          # 好不到这么多的不列：和随便上谁差不多
PARTNERS_HINT = f"{SITE}；绿字 = 比两人各自该有的名次还好多少"
PARTNERS_TIP = ("一起在场时的平均名次，减去两个英雄各自平时好多少，剩下的才是他们合不合得来，越负越好。"
                "只列他在场的局里 5% 以上这样搭的，都是打完时的棋盘。")


def link_text(found: Link) -> str:
    return f"一起时平均 {found.avg:.2f}，比他平时 {found.gain:+.2f}；他在场的局里 {pct(found.share, 0)} 这样，{found.count:,} 局"


def partner_traits_html(snap: Snapshot, found: Partners, top: int = 5) -> str:
    """他和哪档羁绊合得来。"""
    good = [(t, x) for t, x in found.traits if x.beyond <= FITS][:top]
    if not good:
        return ""
    named = [f"{e(keep(snap.name(t) + str(snap.traits[t].needed(level) or '')))}&nbsp;{span(keep(f'{x.beyond:+.2f}'), GOOD, size=10)}" for (t, level), x in good]
    return p(dim("羁绊：") + "&nbsp; ".join(named), top=2)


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
    # 按主类分行（有两类的放在主要的那类里）：看得出这个阵容偏经济还是偏装备。还没有分类的放最后，不写类别
    rows: dict[str, list[str]] = {kind: [] for kind in (*KINDS, "")}
    for a in comp.augments:
        aug = snap.augments.get(a.id)
        rows[aug.kinds[0] if aug and aug.kinds else ""].append(f"{e(snap.name(a.id))}{dim(a.tier, 10)}")
    known = sorted((k for k in KINDS if rows[k]), key=lambda k: -len(rows[k]))
    hint = " · ".join(f"{k} {len(rows[k])}" for k in known)
    return section(title, hint) + "".join(
        p((f"{kind_badge(k)} " if k else "") + "、".join(rows[k]), top=2) for k in (*known, "") if rows[k])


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

CRAFT_EMPTY = ("点上面的散件记下你手里有什么（左键 +1，右键 −1）；已经合好的装备点“已经合成的装备”记下来。"
               "这里会推荐合得出主 C / 主坦核心装备的阵容，告诉你哪些散件留着、剩下的合什么过渡装。")
CRAFT_NONE = "这些散件还凑不成一件成装，再拿一个散件试试。"


def craft_title_html(target: Comp | None) -> str:
    return section("能合成的装备", "常用的在前，小图是合成用的散件" + ("，✓=目标阵容要" if target else ""))


def craft_row_html(snap: Snapshot, craft: advisor.Craft, wanted: set[str]) -> str:
    """能合成的一件装备（图标另外画）：名字、✓、平均名次、谁用得好。"""
    mark = span(" ✓", GOOD, bold=True) if craft.item.id in wanted else ""
    avg = f"&nbsp; {dim('平均 %.2f' % craft.stat.avg, 10)}" if craft.stat else ""
    out = p(f"<b>{e(craft.item.name)}</b>{mark}{avg}")
    if craft.stat and craft.stat.units:
        out += p(dim("谁用得好：" + "、".join(snap.name(u) for u in craft.stat.units[:4]), 10))
    return out


MATCHES_TITLE = ("推荐阵容", "合得出主 C / 主坦的核心装备才推荐；图标是合得出、已经有的")
CLOSE_TITLE = ("差一个散件", "再拿一个散件就能合出这些阵容的关键装备")
ADVICE_TIP = ("按你的散件和已经合好的装备推荐：先看能不能合出这个阵容主 C、主坦的核心装备（MetaTFT 推荐出装）"
              "和出场率高的装备，合得多、越重要越靠前，差不多时平均名次好的阵容在前。"
              "只合得出通用装备（重伤、通用肉装，几乎每个阵容都要）时看不出该玩什么，不推荐。")


def _link(href: str, text: str) -> str:
    return f'<a href="{e(href)}" style="color:{LINK}; text-decoration:none">{e(text)}</a>'


def match_html(plan: itemplan.CompPlan, *, target: bool = False, shown: bool = False) -> str:
    """推荐的一个阵容（合得出的装备图标另外画）：档位、名字（点了看详情）、“怎么合”。"""
    head = f"{tier_badge(plan.comp.tier)} {_link('comp:' + plan.comp.id, plan.comp.name)}"
    if target:
        head += f" {span('★目标', STAR, size=10)}"
    plan_link = span("▾ 怎么合", STAR, size=11) if shown else _link("plan:" + plan.comp.id, "怎么合 ▸")
    return p(f"{head}&nbsp; {plan_link}")


def match_note_html(snap: Snapshot, plan: itemplan.CompPlan) -> str:
    """推荐行下面的一行小字：主 C、能合几件、留几个散件。"""
    parts = []
    if plan.carry:
        parts.append("主 C " + snap.name(plan.carry))
    got = [n for n in plan.got if n.key]
    if got:
        parts.append(f"关键装备 {len(got)} 件")
    elif plan.keep:
        need = next((r for r in plan.keep if r.need.key), plan.keep[0])
        parts.append(f"再拿 {snap.name(need.missing)} 合 {snap.name(need.need.item)}")
    if plan.keep and got:
        parts.append(f"留 {len(plan.keep)} 个散件")
    return p(dim(" · ".join(parts), 10)) if parts else ""


def no_direction_html(snap: Snapshot, slams: Sequence[itemplan.Slam]) -> str:
    """一个推荐阵容都没有时：还看不出玩什么，先合过渡装。"""
    text = "还看不出该玩什么：这些散件合不出哪个阵容的关键装备。"
    if slams:
        text += "可以先合过渡装给前排带着（大部分阵容都用得上）："
        text += "、".join(f"{snap.name(s.item)}（{s.kind}）" for s in slams)
        text += "。拿到主 C 的散件再定阵容。"
    else:
        text += "先留着散件，拿到主 C 的散件再定阵容。"
    return p(dim(text))


def unit_role_text(snap: Snapshot, plan: itemplan.CompPlan, unit: str) -> str:
    if not unit:
        return "阵容常出"
    role = plan.role(unit)
    return snap.name(unit) + (f"（{role}）" if role else "")


def plan_title_html(plan: itemplan.CompPlan, reason: str) -> str:
    return section("怎么合：" + plan.comp.name, reason)


def plan_done_html(snap: Snapshot, plan: itemplan.CompPlan, need: itemplan.Need) -> str:
    return p(f"<b>{e(snap.name(need.item))}</b> {span('✓ 已经有', GOOD, size=11)} {dim('→ ' + unit_role_text(snap, plan, need.unit), 11)}")


def plan_craft_html(snap: Snapshot, plan: itemplan.CompPlan, need: itemplan.Need) -> str:
    return p(f"<b>{e(snap.name(need.item))}</b> {span('现在合', STAR, bold=True, size=11)} {dim('→ ' + unit_role_text(snap, plan, need.unit), 11)}")


def plan_keep_html(snap: Snapshot, plan: itemplan.CompPlan, reserve: itemplan.Reserve) -> str:
    return p(
        f"{span('留着', LINK, bold=True, size=11)} <b>{e(snap.name(reserve.have))}</b>"
        + dim(f"：再拿 {snap.name(reserve.missing)} 合 {snap.name(reserve.need.item)} → {unit_role_text(snap, plan, reserve.need.unit)}", 11)
    )


def plan_slam_html(snap: Snapshot, slam: itemplan.Slam) -> str:
    later = f"，之后给 {snap.name(slam.unit)}" if slam.unit else ""
    return p(
        f"<b>{e(snap.name(slam.item))}</b> {span('过渡装', GOOD, bold=True, size=11)}"
        + dim(f"（{slam.kind}）：剩下的散件先合了给前排带着{later}", 11)
    )


def plan_spare_html(snap: Snapshot, spare: Sequence[str]) -> str:
    return p(dim("剩下 " + "、".join(snap.name(c) for c in spare) + "：这个阵容暂时用不上，先留着", 11))


def plan_unused_html(snap: Snapshot, item: str, kind: str) -> str:
    if kind:
        return p(f"<b>{e(snap.name(item))}</b> {dim(f'过渡装（{kind}）：这个阵容不常出，先给前排带着', 11)}")
    return p(f"<b>{e(snap.name(item))}</b> {dim('这个阵容用不上', 11)}")


def plan_empty_html() -> str:
    return p(dim("手里的散件和装备这个阵容都用不上。", 11))


# ---------------------------------------------------------------------------
# 装备榜：评级和适配英雄（图标、头像另外画）
# ---------------------------------------------------------------------------

ITEM_TIERS_HINT = p(dim("MetaTFT 的装备评级。右边是最常带它的英雄，点一下看适配英雄", 10))
LIVE_ITEMS_TITLE = p(f"<b>刚认出的装备</b>&nbsp; {dim('局内自动认出，MetaTFT 的评级和适配英雄', 10)}")


def item_rating_html(item: Item, tier: str) -> str:
    badge = tier_badge(tier) if tier else dim("没有评级", 10)
    return p(f"{badge}&nbsp; <b>{e(item.name)}</b>&nbsp; {dim(ITEM_KIND_LABELS.get(item.kind, ''), 10)}")


def item_desc_html(item: Item) -> str:
    return p(dim(" ".join(item.desc.split()), 10))


def fits_title_html(holders: Sequence[tuple[str, str]], *, waiting: bool = False, failed: bool = False) -> str:
    """头像上面的一句话：说清楚这几个英雄是怎么来的。"""
    if waiting:
        return p(dim("正在下载适配英雄…", 10))
    if not holders:
        return p(dim("还没有英雄带它的数据", 10))
    if holders[0][1]:
        return p(dim("适配英雄：带上它名次提升最多的在前", 10))
    return p(dim("最常带它的英雄（" + ("适配英雄没下载到" if failed else "没有特别适合的") + "）", 10))


def missing_html(count: int, unit: str = "件") -> str:
    return p(dim(f"还有 {count} {unit}没认出来", 10))


# ---------------------------------------------------------------------------
# 海克斯
# ---------------------------------------------------------------------------

def augment_head_html(aug: Augment) -> str:
    """强度档、名字、品质、主类，一行。"""
    color = RARITY_COLORS.get(aug.rarity, DIM)
    head = f'{tier_badge(aug.tier) if aug.tier else dim("未上榜", 10)}&nbsp; {span(aug.name, color, bold=True)}'
    if aug.rarity_label:
        head += f" {dim(aug.rarity_label, 10)}"
    return head + "".join(f"&nbsp; {kind_badge(k)}" if i == 0 else f" {kind_badge(k)}" for i, k in enumerate(aug.kinds))


def augment_desc_html(aug: Augment) -> str:
    """细标注和说明的开头。都没有时是空的。"""
    desc = aug.desc.replace("\n", " ")
    if len(desc) > 60:
        desc = desc[:59] + "…"
    out = [p(span(" · ".join(aug.details), TEXT, size=10), top=1)] if aug.details else []
    if desc:
        out.append(p(dim(desc, 10), top=1))
    return "".join(out)


def augment_row_html(aug: Augment, *, comp_tier: str = "") -> str:
    head = augment_head_html(aug)
    if comp_tier:
        head += f"&nbsp; {span('目标阵容推荐', GOOD, size=10)}"
    return p(head) + augment_desc_html(aug)


def augment_tooltip(aug: Augment) -> str:
    """名字、完整说明，每个细标注是什么意思。"""
    lines = [f"<b>{e(aug.name)}</b>", e(aug.desc).replace("\n", "<br>")]
    lines += [f"<b>{e(d)}</b>：{e(DETAILS[d])}" for d in aug.details if d in DETAILS]
    return "<br>".join(line for line in lines if line)


# ---------------------------------------------------------------------------
# 局内认出的海克斯（只显示强度档，见 vision/watcher.py）
# ---------------------------------------------------------------------------

LIVE_TITLE = "刚认出的海克斯"
LIVE_HINT = "局内自动认出，只显示 MetaTFT 强度档和分类"


def live_augments_html(view: AugmentView) -> str:
    if not view.visible:
        return p(dim("局内评级：" + (view.note or "等游戏开始"), 10))
    rows = [p(f"<b>{e(LIVE_TITLE)}</b>&nbsp; {dim(LIVE_HINT, 10)}")]
    for card in view.cards:
        rows.append(p(augment_head_html(card.augment), top=4) + augment_desc_html(card.augment))
    if view.missing:
        rows.append(p(dim(f"还有 {len(view.missing)} 张没认出来", 10), top=4))
    return "".join(rows)
