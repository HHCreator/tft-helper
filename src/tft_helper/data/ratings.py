"""装备评级和适配英雄：照 MetaTFT 网页的算法，从名次分布算出来。

网页的“装备”榜和装备页上的档位（S / A / B / C / D）不在接口里，接口只给名次分布，档位是网页自己在浏览器里算的。
这里的算法是 2026-12-24（S19 19.2b）从网页代码里对出来的：装备榜 146 件的先后和网页完全一样，
“最佳携带者”用巨型九头蛇的前五个英雄核对过，档位也一样。网页改算法时这里要跟着改。

- 装备评级：带着这件装备的平均名次比 4.5 好多少。成装和纹章大家都在出，平均名次天然靠近 4.5，
  所以按出场率打折、再加一点补偿；神器、光明装备不打折。
- 适配英雄：这个英雄带上它以后，平均名次比不带时好多少。几乎每局都带着它的英雄没有多少“不带”的对局可比，
  带得很少的英雄样本又小，都会往回收一些。
"""

from __future__ import annotations

from typing import Any, Iterable, Sequence

from tft_helper.data.models import Item, ItemFit, ItemRating

# 给评级的几种装备。散件、辅助装备、消耗品网页也算，但拿到它们不是这样比的（出场率太低，算出来都挤在 0 附近）
RATED_KINDS = ("craftable", "artifact", "radiant", "emblem")
# 种类 → (补偿, 出场率打折的指数)
_KIND_WEIGHTS = {"artifact": (0.0, 0.0), "radiant": (0.0, 0.0), "emblem": (0.125, 0.25)}
_DEFAULT_WEIGHTS = (0.5, 1.0)
_ITEM_BOUNDS = ((0.3, "S"), (0.2, "A"), (0.1, "B"), (0.0, "C"))
_FIT_BOUNDS = ((0.4, "S"), (0.3, "A"), (0.2, "B"), (0.1, "C"))
AVERAGE_PLACE = 4.5


def _tier(score: float, bounds: Sequence[tuple[float, str]]) -> str:
    return next((tier for bound, tier in bounds if score > bound), "D")


def _places(row: dict[str, Any]) -> tuple[int, float]:
    """名次分布 [第一名几盘, …, 第八名几盘] → (盘数, 平均名次)。"""
    places = [int(x or 0) for x in (row.get("places") or [])[:8]]
    count = sum(places)
    return count, sum((i + 1) * n for i, n in enumerate(places)) / count if count else 0.0


def rate_items(raw: dict[str, Any] | None, items: dict[str, Item]) -> dict[str, ItemRating]:
    """items_matches 接口 → 每件装备的评级，好的在前。"""
    raw = raw or {}
    games = raw.get("games") or []
    boards = int((games[0] if games else {}).get("count") or 0)
    if not boards:
        return {}
    out = []
    for row in raw.get("results") or []:
        item = items.get(row.get("itemName") or "")
        count, avg = _places(row)
        if item is None or item.kind not in RATED_KINDS or not count:
            continue
        rate = count / boards
        bonus, power = _KIND_WEIGHTS.get(item.kind, _DEFAULT_WEIGHTS)
        score = (AVERAGE_PLACE - avg + bonus) * rate ** power
        out.append(ItemRating(item.id, _tier(score, _ITEM_BOUNDS), avg, rate, count, score))
    out.sort(key=lambda r: -r.score)
    return {r.item: r for r in out}


def item_fits(raw: dict[str, Any] | None) -> tuple[ItemFit, ...]:
    """item_detail 接口 → 适合带这件装备的英雄，好的在前（网页的“最佳携带者”）。"""
    raw = raw or {}
    overall = {row.get("unit"): _places(row) for row in raw.get("units_overall") or []}
    rows = []
    for row in raw.get("units") or []:
        unit = row.get("unit")
        count, avg = _places(row)
        games, games_avg = overall.get(unit, (0, 0.0))
        if unit and count and games:
            rows.append((unit, count, avg, max(games, count), games_avg))
    if not rows:
        return ()
    total = sum(count for _, count, _, _, _ in rows)
    top_rate = max(count / games for _, count, _, games, _ in rows)
    out = []
    for unit, count, avg, games, games_avg in rows:
        share = count / total
        worn = float(count)
        if count / games > 0.85:   # 几乎每局都带着：当作有 15% 左右没带，不然没有可比的
            worn = games * (0.85 + 0.1 * share / 3)
        without = (games_avg * games - avg * worn) / (games - worn)
        change = avg - without
        trust = 1.0 if share >= 0.08 else (share / 0.08) ** 0.5
        score = (0.5 - change) * 0.7 * trust * top_rate ** 0.1
        out.append(ItemFit(unit, _tier(score, _FIT_BOUNDS), change, share, count, score))
    out.sort(key=lambda f: -f.score)
    return tuple(out)


def best_fits(fits: Iterable[ItemFit], top: int) -> list[ItemFit]:
    """列给人看的几个：D 档的不算适配。"""
    return [f for f in fits if f.tier != "D"][:top]
