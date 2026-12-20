"""给新手的建议逻辑（不联网、不碰界面，界面和命令行工具共用）。

- 升级节奏的中文说明（Fast 8 / lvl 6 / Standard）
- 手里的散件能合成什么、合成后适合哪些阵容
- 按英雄 / 羁绊名字找阵容（“我已经有锤石和烬了，玩什么？”）
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import Iterable, Mapping

from tft_helper.data.models import Comp, Item, ItemStat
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
        common = {i for i, _n, _avg in comp.top_items[:8]}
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
