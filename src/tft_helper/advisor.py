"""给新手的建议逻辑（不联网、不碰界面，界面和命令行工具共用）。

- 升级节奏的中文说明（Fast 8 / lvl 6 / Standard）
- 手里的散件能合成什么、合成后适合哪些阵容；一件装备适合给谁带
- 按英雄 / 羁绊名字找阵容（“我已经有锤石和烬了，玩什么？”）
- 站位（每个英雄放哪一格）、阵容代码（复制进游戏的阵容规划器）
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import Iterable, Mapping, Sequence

from tft_helper.data.models import Comp, CompDetail, CompItem, Item, ItemCarrier, ItemFit, ItemStat
from tft_helper.data.ratings import best_fits
from tft_helper.data.snapshot import Snapshot


# ---------------------------------------------------------------------------
# 升级节奏
# ---------------------------------------------------------------------------

def levelling_info(raw: str) -> tuple[str, str]:
    """MetaTFT 的升级节奏 → (短标签, 一句话说明)。"""
    text = (raw or "").strip()
    m = re.fullmatch(r"(?i)fast\s*(\d+)", text)
    if m:
        lvl = m.group(1)
        return f"速{lvl}", f"运营：前期稳血存钱，4 阶段左右快速升到 {lvl} 级，再搜高费主力"
    m = re.fullmatch(r"(?i)lvl\s*(\d+)", text)
    if m:
        lvl = m.group(1)
        return f"{lvl}级D", f"赌狗：停在 {lvl} 级慢慢 D 牌，把低费主力升到三星后再升级"
    if text.lower() == "standard":
        return "标准", "标准运营：跟着节奏正常升级，不刻意赌牌"
    return text or "?", text


# ---------------------------------------------------------------------------
# 装备
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Craft:
    item: Item
    recipe: tuple[str, ...]
    stat: ItemStat | None


def _fits(recipe: Iterable[str], have: Counter) -> bool:
    need = Counter(recipe)
    return all(have[c] >= n for c, n in need.items())


def craftable(snapshot: Snapshot, have: Mapping[str, int]) -> list[Craft]:
    """手里的散件（散件 id → 个数）能合成的成装，常用的在前，纹章放后面。"""
    counter = Counter({k: v for k, v in have.items() if v > 0})
    out: list[Craft] = []
    for item in snapshot.items.values():
        if item.kind not in ("craftable", "emblem") or len(item.composition) != 2:
            continue
        if _fits(item.composition, counter):
            out.append(Craft(item, item.composition, snapshot.item_stats.get(item.id)))
    out.sort(key=lambda c: (c.item.kind == "emblem", -(c.stat.count if c.stat else 0), c.item.name))
    return out


def builds_into(snapshot: Snapshot, component: str) -> list[Item]:
    """这个散件能合成哪些成装（常用的在前）。"""
    items = [i for i in snapshot.items.values() if component in i.composition and i.kind in ("craftable", "emblem")]
    items.sort(key=lambda i: (i.kind == "emblem", -(snapshot.item_stats[i.id].count if i.id in snapshot.item_stats else 0)))
    return items


def item_holders(snapshot: Snapshot, item_id: str, fits: Sequence[ItemFit] | None, top: int = 5) -> list[tuple[str, str]]:
    """适合带这件装备的英雄和档位，好的在前。fits 是 None（还没下载到）、或者没有一个够格时，
    改列最常带它的英雄，档位是空的。"""
    best = best_fits(fits or (), top)
    if best:
        return [(f.unit, f.tier) for f in best]
    stat = snapshot.item_stats.get(item_id)
    return [(unit, "") for unit in (stat.units[:top] if stat else ())]


@dataclass(frozen=True)
class CompMatch:
    comp: Comp
    score: float
    hits: tuple[str, ...]     # 命中的装备 / 英雄 / 羁绊 id


def comps_for_items(snapshot: Snapshot, items: Iterable[str], comps: list[Comp] | None = None, top: int = 5) -> list[CompMatch]:
    """这些成装最适合哪些阵容：主 C 推荐出装里有的算 2 分，阵容常出装备里有的算 1 分。"""
    wanted = set(items)
    if not wanted:
        return []
    out: list[CompMatch] = []
    for comp in comps if comps is not None else snapshot.visible_comps():
        build_items = {i for b in comp.builds for i in b.items}
        common = {i.item for i in comp.top_items[:8]}
        hits = [i for i in comp.wanted_items() if i in wanted]
        score = sum(2.0 if i in build_items else 1.0 if i in common else 0.0 for i in hits)
        if score:
            out.append(CompMatch(comp, score, tuple(hits)))
    out.sort(key=lambda m: (-m.score, m.comp.avg))
    return out[:top]


def comps_for_components(snapshot: Snapshot, have: Mapping[str, int], top: int = 5) -> list[CompMatch]:
    return comps_for_items(snapshot, [c.item.id for c in craftable(snapshot, have)], top=top)


# ---------------------------------------------------------------------------
# 按名字找
# ---------------------------------------------------------------------------

_SPLIT = re.compile(r"[\s,，、;；/]+")


def _norm(text: str) -> str:
    return re.sub(r"[\s'·.\-_]", "", text).lower()


def find(snapshot: Snapshot, text: str, kinds: Iterable[str] = ("unit", "trait", "item", "augment")) -> list[tuple[str, str, str]]:
    """按名字或 id 找，返回 [(类型, id, 名字)]：完全相同的排前面。"""
    q = _norm(text)
    if not q:
        return []
    tables = {"unit": snapshot.units, "trait": snapshot.traits, "item": snapshot.items, "augment": snapshot.augments}
    exact: list[tuple[str, str, str]] = []
    partial: list[tuple[str, str, str]] = []
    for kind in kinds:
        for api, entry in tables[kind].items():
            name = _norm(entry.name)
            short = _norm(re.sub(r"^(DA|TFT\d*)_", "", api))
            if q in (name, short, _norm(api)):
                exact.append((kind, api, entry.name))
            elif q in name or q in short:
                partial.append((kind, api, entry.name))
    return exact + partial


def search_comps(snapshot: Snapshot, query: str, comps: list[Comp] | None = None) -> list[CompMatch]:
    """空格分开的几个英雄 / 羁绊名字，命中越多越靠前，一样多时平均名次好的在前。"""
    tokens = [t for t in _SPLIT.split(query or "") if t]
    pool = comps if comps is not None else snapshot.visible_comps()
    if not tokens:
        return [CompMatch(c, 0.0, ()) for c in pool]
    token_ids: list[set[str]] = []
    for token in tokens:
        token_ids.append({api for kind, api, _ in find(snapshot, token, ("unit", "trait"))})
    out: list[CompMatch] = []
    for comp in pool:
        trait_ids = {t.id for t in comp.traits}
        hits: list[str] = []
        score = 0.0
        for token, ids in zip(tokens, token_ids):
            matched = [i for i in ids if i in comp.units or i in trait_ids]
            if matched:
                score += 1
                hits.extend(m for m in matched if m not in hits)
            elif _norm(token) in _norm(comp.name):
                score += 1
        if score:
            out.append(CompMatch(comp, score, tuple(hits)))
    out.sort(key=lambda m: (-m.score, m.comp.avg))
    return out


# ---------------------------------------------------------------------------
# 站位
# ---------------------------------------------------------------------------

# 棋盘 4 排 × 7 格。格子编号和 MetaTFT 一样：1~7 是最后一排（离对手最远），22~28 是第一排，每排从左往右
ROWS, COLS = 4, 7
# 没有站位数据时：近战从第一排中间往两边放，远程从最后一排两个角往中间放
_FRONT_ORDER = (25, 24, 26, 23, 27, 22, 28)
_BACK_ORDER = (1, 7, 2, 6, 3, 5, 4)


def cell_row_col(cell: int) -> tuple[int, int]:
    """格子 → (第几排, 第几格)，都从 0 数；第 0 排是第一排（最靠前）。"""
    return ROWS - 1 - (cell - 1) // COLS, (cell - 1) % COLS


def place_units(units: Sequence[str], positions: Mapping[str, Sequence[tuple[int, float]]],
                ranges: Mapping[str, int] | None = None) -> dict[str, int]:
    """给一套阵容排站位：每个英雄放到它在这个阵容里最常站的空格子。

    和 MetaTFT 网页的站位图一致：站位最固定的英雄先挑（比例越高越先），被占了就挑下一个常站的格子。
    没有数据的英雄按攻击距离放：近战第一排、远程最后一排。
    """
    ranges = ranges or {}
    taken: dict[int, str] = {}
    out: dict[str, int] = {}
    known = [u for u in dict.fromkeys(units) if positions.get(u)]
    known.sort(key=lambda u: -positions[u][0][1])
    for unit in known:
        for cell, _share in positions[unit]:
            if cell not in taken:
                taken[cell] = unit
                out[unit] = cell
                break
    for unit in dict.fromkeys(units):
        if unit in out:
            continue
        order = _BACK_ORDER if ranges.get(unit, 1) >= 3 else _FRONT_ORDER
        free = [c for c in order if c not in taken] or [c for c in range(1, ROWS * COLS + 1) if c not in taken]
        if free:
            taken[free[0]] = unit
            out[unit] = free[0]
    return out


def by_cost(snapshot: Snapshot, units: Iterable[str]) -> list[str]:
    """按费用从低到高（同费用按名字），MetaTFT 网页各等级阵容的排法。"""
    return sorted(dict.fromkeys(units), key=lambda u: (snapshot.unit_cost(u), snapshot.name(u)))


def board_positions(snapshot: Snapshot, detail: CompDetail, units: Sequence[str]) -> dict[str, int]:
    ranges = {u: snapshot.units[u].range for u in units if u in snapshot.units}
    return place_units(units, detail.positions, ranges)


# ---------------------------------------------------------------------------
# 阵容代码
# ---------------------------------------------------------------------------

TEAM_CODE_SLOTS = 10


def team_code(snapshot: Snapshot, units: Iterable[str]) -> str | None:
    """游戏阵容规划器（Team Planner）认的阵容代码，和 MetaTFT 网页“复制阵容代码”的格式一样：
    "02" + 10 个英雄各 3 位十六进制编号（不够的用 000 补）+ 赛季，如 0243240843a…000TFTSet19。
    一个能编码的英雄都没有时返回 None。"""
    codes = []
    for unit in dict.fromkeys(units):
        info = snapshot.units.get(unit)
        if info and info.code:
            codes.append(info.code)
    if not codes or not snapshot.tft_set:
        return None
    codes = codes[:TEAM_CODE_SLOTS]
    return "02" + "".join(codes) + "000" * (TEAM_CODE_SLOTS - len(codes)) + snapshot.tft_set


# ---------------------------------------------------------------------------
# 要解锁的英雄
# ---------------------------------------------------------------------------

def unlock_text(snapshot: Snapshot, unit_id: str) -> str:
    """要解锁的英雄的解锁条件（带等级要求）；普通英雄返回空。"""
    unit = snapshot.units.get(unit_id)
    if unit is None or not unit.unlock:
        return ""
    return unit.unlock + (f"（{unit.unlock_level} 级起才算）" if unit.unlock_level else "")


def unlockables(snapshot: Snapshot, units: Iterable[str]) -> list[tuple[str, str]]:
    """一套阵容里要解锁的英雄和条件。"""
    return [(u, unlock_text(snapshot, u)) for u in dict.fromkeys(units) if unlock_text(snapshot, u)]


# ---------------------------------------------------------------------------
# 装备优先级、优先给谁带装备
# ---------------------------------------------------------------------------

# 列进“装备优先级”的装备：散件合成的成装和纹章。散件、神器、光明装备、辅助装备不是自己合的，不列
PRIORITY_KINDS = ("craftable", "emblem")


def _craftable(snapshot: Snapshot, item_id: str) -> bool:
    item = snapshot.items.get(item_id)
    return item is not None and item.kind in PRIORITY_KINDS


def item_priority(snapshot: Snapshot, comp: Comp, detail: CompDetail | None = None, top: int = 9) -> list[CompItem]:
    """这个阵容先做哪些成装：按在这个阵容里的出场率排（平均每局几件）。
    有详情时带“谁带”；没有时用阵容榜里的前几件（顺序一样，只是没有“谁带”）。"""
    source = detail.items if detail is not None and detail.items else comp.top_items
    return [i for i in source if _craftable(snapshot, i.item)][:top]


def item_carriers(detail: CompDetail, top: int = 5, min_priority: float = 0.1) -> list[ItemCarrier]:
    """优先给谁带装备：按整个阵容里带满 3 件的比例排；不到 10% 的不算核心（一般是前排挂件）。"""
    return [c for c in detail.carriers if c.priority >= min_priority][:top]


def carrier_items(snapshot: Snapshot, detail: CompDetail, unit: str, top: int = 4, min_rate: float = 0.05) -> list[tuple[str, float]]:
    """这个英雄常带的成装和带它的比例（上场时）。"""
    return [(i, r) for i, r in detail.items_on(unit) if r >= min_rate and _craftable(snapshot, i)][:top]
