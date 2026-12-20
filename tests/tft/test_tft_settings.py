"""小窗设置（settings.json）：读写、坏文件、存放位置。"""

from __future__ import annotations

from tft_helper.settings import Settings, data_dir


def test_settings_round_trip(tmp_path):
    path = tmp_path / "sub" / "settings.json"
    settings = Settings(path)
    assert settings.get("ranks") is None
    settings.set("ranks", "DIAMOND,MASTER")
    assert path.exists()
    assert Settings(path).get("ranks") == "DIAMOND,MASTER"


def test_broken_settings_file_falls_back_to_defaults(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{不是 JSON", encoding="utf-8")
    settings = Settings(path)
    assert settings.get("ranks", "默认") == "默认"
    settings.set("ranks", "PLATINUM")          # 坏文件会被覆盖成好的
    assert Settings(path).get("ranks") == "PLATINUM"
    path.write_text("[1, 2]", encoding="utf-8")  # 不是对象也当没有
    assert Settings(path).data == {}


def test_memory_only_settings_never_touch_disk(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    settings = Settings()
    settings.set("ranks", "MASTER")
    assert settings.get("ranks") == "MASTER"
    assert list(tmp_path.iterdir()) == []


def test_data_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("TFT_HELPER_HOME", str(tmp_path / "home"))
    assert data_dir() == tmp_path / "home"
    monkeypatch.delenv("TFT_HELPER_HOME")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    assert data_dir() == tmp_path / "local" / "tft-helper"
    assert Settings.default().path == tmp_path / "local" / "tft-helper" / "settings.json"
