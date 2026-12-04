from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from call_generator.core.config_store import AppSettings, ConfigStore
from call_generator.core.song_project import SongRepository
from call_generator.gui.main_window import MainWindow
from call_generator.gui.views.lrc_maker_view import LrcMakerView
from call_generator.gui.views.recorder_view import RecorderView
from call_generator.gui.widgets.keypad_widget import CallKeypadWidget
from call_generator.util.mediakey_controller import MediaKeyController


class DummyMediaKeyController(MediaKeyController):
    """テスト時に OS へ実メディアキーを送出しないダミーコントローラ"""

    def __init__(self) -> None:
        self.calls: int = 0

    def _find_mediago_hwnd(self) -> int | None:
        return None

    def send_play_pause(self) -> None:
        self.calls += 1


def test_keypad_widget_triggers_and_flashes(qapp: QApplication) -> None:
    _ = qapp
    keypad = CallKeypadWidget()
    received: list[str] = []
    keypad.key_triggered.connect(received.append)

    keypad._buttons["1"].click()
    assert received == ["1"]
    keypad.flash_key("2")


def test_lrc_maker_view_stamp_interlude_undo_and_save(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    _ = qapp
    repo = SongRepository(export_root=tmp_path / "export")
    project = repo.create(
        "LRCテスト曲",
        initial_lyrics="1行目の歌詞\n2行目の歌詞\n",
    )

    media = DummyMediaKeyController()
    view = LrcMakerView(media_controller=media)
    try:
        view.load_project(project)
        assert len(view.session.lines) == 2
        assert view._table.columnCount() == 3

        view.start_recording()
        assert view.is_recording is True
        assert media.calls == 1

        view._on_space_action()
        # スタンプ済み行が「再生中」ラベルに表示されること
        assert "1行目の歌詞" in view._prev1_label.text()

        # 間奏を挿入 (B) -> 空白行が差し込まれて 3 行になる
        view._on_insert_blank_action()
        assert len(view.session.lines) == 3
        assert view.session.lines[1] == ""

        # Undo で間奏挿入を取り消して 2 行に戻る
        view._on_undo_action()
        assert len(view.session.lines) == 2
        assert view.session.position == 1

        # 再度間奏挿入し、2行目をスタンプ
        view._on_insert_blank_action()
        view._on_space_action()
        assert view.session.is_completed is True

        view.stop_recording()
        assert media.calls == 2

        saved = view.save_lrc()
        assert saved == project.lrc_path
        assert project.lrc_path.exists()
        assert project.lyrics_path.exists()
        lrc_lines = project.lrc_path.read_text(encoding="utf-8").splitlines()
        assert len(lrc_lines) == 3
        assert "1行目の歌詞" in lrc_lines[0]
        assert lrc_lines[1].startswith("[") and lrc_lines[1].endswith("]")
        assert "2行目の歌詞" in lrc_lines[2]
    finally:
        view.close()


def test_lrc_maker_view_playback_preview_offset_and_dimmed_blank(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    _ = qapp
    repo = SongRepository(export_root=tmp_path / "export")
    project = repo.create("プレビュー曲")
    project.lrc_path.write_text(
        "[00:01.00]1行目\n[00:02.00]\n[00:03.00]3行目\n",
        encoding="utf-8",
    )

    media = DummyMediaKeyController()
    view = LrcMakerView(media_controller=media)
    try:
        view.load_project(project)

        # 空白行 (row=1) が通常行 (row=0) より薄い文字色で表示されていること
        item_normal = view._table.item(0, 2)
        item_blank = view._table.item(1, 2)
        assert item_normal is not None and item_blank is not None
        assert item_blank.foreground().color().name() == "#94a3b8"
        assert item_normal.foreground().color().name() != "#94a3b8"

        # 再生プレビュー開始・遷移・停止
        view.start_preview()
        assert view.is_previewing is True
        assert media.calls == 1
        view._highlight_preview_row(1)
        assert view._preview_active_row == 1
        view.stop_preview()
        assert view.is_previewing is False
        assert media.calls == 2

        # オフセット適用で全行タイムスタンプが一括シフトされること
        view._offset_spin.setValue(-500)
        assert view.apply_offset_to_all() == 3
        assert view._offset_spin.value() == 0
        assert view.session.marked[0] == pytest.approx(0.5, abs=1e-6)
        assert view.session.marked[1] == pytest.approx(1.5, abs=1e-6)
        assert view.session.marked[2] == pytest.approx(2.5, abs=1e-6)
    finally:
        view.close()


def test_recorder_view_records_and_exports_midi_and_guided_txt(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    _ = qapp
    repo = SongRepository(export_root=tmp_path / "export")
    project = repo.create("コールテスト曲", bpm=120.0)
    project.lrc_path.write_text(
        "[00:00.00]Aメロ歌詞\n[00:05.00]Bメロ歌詞\n",
        encoding="utf-8",
    )

    media = DummyMediaKeyController()
    view = RecorderView(settings=AppSettings(), media_controller=media)
    try:
        view.load_project(project)
        view._bpm_spin.setValue(160.0)

        view.start_recording()
        assert view.is_recording is True
        assert media.calls == 1

        view._handle_call_key("1")
        view._handle_call_key("2")
        assert len(view.recorded_events) == 2

        # 停止と同時に自動エクスポート
        view.stop_recording()
        assert media.calls == 2
        assert project.midi_path.exists()
        assert project.call_guide_path.exists()

        guided = project.call_guide_path.read_text(encoding="utf-8")
        assert "Aメロ歌詞" in guided
        assert "(fu)" in guided
        assert "(fufuu!)" in guided

        reloaded = repo.get("コールテスト曲")
        assert reloaded.metadata.bpm == 160.0
    finally:
        view.close()


def test_main_window_end_to_end_tab1_to_tab2_to_tab3_workflow(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    _ = qapp
    export_root = tmp_path / "export"
    repo = SongRepository(export_root=export_root)
    project = repo.create(
        "通貫テスト曲",
        initial_lyrics="スタート歌詞\nサビ歌詞\n",
    )

    store = ConfigStore(tmp_path / "config.json")
    settings = AppSettings(export_root=export_root)
    window = MainWindow(config_store=store, settings=settings)
    # 外部プレイヤーへメディアキーを飛ばさないようダミーに差し替え
    dummy_media = DummyMediaKeyController()
    window._lrc_view._media_controller = dummy_media
    window._recorder_view._media_controller = dummy_media

    try:
        window._on_song_selected(project)

        # Tab 1: LRC 作成 & Tab 2 へ遷移
        window._lrc_view.start_recording()
        window._lrc_view._on_space_action()
        window._lrc_view._on_space_action()
        window._lrc_view._save_and_proceed()
        assert window._tabs.currentWidget() is window._recorder_view
        assert len(window._recorder_view._lyrics) == 2

        # Tab 2: コール記録 & Tab 3 へ遷移
        window._recorder_view.start_recording()
        window._recorder_view._handle_call_key("2")
        window._recorder_view.stop_recording()
        window._recorder_view._open_in_editor()

        assert window._tabs.currentWidget() is window._editor_view
        assert "(fufuu!)" in window._editor_view._editor.toPlainText()
    finally:
        window.close()
