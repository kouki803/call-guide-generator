from __future__ import annotations

import os
import sys
from pathlib import Path


def is_frozen() -> bool:
    """PyInstaller 等でバイナリ化（frozen）されて実行中かを返す"""
    return bool(getattr(sys, "frozen", False))


def get_app_root() -> Path:
    """アプリケーションの基準ディレクトリを返す。

    - frozen 実行時: 実行ファイル (.exe) の親ディレクトリ
    - 開発実行時: pyproject.toml が存在するプロジェクトルート
    - フォールバック: VIRTUAL_ENV の親ディレクトリ、またはカレントディレクトリ
    """
    if is_frozen():
        return Path(sys.executable).resolve().parent

    # src/call_generator/core/paths.py -> parents[3] がリポジトリルート
    candidate = Path(__file__).resolve().parents[3]
    if (candidate / "pyproject.toml").exists():
        return candidate

    venv = os.environ.get("VIRTUAL_ENV")
    if venv:
        return Path(venv).resolve().parent

    return Path.cwd()


def get_default_export_root() -> Path:
    """成果物ルートディレクトリ（既定: <app_root>/export）を返す"""
    return get_app_root() / "export"


def get_user_config_dir(app_name: str = "call-generator") -> Path:
    """OS 標準のユーザー設定ディレクトリを返す"""
    if os.name == "nt":
        appdata = os.environ.get("APPDATA")
        if appdata:
            return Path(appdata) / app_name
        return Path.home() / f".{app_name}"

    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / app_name

    xdg_config = os.environ.get("XDG_CONFIG_HOME")
    if xdg_config:
        return Path(xdg_config) / app_name
    return Path.home() / ".config" / app_name


def get_fonts_dir() -> Path:
    """パッケージ同梱フォント (assets/fonts/) のディレクトリパスを返す"""
    meipass = getattr(sys, "_MEIPASS", None)
    if is_frozen() and isinstance(meipass, str):
        candidate = Path(meipass) / "call_generator" / "assets" / "fonts"
        if candidate.exists():
            return candidate
    return Path(__file__).resolve().parents[1] / "assets" / "fonts"


def get_default_config_path() -> Path:
    """アプリ全体設定ファイル (config.json) の既定パスを返す"""
    return get_user_config_dir() / "config.json"
