"""把 MetaTFT 几个接口的原始 JSON 整理成一份 Snapshot（阵容、装备、海克斯、名字）。

build_snapshot() / parse_comp_detail() 只处理传进来的 dict，不联网，测试直接喂 fixture；
load_snapshot() 负责并行下载再调用 build_snapshot()。
"""

from __future__ import annotations

import dataclasses
import re
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from tft_helper.data.augtags import classify
from tft_helper.data.metatft import MetaTftClient, MetaTftError
from tft_helper.data.models import (
    Augment,
    Board,
    Comp,
    CompAugment,
    CompDetail,
    CompItem,
    CompTrait,
    Item,
    ItemCarrier,
    ItemHolder,
    ItemRating,
    ItemStat,
    Trait,
    Unit,
    UnitBuild,
    UnitStat,
    comp_tier,
    pretty_id,
)
from tft_helper.data.ranks import DEFAULT_RANKS
from tft_helper.data.ratings import rate_items
from tft_helper.data.text import plain_text, strip_markup

# 选取率低于这个的阵容默认不列（MetaTFT 网页默认也藏起冷门阵容；0.2% 时数量和网页差不多）
MIN_SHARE = 0.002

# 名字说明里几个人一档写的是占位数 0 的羁绊。照 MetaTFT 记下的棋盘数：海之歌 3 个人是第一档，5 个第二档，6 个第三档
PLACEHOLDERS = {"DA_OceanSong19": (3, 5, 6)}

COMPONENT_ORDER = (
    "DA_Component_BFSword",
    "DA_Component_RecurveBow",
    "DA_Component_NeedlesslyLargeRod",
    "DA_Component_TearOfTheGoddess",
    "DA_Component_ChainVest",
    "DA_Component_NegatronCloak",
    "DA_Component_GiantsBelt",
    "DA_Component_SparringGloves",
    "DA_Component_Spatula",
    "DA_Component_FryingPan",
)


@dataclass
class Snapshot:
    tft_set: str                     # TFTSet19
    set_name: str                    # Set 19
    patch: str                       # 19.2b
    lang: str
    cluster_id: int
    total_boards: int
    units: dict[str, Unit] = field(default_factory=dict)
    traits: dict[str, Trait] = field(default_factory=dict)
    items: dict[str, Item] = field(default_factory=dict)
    augments: dict[str, Augment] = field(default_factory=dict)
    comps: list[Comp] = field(default_factory=list)                 # 按平均名次排好
    augment_tiers: dict[str, list[str]] = field(default_factory=dict)   # "S" → [海克斯 id]
    unit_stats: dict[str, UnitStat] = field(default_factory=dict)
    item_stats: dict[str, ItemStat] = field(default_factory=dict)
    item_ratings: dict[str, ItemRating] = field(default_factory=dict)   # 装备评级，好的在前（算法见 ratings.py）
    en_names: dict[str, str] = field(default_factory=dict)          # 英雄、羁绊、装备、海克斯的英文名（英文客户端的局内识别用）
    warnings: list[str] = field(default_factory=list)               # 可选数据没下载到时的说明
    fetched_at: float = 0.0
    ranks: str = DEFAULT_RANKS       # 名次统计用的段位（请求的）
    ranks_used: str = ""             # 样本太少时 MetaTFT 会自动放宽，这是实际用的；和 ranks 一样时为空

    def name(self, api_name: str) -> str:
        for table in (self.units, self.traits, self.items, self.augments):
            entry = table.get(api_name)
            if entry is not None:
                return entry.name
        return pretty_id(api_name)

    def tier(self, api_name: str) -> str:
        """这个海克斯或装备的档位（S、A、B、C、D）。没有评级的是空的，比如散件。"""
        found = self.augments.get(api_name) or self.item_ratings.get(api_name)
        return found.tier if found else ""

    def comp(self, comp_id: str) -> Comp | None:
        for comp in self.comps:
            if comp.id == comp_id:
                return comp
        return None

    def visible_comps(self, min_share: float = MIN_SHARE) -> list[Comp]:
        return [c for c in self.comps if c.share >= min_share]

    def components(self) -> list[Item]:
        return [self.items[i] for i in COMPONENT_ORDER if i in self.items]

    def champions(self) -> list[Unit]:
        """会出现在商店里的英雄：有羁绊、有费用。DA_ 开头的是正式编号，同名同羁绊的别的编号（变身形态等）不要。"""
        out: dict[tuple[str, frozenset[str]], Unit] = {}
        for unit in sorted(self.units.values(), key=lambda u: (not u.id.startswith("DA_"), u.id)):
            if unit.traits and 1 <= unit.cost <= 7:
                out.setdefault((unit.name, frozenset(unit.traits)), unit)
        return list(out.values())

    def unit_cost(self, unit_id: str) -> int:
        unit = self.units.get(unit_id)
        return unit.cost if unit else 0

    def short_name(self, unit_id: str) -> str:
        unit = self.units.get(unit_id)
        return unit.short_name if unit else pretty_id(unit_id)


# ---------------------------------------------------------------------------
# lookup：名字、费用、羁绊、合成
# ---------------------------------------------------------------------------

def _item_kind(raw: dict[str, Any]) -> str:
    api = raw.get("apiName", "")
    tags = set(raw.get("tags") or []) | set(raw.get("itemTags") or [])
    if api.startswith("DA_Component_") or api.startswith("TFT_Item_Component"):
        return "component"
    if "Emblem" in tags or api.endswith("_Emblem") or "Item.Equippable.Item.Emblem" in tags:
        return "emblem"
    if "Radiant" in tags or "Radiant" in api:
        return "radiant"
    if "Artifact" in api or "Item.Equippable.Item.Artifact" in tags:
        return "artifact"
    if raw.get("composition"):
        return "craftable"
    return "other"


def _planner_code(code: Any) -> str:
    """阵容代码里每个英雄占 3 位十六进制；格式不对的当作没有。"""
    text = str(code or "").strip().lower()
    return text if re.fullmatch(r"[0-9a-f]{3}", text) and text != "000" else ""


def parse_lookup(lookup: dict[str, Any]) -> tuple[dict[str, Unit], dict[str, Trait], dict[str, Item], dict[str, Augment]]:
    roles = lookup.get("roles") or {}

    traits: dict[str, Trait] = {}
    for raw in lookup.get("traits") or []:
        api = raw.get("apiName")
        if not api:
            continue
        points = sorted({int(e.get("minUnits") or 0) for e in raw.get("effects") or [] if e.get("minUnits")})
        unique = raw.get("type") == "unique" or len(raw.get("units") or []) == 1
        traits[api] = Trait(api, strip_markup(raw.get("name")) or pretty_id(api), tuple(points) or PLACEHOLDERS.get(api, (1,)), unique,
                            plain_text(raw.get("desc"), raw.get("curveValues")))

    units: dict[str, Unit] = {}
    for raw in lookup.get("units") or []:
        api = raw.get("apiName")
        if not api:
            continue
        unlock = raw.get("unlock") or {}
        units[api] = Unit(
            api,
            strip_markup(raw.get("name")) or pretty_id(api),
            int(raw.get("cost") or 0),
            tuple(raw.get("traitApiNames") or ()),
            roles.get(raw.get("role") or "", ""),
            code=_planner_code(raw.get("code")),
            unlock=strip_markup(unlock.get("manual_conditions")) if unlock else "",
            unlock_level=int(unlock.get("levelRequired") or 0) if unlock else 0,
            range=int((raw.get("stats") or {}).get("range") or 0),
            tank="Tank" in str(raw.get("role") or ""),
        )

    items: dict[str, Item] = {}
    for key in ("items", "armory_items"):
        for raw in lookup.get(key) or []:
            api = raw.get("apiName")
            if not api or api in items:
                continue
            items[api] = Item(
                api,
                strip_markup(raw.get("name")) or pretty_id(api),
                _item_kind(raw) if key == "items" else "other",
                tuple(raw.get("composition") or ()),
                plain_text(raw.get("desc"), raw.get("curveValues")),
            )

    augments: dict[str, Augment] = {}
    for raw in lookup.get("augments") or []:
        api = raw.get("apiName")
        if not api:
            continue
        desc = plain_text(raw.get("desc"), raw.get("curveValues"))
        kinds, details = classify(raw, desc)
        augments[api] = Augment(
            api, strip_markup(raw.get("name")) or pretty_id(api), raw.get("rarity") or "", desc, kinds=kinds, details=details,
        )
    return units, traits, items, augments


# ---------------------------------------------------------------------------
# 阵容
# ---------------------------------------------------------------------------

def _split(text: str | None, sep: str = ",") -> list[str]:
    return [p.strip() for p in (text or "").split(sep) if p.strip()]


def _parse_trait_tag(tag: str, traits: dict[str, Trait]) -> CompTrait | None:
    m = re.match(r"^(.+)_(\d+)$", tag)
    if not m:
        return None
    trait_id, level = m.group(1), int(m.group(2))
    trait = traits.get(trait_id)
    return CompTrait(trait_id, level, trait.needed(level) if trait else None)


def _stats_by_cluster(comps_stats: dict[str, Any]) -> tuple[dict[str, list[int]], int]:
    places: dict[str, list[int]] = {}
    total = 0
    for row in comps_stats.get("results") or []:
        cluster = str(row.get("cluster", ""))
        p = row.get("places") or []
        if cluster == "":
            total = int(p[0]) if p else 0
        elif len(p) >= 9:
            places[cluster] = [int(x) for x in p[:9]]
    return places, total


def _parse_build(raw: dict[str, Any]) -> UnitBuild | None:
    unit = raw.get("unit")
    items = tuple(raw.get("buildName") or ())
    if not unit or not items:
        return None
    return UnitBuild(unit, items, int(raw.get("count") or 0), float(raw.get("avg") or 0), float(raw.get("place_change") or 0))


def _parse_comp_item(raw: dict[str, Any]) -> CompItem | None:
    """comps_data 的 top_itemNames 和 comp_details 的 itemNames 是同一种格式。"""
    item = raw.get("itemNames")
    if not item:
        return None
    holders = tuple(
        ItemHolder(
            str(h["units"]), float(h.get("item_pick") or 0), float(h.get("unit_pick") or 0),
            float(h.get("avg") or 0), int(h.get("count") or 0),
        )
        for h in raw.get("units") or []
        if h.get("units")
    )
    return CompItem(str(item), int(raw.get("count") or 0), float(raw.get("avg") or 0), float(raw.get("pcnt") or 0), holders)


def _top_items(raw: dict[str, Any]) -> tuple[CompItem, ...]:
    """阵容榜里每个阵容最常出的装备。没有 pcnt 时用 盘数 / 这个阵容的总盘数 算（pcnt 就是这么来的）。"""
    games = int((raw.get("overall") or {}).get("count") or 0)
    out = []
    for x in raw.get("top_itemNames") or []:
        item = _parse_comp_item(x)
        if item is None:
            continue
        if not item.rate and games:
            item = dataclasses.replace(item, rate=item.count / games)
        out.append(item)
    return tuple(out)


def _order_units(units: list[str], carries: list[str], unit_table: dict[str, Unit]) -> tuple[str, ...]:
    rest = [u for u in units if u not in carries]
    rest.sort(key=lambda u: (-(unit_table[u].cost if u in unit_table else 0), unit_table[u].name if u in unit_table else u))
    return tuple([u for u in carries if u in units] + rest)


def parse_comps(
    comps_data: dict[str, Any],
    comps_stats: dict[str, Any],
    comp_augments: dict[str, Any] | None,
    units: dict[str, Unit],
    traits: dict[str, Trait],
    names: dict[str, str],
) -> tuple[list[Comp], int]:
    data = (comps_data.get("results") or {}).get("data") or {}
    places, total = _stats_by_cluster(comps_stats)
    augs_by_comp = (comp_augments or {}).get("results") or {}
    if not total:
        total = sum(p[8] for p in places.values())

    comps: list[Comp] = []
    for cid, raw in (data.get("cluster_details") or {}).items():
        cid = str(cid)
        p = places.get(cid)
        if p and p[8] > 0:
            count = p[8]
            avg = sum((i + 1) * p[i] for i in range(8)) / count
            top4: float | None = sum(p[:4]) / count
            win: float | None = p[0] / count
        else:
            overall = raw.get("overall") or {}
            count = int(overall.get("count") or 0)
            avg = float(overall.get("avg") or 0)
            top4 = win = None
            if not count or not avg:
                continue

        builds = tuple(b for b in (_parse_build(x) for x in raw.get("builds") or []) if b)
        carries: list[str] = []
        for b in builds:
            if b.unit not in carries:
                carries.append(b.unit)
        board = _split(raw.get("units_string"))
        name_parts = [n.get("name", "") for n in raw.get("name") or [] if n.get("name")]
        if not name_parts:
            name_parts = _split(raw.get("name_string"))
        comp_traits = [t for t in (_parse_trait_tag(x, traits) for x in _split(raw.get("traits_string"))) if t]
        comp_traits.sort(key=lambda t: (-(t.needed or 0), -t.level))
        aug_entry = augs_by_comp.get(cid) or {}

        comps.append(
            Comp(
                id=cid,
                name=" ".join(names.get(n, pretty_id(n)) for n in name_parts),
                tier=comp_tier(avg),
                avg=avg,
                top4=top4,
                win=win,
                share=count / total if total else 0.0,
                count=count,
                units=_order_units(board, carries, units),
                carries=tuple(carries),
                three_stars=tuple(u for u in raw.get("stars") or [] if u in board),
                traits=tuple(comp_traits),
                levelling=str(raw.get("levelling") or ""),
                builds=builds,
                top_items=_top_items(raw),
                augments=tuple(
                    CompAugment(a["id"], str(a.get("tier") or ""))
                    for a in aug_entry.get("augments") or []
                    if a.get("id")
                ),
                name_ids=tuple(name_parts),
            )
        )
    comps.sort(key=lambda c: c.avg)
    return comps, total


def parse_augment_tiers(raw: dict[str, Any] | None) -> dict[str, list[str]]:
    """海克斯强度榜：只取档位和 id（原始数据里还有整理者的账号信息，用不到也不保留）。"""
    content = ((raw or {}).get("content") or {}).get("content") or {}
    tiers: dict[str, list[str]] = {}
    for group in content.get("tierList") or []:
        label = str(group.get("label") or "").strip()
        if not label:
            continue
        ids = [x["id"] for x in group.get("content") or [] if x.get("id") and x.get("type", "augment") == "augment"]
        if ids:
            tiers.setdefault(label, []).extend(ids)
    return tiers


def parse_unit_items(raw: dict[str, Any] | None) -> tuple[dict[str, UnitStat], dict[str, ItemStat]]:
    raw = raw or {}
    unit_stats = {
        k: UnitStat(
            k, int(v.get("count") or 0), float(v.get("avg") or 0), float(v.get("pick") or 0),
            tuple(i["itemName"] for i in v.get("items") or [] if i.get("itemName")),
        )
        for k, v in (raw.get("units") or {}).items()
    }
    item_stats = {
        k: ItemStat(
            k, int(v.get("count") or 0), float(v.get("avg") or 0), float(v.get("pick") or 0),
            tuple(u["unit"] for u in v.get("units") or [] if u.get("unit")),
        )
        for k, v in (raw.get("itemNames") or {}).items()
    }
    return unit_stats, item_stats


def _patch_label(patch: dict[str, Any] | None) -> str:
    if not patch:
        return ""
    return f"{patch.get('patch', '')}{patch.get('b_patch_version', '') or ''}"


def _names(*tables: dict[str, Any]) -> dict[str, str]:
    names: dict[str, str] = {}
    for table in tables:   # 后面的覆盖前面的：同名时优先英雄、羁绊
        names.update({k: v.name for k, v in table.items()})
    return names


def ranks_used(comps_stats: dict[str, Any], requested: str) -> str:
    """样本太少时 MetaTFT 自动放宽段位（filter_adjustment.override_applied），返回实际用的；没放宽返回空。"""
    adjust = comps_stats.get("filter_adjustment") or {}
    if adjust.get("override_applied") and adjust.get("new_rank_filter"):
        used = str(adjust["new_rank_filter"])
        return "" if set(used.split(",")) == set(requested.split(",")) else used
    return ""


def parse_en_names(lookup: dict[str, Any] | None) -> dict[str, str]:
    """英文的名字说明 → 英雄、羁绊、装备、海克斯的英文名。"""
    out: dict[str, str] = {}
    for key in ("units", "traits", "items", "armory_items", "augments"):
        for raw in (lookup or {}).get(key) or []:
            api, name = raw.get("apiName"), strip_markup(raw.get("name"))
            if api and name:
                out.setdefault(api, name)
    return out


def build_snapshot(raw: dict[str, Any], lang: str = "zh_cn") -> Snapshot:
    """raw 的键：lookup、comps_data、comps_stats（必需）；comp_augment_tiers、augment_tiers、unit_items、items_matches、
    patch、lookup_en（英文名字）、ranks（可选，名次统计用的段位，默认铂金及以上）。"""
    lookup = raw["lookup"]
    units, traits, items, augments = parse_lookup(lookup)
    names = _names(augments, items, units, traits)
    ranks = str(raw.get("ranks") or DEFAULT_RANKS)

    comps, total = parse_comps(raw["comps_data"], raw["comps_stats"], raw.get("comp_augment_tiers"), units, traits, names)
    tiers = parse_augment_tiers(raw.get("augment_tiers"))
    tier_of = {aug: label for label, ids in tiers.items() for aug in ids}
    augments = {k: dataclasses.replace(a, tier=tier_of.get(k, "")) for k, a in augments.items()}
    unit_stats, item_stats = parse_unit_items(raw.get("unit_items"))
    data = (raw["comps_data"].get("results") or {}).get("data") or {}
    meta = lookup.get("_metadata") or {}
    return Snapshot(
        tft_set=str(data.get("tft_set") or meta.get("set") or ""),
        set_name=str(meta.get("setName") or ""),
        patch=_patch_label(raw.get("patch")),
        lang=lang,
        cluster_id=int(data.get("cluster_id") or 0),
        total_boards=total,
        units=units,
        traits=traits,
        items=items,
        augments=augments,
        comps=comps,
        augment_tiers=tiers,
        unit_stats=unit_stats,
        item_stats=item_stats,
        item_ratings=rate_items(raw.get("items_matches"), items),
        en_names=parse_en_names(raw.get("lookup_en")),
        warnings=list(raw.get("warnings") or []),
        fetched_at=time.time(),
        ranks=ranks,
        ranks_used=ranks_used(raw["comps_stats"], ranks),
    )


def restat(snap: Snapshot, comps_data: dict[str, Any], comps_stats: dict[str, Any],
           comp_augments: dict[str, Any] | None, ranks: str, items_matches: dict[str, Any] | None = None) -> Snapshot:
    """换了段位：只用新的名次统计重算阵容（档位、平均名次、选取率）和装备评级，其余数据照旧。
    items_matches 是 None（没下载到）时，装备评级还是原来段位的。"""
    names = _names(snap.augments, snap.items, snap.units, snap.traits)
    comps, total = parse_comps(comps_data, comps_stats, comp_augments, snap.units, snap.traits, names)
    ratings = rate_items(items_matches, snap.items) if items_matches is not None else snap.item_ratings
    return dataclasses.replace(
        snap, comps=comps, total_boards=total, ranks=ranks, ranks_used=ranks_used(comps_stats, ranks),
        item_ratings=ratings, fetched_at=time.time(),
    )


def load_snapshot(client: MetaTftClient, lang: str = "zh_cn") -> Snapshot:
    """并行下载所有需要的数据（约 2 MB），整理成 Snapshot。必需的数据下载失败时抛 MetaTftError。"""
    return build_snapshot(load_raw(client, lang), lang)


def load_raw(client: MetaTftClient, lang: str = "zh_cn", *, en_names: bool = False) -> dict[str, Any]:
    """并行下载 build_snapshot() 要的原始数据。名次统计按 client.ranks 的段位。
    en_names=True 时多下载一份英文的名字说明（压缩后约 150 KB）：玩英文客户端时局内识别要用。"""
    warnings: list[str] = []
    with ThreadPoolExecutor(max_workers=5) as pool:
        f_data = pool.submit(client.comps_data)
        f_stats = pool.submit(client.comps_stats)
        optional = {
            "augment_tiers": pool.submit(client.augment_tiers),
            "unit_items": pool.submit(client.unit_items),
            "items_matches": pool.submit(client.items_matches),
            "patch": pool.submit(client.patch),
        }
        comps_data = f_data.result()
        data = (comps_data.get("results") or {}).get("data") or {}
        tft_set = data.get("tft_set")
        cluster_id = data.get("cluster_id")
        if not tft_set:
            raise MetaTftError("MetaTFT 的阵容数据里没有赛季信息（接口可能改版了）")
        f_lookup = pool.submit(client.lookup, tft_set, lang)
        if cluster_id:
            optional["comp_augment_tiers"] = pool.submit(client.comp_augment_tiers, int(cluster_id))
        if en_names and lang != "en_us":
            optional["lookup_en"] = pool.submit(client.lookup, tft_set, "en_us")
        raw: dict[str, Any] = {"comps_data": comps_data, "comps_stats": f_stats.result(), "lookup": f_lookup.result()}
        for key, future in optional.items():
            try:
                raw[key] = future.result()
            except MetaTftError as exc:
                warnings.append(f"{key}：{exc}")
    raw["warnings"] = warnings
    raw["ranks"] = client.ranks
    return raw


# ---------------------------------------------------------------------------
# 单个阵容的详情
# ---------------------------------------------------------------------------

def _units_of(text: str | None) -> tuple[str, ...]:
    return tuple(_split(text, "&"))


def _cell(name: Any) -> int:
    m = re.fullmatch(r"cell_(\d+)", str(name or ""))
    return int(m.group(1)) if m else 0


def parse_comp_detail(raw: dict[str, Any], comp_id: str) -> CompDetail:
    res = raw.get("results") or {}

    timings: list[tuple[int, str]] = []
    for row in res.get("levels") or []:
        stage, rnd, level = row.get("stage"), row.get("round"), row.get("level")
        if stage and rnd and level:
            timings.append((int(level), f"{stage}-{rnd}"))
    timings.sort()

    # 前期过渡（网页的 Early）：每级按次数取前两套，带回合胜率
    early: list[Board] = []
    for level, rows in sorted((res.get("early_options") or {}).items(), key=lambda kv: int(kv[0])):
        for row in sorted(rows, key=lambda r: -int(r.get("count") or 0))[:2]:
            win = row.get("win")
            early.append(Board(
                int(level), _units_of(row.get("unit_list")), int(row.get("count") or 0), float(row.get("avg") or 0),
                float(win) if win is not None else None, early=True,
            ))

    # 最终停在这一级的阵容（网页的 Lvl 7 / 8 / 9 / 10）：和网页一样按 score 取前三，再按平均名次排。
    # 前三里英雄完全一样、只是羁绊不同（多了纹章）的合成一套，盘数相加、名次按盘数加权
    boards: list[Board] = []
    for level, rows in sorted((res.get("options") or {}).items(), key=lambda kv: int(kv[0])):
        merged: dict[frozenset[str], list[Any]] = {}
        for row in sorted(rows, key=lambda r: -float(r.get("score") or 0))[:3]:
            units = _units_of(row.get("units_list"))
            count, avg = int(row.get("count") or 0), float(row.get("avg") or 0)
            slot = merged.setdefault(frozenset(units), [units, 0, 0.0])
            slot[1] += count
            slot[2] += avg * count
        for units, count, total_place in merged.values():
            boards.append(Board(int(level), units, count, total_place / count if count else 0.0))
    boards.sort(key=lambda b: (b.level, b.avg))

    stars: dict[str, dict[int, float]] = {}
    carriers: list[ItemCarrier] = []
    for row in res.get("unit_stats") or []:
        unit = row.get("unit")
        if not unit:
            continue
        stars[unit] = {
            int(t["tier"]): float(t.get("pcnt") or 0) for t in row.get("tiers") or [] if t.get("tier") in (1, 2, 3, 4)
        }
        # 上场时带 0~3 件装备的比例
        shares = [0.0] * 4
        for n in row.get("num_items") or []:
            k = n.get("num_items")
            if isinstance(k, int) and 0 <= k <= 3:
                shares[k] = float(n.get("pcnt") or 0)
        if any(shares):
            carriers.append(ItemCarrier(
                unit, int(row.get("count") or 0), float(row.get("avg") or 0), float(row.get("pcnt") or 0), tuple(shares),
            ))
    carriers.sort(key=lambda c: -c.priority)

    # 核心棋子的整套出装：带满 3 件的盘数最多的 5 个英雄，每人最常见的 3 套（按出场率，不按名次：
    # 名次最好的往往只有几十盘，带着神器、光明装备）。出场率 = 这一套的盘数 / 这个英雄带满 3 件的盘数
    by_unit: dict[str, list[UnitBuild]] = defaultdict(list)
    full: dict[str, int] = {c.unit: c.full_count for c in carriers}
    for row in res.get("builds") or []:
        build = _parse_build(row)
        if build and len(build.items) == 3:
            by_unit[build.unit].append(build)
            if not full.get(build.unit):   # 没有 unit_stats 时用接口给的（大多数行没有这个字段）
                full[build.unit] = int(row.get("unit_numitems_count") or 0)
    for unit, rows in by_unit.items():
        total = max(full.get(unit) or 0, sum(b.count for b in rows))
        by_unit[unit] = [dataclasses.replace(b, share=b.count / total if total else 0.0) for b in rows]
    builds: list[UnitBuild] = []
    for unit in sorted(by_unit, key=lambda u: -max(full.get(u) or 0, sum(b.count for b in by_unit[u])))[:5]:
        builds.extend(sorted(by_unit[unit], key=lambda b: -b.count)[:3])

    items = tuple(i for i in (_parse_comp_item(x) for x in res.get("itemNames") or []) if i)
    items = tuple(sorted(items, key=lambda i: -i.count))

    finals = [(int(r["level"]), int(r.get("count") or 0)) for r in res.get("final_levels") or [] if str(r.get("level", "")).isdigit()]
    total = sum(c for _, c in finals) or 1
    final_levels = tuple(sorted(((lvl, c / total) for lvl, c in finals), key=lambda x: -x[1]))

    # 每级平均搜牌次数 = 这一级的搜牌总数 / 局数（和网页的数字一致）。1~3 级的数是负的（算法副作用），按 0 算
    rolls: list[tuple[int, float]] = []
    for level, row in (res.get("rerolls") or {}).items():
        if str(level).isdigit() and int(level) > 0 and int(row.get("matches") or 0) > 0:
            rolls.append((int(level), max(0.0, float(row.get("rerolls") or 0) / int(row["matches"]))))
    rolls.sort()

    # 站位：每个英雄最常站的格子。格子 1~28：1~7 是最后一排（离对手最远），22~28 是第一排；每排从左往右
    positions: dict[str, tuple[tuple[int, float], ...]] = {}
    for unit, row in ((res.get("positioning") or {}).get("units") or {}).items():
        cells = [(_cell(p.get("cell")), int(p.get("count") or 0)) for p in row.get("positions") or []]
        cells = [(c, n) for c, n in cells if 1 <= c <= 28 and n > 0]
        n_total = sum(n for _, n in cells)
        if n_total:
            positions[unit] = tuple((c, n / n_total) for c, n in sorted(cells, key=lambda x: -x[1])[:6])

    return CompDetail(
        comp_id, tuple(timings), tuple(early), tuple(boards), tuple(builds), stars, final_levels,
        tuple(rolls), positions, items, tuple(carriers),
    )
