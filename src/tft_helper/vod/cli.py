"""录像识别的命令行。

    python tools/vod.py 录像.mp4                    # 从头认到尾：每局一个网页，外加 JSON 和原始读数
    python tools/vod.py 录像.mp4 --check             # 先花十来秒看看位置对不对，存几张画了框的核对图
    python tools/vod.py 录像.mp4 --start 5:00 --end 12:00
    python tools/vod.py 录像.readings.jsonl          # 认过一遍的录像：只重新拼回合、出网页，几秒就好

说明见 docs/VOD-KIT.md。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from itertools import islice
from pathlib import Path
from typing import Any, Sequence

from tft_helper.data.metatft import MetaTftError
from tft_helper.data.snapshot import Snapshot, load_snapshot
from tft_helper.kit.cache import CachingClient, cache_dir
from tft_helper.vision import ocr
from tft_helper.vod.hud import Frame, Hud
from tft_helper.vod.icons import AugmentIcons, IconFiles, ItemIcons, http_fetch, item_order
from tft_helper.vod.reader import HudReader, Names, Reading, calibrate, scan
from tft_helper.vod.text import TextReader
from tft_helper.vod.video import Video, VideoError

READINGS = ".readings.jsonl"
LANGS = {"zh": "zh_cn", "en": "en_us"}
CALIBRATE_FRAMES = 60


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


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="vod", description="云顶之弈录像识别：一局录像 → 每回合的数据和变阵时间线")
    p.add_argument("video", type=Path, help="录像文件（mp4 / mkv / flv / mov），或者以前认过的 .readings.jsonl")
    p.add_argument("--out", type=Path, help="结果放哪个文件夹（默认和录像放一起）")
    p.add_argument("--start", type=parse_time, default=0.0, metavar="分:秒", help="从哪里开始看")
    p.add_argument("--end", type=parse_time, metavar="分:秒", help="看到哪里")
    p.add_argument("--lang", choices=("auto", *LANGS), default="auto", help="游戏客户端的语言（默认自动判断）")
    p.add_argument("--bar", type=float, metavar="像素", help="底部那一条往右挪了多少（默认自动对准，对不准时手动指定）")
    p.add_argument("--check", action="store_true", help="只看几帧，存几张画了框的核对图，看位置对不对")
    p.add_argument("--fresh", action="store_true", help="重新下载 MetaTFT 的名字和阵容，不用缓存")
    return p


# ---- 准备 --------------------------------------------------------------------


class Session:
    """名字表、文字识别、图标，用到时才加载。"""

    def __init__(self, fresh: bool = False) -> None:
        self.client = CachingClient(fresh=fresh)
        self.files = IconFiles(cache_dir() / "icons", http_fetch())
        self._snaps: dict[str, Snapshot] = {}

    def snap(self, lang: str) -> Snapshot:
        if lang not in self._snaps:
            self._snaps[lang] = load_snapshot(self.client, LANGS[lang])
        return self._snaps[lang]

    def text(self) -> TextReader:
        # 离线分析，不和游戏抢 CPU，可以多用几个线程
        ocr.OCR_THREADS = max(ocr.OCR_THREADS, min(6, (os.cpu_count() or 2) // 2))
        return TextReader()

    def reader(self, video: Video, lang: str, bar: float | None) -> HudReader:
        text = self.text()
        names = [Names(self.snap(k)) for k in (LANGS if lang == "auto" else [lang])]
        frames = video.at(video.spread(CALIBRATE_FRAMES))
        if bar is not None:
            hud, best = Hud(bar), names[0]
            if len(names) > 1:
                shown = list(islice((f for f in frames if hud.bar_visible(f)), 8))
                best = max(names, key=lambda n: _named(shown, HudReader(n, text, hud)))
        else:
            found = calibrate(frames, names, text)
            if found is None:
                raise VideoError(
                    "没找到底部的商店。要整局全屏录的画面（1080p 最好），商店别被摄像头、弹幕挡住；"
                    "先用 --check 看看位置对不对")
            hud, best, _ = found
        snap = best.snap
        items = ItemIcons(self.files.load("items", item_order({i.id: i.kind for i in snap.items.values()})))
        augments = AugmentIcons(self.files.load("augments", snap.augments))
        if not items.ids or not augments.ids:
            print("提示：图标没下载到，这次不认装备栏和已选海克斯", file=sys.stderr)
        return HudReader(best, text, hud, items if items.ids else None, augments if augments.ids else None)


def _language(reader: HudReader) -> str:
    return "中文" if reader.names.snap.lang == LANGS["zh"] else "英文"


def _named(frames: Sequence[Frame], reader: HudReader) -> int:
    """这几帧的商店里认出几个名字（手动指定偏移时，用来判断语言）。"""
    return sum(bool(n) for f in frames for n in reader.shop_names(f, reader.hud.shop_costs(f)))


# ---- 存、读原始读数 ------------------------------------------------------------


def save_readings(path: Path, readings: Sequence[Reading], meta: dict[str, Any]) -> None:
    lines = [json.dumps({"meta": meta}, ensure_ascii=False)]
    lines += [json.dumps([r.t, r.kind, r.value], ensure_ascii=False) for r in readings]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def load_readings(path: Path) -> tuple[list[Reading], dict[str, Any]]:
    try:
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        meta = rows[0]["meta"]
        return [Reading(float(t), str(kind), value) for t, kind, value in rows[1:]], meta
    except (OSError, ValueError, LookupError, TypeError) as exc:
        raise VideoError(f"读不了 {path.name}：要用这个工具存的 {READINGS} 文件") from exc


# ---- 干活 --------------------------------------------------------------------


class Progress:
    """每隔一阵说一声看到哪了、大概还要多久。"""

    def __init__(self, start: float, end: float, every: float = 15.0) -> None:
        self.start, self.end, self.every = start, end, every
        self.began = self.said = time.monotonic()

    def __call__(self, t: float) -> None:
        now = time.monotonic()
        if now - self.said < self.every or self.end <= self.start or t <= self.start:
            return
        self.said = now
        share = min(1.0, (t - self.start) / (self.end - self.start))
        left = (now - self.began) * (1 - share) / share
        from tft_helper.vod.report import clock

        print(f"  看到 {clock(t)}（{share:.0%}），还要大约 {max(1, round(left / 60))} 分钟", file=sys.stderr, flush=True)


def recognize(session: Session, args: argparse.Namespace) -> tuple[list[Reading], dict[str, Any]]:
    video = Video(args.video, args.start, args.end)
    print(f"{args.video.name}：{video.width}×{video.height}，{video.fps:.0f} 帧/秒", file=sys.stderr)
    if video.height < 700:
        print("提示：画面高度不到 720，商店和羁绊的小字可能认不准，最好用 1080p 的录像", file=sys.stderr)
    reader = session.reader(video, args.lang, args.bar)
    lang = next(k for k, v in LANGS.items() if v == reader.names.snap.lang)
    print(f"客户端语言：{_language(reader)}，底部那一条偏移 {reader.hud.bar_dx:.0f} 像素。开始认，可以去做别的事。",
          file=sys.stderr, flush=True)
    end = args.end if args.end is not None else video.duration
    began = time.monotonic()
    readings = scan(video, reader, Progress(args.start, end))
    last = max([r.t for r in readings], default=end)
    meta = {"video": args.video.name, "start": args.start, "end": round(max(last, min(end, video.duration or end)), 2),
            "size": [video.width, video.height], "lang": lang, "bar": reader.hud.bar_dx,
            "set": reader.names.snap.tft_set, "patch": reader.names.snap.patch}
    print(f"认完了，用了 {round(time.monotonic() - began)} 秒，{len(readings)} 条读数", file=sys.stderr)
    return readings, meta


def write_games(session: Session, readings: Sequence[Reading], meta: dict[str, Any], folder: Path, stem: str) -> list[Path]:
    from tft_helper.vod.board import TraitTable
    from tft_helper.vod.game import build, to_dict
    from tft_helper.vod.report import render, text

    snap = session.snap("zh")
    if meta.get("set") and meta["set"] != snap.tft_set:
        print(f"提示：录像是 {meta['set']} 的，MetaTFT 现在是 {snap.tft_set}，名字和阵容可能对不上", file=sys.stderr)
    games = build(readings, snap, TraitTable.from_snapshot(snap), float(meta["end"]))
    out: list[Path] = []
    for i, game in enumerate(games, 1):
        title = stem if len(games) == 1 else f"{stem} 第 {i} 局"
        path = folder / f"{stem}{'' if len(games) == 1 else f'_第{i}局'}.html"
        path.write_text(render(game, snap, title=title, icon=session.files.png), encoding="utf-8")
        out.append(path)
        print(f"\n{title}")
        print(text(game, snap))
    data = {"video": meta.get("video", ""), "patch": meta.get("patch", ""), "games": [to_dict(g, snap) for g in games]}
    path = folder / f"{stem}.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    out.append(path)
    if not games:
        print("没有认出完整的回合：看不到顶部的回合数字（比如 3-2）时没法分回合", file=sys.stderr)
    return out


def check(session: Session, args: argparse.Namespace, folder: Path, stem: str) -> list[Path]:
    """存几张画了框的画面，框旁边写着读出来的值。"""
    from tft_helper.vod.debug import annotate, describe, values

    video = Video(args.video, args.start, args.end)
    print(f"{args.video.name}：{video.width}×{video.height}，{video.fps:.0f} 帧/秒，{video.duration / 60:.1f} 分钟")
    reader: HudReader | None = None
    try:
        reader = session.reader(video, args.lang, args.bar)
        print(f"客户端语言：{_language(reader)}，底部那一条偏移 {reader.hud.bar_dx:.0f} 像素")
    except VideoError as exc:
        print(f"没对准：{exc}")
        lang = "zh" if args.lang == "auto" else args.lang
        reader = HudReader(Names(session.snap(lang)), session.text(), Hud(args.bar or 0.0))
    out = []
    good = [f for f in video.at(video.spread(12)) if reader.hud.bar_visible(f)]
    # 前期、中期、后期各一张：后期羁绊多、数字大，最容易看出问题
    shown = [good[k] for k in sorted({0, len(good) // 2, len(good) - 1})] if good else list(video.at(video.spread(3)))
    for frame in shown:
        path = folder / f"{stem}_核对_{int(frame.t // 60)}m{int(frame.t % 60):02d}s.png"
        read = values(frame, reader)
        annotate(frame, reader, read).save(path)
        out.append(path)
        print("\n" + describe(frame, read, session.snap("zh")))
    return out


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")   # Windows 控制台默认 GBK，中文会乱
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    folder = args.out or args.video.parent
    session = Session(args.fresh)
    try:
        if not args.video.is_file():
            raise VideoError(f"找不到文件：{args.video}")
        folder.mkdir(parents=True, exist_ok=True)
        if args.video.name.endswith(READINGS):
            stem = args.video.name[:-len(READINGS)]
            readings, meta = load_readings(args.video)
            out = write_games(session, readings, meta, folder, stem)
        elif args.check:
            out = check(session, args, folder, args.video.stem)
        else:
            stem = args.video.stem
            readings, meta = recognize(session, args)
            raw = folder / f"{stem}{READINGS}"
            save_readings(raw, readings, meta)
            out = [*write_games(session, readings, meta, folder, stem), raw]
    except (VideoError, MetaTftError, ocr.OcrUnavailable) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    finally:
        session.client.close()
    print("\n存好了：")
    for path in out:
        print(f"  {path}")
    return 0
