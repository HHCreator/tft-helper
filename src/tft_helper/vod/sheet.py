"""核对拼图：每回合只裁出要核对的那几小块，和读出来的值放在一起，一张图能看五六个回合。

抽查准不准时用：不用一帧一帧翻录像，也不会把别人的名字、整幅画面带出来（右边只留自己的血量那一格，
和打完时伤害统计里自己英雄的头像）。
先挑程序自己觉得有疑点的回合，剩下的在整局里均匀地挑。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable, Sequence

from PIL import Image, ImageDraw, ImageFont

from tft_helper.data.snapshot import Snapshot
from tft_helper.vod import hud as H
from tft_helper.vod.game import STAGE_LAG, Game, Round, Span, at, head_count, spans, teams
from tft_helper.vod.hud import Box, Frame, Hud
from tft_helper.vod.icons import bench_name
from tft_helper.vod.reader import Reading
from tft_helper.vod.report import clock

ROUNDS = 30
PER_IMAGE = 5
TILE_W, TILE_H, GAP = 960, 306, 6
BACK, INK, SOFT = (24, 26, 30), (245, 245, 245), (170, 175, 182)
FONTS = ("msyh.ttc", "simhei.ttf", "NotoSansCJK-Regular.ttc", "wqy-microhei.ttc", "PingFang.ttc")
# 要核对的几块（1080p 像素），和放在拼图上的位置、缩放
PIECES = (
    (Box(56, 250, 296, 780, "left"), (0, 26), 0.525),            # 羁绊栏
    (Box(6, 256, 60, 796, "left"), (132, 26), 0.515),            # 装备栏
    (Box(756, 0, 876, 36), (172, 26), 0.8),                      # 回合数
    (Box(440, 222, 584, 268), (276, 26), 0.8),                   # 已选的海克斯
    (H.UNIT_COUNT_WIDE, (398, 26), 0.4),                         # 场上人数
    (Box(262, 876, 1492, 918, "bar"), (172, 70), 0.63),          # 等级、经验、金币
    (Box(262, 1040, 1492, 1078, "bar"), (172, 98), 0.63),        # 商店的名字
)
HEALTH_AT, HEALTH_SCALE = (562, 26), 0.8
TEAM_AT, TEAM_TILE = (606, 26), 39                               # 打完时伤害统计里的头像，从左到右排开


def _font(size: int) -> Any:
    for name in FONTS:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size)
    except TypeError:
        return ImageFont.load_default()


def moment(r: Round, readings: Sequence[Reading], end: float) -> float | None:
    """这回合在哪一刻截图：看得到自己的商店，最好场上人数也还在（备战快结束时）。"""
    bar = [s for s in spans(readings, "bar", end) if s.value and min(s.t1, r.t1) - max(s.t0, r.t0) > 1]
    if not bar:
        return None
    count = head_count(readings, r.t0, r.t1)
    t = count[2] + 1 if count else max(r.t0, bar[0].t0) + 0.6 * (min(bar[0].t1, r.t1) - max(r.t0, bar[0].t0))
    inside = [s for s in bar if s.t0 <= t < s.t1]
    return t if inside else (max(bar[-1].t0, r.t0) + min(bar[-1].t1, r.t1)) / 2


def team_moments(game: Game, readings: Sequence[Reading]) -> dict[str, float]:
    """每回合在哪一刻看伤害统计里的头像：认出来最多的那一刻。没看到的回合没有。"""
    found = teams(readings, [Span(r.t0, r.t1, r.stage) for r in game.rounds])
    return {r.stage: max(seen, key=lambda x: sum(bool(unit) for unit, _ in x.value)).t for r, seen in zip(game.rounds, found) if seen}


def choose(game: Game, doubtful: Iterable[str], count: int) -> list[Round]:
    """挑哪几回合：有疑点的最多占一半，其余均匀分布。"""
    rounds, marked = game.rounds, set(doubtful)
    if len(rounds) <= count:
        return list(rounds)
    first = [r for r in rounds if r.stage in marked][:count // 2]
    rest = [r for r in rounds if r not in first]
    need = count - len(first)
    spread = [rest[int((i + 0.5) * len(rest) / need)] for i in range(need)]
    return [r for r in rounds if r in first or r in spread]


def values(t: float, readings: Sequence[Reading], end: float) -> dict[str, Any]:
    """那一刻的读数（录像认完以后存下来的，不是重新认的）。"""
    kinds = ("stage", "level", "xp", "gold", "shop", "traits", "units", "health", "items", "augments")
    return {k: at(spans(readings, k, end), t) for k in kinds}


def lines(r: Round, t: float, v: dict[str, Any], snap: Snapshot) -> list[str]:
    """读出来的值，写成几行。棋盘里 * 是在伤害统计里看到头像的，? 是拿不准的，!! 是和羁绊栏对不上。"""
    name = snap.name
    show = lambda x: "?" if x is None else str(x)  # noqa: E731
    pair = lambda x: "?" if x is None else f"{show(x[0])}/{show(x[1])}"  # noqa: E731
    rows = (v["traits"] or {}).get("rows", ())
    traits = "  ".join(f"{name(i)} {show(n)}{'' if on else '*'}" for i, n, on in rows)
    return [
        f"{show(v['stage'])}   Lv {show(v['level'])}   XP {pair(v['xp'])}   $ {show(v['gold'])}   HP/# {pair(v['health'])}   {pair(v['units'])}",
        "shop: " + " | ".join("-" if u == "" else "?" if u is None else name(u) for u in v["shop"] or ()),
        "traits: " + traits + (f"  +{v['traits']['hidden']}" if v["traits"] and v["traits"]["hidden"] else ""),
        "items: " + " | ".join(bench_name(i, name) or "?" for i in v["items"] or ()),
        f"rolls {r.rolls}   bought: " + " | ".join(name(e.unit) for e in r.bought),
        "board: " + (" | ".join(name(u) + ("*" if u in r.board.seen else "" if r.board.chance.get(u, 1) >= 0.85 else "?")
                               for u in r.board.units) + ("" if r.board.agrees else "   !!") if r.board else "?"),
        "augments: " + " | ".join("/".join(dict.fromkeys(map(name, ids))) or "?" for ids in v["augments"] or ()),
    ]


def tile(frame: Frame, hud: Hud, said: Sequence[str], head: str, rank: int | None, team: Frame | None = None) -> Image.Image:
    """team：打完时有伤害统计的那一帧。"""
    out = Image.new("RGB", (TILE_W, TILE_H), BACK)
    pieces = list(PIECES)
    if rank:
        pieces.append((H.HEALTH.moved(dy=(rank - 1) * H.HEALTH_PITCH), HEALTH_AT, HEALTH_SCALE))
    for box, where, scale in pieces:
        piece = Image.fromarray(hud.crop(frame, box))
        out.paste(piece.resize((round(piece.width * scale), round(piece.height * scale)), Image.LANCZOS), where)
    if team is not None:
        half, x = TEAM_TILE / 2, H.TEAM_X + next(iter(hud.team_dxs(team)), 0)
        face = Box(x - half, H.TEAM_Y0 - half, x + half, H.TEAM_Y0 + half, "right")
        for k in range(H.TEAM_ROWS):
            out.paste(Image.fromarray(hud.crop(team, face.moved(dy=k * H.TEAM_PITCH))), (TEAM_AT[0] + k * TEAM_TILE, TEAM_AT[1]))
    draw = ImageDraw.Draw(out)
    draw.text((4, 3), head, font=_font(16), fill=INK)
    font, y = _font(15), 130
    for text in said:
        for part in _wrap(text, font, TILE_W - 180):
            draw.text((174, y), part, font=font, fill=INK if part is text else SOFT)
            y += 19
    return out


def _wrap(text: str, font: Any, width: int) -> list[str]:
    out, line = [], ""
    for word in text.split(" "):
        longer = f"{line} {word}" if line else word
        if line and font.getlength(longer) > width:
            out.append(line)
            line = word
        else:
            line = longer
    return [*out, line] if line != text else [text]


def sheets(video: Any, hud: Hud, game: Game, readings: Sequence[Reading], end: float, snap: Snapshot,
           folder: Path, stem: str, *, doubtful: Iterable[str] = (), count: int = ROUNDS) -> list[Path]:
    """video 要有 at(times)，取不到的那一帧可以不给。返回存好的图。"""
    readings = [r for r in readings if r.t >= game.t0 - STAGE_LAG]          # 同一个录像里前面几局的不算
    chosen = [(r, t) for r in choose(game, doubtful, count) if (t := moment(r, readings, end)) is not None]
    fought = {stage: t for stage, t in team_moments(game, readings).items() if stage in {r.stage for r, _ in chosen}}
    faces = {frame.t: frame for frame in video.at(fought.values())}
    frames = {frame.t: frame for frame in video.at([t for _, t in chosen])}
    tiles = []
    for r, t in chosen:
        if t not in frames:
            continue
        v = values(t, readings, end)
        rank = (v["health"] or [None, None])[1]
        tiles.append(tile(frames[t], hud, lines(r, t, v, snap), f"{r.stage}   {clock(t)}", rank, faces.get(fought.get(r.stage))))
    out = []
    for k in range(0, len(tiles), PER_IMAGE):
        part = tiles[k:k + PER_IMAGE]
        image = Image.new("RGB", (TILE_W, len(part) * (TILE_H + GAP) - GAP), (90, 94, 100))
        for i, one in enumerate(part):
            image.paste(one, (0, i * (TILE_H + GAP)))
        path = folder / f"{stem}_核对拼图{k // PER_IMAGE + 1}.png"
        image.save(path)
        out.append(path)
    return out
