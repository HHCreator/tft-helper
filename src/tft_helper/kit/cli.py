"""MetaTFT 数据查询工具：把几 MB 的原始 JSON 整理成几十行的紧凑文字（或 JSON）。

    python tools/mtft.py comps                 # 阵容榜
    python tools/mtft.py comps -q 锤石 烬       # 含这些英雄 / 羁绊的阵容
    python tools/mtft.py comp 锤石 --detail     # 一个阵容的全部信息（升级节奏、每级搜牌、各等级阵容、站位、阵容代码）
    python tools/mtft.py comps --rank 大师+      # 换段位（默认和网页一样：铂金+）
    python tools/mtft.py unit 烬 / item 无尽之刃 / aug 远征 / augs --tier S
    python tools/mtft.py items --kind 神器       # 装备榜：评级、出场率、谁常带（item 里还有适配英雄）
    python tools/mtft.py craft 暴风大剑 拳套 拳套 --built 莫雷洛秘典  # 推荐阵容、哪些散件留着、合什么过渡装
    python tools/mtft.py check / check 锤石     # 和 tactics.tools、TFT Academy 互相核对
    python tools/mtft.py route 无尽 --on 内瑟斯 莎弥拉     # 选路（开发者功能）：手里的英雄、装备、海克斯最指着哪几条路
    python tools/mtft.py find 金铲 / raw comps_data --pick results.data.tft_set

说明见 docs/METATFT-KIT.md。
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from typing import Any, Sequence

from tft_helper import advisor, itemplan
from tft_helper.data import augtags
from tft_helper.data import ranks as rank_filter
from tft_helper.data.metatft import LANGS, MetaTftError
from tft_helper.data.models import ITEM_KIND_LABELS, Augment, Comp, CompDetail
from tft_helper.data.ratings import RATED_KINDS, best_fits, item_fits
from tft_helper.data.snapshot import Snapshot, build_snapshot, parse_comp_detail
from tft_helper.kit.cache import CachingClient

UNITS_NOTE = "单位：avg=平均名次（越小越好），top4/win/pick 是百分比（前四率/吃鸡率/选取率：所有玩家里玩它的比例）"
UNIT_MARKS = "英雄后的数字是费用，★=常追三星，🔒=要先解锁才会出现在商店"


# ---------------------------------------------------------------------------
# 加载
# ---------------------------------------------------------------------------

class Kit:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.client = CachingClient(fresh=args.fresh, ranks=args.ranks)
        self._snapshot: Snapshot | None = None

    @property
    def snap(self) -> Snapshot:
        if self._snapshot is None:
            c = self.client
            comps_data = c.comps_data()
            tft_set = comps_data["results"]["data"]["tft_set"]
            cluster = comps_data["results"]["data"]["cluster_id"]
            raw: dict[str, Any] = {
                "comps_data": comps_data,
                "comps_stats": c.comps_stats(),
                "lookup": c.lookup(tft_set, self.args.lang),
                "warnings": [],
                "ranks": c.ranks,
            }
            for key, fn in (
                ("comp_augment_tiers", lambda: c.comp_augment_tiers(cluster)),
                ("augment_tiers", c.augment_tiers),
                ("items_matches", c.items_matches),
                ("unit_items", c.unit_items),
                ("patch", c.patch),
            ):
                try:
                    raw[key] = fn()
                except MetaTftError as exc:
                    raw["warnings"].append(f"{key}: {exc}")
            self._snapshot = build_snapshot(raw, self.args.lang)
        return self._snapshot

    def header(self) -> str:
        s = self.snap
        days = self.client.days
        line = f"MetaTFT {s.set_name or s.tft_set} {s.patch}（排位，{rank_filter.label(s.ranks)}，近 {days} 天，{s.total_boards:,} 个阵容样本）"
        if s.ranks_used:
            line += f"\n注意：{rank_filter.label(s.ranks)}样本太少，MetaTFT 自动放宽到{rank_filter.label(s.ranks_used)}"
        if s.warnings:
            line += "\n注意：" + "；".join(s.warnings)
        return line


# ---------------------------------------------------------------------------
# 格式
# ---------------------------------------------------------------------------

def pct(v: float | None, digits: int = 1) -> str:
    return "-" if v is None else f"{v * 100:.{digits}f}"


def unit_label(s: Snapshot, unit: str, comp: Comp | None = None) -> str:
    star = "★" if comp and unit in comp.three_stars else ""
    lock = "🔒" if unit in s.units and s.units[unit].unlockable else ""
    return f"{s.name(unit)}{s.unit_cost(unit) or ''}{star}{lock}"


def trait_label(s: Snapshot, comp: Comp) -> str:
    return " ".join(f"{s.name(t.id)}{t.needed or ''}" for t in comp.traits)


def build_label(s: Snapshot, items: Sequence[str]) -> str:
    return " + ".join(s.name(i) for i in items)


def item_label(s: Snapshot, item_id: str) -> str:
    """装备名字，后面括号写合成用的两个散件。"""
    item = s.items.get(item_id)
    if item and len(item.composition) == 2:
        return f"{s.name(item_id)}（{'+'.join(s.name(c) for c in item.composition)}）"
    return s.name(item_id)


def pick_one(kit: Kit, text: str, kinds: Sequence[str]) -> tuple[str, str] | None:
    hits = advisor.find(kit.snap, text, kinds)
    if not hits:
        print(f"没找到“{text}”。试试 find {text}", file=sys.stderr)
        return None
    exact = [h for h in hits if advisor._norm(h[2]) == advisor._norm(text)]
    if len(exact) == 1 or len(hits) == 1:
        kind, api, _ = (exact or hits)[0]
        return kind, api
    print(f"“{text}”对上多个，写清楚一点：", file=sys.stderr)
    for kind, api, name in hits[:12]:
        print(f"  {kind:7} {name}  ({api})", file=sys.stderr)
    return None


def find_comp(kit: Kit, text: str) -> Comp | None:
    s = kit.snap
    if text.startswith("#") and text[1:].isdigit():
        comps = s.visible_comps()
        idx = int(text[1:]) - 1
        return comps[idx] if 0 <= idx < len(comps) else None
    comp = s.comp(text)
    if comp:
        return comp
    exact = [c for c in s.comps if advisor._norm(c.name) == advisor._norm(text)]
    if exact:
        return exact[0]
    matches = advisor.search_comps(s, text, s.comps)
    if not matches:
        print(f"没有阵容对上“{text}”。用 comps -q {text} 看看", file=sys.stderr)
        return None
    best = matches[0]
    others = [m.comp for m in matches[1:4] if m.score == best.score]
    if others:
        print("（同样对上的还有：" + "、".join(f"{c.name} {c.id}" for c in others) + "）", file=sys.stderr)
    return best.comp


def emit_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=1, default=str))


# ---------------------------------------------------------------------------
# 命令
# ---------------------------------------------------------------------------

def cmd_comps(kit: Kit, a: argparse.Namespace) -> int:
    s = kit.snap
    pool = s.comps if a.all else s.visible_comps()
    if a.tier:
        tiers = set(a.tier.upper().replace(",", ""))
        pool = [c for c in pool if c.tier in tiers]
    matches = advisor.search_comps(s, " ".join(a.q or []), pool)
    rows = matches[: a.top] if a.top else matches
    if a.json:
        emit_json([dict(asdict(m.comp), rank=i + 1) for i, m in enumerate(rows)])
        return 0
    print(kit.header())
    print(UNITS_NOTE + "；节奏：速8=运营快升 8 级，6级D=停在 6 级赌三星；" + UNIT_MARKS)
    hidden = len(s.comps) - len(s.visible_comps())
    print(f"【阵容】{len(rows)}/{len(pool)} 个" + ("" if a.all else f"（另有 {hidden} 个选取率 < 0.2% 的冷门阵容，加 --all 显示）"))
    print("#  T  avg top4  win pick 节奏 名字 | 最终阵容")
    for i, m in enumerate(rows, 1):
        c = m.comp
        short, _ = advisor.levelling_info(c.levelling)
        units = " ".join(unit_label(s, u, c) for u in c.units)
        print(f"{i:<2} {c.tier} {c.avg:.2f} {pct(c.top4)} {pct(c.win):>4} {pct(c.share):>4} {short:4} {c.name} [{c.id}] | {units}")
    return 0


def print_detail(s: Snapshot, comp: Comp, d: CompDetail) -> None:
    if d.level_timings:
        print("升级节奏：" + "  ".join(f"{lvl}级 {stage}" for lvl, stage in d.level_timings))
    if d.rolls:
        top = d.roll_level()
        print("每级平均搜牌（次）：" + "  ".join(
            f"{lvl}级 {n:.1f}" + ("（最多）" if lvl == top else "") for lvl, n in d.rolls if lvl >= 4 and n >= 0.05
        ))
    if d.final_levels:
        print("最终等级：" + "  ".join(f"{lvl}级 {pct(p, 0)}%" for lvl, p in d.final_levels[:3]))
    if d.early_boards:
        print("前期过渡（每级最常见的两套，win=回合胜率）：")
        for b in d.early_boards:
            print(f"  {b.level}级 win {pct(b.win, 0)}% n={b.count:,}: " + " ".join(unit_label(s, u) for u in advisor.by_cost(s, b.units)))
    if d.boards:
        print("最终停在各等级的阵容（MetaTFT 每级前三套，英雄一样的合成一套）：")
        for b in d.boards:
            code = advisor.team_code(s, b.units) or ""
            print(f"  {b.level}级 avg {b.avg:.2f} n={b.count:,}: " + " ".join(unit_label(s, u, comp) for u in advisor.by_cost(s, b.units)) + f"  代码 {code}")
    if d.positions:
        cells = advisor.board_positions(s, d, comp.units)
        print("站位（最终阵容；每个英雄放在它最常站的格子，格=从左数第几格）：")
        rows: dict[int, list[str]] = {}
        for unit, cell in cells.items():
            row, col = advisor.cell_row_col(cell)
            rows.setdefault(row, []).append((col, f"{s.name(unit)}@{col + 1}"))
        for row in range(advisor.ROWS):
            names = [label for _col, label in sorted(rows.get(row, []))]
            print(f"  第{row + 1}排{'（最前）' if row == 0 else '（最后）' if row == advisor.ROWS - 1 else ''}：" + ("、".join(names) or "-"))
    priority = advisor.item_priority(s, comp, d)
    if priority:
        print("装备优先级（按出场率=平均每局几件，100%=每局一件；—— 后面是谁带、这件装备有多少在他身上）：")
        for n, i in enumerate(priority, 1):
            holders = "、".join(f"{s.name(h.unit)} {pct(h.share, 0)}%" for h in i.holders[:3])
            print(f"  {n}. {item_label(s, i.item)} {pct(i.rate, 0)}% avg {i.avg:.2f}" + (f" —— {holders}" if holders else ""))
    carriers = advisor.item_carriers(d)
    if carriers:
        print("优先给谁带装备（按整个阵容里带满 3 件的比例；常带=上场时带这件的比例；整套出场=带满 3 件时用这一套的比例）：")
        for c in carriers:
            print(f"  {s.name(c.unit)}：带满 3 件 {pct(c.priority, 0)}%（上场时 {pct(c.full_rate, 0)}%，平均 {c.avg_items:.1f} 件）")
            common = advisor.carrier_items(s, d, c.unit)
            if common:
                print("    常带：" + "、".join(f"{s.name(i)} {pct(r, 0)}%" for i, r in common))
            for b in d.builds_for(c.unit):
                print(f"    整套：{build_label(s, b.items)}  出场 {pct(b.share)}% avg {b.avg:.2f}（比阵容平均 {b.place_change:+.2f}）n={b.count:,}")
    stars = sorted(((u, p) for u, p in d.three_star_rates.items() if p >= 0.1), key=lambda x: -x[1])
    if stars:
        print("三星率：" + "  ".join(f"{s.name(u)} {pct(p, 0)}%" for u, p in stars))


def cmd_comp(kit: Kit, a: argparse.Namespace) -> int:
    s = kit.snap
    comp = find_comp(kit, " ".join(a.name))
    if not comp:
        return 1
    detail = parse_comp_detail(kit.client.comp_details(comp.id, s.cluster_id), comp.id) if a.detail else None
    if a.json:
        emit_json({"comp": asdict(comp), "detail": asdict(detail) if detail else None})
        return 0
    short, long = advisor.levelling_info(comp.levelling)
    print(kit.header())
    print(f"【{comp.name}】[{comp.id}] {comp.tier} · avg {comp.avg:.2f} · top4 {pct(comp.top4)}% · win {pct(comp.win)}% · pick {pct(comp.share, 2)}% · n={comp.count:,}")
    print(f"节奏：{short}（{comp.levelling}）—— {long}")
    print("阵容：" + " ".join(unit_label(s, u, comp) for u in comp.units) + f"   （{UNIT_MARKS}）")
    print("羁绊：" + trait_label(s, comp) + "   （数字=激活这一档要几个人）")
    code = advisor.team_code(s, comp.units)
    if code:
        print(f"阵容代码：{code}（复制后在游戏的阵容规划器里粘贴）")
    for unit, text in advisor.unlockables(s, comp.units):
        print(f"要解锁：{s.name(unit)} —— {text}")
    if comp.builds:
        print("推荐出装：")
        for b in comp.builds:
            print(f"  {s.name(b.unit)}: {build_label(s, b.items)}  avg {b.avg:.2f}（比阵容平均 {b.place_change:+.2f}）")
    if comp.top_items:
        print("阵容里最常出：" + "、".join(f"{s.name(i.item)}" for i in comp.top_items[:8]))
    if comp.augments:
        print("推荐海克斯：" + "、".join(f"{s.name(x.id)}({x.tier})" for x in comp.augments))
    else:
        print("推荐海克斯：MetaTFT 没给这个阵容整理")
    if detail:
        print_detail(s, comp, detail)
    elif not a.json:
        print("（加 --detail 看升级节奏、每级搜牌、前期过渡、各等级阵容、站位、装备优先级、优先给谁带装备，要多下载约 300 KB）")
    return 0


def cmd_unit(kit: Kit, a: argparse.Namespace) -> int:
    s = kit.snap
    hit = pick_one(kit, " ".join(a.name), ("unit",))
    if not hit:
        return 1
    unit = s.units[hit[1]]
    stat = s.unit_stats.get(unit.id)
    comps = [m.comp for m in advisor.search_comps(s, unit.name) if unit.id in m.comp.units]
    if a.json:
        emit_json({"unit": asdict(unit), "stat": asdict(stat) if stat else None, "comps": [c.id for c in comps]})
        return 0
    print(kit.header())
    traits = "、".join(s.name(t) for t in unit.traits)
    print(f"【{unit.name}】{unit.cost} 费 · {traits}" + (f" · {unit.role}" if unit.role else "") + f"  ({unit.id})")
    if unit.unlockable:
        print(f"要先解锁才会出现在商店：{advisor.unlock_text(s, unit.id)}")
    if stat:
        print(f"上场时 avg {stat.avg:.2f} · pick {pct(stat.pick)}% · n={stat.count:,}")
        print("常出装备：" + "、".join(s.name(i) for i in stat.items[:8]))
    print(f"出现在 {len(comps)} 个阵容里：")
    for c in comps[:8]:
        b = c.best_build(unit.id)
        extra = f" — 出装 {build_label(s, b.items)}" if b else ""
        print(f"  {c.tier} {c.avg:.2f} {c.name} [{c.id}]{extra}")
    return 0


def cmd_item(kit: Kit, a: argparse.Namespace) -> int:
    s = kit.snap
    hit = pick_one(kit, " ".join(a.name), ("item",))
    if not hit:
        return 1
    item = s.items[hit[1]]
    stat = s.item_stats.get(item.id)
    rating = s.item_ratings.get(item.id)
    fits = ()
    if rating:
        try:
            fits = item_fits(kit.client.item_detail(item.id))
        except MetaTftError as exc:
            print(f"适配英雄没下载到：{exc}", file=sys.stderr)
    if a.json:
        emit_json({"item": asdict(item), "stat": asdict(stat) if stat else None,
                   "rating": asdict(rating) if rating else None, "fits": [asdict(f) for f in fits]})
        return 0
    print(kit.header())
    print(f"【{item.name}】{ITEM_KIND_LABELS.get(item.kind, item.kind)}" + (f" · 评级 {rating.tier}" if rating else "") + f"  ({item.id})")
    if item.composition:
        print("合成：" + " + ".join(s.name(c) for c in item.composition))
    if item.desc:
        print("说明：" + item.desc.replace("\n", " "))
    if rating:
        print(f"评级 {rating.tier}：avg {rating.avg:.2f} · 出场率 {pct(rating.rate)}% · n={rating.count:,}（和网页的装备榜一样，算法见 data/ratings.py）")
        good = best_fits(fits, a.top or 8)
        if good:
            print("适配英雄（档位，带上它平均名次变多少，这件装备有多少在他身上）：" + "、".join(
                f"{s.name(f.unit)} {f.tier}（{f.change:+.2f}，{pct(f.share, 0 if f.share >= 0.01 else 1)}%）" for f in good))
    if stat:
        print(f"avg {stat.avg:.2f} · pick {pct(stat.pick)}% · 最常带的英雄：" + "、".join(s.name(u) for u in stat.units))
    if item.kind == "component":
        print("能合成：" + "、".join(f"{i.name}(+{s.name(next((c for c in i.composition if c != item.id), item.id))})" for i in advisor.builds_into(s, item.id)))
    else:
        matches = advisor.comps_for_items(s, [item.id], top=6)
        if matches:
            print("想要它的阵容：" + "；".join(f"{m.comp.tier} {m.comp.name}" for m in matches))
    return 0


KIND_WORDS = {label: kind for kind, label in ITEM_KIND_LABELS.items() if kind in RATED_KINDS} | {"光明": "radiant"}


def cmd_items(kit: Kit, a: argparse.Namespace) -> int:
    s = kit.snap
    tiers = set(a.tier.upper().replace(",", "")) if a.tier else None
    kind = KIND_WORDS.get(a.kind, a.kind)
    q = advisor._norm(" ".join(a.q or []))
    rows = [r for r in s.item_ratings.values()
            if (not tiers or r.tier in tiers) and (not kind or s.items[r.item].kind == kind)
            and (not q or q in advisor._norm(s.name(r.item)))]
    total, rows = len(rows), rows[: a.top] if a.top else rows
    if a.json:
        emit_json([dict(asdict(r), name=s.name(r.item), kind=s.items[r.item].kind) for r in rows])
        return 0
    print(kit.header())
    print(f"【装备榜】{len(rows)}/{total} 件。档位和网页一样；成装、纹章按出场率打过折，所以不是按 avg 排。适配英雄看 item 名字")
    print("T  avg 出场率% 种类 名字 | 最常带它的英雄")
    for r in rows:
        holders = "、".join(s.name(u) for u, _ in advisor.item_holders(s, r.item, None, 5))
        print(f"{r.tier} {r.avg:.2f} {pct(r.rate):>5} {ITEM_KIND_LABELS[s.items[r.item].kind]} {s.name(r.item)} | {holders}")
    return 0


def _labels(aug: Augment) -> str:
    """分类，如“经济：大量经济 持续经济”。"""
    return "/".join(aug.kinds) + ("：" + " ".join(aug.details) if aug.details else "")


def _wanted(aug: Augment, a: argparse.Namespace) -> bool:
    """符不符合命令行里写的档位、品质、名字、分类。"""
    q = advisor._norm(" ".join(a.q or []))
    return ((not a.tier or bool(aug.tier) and aug.tier in a.tier.upper())
            and (not a.rarity or a.rarity.lower() in (aug.rarity_label, aug.rarity.lower()))
            and (not q or q in advisor._norm(aug.name) or q in advisor._norm(aug.desc))
            and all(word in (*aug.kinds, *aug.details) for word in a.kind or ()))


def _augs_by_kind(kit: Kit, a: argparse.Namespace) -> int:
    """按分类列海克斯（没上榜的也算）：换赛季以后用来看一遍标得对不对。"""
    groups: dict[str, list[str]] = {}
    for aug in kit.snap.augments.values():
        if _wanted(aug, a):
            groups.setdefault(_labels(aug) or "没有分类", []).append(f"{aug.name}({aug.rarity_label}{aug.tier})")
    if a.json:
        emit_json(groups)
        return 0
    print(kit.header())
    print("海克斯分类（主类来自游戏和 MetaTFT 的标签，细标注是推算和人工改的，见 data/augtags.py；括号里是品质和强度档）")
    for label, names in sorted(groups.items(), key=lambda x: (x[0].split("：")[0], -len(x[1]))):
        print(f"【{label}】{len(names)} 个：" + "、".join(names[: a.top] if a.top else names))
    return 0


def cmd_augs(kit: Kit, a: argparse.Namespace) -> int:
    s = kit.snap
    if a.kind is not None:
        return _augs_by_kind(kit, a)
    out: dict[str, list[str]] = {}
    for label, ids in s.augment_tiers.items():
        for aid in ids:
            aug = s.augments.get(aid)
            if not aug or not _wanted(aug, a):
                continue
            out.setdefault(label, []).append(f"{aug.name}({aug.rarity_label})" if aug.rarity_label else aug.name)
    if a.json:
        emit_json(out)
        return 0
    print(kit.header())
    print("海克斯强度榜（MetaTFT 人工整理；括号里是品质：银/金/彩）")
    for label, names in out.items():
        print(f"【{label}】{len(names)} 个：" + "、".join(names[: a.top] if a.top else names))
    return 0


def cmd_aug(kit: Kit, a: argparse.Namespace) -> int:
    s = kit.snap
    hit = pick_one(kit, " ".join(a.name), ("augment",))
    if not hit:
        return 1
    aug = s.augments[hit[1]]
    comps = [(c, x.tier) for c in s.comps for x in c.augments if x.id == aug.id]
    if a.json:
        emit_json({"augment": asdict(aug), "comps": [(c.id, t) for c, t in comps]})
        return 0
    print(kit.header())
    print(f"【{aug.name}】{aug.rarity_label or aug.rarity} · 强度榜 {aug.tier or '未上榜'}  ({aug.id})")
    if aug.kinds:
        print("分类：" + _labels(aug))
    print("说明：" + aug.desc.replace("\n", " "))
    if comps:
        print("推荐它的阵容：" + "；".join(f"{c.name}({t})" for c, t in comps))
    return 0


def _parse_items(kit: Kit, words: Sequence[str], component: bool) -> dict[str, int] | None:
    """名字（可以用逗号分开）→ {id: 个数}；component=True 时只收散件，否则只收成装 / 纹章。"""
    s = kit.snap
    out: dict[str, int] = {}
    for word in [w for text in words for w in advisor._SPLIT.split(text) if w]:
        hit = pick_one(kit, word, ("item",))
        if not hit:
            return None
        kind = s.items[hit[1]].kind
        if component and kind != "component":
            print(f"{s.name(hit[1])} 不是散件", file=sys.stderr)
            return None
        if not component and kind == "component":
            print(f"{s.name(hit[1])} 是散件，写在前面", file=sys.stderr)
            return None
        out[hit[1]] = out.get(hit[1], 0) + 1
    return out


def _plan_lines(s: Snapshot, plan: itemplan.CompPlan, generic: dict[str, str]) -> list[str]:
    def who(unit: str) -> str:
        if not unit:
            return "阵容常出"
        role = plan.role(unit)
        return s.name(unit) + (f"（{role}）" if role else "")

    lines = [f"  已经有：{s.name(n.item)} → {who(n.unit)}" for n in plan.done]
    lines += [f"  现在合：{item_label(s, n.item)} → {who(n.unit)}" for n in plan.craft]
    lines += [f"  留着：{s.name(r.have)}，再拿 {s.name(r.missing)} 合 {s.name(r.need.item)} → {who(r.need.unit)}" for r in plan.keep]
    lines += [f"  过渡装：{item_label(s, x.item)}（{x.kind}）先给前排" + (f"，之后给 {s.name(x.unit)}" if x.unit else "") for x in plan.slam]
    if plan.spare:
        lines.append("  剩下的散件：" + "、".join(s.name(c) for c in plan.spare))
    for item in plan.unused:
        kind = generic.get(item)
        lines.append(f"  用不上：{s.name(item)}" + (f"（过渡装·{kind}，先给前排带着）" if kind else ""))
    return lines or ["  手里的散件和装备这个阵容都用不上"]


def cmd_craft(kit: Kit, a: argparse.Namespace) -> int:
    s = kit.snap
    have = _parse_items(kit, a.components, component=True)
    built = _parse_items(kit, a.built or [], component=False) if a.built else {}
    if have is None or built is None:
        return 1
    advice = itemplan.recommend(s, have, built, top=a.top or 5)
    crafts = advisor.craftable(s, have)
    target = find_comp(kit, a.comp) if a.comp else None
    if a.comp and target is None:
        return 1
    if a.json:
        emit_json({
            "craftable": [c.item.id for c in crafts],
            "generic": advice.generic,
            "recommended": [asdict(p) | {"comp": p.comp.id, "rank": p.rank} for p in advice.good],
            "close": [asdict(p) | {"comp": p.comp.id, "rank": p.rank} for p in advice.close],
            "slams": [asdict(x) for x in advice.slams],
        })
        return 0
    print(kit.header())
    print("手里：" + "、".join(f"{s.name(k)}×{v}" for k, v in have.items())
          + ("；已经合好：" + "、".join(f"{s.name(k)}×{v}" for k, v in built.items()) if built else ""))
    if crafts:
        print("能合成（常用的在前）：" + "、".join(item_label(s, c.item.id) for c in crafts[:10]))
    print("通用装备（过渡装）：" + "、".join(f"{s.name(i)}（{k}）" for i, k in advice.generic.items()))
    print("推荐阵容（合得出主 C / 主坦核心装备或出场率高的非通用装备才推荐；分=合得出的出场率之和，通用装备算一半，留着的散件算 0.3）：")
    if not advice.good:
        print("  没有：还看不出该玩什么" + ("，可以先合过渡装：" + "、".join(f"{s.name(x.item)}（{x.kind}）" for x in advice.slams) if advice.slams else ""))
    for label, plans in (("推荐", advice.good), ("差一个散件", advice.close)):
        for plan in plans:
            print(f"{label} {plan.comp.tier} {plan.comp.avg:.2f} {plan.comp.name} [{plan.comp.id}] 分 {plan.score:.2f}"
                  f" · 主 C {s.name(plan.carry) if plan.carry else '-'} · 主坦 {s.name(plan.tank) if plan.tank else '-'}")
            print("\n".join(_plan_lines(s, plan, advice.generic)))
    if target is not None:
        plan = itemplan.plan_comp(s, target, have, built, advice.generic)
        print(f"指定阵容 {target.tier} {target.name} [{target.id}] 分 {plan.score:.2f}"
              f"（{'会推荐' if plan.recommended else '不会推荐：合不出关键装备'}）")
        print("\n".join(_plan_lines(s, plan, advice.generic)))
    return 0


def cmd_check(kit: Kit, a: argparse.Namespace) -> int:
    from tft_helper.kit import check   # 公开版的 exe 里没有这个模块（packaging/TftHelper.spec），用到时才加载

    return check.cmd_check(kit, a)


def cmd_pair(kit: Kit, a: argparse.Namespace) -> int:
    from tft_helper.kit import pair_cli   # 它要用这个文件里的 Kit，写在开头会互相引用

    return pair_cli.cmd_pair(kit, a)


def cmd_smeech(kit: Kit, a: argparse.Namespace) -> int:
    from tft_helper.kit import smeech_cli

    return smeech_cli.cmd_smeech(kit, a)


def cmd_route(kit: Kit, a: argparse.Namespace) -> int:
    from tft_helper.dev import routes_cli   # 开发者功能，用到时才加载

    return routes_cli.cmd_route(kit, a)


def cmd_find(kit: Kit, a: argparse.Namespace) -> int:
    hits = advisor.find(kit.snap, " ".join(a.text), (a.type,) if a.type else ("unit", "trait", "item", "augment"))
    if a.json:
        emit_json(hits)
        return 0
    for kind, api, name in hits[: a.top or 30]:
        print(f"{kind:7} {name}  ({api})")
    if not hits:
        print("没找到")
    return 0 if hits else 1


ENDPOINTS = ("patch", "comps_data", "comps_stats", "comp_augment_tiers", "comp_details", "augment_tiers", "unit_items",
             "items_matches", "item_detail", "lookup")


def _summarize(value: Any, depth: int = 0) -> str:
    if isinstance(value, dict):
        parts = []
        for k, v in list(value.items())[:40]:
            size = len(json.dumps(v, ensure_ascii=False))
            kind = type(v).__name__ + (f"[{len(v)}]" if isinstance(v, (list, dict)) else "")
            preview = "" if isinstance(v, (list, dict)) else " = " + json.dumps(v, ensure_ascii=False)[:60]
            parts.append(f"{'  ' * depth}{k}: {kind} ({size:,} 字节){preview}")
        if len(value) > 40:
            parts.append(f"{'  ' * depth}…共 {len(value)} 个键")
        return "\n".join(parts)
    if isinstance(value, list):
        head = json.dumps(value[0], ensure_ascii=False)[:600] if value else ""
        return f"list[{len(value)}]，第一个：{head}"
    return json.dumps(value, ensure_ascii=False)


def cmd_raw(kit: Kit, a: argparse.Namespace) -> int:
    c = kit.client
    if a.endpoint == "lookup":
        data = c.lookup(kit.snap.tft_set, kit.args.lang)
    elif a.endpoint == "comp_details":
        comp = find_comp(kit, a.comp or "#1")
        if not comp:
            return 1
        data = c.comp_details(comp.id, kit.snap.cluster_id)
    elif a.endpoint == "item_detail":
        hit = pick_one(kit, a.item or "", ("item",))
        if not hit:
            return 1
        data = c.item_detail(hit[1])
    elif a.endpoint == "comp_augment_tiers":
        data = c.comp_augment_tiers(kit.snap.cluster_id)
    else:
        data = getattr(c, a.endpoint)()
    for key in [k for k in (a.pick or "").split(".") if k]:
        if isinstance(data, list):
            data = data[int(key)]
        elif isinstance(data, dict):
            if key not in data:
                print(f"没有键 {key}，可选：{', '.join(list(data)[:30])}", file=sys.stderr)
                return 1
            data = data[key]
        else:
            print(f"{key} 前面已经是 {type(data).__name__}", file=sys.stderr)
            return 1
    text = json.dumps(data, ensure_ascii=False)
    if a.full or len(text) <= 1500:
        print(text if not a.full else json.dumps(data, ensure_ascii=False, indent=1))
    else:
        print(f"（{len(text):,} 字节，只列结构；加 --full 输出全部，或用 --pick 往下走）")
        print(_summarize(data))
    return 0


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="输出 JSON")
    common.add_argument("--top", type=int, default=0, help="只列前几个")
    common.add_argument("--lang", default="zh_cn", choices=LANGS, help="名字的语言（默认中文）")
    common.add_argument("--fresh", action="store_true", help="不用缓存，重新下载")
    common.add_argument("--rank", default="铂金+",
                        help="名次统计用的段位：铂金+（默认，和网页一样）/ 大师+ / 王者 / 黄金 / 全部 / MASTER,GRANDMASTER")

    p = argparse.ArgumentParser(prog="mtft", description="MetaTFT 云顶之弈数据查询（说明：docs/METATFT-KIT.md）")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("comps", parents=[common], help="阵容榜")
    sp.add_argument("-q", nargs="*", help="只看含这些英雄 / 羁绊的阵容（命中多的在前）")
    sp.add_argument("--tier", help="只看这些档，如 SA")
    sp.add_argument("--all", action="store_true", help="包括选取率 < 0.2%% 的冷门阵容")
    sp.set_defaults(fn=cmd_comps)

    sp = sub.add_parser("comp", parents=[common], help="一个阵容（名字、英雄名、id 或 #序号）")
    sp.add_argument("name", nargs="+")
    sp.add_argument("--detail", action="store_true", help="再下载详情：升级节奏、前期过渡、各等级阵容、三星率")
    sp.set_defaults(fn=cmd_comp)

    for name, fn, help_text in (
        ("unit", cmd_unit, "英雄：费用、羁绊、常出装备、出现在哪些阵容"),
        ("item", cmd_item, "装备：评级、适配英雄、合成、说明、谁带、哪些阵容要"),
        ("aug", cmd_aug, "海克斯：说明、强度档、推荐它的阵容"),
    ):
        sp = sub.add_parser(name, parents=[common], help=help_text)
        sp.add_argument("name", nargs="+")
        sp.set_defaults(fn=fn)

    sp = sub.add_parser("items", parents=[common], help="装备榜：成装、神器、光明装备、纹章的评级")
    sp.add_argument("--tier", help="只看这些档，如 S 或 SA")
    sp.add_argument("--kind", choices=list(KIND_WORDS) + list(RATED_KINDS), help="只看一种")
    sp.add_argument("-q", nargs="*", help="名字里含这些字")
    sp.set_defaults(fn=cmd_items)

    sp = sub.add_parser("augs", parents=[common], help="海克斯强度榜")
    sp.add_argument("--tier", help="只看这些档，如 S 或 SA")
    sp.add_argument("--rarity", help="银 / 金 / 彩（或 Silver / Gold / Prismatic）")
    sp.add_argument("-q", nargs="*", help="名字或说明里含这些字")
    sp.add_argument("--kind", nargs="*", choices=[*augtags.KINDS, *augtags.DETAILS], metavar="标注",
                    help="按分类列；后面可以写 装备 / 经济 / 战力 / 特殊 和细标注（延迟经济、优质装备……），都有的才列")
    sp.set_defaults(fn=cmd_augs)

    sp = sub.add_parser("craft", parents=[common], help="散件（和已经合好的装备）推荐哪些阵容、散件怎么分")
    sp.add_argument("components", nargs="+", help="散件名字，有两个就写两次")
    sp.add_argument("--built", nargs="*", help="已经合好的装备，如 --built 莫雷洛秘典 狂徒铠甲")
    sp.add_argument("--comp", help="再看这个阵容（名字、英雄名或 id）散件怎么分")
    sp.set_defaults(fn=cmd_craft)

    sp = sub.add_parser("check", parents=[common], help="和别的阵容网站（tactics.tools、TFT Academy）互相核对")
    sp.add_argument("name", nargs="*", help="只看一个阵容的详细对照（名字、英雄名、id 或 #序号）；不写就列总表")
    sp.add_argument("--all", action="store_true", help="列出全部阵容，包括冷门的和别的网站没有的")
    sp.set_defaults(fn=cmd_check)

    sp = sub.add_parser("pair", parents=[common], help="棋子搭配：一个英雄配谁、开什么羁绊、带什么最好（tactics.tools、MetaTFT）")
    sp.add_argument("name", nargs="*", help="1 到 3 个英雄或羁绊；羁绊后面可以跟人数，如 pair 巴德 迅击鼓手3")
    sp.add_argument("--sort", choices=("beyond", "gain", "share"), default="beyond",
                    help="beyond 按合不合得来（默认），gain 按一起时的名次，share 按常不常一起上")
    sp.add_argument("--min-share", type=float, default=2, metavar="百分比", help="只列这些棋盘里出现过这么多的（默认 2%%）")
    sp.add_argument("--fetch", action="store_true", help="改为下载整份搭配存在本机，给开发者功能的“实时”页用")
    sp.set_defaults(fn=cmd_pair)

    sp = sub.add_parser("smeech", parents=[common], help="史密奇路线：哪些阵容上他好、临时换谁能凑够羁绊解锁他")
    sp.add_argument("name", nargs="*", help="只看一个阵容的几种换法（名字、英雄名、id 或 #序号）；不写就列总表")
    sp.add_argument("--have", nargs="*", metavar="英雄", help="手里还有谁，换上来不用花钱")
    sp.add_argument("--emblem", nargs="*", metavar="羁绊", help="手里有哪些纹章，写羁绊名字")
    sp.add_argument("--all", action="store_true", help="列出全部阵容，包括很少上他的")
    sp.set_defaults(fn=cmd_smeech)

    sp = sub.add_parser("route", parents=[common], help="选路（开发者功能）：手里的英雄、装备、海克斯最指着哪几条路")
    sp.add_argument("items", nargs="*", help="手里的装备，散件和合好的都写，有两件就写两次；常用的俗称也认，如 羊刀")
    sp.add_argument("--have", nargs="*", metavar="英雄=几张",
                    help="手里的关键牌（一个两星算 3 张）。不写就按平时算；写了以后，没提到的二费三费算 0 张")
    sp.add_argument("--rival", nargs="*", metavar="英雄=几家", help="同桌另外几家在用这张牌，没写的按平时算")
    sp.add_argument("--on", nargs="*", metavar="英雄", help="场上有谁：打工的也写，走每条路的人这时候常上谁不一样")
    sp.add_argument("--aug", nargs="*", metavar="海克斯", help="依次选了哪些海克斯（第一个是 2-1 选的）")
    sp.add_argument("--round", default="3-2", metavar="阶段-回合", help="现在到哪一回合（默认 3-2）")
    sp.add_argument("--old", action="store_true", help="用原来的选路（先按装备筛，再按预计名次排），留着对照；不看 --on、--aug")
    mode = sp.add_mutually_exclusive_group()
    mode.add_argument("--cards", action="store_true", help="改为列每个强阵容的路线卡：先合什么、起步几张、走不成换谁")
    mode.add_argument("--odds", action="store_true", help="改为列追到的概率表")
    mode.add_argument("--check", action="store_true", help="改为和 MetaTFT 实测对一遍，看算得准不准（换版本先跑它）")
    sp.set_defaults(fn=cmd_route)

    sp = sub.add_parser("find", parents=[common], help="按名字找 id")
    sp.add_argument("text", nargs="+")
    sp.add_argument("--type", choices=("unit", "trait", "item", "augment"))
    sp.set_defaults(fn=cmd_find)

    sp = sub.add_parser("raw", parents=[common], help="原始接口：默认只列结构，--pick 往下走")
    sp.add_argument("endpoint", choices=ENDPOINTS)
    sp.add_argument("--pick", help="用点分隔的路径，如 results.data.cluster_details.431004.builds.0")
    sp.add_argument("--comp", help="comp_details 用：阵容名字或 id（默认第 1 个）")
    sp.add_argument("--item", help="item_detail 用：装备名字")
    sp.add_argument("--full", action="store_true", help="输出全部 JSON")
    sp.set_defaults(fn=cmd_raw)
    return p


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")   # Windows 控制台默认 GBK，中文和 ★ 会乱
        except (AttributeError, ValueError):
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        args.ranks = rank_filter.parse(args.rank)
    except ValueError as exc:
        parser.error(str(exc))
    kit = Kit(args)
    try:
        return args.fn(kit, args)
    except MetaTftError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    finally:
        kit.client.close()
