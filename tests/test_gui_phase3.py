from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QTableWidgetItem

from call_generator.core.config_store import AppSettings, ConfigStore
from call_generator.gui.main_window import MainWindow


def test_settings_view_save_applies_live_to_all_tabs(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    _ = qapp
    store = ConfigStore(tmp_path / "config.json")
    initial_export = tmp_path / "export_a"
    new_export = tmp_path / "export_b"
    settings = AppSettings(export_root=initial_export)

    window = MainWindow(config_store=store, settings=settings)
    try:
        sv = window._settings_view
        sv._export_root_edit.setText(str(new_export))
        sv._bpm_spin.setValue(185.0)
        sv._scale_spin.setValue(2.0)

        # キーバインドを 1 行追加
        sv._append_keybind_row("z", "テストコール", 72, "sounds/test.wav")
        # マーカールールを 1 行追加
        sv._append_marker_row("★", "#9333ea", "紫字", "全力箇所")
        # コール文字色を変更
        sv._color_buttons["call_color"].set_color_hex("#0055aa")
        qss = sv._color_buttons["call_color"].styleSheet()
        assert qss.count("{") == qss.count("}")

        assert sv.save_and_apply() is True

        # JSON 永続化確認
        reloaded = store.load()
        assert reloaded.export_root == new_export
        assert reloaded.default_bpm == 185.0
        assert reloaded.scale_factor == 2.0
        assert reloaded.profile.find_by_key("z") is not None
        assert any(r.marker == "★" for r in reloaded.render_config.marker_rules)
        assert reloaded.render_config.call_color == "#0055aa"

        # 他タブへ即時反映されていること
        assert "z" in window._recorder_view._keypad._buttons
        assert window._editor_view._scale_factor == 2.0
        assert window._editor_view._base_config.call_color == "#0055aa"
        assert str(new_export) in window._export_label.text()

        # 既定値リセット確認
        sv.reset_to_defaults()
        assert "z" not in window._recorder_view._keypad._buttons
        assert window._settings.default_bpm == 120.0
    finally:
        window.close()


def test_settings_view_rejects_duplicate_keybind(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    _ = qapp
    store = ConfigStore(tmp_path / "config.json")
    window = MainWindow(
        config_store=store,
        settings=AppSettings(export_root=tmp_path / "export"),
    )
    try:
        sv = window._settings_view
        # 既存の "1" と重複するキーを追加
        row = sv._keybind_table.rowCount()
        sv._keybind_table.insertRow(row)
        sv._keybind_table.setItem(row, 0, QTableWidgetItem("1"))
        sv._keybind_table.setItem(row, 1, QTableWidgetItem("重複"))
        sv._keybind_table.setItem(row, 2, QTableWidgetItem("60"))
        sv._keybind_table.setItem(row, 3, QTableWidgetItem(""))

        with pytest.raises(ValueError, match="重複"):
            sv.build_settings()
    finally:
        window.close()
