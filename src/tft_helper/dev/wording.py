"""“实时”页上的一行行字（开发者功能）：运营、场上怎么摆、同行、选哪张海克斯，都从算好的结果（coach.View）写成话。

不碰界面：小窗（live_page.py）和每一局的记录（journal.py）用同一份。
"""

from __future__ import annotations

from tft_helper.dev.coach import View
from tft_helper.dev.lineup import Stand, heir_text, swap_text
from tft_helper.dev.routes import Planner
from tft_helper.dev.tips import Tip, contested_units

HEAVY = 0.4                   # 同行让首选差这么多名以上，说可以改看哪条
SAFE = 0.15                   # 别的路差不到这么多，算没人抢
OPENED, BENCH = 5, 4          # 开着的羁绊最多写几个；备战席上留着的、用不上的各最多写几个
TEAM = "现组"                 # 这一句画成一整行头像


def plans(planner: Planner, view: View) -> tuple[Tip, ...]:
    """这回合怎么打：升不升级、搜不搜牌，手里的牌怎么组、场上换谁。"""
    return (*money(view), *field(planner, view))


def money(view: View) -> tuple[Tip, ...]:
    """这回合升不升级、搜不搜牌。"""
    spend = view.spend
    if spend is None:
        return ()
    level = (Tip("升级", spend.level_text),) if spend.level_text else ()
    return (*level, Tip("搜牌" if spend.rolling else "攒钱", spend.roll_text, units=spend.units[:3] if spend.rolling else ()))


def field(planner: Planner, view: View) -> tuple[Tip, ...]:
    """不套哪个阵容，手里的牌现在怎么组最能打；先换谁，装备交给谁，来了贵的牌为什么先不上；再来哪张最好，备战席上留谁。"""
    stand, name = view.stand, planner.name
    if stand is None:
        return ()
    rows = [Tip(TEAM, _team(planner, view, stand), units=stand.units if stand.swap else ())]
    if stand.swap:
        rows.append(Tip("场上", ("先 " if stand.later else "") + swap_text(stand.swap, name, stand.up), units=stand.swap.into))
    if stand.heirs:
        rows.append(Tip("交装备", heir_text(stand, name), units=tuple(new for _, new in stand.heirs)))
    if stand.no:
        rows.append(Tip("场上", stand.no))
    if stand.finds:
        rows.append(Tip("最该找", "、".join(f"{name(x.unit)}" + (f"（{x.why}）" if x.why else "") for x in stand.finds), units=tuple(x.unit for x in stand.finds)))
    names = lambda units: "、".join(map(name, units[:BENCH]))  # noqa: E731
    bench = [f"{names(stand.keep)} 先别卖" if stand.keep else "", f"{names(stand.spare)} 多半用不上，缺钱可以卖" if stand.spare else ""]
    if any(bench):
        rows.append(Tip("备战席", "；".join(filter(None, bench)), units=stand.keep[:BENCH]))
    return tuple(rows)


def _team(planner: Planner, view: View, stand: Stand) -> str:
    """手里最能打的那一套开着什么羁绊。一个人就有的不写。"""
    traits = planner.snap.traits
    opened = [f"{planner.name(t)} {traits[t].breakpoints[tier - 1]}" for t, tier in stand.tiers if t in traits and traits[t].breakpoints[tier - 1] > 1][:OPENED]
    head = "场上这套已经是手里最能打的" if not stand.swap else "手里最能打的一套" + ("（升完级）" if stand.up else "")
    return head + (f"，{'还' if stand.swap is None else ''}开着 {'、'.join(opened)}" if opened else "")


def crowd(planner: Planner, view: View) -> str:
    """首选的主 C、主坦有几家在用，商店里是不是少见，抢得厉害时可以改看哪条。看过别人、或者搜得够多以后才有。"""
    pick, rivals = view.pick, view.rivals
    if pick is None:
        return ""
    name, parts = planner.name, []
    leads = contested_units(planner, pick)
    watched = (*leads, *(k.key.unit for k in pick.keys if k.key.unit not in leads and any(rivals.using(k.key.unit))))
    if rivals.guesses and watched:
        parts.append(f"看过 {len(rivals.guesses)} 家，" + "、".join(f"{name(u)} {_users(*rivals.using(u))}" for u in watched))
    parts += [f"看了 {luck.shops} 批商店，{name(u)} 只见到 {luck.seen} 张，平时该有 {luck.due:.0f} 张，可能有人拿着"
              for u in watched if (luck := rivals.lucks.get(u)) and luck.rare]
    if parts and pick.crowd >= HEAVY:
        free = [r.comp.name for r in view.routes[1:] if r.crowd <= SAFE]
        parts.append(f"这么抢，{pick.comp.name} 大约要差 {pick.crowd:.1f} 名" + (f"，没人抢的有 {'、'.join(free)}" if free else ""))
    return "；".join(parts)


def _users(on: int, later: int) -> str:
    return "，".join(x for x in (f"{on} 家在用" if on else "", f"{later} 家多半会用到" if later else "") if x) or "没人用"


def about(view: View) -> tuple:
    """说了些什么。拿来和上一次比：一样的就不用再提醒看这一页。"""
    spend, swap = view.spend, view.stand.swap if view.stand else None
    return (
        view.pick.comp.id if view.pick else "", tuple(t.about for t in view.tips),
        (spend.up, spend.rolling) if spend else (), (swap.into, swap.out) if swap else (),
        view.choice.about if view.choice else (),
    )
