from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import (
    QAction,
    QCloseEvent,
    QDragEnterEvent,
    QDropEvent,
    QKeySequence,
)
from PySide6.QtWidgets import (
    QLabel,
    QMainWindow,
    QSplitter,
    QStatusBar,
    QTabWidget,
)

from call_generator.core.config_store import AppSettings, ConfigStore
from call_generator.core.song_project import SongProject, SongRepository
from call_generator.gui.emoji_font_adapter import get_shared_emoji_font_adapter
from call_generator.gui.views.editor_view import EditorPreviewView
from call_generator.gui.views.lrc_maker_view import LrcMakerView
from call_generator.gui.views.recorder_view import RecorderView
from call_generator.gui.views.settings_view import SettingsView
from call_generator.gui.widgets.song_sidebar import SongSidebar
from call_generator.util.mediakey_controller import MediaKeyController


class MainWindow(QMainWindow):
    """Call Guide Generator 統合メインウィンドウ"""

    def __init__(
        self,
        config_store: ConfigStore | None = None,
        settings: AppSettings | None = None,
    ) -> None:
        super().__init__()
        self._config_store = config_store or ConfigStore()
        self._settings = settings or self._config_store.load()
        get_shared_emoji_font_adapter().update_target_chars(
            self._settings.render_config.emoji_font_chars
        )
        self._repository = SongRepository(export_root=self._settings.export_root)
        self._media_controller = MediaKeyController()
        self._current_project: SongProject | None = None

        self.setWindowTitle("Call Guide Generator")
        self.resize(1360, 860)
        self.setAcceptDrops(True)

        self._build_menu()
        self._build_ui()
        self._build_status_bar()

    def _build_menu(self) -> None:
        menu_bar = self.menuBar()

        file_menu = menu_bar.addMenu("ファイル(&F)")

        new_song_action = QAction("新規楽曲作成(&N)...", self)
        new_song_action.setShortcut(QKeySequence.StandardKey.New)
        new_song_action.triggered.connect(lambda: self._sidebar.create_new_song())
        file_menu.addAction(new_song_action)

        open_txt_action = QAction("単体テキストを開く(&O)...", self)
        open_txt_action.setShortcut(QKeySequence.StandardKey.Open)
        open_txt_action.triggered.connect(
            lambda: self._editor_view.open_standalone_dialog()
        )
        file_menu.addAction(open_txt_action)

        open_lrc_action = QAction("単体LRCを開く(&L)...", self)
        open_lrc_action.triggered.connect(self._open_lrc_from_menu)
        file_menu.addAction(open_lrc_action)

        save_action = QAction("保存(&S)", self)
        save_action.setShortcut(QKeySequence.StandardKey.Save)
        save_action.triggered.connect(self._save_active_tab)
        file_menu.addAction(save_action)

        file_menu.addSeparator()

        export_png_action = QAction("PNG出力(&E)", self)
        export_png_action.setShortcut(QKeySequence("Ctrl+Shift+E"))
        export_png_action.triggered.connect(lambda: self._editor_view.export_png())
        file_menu.addAction(export_png_action)

        file_menu.addSeparator()

        quit_action = QAction("終了(&Q)", self)
        quit_action.triggered.connect(self.close)
        file_menu.addAction(quit_action)

        view_menu = menu_bar.addMenu("表示(&V)")
        refresh_action = QAction("楽曲一覧を更新(&R)", self)
        refresh_action.setShortcut(QKeySequence("F5"))
        refresh_action.triggered.connect(lambda: self._sidebar.refresh())
        view_menu.addAction(refresh_action)

    def _build_ui(self) -> None:
        splitter = QSplitter(Qt.Orientation.Horizontal)

        self._sidebar = SongSidebar(
            repository=self._repository,
            default_bpm=self._settings.default_bpm,
        )
        self._sidebar.setMinimumWidth(230)
        self._sidebar.setMaximumWidth(360)
        self._sidebar.song_selected.connect(self._on_song_selected)
        splitter.addWidget(self._sidebar)

        self._tabs = QTabWidget()

        self._lrc_view = LrcMakerView(media_controller=self._media_controller)
        self._lrc_view.status_message.connect(self._show_status)
        self._lrc_view.artifacts_updated.connect(lambda: self._sidebar.refresh())
        self._lrc_view.proceed_to_recorder.connect(self._on_proceed_to_recorder)

        self._recorder_view = RecorderView(
            settings=self._settings,
            media_controller=self._media_controller,
        )
        self._recorder_view.status_message.connect(self._show_status)
        self._recorder_view.artifacts_updated.connect(lambda: self._sidebar.refresh())
        self._recorder_view.proceed_to_editor.connect(self._on_proceed_to_editor)

        self._editor_view = EditorPreviewView(
            render_config=self._settings.render_config,
            scale_factor=self._settings.scale_factor,
        )
        self._editor_view.status_message.connect(self._show_status)
        self._editor_view.artifacts_updated.connect(lambda: self._sidebar.refresh())

        self._settings_view = SettingsView(
            config_store=self._config_store,
            settings=self._settings,
        )
        self._settings_view.status_message.connect(self._show_status)
        self._settings_view.settings_saved.connect(self._on_settings_saved)

        self._tabs.addTab(self._lrc_view, "1. LRC作成")
        self._tabs.addTab(self._recorder_view, "2. コール記録")
        self._tabs.addTab(self._editor_view, "3. エディタ & プレビュー")
        self._tabs.addTab(self._settings_view, "4. 設定")
        self._tabs.setCurrentWidget(self._editor_view)
        self._tabs.currentChanged.connect(self._on_tab_changed)

        splitter.addWidget(self._tabs)
        splitter.setSizes([260, 1100])
        self.setCentralWidget(splitter)

    def _build_status_bar(self) -> None:
        status_bar = QStatusBar()
        self.setStatusBar(status_bar)

        player_state = (
            "プレイヤー: Media Go 検出済み"
            if self._media_controller._find_mediago_hwnd() is not None
            else "プレイヤー: 汎用メディアキー"
        )
        self._player_label = QLabel(player_state)
        self._export_label = QLabel(f"export: {self._settings.export_root}")
        self._export_label.setStyleSheet("color: #64748b; padding-right: 8px;")
        status_bar.addPermanentWidget(self._export_label)
        status_bar.addPermanentWidget(self._player_label)
        status_bar.showMessage("準備完了")

    def _show_status(self, message: str) -> None:
        self.statusBar().showMessage(message, 6000)

    def _open_lrc_from_menu(self) -> None:
        self._tabs.setCurrentWidget(self._recorder_view)
        self._recorder_view.open_lrc_dialog()

    def _save_active_tab(self) -> None:
        current = self._tabs.currentWidget()
        if current is self._lrc_view:
            self._lrc_view.save_lrc()
        elif current is self._recorder_view:
            self._recorder_view.export_recorded_events()
        elif current is self._editor_view:
            self._editor_view.save_current_text()
        elif current is self._settings_view:
            self._settings_view.save_and_apply()

    def _on_settings_saved(self, new_settings: object) -> None:
        if not isinstance(new_settings, AppSettings):
            return
        self._settings = new_settings
        get_shared_emoji_font_adapter().update_target_chars(
            new_settings.render_config.emoji_font_chars
        )
        self._repository = SongRepository(export_root=new_settings.export_root)
        self._sidebar.set_repository(self._repository, new_settings.default_bpm)
        self._recorder_view.apply_settings(new_settings)
        self._editor_view.apply_settings(
            new_settings.render_config, new_settings.scale_factor
        )
        self._export_label.setText(f"export: {new_settings.export_root}")

    def _on_tab_changed(self, _index: int) -> None:
        current = self._tabs.currentWidget()
        if current is not self._lrc_view:
            self._lrc_view.stop_all_playback(send_media_key=False)
        if current is not self._recorder_view and self._recorder_view.is_recording:
            self._recorder_view.stop_recording(send_media_key=False, auto_export=False)

    def _on_song_selected(self, project: object) -> None:
        if not isinstance(project, SongProject):
            return
        if not self._editor_view.confirm_discard_if_dirty():
            return
        self._current_project = project
        self._lrc_view.load_project(project)
        self._recorder_view.load_project(project)
        self._editor_view.load_project(project, force=True)

    def _on_proceed_to_recorder(self, lrc_path: object) -> None:
        if self._current_project is not None:
            reloaded = SongProject.open(self._current_project.directory)
            self._current_project = reloaded
            self._recorder_view.load_project(reloaded)
        elif isinstance(lrc_path, Path):
            self._recorder_view.load_lrc_file(lrc_path)
        self._tabs.setCurrentWidget(self._recorder_view)

    def _on_proceed_to_editor(self, guided_path: object) -> None:
        if self._current_project is not None:
            reloaded = SongProject.open(self._current_project.directory)
            self._current_project = reloaded
            self._editor_view.load_project(reloaded, force=True)
        elif isinstance(guided_path, Path):
            self._editor_view.load_standalone_file(guided_path)
        self._tabs.setCurrentWidget(self._editor_view)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile() and Path(url.toLocalFile()).suffix.lower() in (
                    ".txt",
                    ".lrc",
                ):
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        for url in event.mimeData().urls():
            if not url.isLocalFile():
                continue
            path = Path(url.toLocalFile())
            suffix = path.suffix.lower()
            if suffix == ".lrc":
                self._tabs.setCurrentWidget(self._recorder_view)
                self._recorder_view.load_lrc_file(path)
                event.acceptProposedAction()
                return
            if suffix == ".txt":
                if self._tabs.currentWidget() is self._lrc_view:
                    self._lrc_view.load_lyrics_file(path)
                else:
                    self._tabs.setCurrentWidget(self._editor_view)
                    self._editor_view.load_standalone_file(path)
                event.acceptProposedAction()
                return

    def closeEvent(self, event: QCloseEvent) -> None:
        self._lrc_view.stop_all_playback(send_media_key=False)
        self._recorder_view.stop_recording(send_media_key=False, auto_export=False)
        if self._editor_view.confirm_discard_if_dirty():
            event.accept()
        else:
            event.ignore()
