from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from pydantic import TypeAdapter

from call_generator.core.paths import get_default_config_path, get_default_export_root
from call_generator.type.configs import CallgenConfig, UserProfile
from call_generator.type.html_rendar_config import RenderConfig

CONFIG_SCHEMA_VERSION = 1


@dataclass
class AppSettings:
    """アプリケーション全体の設定（JSON永続化対象）"""

    export_root: Path = field(default_factory=get_default_export_root)
    default_bpm: float = 120.0
    default_meter: str = "4/4"
    default_offset_ms: int = -30
    default_chars_per_beat: int = 1
    resolution: int = 480
    scale_factor: float = 1.5
    profile: UserProfile = field(default_factory=UserProfile.default)
    render_config: RenderConfig = field(default_factory=RenderConfig)
    schema_version: int = CONFIG_SCHEMA_VERSION

    def to_callgen_config(
        self,
        *,
        bpm: float | None = None,
        meter: str | None = None,
        offset_ms: int | None = None,
        chars_per_beat: int | None = None,
    ) -> CallgenConfig:
        """現在のアプリ設定と曲固有パラメータから CallgenConfig を構築する"""
        return CallgenConfig(
            bpm=self.default_bpm if bpm is None else bpm,
            meter=self.default_meter if meter is None else meter,
            resolution=self.resolution,
            chars_per_beat=(
                self.default_chars_per_beat
                if chars_per_beat is None
                else chars_per_beat
            ),
            offset_ms=self.default_offset_ms if offset_ms is None else offset_ms,
            profile=self.profile,
        )


_APP_SETTINGS_ADAPTER = TypeAdapter(AppSettings)


class ConfigStore:
    """AppSettings を JSON ファイルとして型安全に永続化・復元するストア"""

    def __init__(self, config_path: Path | None = None) -> None:
        self.config_path = config_path or get_default_config_path()

    def load(self) -> AppSettings:
        """設定ファイルを読み込む。未作成時は既定の AppSettings を返す"""
        if not self.config_path.exists():
            return AppSettings()
        return _APP_SETTINGS_ADAPTER.validate_json(self.config_path.read_bytes())

    def save(self, settings: AppSettings) -> Path:
        """設定を JSON ファイルとして保存し、保存先 Path を返す"""
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        serialized = _APP_SETTINGS_ADAPTER.dump_json(settings, indent=2).decode("utf-8")
        self.config_path.write_text(serialized + "\n", encoding="utf-8")
        return self.config_path

    def reset(self) -> AppSettings:
        """設定を既定値に戻して保存する"""
        defaults = AppSettings()
        self.save(defaults)
        return defaults
