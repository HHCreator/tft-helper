"""录像识别的命令行。

    python tools/vod.py 录像.mp4                    # 从头认到尾：每局一个网页，外加 JSON 和原始读数
    python tools/vod.py 录像.mp4 --check             # 先花十来秒看看位置对不对，存几张画了框的核对图
    python tools/vod.py 录像.mp4 --sheet             # 再出核对拼图：抽 30 个回合，画面和读数放一起
    python tools/vod.py 录像.mp4 --start 5:00 --end 12:00
    python tools/vod.py 录像.readings.jsonl          # 认过一遍的录像：只重新拼回合、出网页，几秒就好
    python tools/vod.py 放录像的文件夹                 # 一个个认完（认过的不再认），最后出一张汇总；一局切在两个文件里的会接起来
    python tools/vod.py 放录像的文件夹 --summary        # 只汇总认过的
    python tools/vod.py 选手甲的文件夹 选手乙的文件夹 --summary --out 放一起    # 几位选手一起汇总，每人一行
    python tools/vod.py 放录像的文件夹 --game "P03 第 2 局" --round 4-2     # 汇总里的这一局，这个回合怎么操作的

说明见 docs/VOD-KIT.md。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time
from collections import Counter
from dataclasses import astuple, replace
from itertools import islice
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

from tft_helper.data.metatft import MetaTftError
from tft_helper.data.snapshot import Snapshot, load_snapshot
from tft_helper.kit.cache import CachingClient, cache_dir, read_cache, write_cache
from tft_helper.vision import ocr
from tft_helper.vod.align import Ruler
from tft_helper.vod.hud import STRAIGHT, Frame, Hud, Place
from tft_helper.vod.icons import (
    RESULT_FACE,
    TEAM_FACE,
    WORN_ITEM,
    AugmentIcons,
    IconFiles,
    ItemIcons,
    UnitIcons,
    http_fetch,
    item_order,
)
from tft_helper.vod.reader import VERSION, HudReader, Names, Reading, calibrate, look_at_results_again, look_away_again, scan, stale
from tft_helper.vod.store import PART, READINGS, Keeper, load_halfway, load_readings, save_readings
from tft_helper.vod.tape import Tape, join, recorded, short_names, stem_of, who
from tft_helper.vod.text import TextReader
from tft_helper.vod.video import Video, VideoError

VIDEOS = (".mp4", ".mkv", ".flv", ".mov", ".avi", ".webm", ".ts")
SUMMARY = "汇总"
ROWS = ("定阵点", "大搜")         # 汇总旁边的两份 .jsonl，教模型用（course.rows）
LANGS = {"zh": "zh_cn", "en": "en_us"}
CALIBRATE_FRAMES = 60
SHEET_ROUNDS = 30
NEXT_LOOK = 0.2               # 秒：重看某一帧时没看到，再往后看这么久
PATCH_DAYS = {"19.2b": "2026-12-18"}      # 版本 → 哪天开始的。MetaTFT 只记得最近一周，满一周还没跑过这个工具的才要写在这里


def parse_time(text: str) -> float:
    """"90"、"1:30"、"1:02:03" → 秒"""
    try:
        parts = [float(p) for p in text.split(":")]
    except ValueError:
        parts = []
    if not 1 <= len(parts) <= 3 or any(p < 0 for p in parts):
        raise argparse.ArgumentTypeError(f"时间要写成 分:秒 或者秒数，比如 12:30，不是“{text}”")
    total = 0.0
    for part in parts:
        total = total * 60 + part
    return total


def parse_place(text: str) -> Place:
    """"0.998,0,8" → 缩到 0.998 倍、往下挪了 8 个像素"""
    try:
        zoom, dx, dy = (float(p) for p in re.split("[,，]", text))
    except ValueError:
        zoom = dx = dy = 0.0
    if not 0.5 <= zoom <= 2:
        raise argparse.ArgumentTypeError(f"要写成 缩放,右移,下移，比如 0.998,0,8，不是“{text}”")
    return Place(zoom, dx, dy)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="vod", description="云顶之弈录像识别：一局录像 → 每回合的数据和变阵时间线")
    p.add_argument("video", type=Path, nargs="+", metavar="录像",
                   help="录像文件（mp4 / mkv / flv / mov）、放录像的文件夹，或者以前认过的 .readings.jsonl；可以写好几个")
    p.add_argument("--out", type=Path, help="结果放哪个文件夹（默认和录像放一起）")
    p.add_argument("--start", type=parse_time, default=0.0, metavar="分:秒", help="从哪里开始看")
    p.add_argument("--end", type=parse_time, metavar="分:秒", help="看到哪里")
    p.add_argument("--lang", choices=("auto", *LANGS), default="auto", help="游戏客户端的语言（默认自动判断）")
    p.add_argument("--bar", type=float, metavar="像素", help="底部那一条往右挪了多少（默认自动对准，对不准时手动指定）")
    p.add_argument("--place", type=parse_place, metavar="缩放,右移,下移",
                   help="整个游戏画面在录像里缩放了几倍、左上角挪了几个像素，比如 0.998,0,8（默认自动量，量不准时手动指定）")
    p.add_argument("--check", action="store_true", help="只看几帧，存几张画了框的核对图，看位置对不对")
    p.add_argument("--sheet", type=int, nargs="?", const=SHEET_ROUNDS, default=0, metavar="几回合",
                   help=f"另外出核对拼图：每个录像抽几个回合（默认 {SHEET_ROUNDS}），画面上的几小块和读数放一起，不含别人的名字")
    p.add_argument("--again", action="store_true", help="认过的录像也从头再认一遍（默认用存下来的读数）")
    p.add_argument("--summary", action="store_true", help="只汇总认过的录像，不认新的，也不重新出网页")
    p.add_argument("--round", nargs="+", default=[], metavar="回合", help="只打印这几个回合的流水账，比如 --round 3-2 4-2")
    p.add_argument("--game", default="", metavar="哪一局",
                   help="只看这一局：照抄汇总里的名字，比如 --game \"P03 第 2 局\"。单独用打印摘要，加 --round 打印那几个回合")
    p.add_argument("--fresh", action="store_true", help="重新下载 MetaTFT 的名字和阵容，不用缓存")
    return p


# ---- 准备 --------------------------------------------------------------------


class Session:
    """名字表、文字识别、图标，用到时才加载。"""

    def __init__(self, fresh: bool = False) -> None:
        self.client = CachingClient(fresh=fresh)
        self.files = IconFiles(cache_dir() / "icons", http_fetch())
        self.ruler: Ruler | None = None                   # 上一个录像是照着什么对准的
        self._snaps: dict[str, Snapshot] = {}
        self._planner: Any = None
        self._patch_day: str | None = None
        self._asked = False

    def snap(self, lang: str) -> Snapshot:
        if lang not in self._snaps:
            self._snaps[lang] = load_snapshot(self.client, LANGS[lang])
        return self._snaps[lang]

    def planner(self) -> Any:
        """选路的思路（dev/routes.py），用来和录像里实际走的比。数据取不到时是 None。"""
        if not self._asked:
            self._asked = True
            from tft_helper.dev.routes_load import load_planner

            try:
                self._planner, note = load_planner(self.client, self.snap("zh"))
            except MetaTftError as exc:
                note = f"阵容详情没取到，这次不和选路的思路比较：{exc}"
            if note:
                print(f"提示：{note}", file=sys.stderr)
        return self._planner

    def patch_day(self) -> str:
        """现在的版本是哪天开始的（年-月-日），取不到是空。

        MetaTFT 只说最近 7 天里最早的一天：版本满一周以后它一天天往后挪，所以见过的最早那天要自己记着。"""
        if self._patch_day is None:
            try:
                patch = self.client.patch()
            except MetaTftError:
                return ""
            name = f"{patch.get('patch') or ''}{patch.get('b_patch_version') or ''}"
            saved = cache_dir() / "patch-days.json"
            seen = read_cache(saved, math.inf) or {}
            days = (str(patch.get("start") or "")[:10], seen.get(name, ""), PATCH_DAYS.get(name, ""))
            self._patch_day = min((d for d in days if d), default="")
            if self._patch_day and self._patch_day != seen.get(name):
                write_cache(saved, {**seen, name: self._patch_day})
        return self._patch_day

    def text(self) -> TextReader:
        # 离线分析，不和游戏抢 CPU，可以多用几个线程
        ocr.OCR_THREADS = max(ocr.OCR_THREADS, min(6, (os.cpu_count() or 2) // 2))
        return TextReader()

    def reader(self, video: Video, lang: str, bar: float | None = None, place: Place | None = None) -> HudReader:
        """对准了画面、认出了语言的 HudReader。bar、place 是手动指定的，没给就自己量。"""
        text = self.text()
        names = [Names(self.snap(k)) for k in (LANGS if lang == "auto" else [lang])]
        snap = names[0].snap                              # 图标和语言没关系
        pictures = self.files.load("items", item_order({i.id: i.kind for i in snap.items.values()}))
        items = ItemIcons(pictures) if pictures else None
        faces = self.files.load("champions", names[0].table.units)
        team = UnitIcons(faces, TEAM_FACE) if faces else None
        frames = video.at(video.spread(CALIBRATE_FRAMES))
        if bar is not None:
            hud, best = Hud(bar, place or STRAIGHT), names[0]
            if len(names) > 1:
                shown = list(islice((f for f in frames if hud.bar_visible(f)), 8))
                best = max(names, key=lambda n: _named(shown, HudReader(n, text, hud)))
        else:
            self.ruler = None if place else Ruler(items, team)
            found = calibrate(frames, names, text, self.ruler, place or STRAIGHT)
            if found is None:
                raise VideoError(
                    "没找到底部的商店。要整局全屏录的画面（1080p 最好），商店别被摄像头、弹幕挡住；"
                    "先用 --check 看看位置对不对")
            hud, best, _ = found
        augments = AugmentIcons(self.files.load("augments", snap.augments))
        if not items or not augments.ids:
            print("提示：图标没下载到，这次不认装备栏和已选海克斯", file=sys.stderr)
        return HudReader(best, text, hud, items, augments if augments.ids else None,
                         UnitIcons(faces, RESULT_FACE) if faces else None, ItemIcons(pictures, WORN_ITEM) if pictures else None, team)


def _aligned(reader: HudReader) -> str:
    """客户端语言和画面怎么摆的，写成一句话。"""
    place = reader.hud.place
    said = f"客户端语言：{'中文' if reader.names.snap.lang == LANGS['zh'] else '英文'}，底部那一条偏移 {reader.hud.bar_dx:.0f} 像素"
    if place != STRAIGHT:
        said += f"；游戏画面缩放 {place.zoom:.4f} 倍、右移 {place.dx:.1f}、下移 {place.dy:.1f} 像素，已经照着对准"
    return said


def _named(frames: Sequence[Frame], reader: HudReader) -> int:
    """这几帧的商店里认出几个名字（手动指定偏移时，用来判断语言）。"""
    return sum(bool(n) for f in frames for n in reader.shop_names(f, reader.hud.shop_costs(f)))


# ---- 干活 --------------------------------------------------------------------


class Progress:
    """每隔一阵说一声看到哪了、大概还要多久。since 是这次从第几秒接着看的，不给就是从头。"""

    def __init__(self, start: float, end: float, since: float | None = None, every: float = 15.0) -> None:
        self.start, self.end, self.every = start, end, every
        self.since = start if since is None else since
        self.began = self.said = time.monotonic()

    def __call__(self, t: float) -> None:
        now = time.monotonic()
        if now - self.said < self.every or self.end <= self.start or t <= self.since:
            return
        self.said = now
        share = min(1.0, (t - self.start) / (self.end - self.start))
        left = (now - self.began) * max(0.0, self.end - t) / (t - self.since)
        from tft_helper.vod.report import clock

        print(f"  看到 {clock(t)}（{share:.0%}），还要大约 {max(1, round(left / 60))} 分钟", file=sys.stderr, flush=True)


def recognize(session: Session, path: Path, args: argparse.Namespace) -> tuple[list[Reading], dict[str, Any]]:
    video = Video(path, args.start, args.end)
    print(f"{path.name}：{video.width}×{video.height}，{video.fps:.0f} 帧/秒", file=sys.stderr)
    if video.height < 700:
        print("提示：画面高度不到 720，商店和羁绊的小字可能认不准，最好用 1080p 的录像", file=sys.stderr)
    part = part_of(path, args)
    about = {"bytes": path.stat().st_size, "asked": [args.start, args.end], "version": VERSION,
             "told": [args.lang, args.bar, args.place and list(astuple(args.place))]}
    begun, found = load_halfway(part, about) or (None, {})
    if begun:                              # 画面怎么摆的、哪种语言都照上次的，不用再对一遍
        reader = session.reader(video, found["lang"], found["bar"], Place(*found["place"]))
        video = Video(path, begun.t, args.end)
    else:
        reader = session.reader(video, args.lang, args.bar, args.place)
    lang = next(k for k, v in LANGS.items() if v == reader.names.snap.lang)
    from tft_helper.vod.report import clock

    print(f"{_aligned(reader)}。" + (f"上次认到 {clock(begun.t)} 断了，从那里接着认（想从头认的话先删掉 {part.name}）。" if begun
                                    else "开始认，可以去做别的事。"), file=sys.stderr, flush=True)
    end = args.end if args.end is not None else video.duration
    began = time.monotonic()
    readings = scan(video, reader, Progress(args.start, end, begun and begun.t), begun,
                    Keeper(part, {**about, "lang": lang, "bar": reader.hud.bar_dx, "place": astuple(reader.hud.place)}))
    last = max([r.t for r in readings], default=end)
    meta = {"video": path.name, "start": args.start, "end": round(max(last, min(end, video.duration or end)), 2),
            "asked": [args.start, args.end], "size": [video.width, video.height], "lang": lang, "bar": reader.hud.bar_dx,
            "place": [round(x, 5) for x in astuple(reader.hud.place)],
            "set": reader.names.snap.tft_set, "patch": reader.names.snap.patch, "version": VERSION}
    print(f"认完了，用了 {round(time.monotonic() - began)} 秒，{len(readings)} 条读数", file=sys.stderr)
    return readings, meta


def relook(session: Session, path: Path, readings: Sequence[Reading], meta: Mapping[str, Any], kinds: Sequence[str]) -> list[Reading]:
    """后来只改了 kinds 这几样的认法（见 reader.ONLY）：重看用得着的那几段，或者照存下来的时间重看那几帧。"""
    video, out = Video(path), list(readings)
    reader = session.reader(video, meta["lang"], float(meta["bar"]), Place(*meta.get("place", ())))
    for kind, again in (("away", look_away_again), ("result", look_at_results_again)):
        if kind in kinds:
            out = again(out, reader, float(meta["end"]), lambda t0, t1: Video(path, t0, t1).frames())
    left = [k for k, r in enumerate(out) if r.kind in kinds and r.kind != "result"]
    for later in (0.0, NEXT_LOOK):              # 照时间取的帧可能差一点，正好还没弹出来
        wanted = {out[k].t + later: k for k in left}
        for frame in video.at(wanted):
            k = wanted[frame.t]
            now = reader.again(out[k].kind, frame, out[k].value)
            if now is not None:
                out[k] = replace(out[k], value=now)
                left.remove(k)
    return out


def saved_of(path: Path, args: argparse.Namespace) -> Path:
    """这个录像的读数存在哪。"""
    return path if path.name.endswith(READINGS) else (args.out or path.parent) / f"{path.stem}{READINGS}"


def part_of(path: Path, args: argparse.Namespace) -> Path:
    """这个录像认到一半的先存在哪。只看其中一段的另外存，不和看整个的混。"""
    some = "" if not args.start and args.end is None else f".{args.start:g}-{'' if args.end is None else format(args.end, 'g')}"
    return saved_of(path, args).with_name(f"{path.stem}{some}{PART}")


def _renew(path: Path, meta: Mapping[str, Any]) -> str:
    """读数是以前认的、认法后来改过时，怎么换成新的。已经是新的是空。"""
    version = meta.get("version", 1)
    if version >= VERSION:
        return ""
    return "不加 --summary 再跑一次就补看" if stale(version) and not path.name.endswith(READINGS) else "要重认加 --again"


def readings_of(session: Session, path: Path, args: argparse.Namespace, quiet: bool = False) -> tuple[list[Reading], dict[str, Any]]:
    """认过的直接用存下来的读数，没认过的（或者要求看的不是同一段）从头认。认法后来改过一点的补看那几段；只要汇总的不去看录像。"""
    saved = saved_of(path, args)
    if path == saved or (saved.is_file() and not args.again):
        readings, meta = load_readings(saved)
        if path == saved or meta.get("asked", [0.0, None]) == [args.start, args.end]:
            kinds = stale(meta.get("version", 1))
            if kinds and path != saved and not args.summary:
                began = time.monotonic()
                print(f"{path.name}：认法后来改过一点，只重看用得着的那几段", file=sys.stderr, flush=True)
                readings, meta = relook(session, path, readings, meta, kinds), {**meta, "version": VERSION}
                save_readings(saved, readings, meta)
                print(f"看完了，用了 {round(time.monotonic() - began)} 秒", file=sys.stderr)
            elif not quiet:
                how = _renew(path, meta)
                print(f"{path.name}：用存下来的读数" + (f"；认法后来改过，{how}" if how else ""), file=sys.stderr)
            return readings, meta
    readings, meta = recognize(session, path, args)
    save_readings(saved, readings, meta)
    part_of(path, args).unlink(missing_ok=True)
    return readings, meta


def names_of(paths: Sequence[Path]) -> dict[Path, str]:
    """汇总里怎么叫这些录像。几个文件夹一起给的，前面写上是谁的。"""
    folders: dict[Path, list[Path]] = {}
    for path in paths:
        folders.setdefault(path.parent, []).append(path)
    return {path: name if len(folders) == 1 else f"{who(path)} {name}"
            for group in folders.values() for path, name in zip(group, short_names([stem_of(path) for path in group]))}


def tapes(session: Session, paths: Sequence[Path], args: argparse.Namespace, names: Mapping[Path, str],
          failed: list[str] | None = None) -> Iterator[Tape]:
    """按顺序一个个认，一局切在两个文件里的接起来：半局挪到前一个后面，后一个里就没有它了。

    给了 failed 的话，出错的记下来接着认下一个；按 Ctrl+C 也只是不再往下认，认完的照样给出来。"""
    held: Tape | None = None
    whole = not args.start and args.end is None          # 只看其中一段的，结尾不是文件的结尾
    old: Counter[str] = Counter()
    for i, path in enumerate(paths, 1):
        mark = f"[{i}/{len(paths)}]"
        try:
            tape = Tape(path, *readings_of(session, path, args, quiet=len(paths) > 1), mark, names[path])
        except KeyboardInterrupt:
            if failed is None:
                raise
            print("停下了，先汇总已经认完的。再运行一次会接着认剩下的", file=sys.stderr)
            break
        except ocr.OcrUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001 — 一个录像坏了不耽误别的
            if failed is None:
                raise
            failed.append(f"{path.name}：{exc}")
            print(f"{mark} {path.name}：没认成，{exc}", flush=True)
            continue
        old[_renew(path, tape.meta)] += 1
        if held and whole and join(held, tape):
            print(f"{tape.name}：开头是 {held.name} 没打完的那一局，接上了", file=sys.stderr)
            if not tape.readings:          # 整个文件都是那一局，后面可能还有
                continue
        if held:
            yield held
        held = tape
    if held:
        yield held
    for how, count in old.items():
        if how and len(paths) > 1:
            print(f"有 {count} 个用的是以前认的读数，认法后来改过，{how}", file=sys.stderr)


def games_of(session: Session, tape: Tape) -> tuple[list[Any], list[Any]]:
    """读数拼成一局一局，再各压成几行。返回 (每局, 每局的摘要)。"""
    from tft_helper.vod import truth
    from tft_helper.vod.board import TraitTable
    from tft_helper.vod.digest import digest
    from tft_helper.vod.game import build

    snap = session.snap("zh")
    if tape.meta.get("set") and tape.meta["set"] != snap.tft_set:
        print(f"提示：录像是 {tape.meta['set']} 的，MetaTFT 现在是 {snap.tft_set}，名字和阵容可能对不上", file=sys.stderr)
    games = build(tape.readings, snap, TraitTable.from_snapshot(snap), tape.end)
    checks: tuple[truth.Check, ...] = ()
    if games and (real := truth.load(tape.path)):
        game, checks = truth.compare(games, real, snap)
        truth.fill(game, real, snap)
        games = [game]
    day = recorded(tape.path)
    old = day if day and day < session.patch_day() else ""
    return games, [replace(digest(game, snap, session.planner(), name, old), player=who(tape.path), checks=checks)
                   for game, name in zip(games, tape.titles(len(games)))]


def write_games(session: Session, tape: Tape, games: Sequence[Any], digests: Sequence[Any], folder: Path) -> list[Path]:
    """每局一个网页，加一份 JSON。"""
    from tft_helper.vod import digest as D
    from tft_helper.vod.game import to_dict
    from tft_helper.vod.report import render

    snap, stem, meta = session.snap("zh"), stem_of(tape.path), tape.meta
    titles = tape.titles(len(games), lambda t: stem_of(t.path))
    out: list[Path] = []
    for i, (game, d) in enumerate(zip(games, digests), 1):
        path = folder / f"{stem}{'' if len(games) == 1 else f'_第{i}局'}.html"
        unsure = ["棋盘没把握的回合：" + "、".join(d.unsure)] if d.unsure else []
        path.write_text(render(game, snap, title=titles[i - 1], icon=session.files.png, doubts=[*d.doubts, *unsure],
                               points=[D.point_text(p, d.comp, snap) for p in d.points],
                               why={t.stage: D.why_text(t, snap) for t in d.turns}), encoding="utf-8")
        out.append(path)
    data = {"video": meta.get("video", ""), "patch": meta.get("patch", ""), "version": meta.get("version", 1),
            "games": [{**to_dict(g, snap), "digest": D.to_dict(d, snap)} for g, d in zip(games, digests)]}
    path = folder / f"{stem}.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return [*out, path]


def write_sheets(session: Session, tape: Tape, args: argparse.Namespace, games: Sequence[Any], digests: Sequence[Any],
                 folder: Path) -> list[Path]:
    from tft_helper.vod.sheet import sheets

    if any(path.name.endswith(READINGS) for path in tape.paths):
        raise VideoError("核对拼图要从录像里取画面：给录像文件，不是 .readings.jsonl")
    snap, stem, out = session.snap(tape.meta.get("lang", "zh")), tape.path.stem, []
    hud = Hud(float(tape.meta["bar"]), Place(*tape.meta.get("place", ())))
    each = max(1, -(-args.sheet // max(1, len(games))))
    for i, (game, d) in enumerate(zip(games, digests), 1):
        out += sheets(tape, hud, game, tape.readings, tape.end, snap, folder,
                      stem if len(games) == 1 else f"{stem}_第{i}局",
                      doubtful=[*(x.split(" ")[0] for x in d.doubts), *d.unsure], count=each)
    return out


def check(session: Session, path: Path, args: argparse.Namespace, folder: Path) -> list[Path]:
    """存几张画了框的画面，框旁边写着读出来的值。"""
    from tft_helper.vod.debug import annotate, describe, values

    video = Video(path, args.start, args.end)
    print(f"{path.name}：{video.width}×{video.height}，{video.fps:.0f} 帧/秒，{video.duration / 60:.1f} 分钟")
    reader: HudReader | None = None
    try:
        reader = session.reader(video, args.lang, args.bar, args.place)
        print(_aligned(reader))
        if session.ruler:
            print("量到的偏移：" + ("；".join(map(str, session.ruler.marks())) or "什么都没量到"))
    except VideoError as exc:
        print(f"没对准：{exc}")
        lang = "zh" if args.lang == "auto" else args.lang
        reader = HudReader(Names(session.snap(lang)), session.text(), Hud(args.bar or 0.0, args.place or STRAIGHT))
    out = []
    good = [f for f in video.at(video.spread(12)) if reader.hud.bar_visible(f)]
    # 前期、中期、后期各一张：后期羁绊多、数字大，最容易看出问题
    shown = [good[k] for k in sorted({0, len(good) // 2, len(good) - 1})] if good else list(video.at(video.spread(3)))
    for frame in shown:
        file = folder / f"{path.stem}_核对_{int(frame.t // 60)}m{int(frame.t % 60):02d}s.png"
        read = values(frame, reader)
        annotate(frame, reader, read).save(file)
        out.append(file)
        print("\n" + describe(frame, read, session.snap("zh")))
    return out


# ---- 一个，或者很多个 ----------------------------------------------------------


def expand(paths: Sequence[Path]) -> list[Path]:
    """文件夹换成里面的录像（不往下一层找）；录像已经删掉、只剩读数的也算。"""
    out: list[Path] = []
    for path in paths:
        if not path.is_dir():
            out.append(path)
            continue
        files = list(path.iterdir())
        videos = [f for f in files if f.suffix.lower() in VIDEOS]
        known = {f.stem for f in videos}
        out += sorted([*videos, *(f for f in files if f.name.endswith(READINGS) and stem_of(f) not in known)], key=_in_order)
    return out


def _in_order(path: Path) -> list[Any]:
    """文件名里的数字按大小排：P2 在 P10 前面。"""
    return [int(x) if k % 2 else x.lower() for k, x in enumerate(re.split(r"([0-9]+)", path.name))]


def single(session: Session, path: Path, args: argparse.Namespace) -> list[Path]:
    from tft_helper.vod import digest as D
    from tft_helper.vod.report import text

    folder, snap = args.out or path.parent, session.snap("zh")
    tape = Tape(path, *readings_of(session, path, args))
    games, digests = games_of(session, tape)
    for game, d in zip(games, digests):
        print(f"\n{d.label}\n{text(game, snap)}\n\n{D.text(d, snap)}")
    if not games:
        print("没有认出完整的回合：看不到顶部的回合数字（比如 3-2）时没法分回合", file=sys.stderr)
    out = write_games(session, tape, games, digests, folder)
    if args.sheet:
        out += write_sheets(session, tape, args, games, digests, folder)
    return [*out, saved_of(path, args)]


def stories(session: Session, paths: Sequence[Path], args: argparse.Namespace) -> None:
    """只打印要看的那几回合，没说哪几回合就打印摘要。--game 里的词，录像名字和“第几局”里都有的才打印。"""
    from tft_helper.vod import digest as D
    from tft_helper.vod.detail import story

    snap, found = session.snap("zh"), False
    wanted = set(args.game.split("（后面在 ")[0].split())
    called = {word for word in wanted if word not in ("第", "局") and not word.isdigit()}
    ready = [p for p in paths if saved_of(p, args).is_file()] if wanted else paths          # 汇总里有的都认过了
    for tape in tapes(session, ready, args, names_of(paths)):
        own = {*stem_of(tape.path).split(), *who(tape.path).split()}
        if called - own:
            continue
        for i, (game, d) in enumerate(zip(*games_of(session, tape)), 1):
            if wanted - own - {"第", str(i), "局"}:
                continue
            found = True
            print("\n" + ("\n".join([d.label, *(story(game, stage, tape.readings, snap) for stage in args.round)])
                          if args.round else D.text(d, snap)))
    if wanted and not found:
        raise VideoError(f"没有叫“{args.game}”的局：名字照抄汇总里的，录像给汇总时的那个文件夹")


def batch(session: Session, paths: Sequence[Path], args: argparse.Namespace) -> list[Path]:
    """一个个认，出错的跳过，每局只打一行；最后出一张汇总。随时可以按 Ctrl+C 停下，下次接着认。"""
    from tft_helper.vod import digest as D
    from tft_helper.vod.course import rows
    from tft_helper.vod.summary import summary, table

    snap, found, files = session.snap("zh"), [], []
    failed: list[str] = []
    out: list[Path] = []
    ready = [p for p in paths if saved_of(p, args).is_file()] if args.summary else paths
    waiting = len(paths) - len(ready)
    for tape in tapes(session, ready, args, names_of(paths), failed):
        path = tape.path
        folder = args.out or path.parent
        try:
            games, digests = games_of(session, tape)
            if not args.summary:
                write_games(session, tape, games, digests, folder)
                if args.sheet and not any(p.name.endswith(READINGS) for p in tape.paths):
                    out += write_sheets(session, tape, args, games, digests, folder)
        except Exception as exc:  # noqa: BLE001 — 一个录像坏了不耽误别的
            failed.append(f"{path.name}：{exc}")
            print(f"{tape.mark} {path.name}：没认成，{exc}", flush=True)
            continue
        found += digests
        files += [path.name] * len(digests)
        for d in digests:
            print(f"{tape.mark} {D.line(d, snap)}", flush=True)
        if not games:
            print(f"{tape.mark} {path.name}：没有认出完整的回合", flush=True)

    report = summary(found, snap, session.planner() if found else None)
    if failed:
        report += f"\n没认成的 {len(failed)} 个：\n" + "\n".join(f"  {x}" for x in failed)
    if waiting:
        report += f"\n还有 {waiting} 个录像没认过，这次没算"
    print("\n" + report)
    folder = args.out or paths[0].parent
    everything = folder / f"{SUMMARY}.txt"
    everything.write_text("\n\n".join([report, f"每局一行：\n{table(found, snap)}", *(D.text(d, snap) for d in found)]) + "\n", encoding="utf-8")
    data = folder / f"{SUMMARY}.json"
    data.write_text(json.dumps([{"video": file, "player": d.player, **D.to_dict(d, snap)} for file, d in zip(files, found)], ensure_ascii=False, indent=1),
                    encoding="utf-8")
    lines = [folder / f"{name}.jsonl" for name in ROWS]
    for path, group in zip(lines, rows(found, snap)):
        path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in group), encoding="utf-8")
    return [everything, data, *lines, *out]


def stay_awake() -> None:
    """成批认要一两个小时：告诉 Windows 这段时间别自己睡着（屏幕照样会关）。程序一结束就不算数了，不改系统设置。"""
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)      # ES_CONTINUOUS | ES_SYSTEM_REQUIRED


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")   # Windows 控制台默认 GBK，中文会乱
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    session = Session(args.fresh)
    try:
        paths = expand(args.video)
        for path in paths:
            if not path.is_file():
                raise VideoError(f"找不到文件：{path}")
        if not paths:
            raise VideoError(f"这个文件夹里没有录像：{args.video[0]}")
        if args.out:
            args.out.mkdir(parents=True, exist_ok=True)
        stay_awake()
        if args.round or args.game:
            stories(session, paths, args)
            return 0
        if args.check:
            out = [file for path in paths for file in check(session, path, args, args.out or path.parent)]
        elif len(paths) == 1 and not args.video[0].is_dir() and not args.summary:
            out = single(session, paths[0], args)
        else:
            out = batch(session, paths, args)
    except (VideoError, MetaTftError, ocr.OcrUnavailable) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    finally:
        session.client.close()
    print("\n存好了：")
    for path in out:
        print(f"  {path}")
    return 0
