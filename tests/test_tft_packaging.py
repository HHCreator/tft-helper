"""打包成 TftHelper.exe 用到的几样：自检、程序图标、只运行一个、入口参数。

exe 本身在 Windows 上由 GitHub Actions 打包后实际跑一遍（build.yml 里的 TftHelper.exe --self-test，
packaging/test_uninstall.ps1、packaging/test_update.ps1 里打开再关掉）。
"""

from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

# 没有可用的 Qt（例如 Linux 上缺 libEGL）时跳过，和 tests/test_ui.py 一样；Windows 的 CI 会跑
QtWidgets = pytest.importorskip("PySide6.QtWidgets", reason="没有可用的 Qt", exc_type=ImportError)

from tft_helper import __main__ as entry  # noqa: E402
from tft_helper import selftest  # noqa: E402
from tft_helper.settings import SWITCH, switched_on  # noqa: E402
from tft_helper.ui import app as tft_app  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def test_self_test_passes_offline_and_writes_only_the_report(qapp, tmp_path, monkeypatch):
    report = tmp_path / "report.txt"
    monkeypatch.setenv("TFT_HELPER_SELFTEST_REPORT", str(report))
    monkeypatch.setenv("TFT_HELPER_HOME", str(tmp_path / "home"))   # 万一写了设置或头像，会出现在这里
    assert selftest.run() == 0
    text = report.read_text(encoding="utf-8")
    assert "自检通过" in text and "小窗能创建" in text and "PNG 能读" in text
    assert "开发者功能：默认关着；打开时多出 选路、合奏、实时" in text
    assert not (tmp_path / "home").exists()


def test_self_test_reports_a_missing_icon(qapp, tmp_path, monkeypatch):
    from PySide6.QtGui import QIcon

    report = tmp_path / "report.txt"
    monkeypatch.setenv("TFT_HELPER_SELFTEST_REPORT", str(report))
    monkeypatch.setattr(tft_app, "app_icon", lambda: QIcon())
    assert selftest.run() == 1
    assert "图标没打包进去" in report.read_text(encoding="utf-8")


def test_entry_point_runs_the_self_test(monkeypatch):
    calls = []
    monkeypatch.setattr(selftest, "run", lambda: calls.append("self-test") or 0)
    assert entry.main(["--self-test"]) == 0
    assert calls == ["self-test"]


def test_app_icon_is_packaged_with_the_code(qapp):
    icon = ROOT / "src" / "tft_helper" / "assets" / "icon.png"
    assert icon.read_bytes().startswith(b"\x89PNG")
    assert not tft_app.app_icon().isNull()
    # pip 安装和 PyInstaller 都要带上这个文件
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'tft_helper = ["assets/*.png", "assets/*.ps1"]' in pyproject
    spec = (ROOT / "packaging" / "TftHelper.spec").read_text(encoding="utf-8")
    assert '"tft_helper", "assets"' in spec and 'name="TftHelper"' in spec


def test_packaging_files_for_users():
    """程序文件夹里给用户看的两个文件：卸载.bat 只能是 ASCII（cmd 按系统代码页读），使用说明是带 BOM 的 UTF-8。"""
    bat = (ROOT / "packaging" / "tft-uninstall.bat").read_bytes()
    bat.decode("ascii")
    assert b"tft_helper\\assets\\uninstall.ps1" in bat
    readme = (ROOT / "packaging" / "README-tft.txt").read_bytes()
    assert readme.startswith(b"\xef\xbb\xbf")
    text = readme.decode("utf-8-sig")
    assert "卸载.bat" in text and "%LOCALAPPDATA%\\tft-helper" in text and "强度档" in text
    spec = (ROOT / "packaging" / "TftHelper.spec").read_text(encoding="utf-8")
    assert '("tft-uninstall.bat", "卸载.bat", "ascii")' in spec and '("README-tft.txt", "使用说明.txt", "utf-8-sig")' in spec


def test_developer_features_are_off_in_the_package(tmp_path, monkeypatch):
    """打包的程序看 _internal/dev.txt：带的那份是关着的，第一行的 0 改成 1 才打开。发布时再查一遍压缩包。"""
    spec = (ROOT / "packaging" / "TftHelper.spec").read_text(encoding="utf-8")
    assert '("dev.txt", os.path.join("_internal", "dev.txt"), "utf-8-sig")' in spec
    workflow = (ROOT / ".github" / "workflows" / "build.yml").read_text(encoding="utf-8")
    assert 'startswith("开发者功能=0' in workflow

    monkeypatch.delenv("TFT_HELPER_DEV", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert tft_app.load_dev([]) is None                                          # 没有这个文件
    shipped = (ROOT / "packaging" / "dev.txt").read_bytes()
    switch = tmp_path / SWITCH
    switch.write_bytes(shipped)
    assert shipped.startswith("\ufeff开发者功能=0\r\n".encode()) and tft_app.load_dev([]) is None
    switch.write_bytes(shipped.replace(b"=0", b"=1", 1))
    assert tft_app.load_dev([]) is not None


@pytest.mark.parametrize("text, on", [
    ("开发者功能=1", True), ("开发者功能 = 1\r\n别的", True), ("开发者功能＝１", True), ("\n开发者功能=开", True),
    ("开发者功能=0", False), ("开发者功能=", False), ("开发者功能", False), ("开发者功能=10", False), ("1", False), ("", False),
    ("开发者功能=0\n开发者功能=1", False),
])
def test_what_counts_as_on(tmp_path, text, on):
    for encoding in ("utf-8", "utf-8-sig", "gbk"):                               # 记事本可能存成哪一种
        (tmp_path / SWITCH).write_bytes(text.encode(encoding))
        assert switched_on(tmp_path) is on, encoding


def test_the_switch_file_does_nothing_from_source(tmp_path, monkeypatch):
    monkeypatch.delenv("TFT_HELPER_DEV", raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    (tmp_path / SWITCH).write_text("开发者功能=1", encoding="utf-8")
    assert tft_app.load_dev([]) is None


def test_the_packaged_app_keeps_developer_files_in_one_folder(tmp_path, monkeypatch):
    """开发者功能记下的对局、下载缓存：打包的程序都放在 dev 里，卸载脚本整个删掉；从源码运行时存的它不动。"""
    from tft_helper.kit.cache import cache_dir
    from tft_helper.settings import dev_dir

    monkeypatch.delenv("TFT_KIT_CACHE", raising=False)
    monkeypatch.setenv("TFT_HELPER_HOME", str(tmp_path))
    assert dev_dir() == tmp_path
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert dev_dir() == tmp_path / "dev" and cache_dir() == tmp_path / "dev" / "cache"
    script = (ROOT / "src" / "tft_helper" / "assets" / "uninstall.ps1").read_text(encoding="utf-8-sig")
    assert "'settings.json', 'settings.tmp', 'icons', 'captures', 'dev'" in script


def test_single_instance_name_is_per_user_and_stable():
    first = tft_app.instance_name()
    assert first == tft_app.instance_name() and first.startswith("tft-helper-")
    assert tft_app.instance_name(dev=True) != first   # 平时的小窗开着时，开发者模式也要能打开
    # 不能和海克斯大乱斗助手的“只运行一个”（aram-helper-…）撞名字，不然打开一个会把另一个叫出来
    assert not first.startswith("aram")


def test_nobody_listening_means_no_running_instance(qapp):
    assert tft_app.notify_running_instance("tft-helper-test-nobody-listens") is False
