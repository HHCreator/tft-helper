"""读数存成文件、再读回来。认到一半的也先存着：电脑重启了、要打游戏了、按了 Ctrl+C，下次从那里接着认，不用从头来。

一行一条 JSON：第一行是这个录像的情况，后面每行 [秒, 种类, 值]。认到一半的（.readings.part）第一行里多一份 Scanner 记着的东西，
所以接着认出来的和一口气认完的一模一样。认完了就删掉。
"""

from __future__ import annotations

import base64
import json
import math
import os
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from tft_helper.vod.reader import Halfway, Reading
from tft_helper.vod.video import VideoError

READINGS = ".readings.jsonl"
PART = ".readings.part"
KEEP_EVERY = 20.0              # 秒：认的时候隔这么久存一次。断了最多少认这么久
BUSY = (0.1, 0.5, 2.0)         # 秒：刚写完的文件常常正被杀毒软件看着，换不过来就等这么久再试


def save_readings(path: Path, readings: Sequence[Reading], meta: Mapping[str, Any]) -> None:
    """先写在旁边，写完再换过来：写到一半断电的话，原来那份还是好的。"""
    lines = [json.dumps({"meta": meta}, ensure_ascii=False, default=_pack)]
    lines += [json.dumps([r.t, r.kind, r.value], ensure_ascii=False) for r in readings]
    beside = path.with_name(f"{path.name}.tmp")
    with beside.open("w", encoding="utf-8") as file:
        file.write("\n".join(lines) + "\n")
        file.flush()
        os.fsync(file.fileno())
    for wait in (*BUSY, None):
        try:
            beside.replace(path)
            return
        except PermissionError:
            if wait is None:
                raise
            time.sleep(wait)


def load_readings(path: Path) -> tuple[list[Reading], dict[str, Any]]:
    try:
        rows = [json.loads(line, object_hook=_unpack) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        meta = rows[0]["meta"]
        return [Reading(float(t), str(kind), value) for t, kind, value in rows[1:]], meta
    except (OSError, ValueError, LookupError, TypeError) as exc:
        raise VideoError(f"读不了 {path.name}：要用这个工具存的 {READINGS} 文件") from exc


def _pack(value: Any) -> Any:
    """Scanner 记着字长什么样的那几张图，每个点只有是和不是：八个点放一个字节。"""
    if isinstance(value, np.ndarray) and value.dtype == bool:
        return {"shape": value.shape, "bits": base64.b64encode(np.packbits(value)).decode()}
    raise TypeError(f"存不了 {type(value).__name__}")


def _unpack(value: dict[str, Any]) -> Any:
    if value.keys() != {"shape", "bits"}:
        return value
    bits = np.unpackbits(np.frombuffer(base64.b64decode(value["bits"]), np.uint8), count=math.prod(value["shape"]))
    return bits.astype(bool).reshape(value["shape"])


# ---- 认到一半 ------------------------------------------------------------------


class Keeper:
    """认的时候隔一阵把认到哪了存一次。about 是这次怎么认的，接着认以前要对得上。"""

    def __init__(self, path: Path, about: Mapping[str, Any]) -> None:
        self.path, self.about = path, about
        self.saved = time.monotonic()

    def __call__(self, now: Halfway) -> None:
        if time.monotonic() - self.saved < KEEP_EVERY:
            return
        try:
            save_readings(self.path, now.readings, {**self.about, "t": now.t, "state": now.state})
        except OSError:
            pass                       # 盘满了、文件正被占着：不耽误认，下次再存
        self.saved = time.monotonic()


def load_halfway(path: Path, same: Mapping[str, Any]) -> tuple[Halfway, dict[str, Any]] | None:
    """上次认到一半存下来的，和那次是怎么认的。没有、坏了，或者 same 里有对不上的（录像换过了、认法改过了），是 None。"""
    try:
        readings, about = load_readings(path)
        half = Halfway(float(about.pop("t")), readings, about.pop("state"))
    except (VideoError, LookupError, TypeError, ValueError):
        return None
    return (half, about) if all(about.get(key) == value for key, value in same.items()) else None
