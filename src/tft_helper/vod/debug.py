"""核对图：把 hud.py 里的每个框画在真实画面上，旁边写读出来的值，一眼就能看出位置有没有偏。"""

from __future__ import annotations

from typing import Any

from PIL import Image, ImageDraw, ImageFont

from tft_helper.data.snapshot import Snapshot
from tft_helper.vod import hud as H
from tft_helper.vod.hud import Box, Frame, Hud
from tft_helper.vod.icons import bench_name
from tft_helper.vod.reader import HudReader

GREEN, YELLOW = (90, 255, 120), (255, 220, 80)
UNREAD = "没认出来"


def boxes(hud: Hud, frame: Frame) -> list[tuple[str, Box]]:
    out = [("stage", H.STAGE), ("", H.STAGE_ONE), ("choose one", H.CHOICE_HEADER), ("", H.UNIT_COUNT_WIDE),
           ("6/6", H.UNIT_COUNT), ("traits", H.TRAITS),
           ("count", H.TRAIT_COUNT), ("3+", H.TRAIT_HIDDEN), ("level", H.LEVEL), ("xp", H.XP), ("gold", H.GOLD)]
    out += [(f"card {k + 1}", H.SHOP_NAME.moved(k * H.SHOP_PITCH)) for k in range(H.SHOP_SLOTS)]
    out += [("", box) for box, _ in H.BAR_PATCHES]
    out += [("hp" if k == 0 else "", H.HEALTH.moved(dy=k * H.HEALTH_PITCH)) for k in range(H.PLAYERS)]
    out += [("items" if k == 0 else "", Box(H.BENCH_X - 19, y - 19, H.BENCH_X + 19, y + 19, "left"))
            for k in range(H.BENCH_SLOTS) for y in [H.BENCH_Y0 + k * H.BENCH_PITCH]]
    x, y = H.TEAM_X + next(iter(hud.team_dxs(frame)), 0), H.TEAM_Y0
    out += [("team" if k == 0 else "", Box(x - 18, y - 18, x + 18, y + 18, "right").moved(dy=k * H.TEAM_PITCH))
            for k in range(H.TEAM_ROWS)]
    x, y = H.AUGMENT_CENTER
    out.append(("augments", Box(x - 1.5 * H.AUGMENT_PITCH, y - 22, x + 1.5 * H.AUGMENT_PITCH, y + 22)))
    out.append(("", H.ARROW))
    return out


def values(frame: Frame, reader: HudReader) -> dict[str, Any]:
    """这一帧每样东西读出来是什么。"""
    hud = reader.hud
    costs = hud.shop_costs(frame)
    level = reader.level(frame)
    return {
        "stage": reader.stage(frame), "bar": hud.bar_visible(frame), "level": level, "xp": reader.xp(frame),
        "gold": reader.gold(frame), "6/6": reader.unit_count(frame, level), "hp": reader.health(frame),
        "shop": reader.shop_names(frame, costs), "costs": costs, "traits": reader.traits(frame),
        "items": reader.items.read(hud, frame) if reader.items else None,
        "augments": reader.augments.read(hud, frame) if reader.augments else None,
        "team": reader.team(frame), "row": reader.looking_at(frame),
    }


def annotate(frame: Frame, reader: HudReader, read: dict[str, Any]) -> Image.Image:
    """read 是 values() 的结果。"""
    image = Image.fromarray(frame.image).convert("RGB")
    draw = ImageDraw.Draw(image)
    s = frame.scale
    try:
        font: Any = ImageFont.load_default(max(11, round(15 * s)))
    except TypeError:      # 老版本的 Pillow 不能选大小
        font = ImageFont.load_default()
    for name, box in boxes(reader.hud, frame):
        x0, y0, x1, y1 = reader.hud.where(frame, box)
        draw.rectangle([x0, y0, x1, y1], outline=GREEN)
        value = read.get(name)
        if name.startswith("card"):
            value = read["costs"][int(name[-1]) - 1]
        if name:
            label = name if value is None or name in ("traits", "items", "augments", "team") else f"{name} = {value}"
            top = max(0.0, y0 - 18 * s)
            draw.rectangle([*draw.textbbox((x0, top), label, font=font)], fill=(0, 0, 0))
            draw.text((x0, top), label, fill=YELLOW, font=font)
    return image


def describe(frame: Frame, v: dict[str, Any], snap: Snapshot) -> str:
    """values() 的结果写成中文，打在命令行里。"""
    name = snap.name

    def show(value: Any) -> str:
        return UNREAD if value is None else str(value)

    traits = v["traits"]
    rows = UNREAD if traits is None else "，".join(
        f"{name(t)}{'' if a else '（没激活）'} {'?' if c is None else c}" for t, c, a in traits["rows"])
    bar = "看得见" if v["bar"] else "看不见（在看别人、三选一，或者没对准）"
    if v["row"]:
        bar = f"看不见，点开了玩家列表里高 {v['row']:.0f} 的那一行：下面的羁绊和装备是他的"
    lines = [
        f"{int(frame.t // 60)}:{int(frame.t % 60):02d}  底部那一条{bar}",
        f"  回合 {show(v['stage'])}，等级 {show(v['level'])}，经验 {show(v['xp'])}，金币 {show(v['gold'])}，"
        f"人数 {show(v['6/6'])}，血量和名次 {show(v['hp'])}",
        "  商店 " + "，".join("空" if u == "" else UNREAD if u is None else name(u) for u in v["shop"]),
        f"  羁绊 {rows}" + (f"，还有 {traits['hidden']} 个没显示" if traits and traits["hidden"] else "")
        + (f"，有 {traits['missing']} 行没认出名字" if traits and traits["missing"] else ""),
    ]
    if v["items"] is not None:
        lines.append("  装备栏 " + ("，".join(bench_name(i, name) or UNREAD for i in v["items"]) or "空"))
    if v["augments"] is not None:
        lines.append("  海克斯 " + ("，".join("或".join(map(name, ids)) or UNREAD for ids in v["augments"]) or "没看到"))
    if v["team"]:
        lines.append("  伤害统计里有 " + "，".join(f"{name(u)} {stars} 星" if u else UNREAD for u, stars in v["team"]))
    return "\n".join(lines)
