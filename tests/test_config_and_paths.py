from __future__ import annotations

from pathlib import Path

from call_generator.core.config_store import AppSettings, ConfigStore
from call_generator.core.paths import get_app_root
from call_generator.type.call_event import CallEvent
from call_generator.type.configs import CallgenConfig, UserProfile
from call_generator.type.html_rendar_config import MarkerRule, RenderConfig


def test_callgen_config_works_without_virtual_env(monkeypatch) -> None:
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    config = CallgenConfig()
    assert config.pj_root_path.exists()
    assert len(config.profile) == 9
    assert get_app_root().exists()


def test_config_store_round_trip(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "config.json")
    custom_export = tmp_path / "custom_export"
    custom_profile = UserProfile([
        ("a", CallEvent("hey!", 61, Path("sounds/hey.wav"))),
        ("b", CallEvent("clap", 63, Path("sounds/clap.wav"))),
    ])
    custom_render = RenderConfig(
        lyrics_color="#111111",
        card_max_width="640px",
        marker_rules=(
            MarkerRule(
                marker="★",
                color="#ff0000",
                label="重要",
                description="全力コール",
            ),
        ),
    )
    settings = AppSettings(
        export_root=custom_export,
        default_bpm=180.0,
        default_meter="3/4",
        default_offset_ms=-45,
        default_chars_per_beat=2,
        resolution=960,
        scale_factor=2.0,
        profile=custom_profile,
        render_config=custom_render,
    )

    store.save(settings)
    loaded = store.load()

    assert loaded.export_root == custom_export
    assert loaded.default_bpm == 180.0
    assert loaded.default_meter == "3/4"
    assert loaded.default_offset_ms == -45
    assert loaded.default_chars_per_beat == 2
    assert loaded.resolution == 960
    assert loaded.scale_factor == 2.0
    assert loaded.profile == custom_profile
    assert loaded.render_config.lyrics_color == "#111111"
    assert loaded.render_config.card_max_width == "640px"
    assert len(loaded.render_config.marker_rules) == 1
    assert loaded.render_config.marker_rules[0].marker == "★"

    callgen_cfg = loaded.to_callgen_config(bpm=150.0)
    assert callgen_cfg.bpm == 150.0
    assert callgen_cfg.offset_ms == -45
    assert callgen_cfg.profile == custom_profile


def test_config_store_load_missing_returns_defaults(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "nonexistent.json")
    loaded = store.load()
    assert loaded.default_bpm == 120.0
    assert len(loaded.profile) == 9
