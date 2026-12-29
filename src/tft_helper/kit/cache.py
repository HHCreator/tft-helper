"""命令行工具和开发者功能用的下载缓存（平时的小窗不用，只在内存里放数据）。

同一份数据短时间内反复查不用重新下载：名字说明（lookup，1.3 MB）缓存 12 小时，其余 30 分钟。
位置：环境变量 TFT_KIT_CACHE；否则 Windows 是 %LOCALAPPDATA%\\tft-helper\\kit-cache，其他系统 ~/.cache/tft-helper/kit；
打包的程序里是 settings.dev_dir() 的 cache。
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

from tft_helper.data.metatft import MetaTftClient
from tft_helper.settings import dev_dir

LOOKUP_TTL = 12 * 3600
DEFAULT_TTL = 30 * 60


def cache_dir() -> Path:
    env = os.environ.get("TFT_KIT_CACHE")
    if env:
        return Path(env)
    if getattr(sys, "frozen", False):
        return dev_dir() / "cache"
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / "tft-helper" / "kit-cache"
    return Path.home() / ".cache" / "tft-helper" / "kit"


def cache_path(directory: Path, key: str) -> Path:
    return directory / (hashlib.sha1(key.encode()).hexdigest()[:20] + ".json")


def read_cache(path: Path, ttl: float) -> Any | None:
    """还没过期的缓存；没有、过期、读不了时是 None。"""
    try:
        if time.time() - path.stat().st_mtime < ttl:
            return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    return None


def write_cache(path: Path, data: Any) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass   # 写不了缓存也照常用刚下载的


class CachingClient(MetaTftClient):
    def __init__(self, *args: Any, fresh: bool = False, directory: Path | None = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fresh = fresh
        self.directory = directory or cache_dir()
        self.hits = 0
        self.downloads = 0

    def get(self, url: str, params: dict[str, Any] | None = None) -> Any:
        key = url + "?" + "&".join(f"{k}={v}" for k, v in sorted((params or {}).items()))
        path = cache_path(self.directory, key)
        if not self.fresh:
            data = read_cache(path, LOOKUP_TTL if "/lookups/" in url else DEFAULT_TTL)
            if data is not None:
                self.hits += 1
                return data
        data = super().get(url, params)
        self.downloads += 1
        write_cache(path, data)
        return data
