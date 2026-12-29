"""小窗的设置和本地文件位置。

- 设置（现在只有“段位”）存成 JSON：settings.json
- 英雄头像和装备图标的缓存：icons/（装备图标在 icons/items/ 里）
都放在 %LOCALAPPDATA%\\tft-helper（Windows）或 ~/.local/share/tft-helper；环境变量 TFT_HELPER_HOME 可以改。
删掉这个文件夹就恢复默认。阵容数据本身不落盘，每次启动重新下载。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any


def data_dir() -> Path:
    env = os.environ.get("TFT_HELPER_HOME")
    if env:
        return Path(env)
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / "tft-helper"
    return Path.home() / ".local" / "share" / "tft-helper"


def dev_dir() -> Path:
    """开发者功能存的东西放哪。打包的程序单独放一个文件夹，卸载时整个删掉（assets/uninstall.ps1）；
    从源码运行时就在 data_dir() 里，卸载打包的程序不会动它。"""
    return data_dir() / "dev" if getattr(sys, "frozen", False) else data_dir()


class Settings:
    """很小的键值设置。path 为 None 时只放在内存里（测试用）。读写失败都不影响使用。"""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self.data: dict[str, Any] = {}
        if path is not None:
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                loaded = None
            if isinstance(loaded, dict):
                self.data = loaded

    @classmethod
    def default(cls) -> "Settings":
        return cls(data_dir() / "settings.json")

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        self.data[key] = value
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            pass
