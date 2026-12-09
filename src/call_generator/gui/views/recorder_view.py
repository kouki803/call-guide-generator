from __future__ import annotations

import html
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QKeyEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from call_generator.core.config_store import AppSettings
from call_generator.core.lrc_parser import LrcLine, format_timestamp, parse_lrc_file
from call_generator.core.recording_session import CallRecordingSession
from call_generator.core.song_project import SongProject
from call_generator.gui.widgets.emoji_font_widgets import EmojiFontListWidget
from call_generator.gui.widgets.global_key_hook import GlobalKeyHook
from call_generator.gui.widgets.keypad_widget import CallKeypadWidget
from call_generator.midi_exporter import MidiExporter
from call_generator.text_exporter import TextChartExporter
from call_generator.type.configs import CallgenConfig
from call_generator.type.record_event import RecordedEvent
from call_generator.util.mediakey_controller import MediaKeyController


class RecorderView(QWidget):
    """Tab 2: 音楽・LRC同期でのリアルタイムコール記録 & MIDI/生テキスト出力画面"""

    status_message = Signal(str)
    artifacts_updated = Signal()
    proceed_to_editor = Signal(object)

    def __init__(
        self,
        settings: AppSettings | None = None,
        media_controller: MediaKeyController | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._settings = settings or AppSettings()
        self._media_controller = media_controller or MediaKeyController()
        self._project: SongProject | None = None
        self._lrc_path: Path | None = None
        self._lyrics: list[LrcLine] = []
        self._session: CallRecordingSession | None = None
        self._last_recorded_events: list[RecordedEvent] = []
        self._last_exported_guided_path: Path | None = None
        self._active_lyric_row: int | None = None

        self._global_hook = GlobalKeyHook(self)
        self._global_hook.space_pressed.connect(self.toggle_recording)
        self._global_hook.char_pressed.connect(self._handle_call_key)
        self._global_hook.escape_pressed.connect(self.stop_recording)

        self._ui_timer = QTimer(self)
        self._ui_timer.setInterval(33)
        self._ui_timer.timeout.connect(self._on_tick)

        self._build_ui()

    @property
    def is_recording(self) -> bool:
        return self._session is not None and self._session.is_recording

    @property
    def recorded_events(self) -> list[RecordedEvent]:
        if self._session is not None and self._session.is_recording:
            return list(self._session.recorded_events)
        return list(self._last_recorded_events)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        # --- 上段: 記録操作・パラメータ（左上） / 出力・次ステップ（右上） ---
        top_bar = QHBoxLayout()
        top_bar.setSpacing(8)

        self._start_stop_btn = QPushButton("記録開始 (Space)")
        self._start_stop_btn.setStyleSheet(
            "QPushButton { background-color: #1a73e8; color: white; font-weight: 700; "
            "padding: 4px 14px; border-radius: 4px; }"
            "QPushButton:hover { background-color: #1557b0; }"
        )
        self._start_stop_btn.clicked.connect(self.toggle_recording)
        top_bar.addWidget(self._start_stop_btn)

        open_lrc_btn = QPushButton("単体LRCを開く")
        open_lrc_btn.clicked.connect(self.open_lrc_dialog)
        top_bar.addWidget(open_lrc_btn)

        top_bar.addWidget(QLabel("BPM:"))
        self._bpm_spin = QDoubleSpinBox()
        self._bpm_spin.setRange(30.0, 350.0)
        self._bpm_spin.setDecimals(1)
        self._bpm_spin.setValue(self._settings.default_bpm)
        top_bar.addWidget(self._bpm_spin)

        top_bar.addWidget(QLabel("オフセット:"))
        self._offset_spin = QSpinBox()
        self._offset_spin.setRange(-500, 500)
        self._offset_spin.setSingleStep(5)
        self._offset_spin.setSuffix(" ms")
        self._offset_spin.setValue(self._settings.default_offset_ms)
        top_bar.addWidget(self._offset_spin)

        top_bar.addWidget(QLabel("拍文字幅:"))
        self._cpb_spin = QSpinBox()
        self._cpb_spin.setRange(1, 4)
        self._cpb_spin.setValue(self._settings.default_chars_per_beat)
        top_bar.addWidget(self._cpb_spin)

        self._media_sync_check = QCheckBox("外部プレイヤー連動")
        self._media_sync_check.setChecked(True)
        top_bar.addWidget(self._media_sync_check)

        self._global_hook_check = QCheckBox("グローバル監視")
        self._global_hook_check.setToolTip(
            "他ウィンドウにフォーカス中でも Space・数字キー (1〜9) を記録します"
        )
        self._global_hook_check.toggled.connect(self._on_global_hook_toggled)
        top_bar.addWidget(self._global_hook_check)

        top_bar.addStretch(1)

        self._export_btn = QPushButton("MIDI & コール表出力")
        self._export_btn.setEnabled(False)
        self._export_btn.clicked.connect(self.export_recorded_events)
        top_bar.addWidget(self._export_btn)

        self._proceed_btn = QPushButton("エディタ & プレビューへ →")
        self._proceed_btn.setEnabled(False)
        self._proceed_btn.setStyleSheet(
            "QPushButton { background-color: #0f766e; color: white; font-weight: 700; "
            "padding: 4px 12px; border-radius: 4px; }"
            "QPushButton:hover { background-color: #115e59; }"
            "QPushButton:disabled { background-color: #94a3b8; }"
        )
        self._proceed_btn.clicked.connect(self._open_in_editor)
        top_bar.addWidget(self._proceed_btn)

        root.addLayout(top_bar)

        # --- 中央スプリッタ（左: 歌詞タイムライン / 右: キーパッド＋打点ログ） ---
        splitter = QSplitter(Qt.Orientation.Horizontal)

        # 左ペイン
        left_panel = QWidget()
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(6)

        now_frame = QFrame()
        now_frame.setFrameShape(QFrame.Shape.StyledPanel)
        now_frame.setStyleSheet(
            "QFrame { background-color: #ffffff; border: 1px solid #cbd5e1; border-radius: 8px; }"
        )
        now_layout = QVBoxLayout(now_frame)
        now_layout.setContentsMargins(14, 10, 14, 10)
        now_layout.setSpacing(6)

        header_row = QHBoxLayout()
        self._state_label = QLabel("待機中（LRC を読み込んで記録開始）")
        self._state_label.setStyleSheet("font-weight: 700; color: #475569; border: none;")
        self._elapsed_label = QLabel("00:00.00")
        self._elapsed_label.setStyleSheet(
            "font-family: Consolas, monospace; font-size: 20px; font-weight: 700; "
            "color: #1e293b; border: none;"
        )
        header_row.addWidget(self._state_label)
        header_row.addStretch(1)
        header_row.addWidget(self._elapsed_label)
        now_layout.addLayout(header_row)

        self._current_lyric_label = QLabel("(LRC 未読込)")
        self._current_lyric_label.setTextFormat(Qt.TextFormat.RichText)
        self._current_lyric_label.setStyleSheet(
            "background-color: #eff6ff; color: #1d4ed8; font-size: 16px; font-weight: 700; "
            "padding: 10px 12px; border-radius: 6px; border: 1px solid #bfdbfe;"
        )
        self._current_lyric_label.setWordWrap(True)
        now_layout.addWidget(self._current_lyric_label)
        left_layout.addWidget(now_frame)

        self._lyrics_list = QListWidget()
        self._lyrics_list.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        left_layout.addWidget(self._lyrics_list, stretch=1)

        splitter.addWidget(left_panel)

        # 右ペイン
        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(8)

        keypad_header = QLabel("コール入力キーパッド（キーボード [1]〜[9] またはクリック）")
        keypad_header.setStyleSheet("font-weight: 700; color: #334155;")
        right_layout.addWidget(keypad_header)

        self._keypad = CallKeypadWidget(profile=self._settings.profile, columns=3)
        self._keypad.key_triggered.connect(self._handle_call_key)
        right_layout.addWidget(self._keypad)

        log_header_row = QHBoxLayout()
        log_header = QLabel("打点ログ")
        log_header.setStyleSheet("font-weight: 700; color: #334155;")
        self._count_label = QLabel("記録数: 0")
        self._count_label.setStyleSheet("color: #475569; font-weight: 600;")
        log_header_row.addWidget(log_header)
        log_header_row.addStretch(1)
        log_header_row.addWidget(self._count_label)
        right_layout.addLayout(log_header_row)

        self._event_log = EmojiFontListWidget()
        right_layout.addWidget(self._event_log, stretch=1)

        splitter.addWidget(right_panel)
        splitter.setSizes([580, 460])
        root.addWidget(splitter, stretch=1)

        # --- 下段: 対象 LRC 情報バー ---
        bottom_bar = QHBoxLayout()
        bottom_bar.setSpacing(8)

        self._target_label = QLabel("対象 LRC: 未選択")
        self._target_label.setStyleSheet("color: #64748b; font-size: 12px;")
        bottom_bar.addWidget(self._target_label, stretch=1)

        root.addLayout(bottom_bar)

    def apply_settings(self, settings: AppSettings) -> None:
        """設定画面の変更（キーバインドや既定パラメータ）を即時反映する"""
        self._settings = settings
        self._keypad.set_profile(settings.profile)
        if self._project is None:
            self._bpm_spin.setValue(settings.default_bpm)
            self._offset_spin.setValue(settings.default_offset_ms)
            self._cpb_spin.setValue(settings.default_chars_per_beat)

    def _current_callgen_config(self) -> CallgenConfig:
        return self._settings.to_callgen_config(
            bpm=float(self._bpm_spin.value()),
            offset_ms=self._offset_spin.value(),
            chars_per_beat=self._cpb_spin.value(),
        )

    def load_project(self, project: SongProject) -> None:
        """SongProject の LRC・BPM・オフセットを読み込む"""
        self.stop_recording(send_media_key=False, auto_export=False)
        self._project = project
        self._last_recorded_events = []
        self._last_exported_guided_path = (
            project.call_guide_path if project.has_call_guide else None
        )
        self._event_log.clear()
        self._count_label.setText("記録数: 0")
        self._export_btn.setEnabled(False)
        self._proceed_btn.setEnabled(project.has_call_guide)

        self._bpm_spin.setValue(project.metadata.bpm)
        self._offset_spin.setValue(project.metadata.offset_ms)
        self._cpb_spin.setValue(project.metadata.chars_per_beat)

        if project.has_lrc:
            self._load_lrc_internal(project.lrc_path)
        else:
            self._lrc_path = None
            self._lyrics = []
            self._lyrics_list.clear()
            self._target_label.setText(
                f"対象: {project.metadata.title}（LRC 未作成 — Tab 1 で作成してください）"
            )
            self._current_lyric_label.setText("(LRC が未作成です。Tab 1 で作成してください)")

    def load_lrc_file(self, lrc_path: Path) -> None:
        """単体の .lrc ファイルを読み込む"""
        if not lrc_path.exists():
            QMessageBox.warning(self, "読み込みエラー", f"LRC が見つかりません: {lrc_path}")
            return
        self.stop_recording(send_media_key=False, auto_export=False)
        if self._project is None or self._project.lrc_path != lrc_path:
            self._project = None
        self._load_lrc_internal(lrc_path)
        self.status_message.emit(f"LRC を読み込みました: {lrc_path}")

    def _load_lrc_internal(self, lrc_path: Path) -> None:
        self._lrc_path = lrc_path
        self._lyrics = parse_lrc_file(lrc_path)
        self._active_lyric_row = None

        self._lyrics_list.clear()
        for line in self._lyrics:
            tag = format_timestamp(line.timestamp)
            is_blank = not line.text.strip()
            text = "(間奏 / 空白行)" if is_blank else line.text
            item = QListWidgetItem(f"{tag}  {text}")
            item.setForeground(
                QBrush(QColor("#94a3b8") if is_blank else QColor("#1e293b"))
            )
            self._lyrics_list.addItem(item)

        self._target_label.setText(f"対象 LRC: {lrc_path.name} ({len(self._lyrics)} 行)")
        if self._lyrics:
            first_text = self._lyrics[0].text
            if first_text.strip():
                self._current_lyric_label.setText(
                    f"準備完了 — 1行目: {html.escape(first_text)}"
                )
            else:
                self._current_lyric_label.setText(
                    "準備完了 — 1行目: <span style='color:#94a3b8; font-weight:400;'>(間奏 / 空白行)</span>"
                )
        else:
            self._current_lyric_label.setText("(タイムスタンプ付き歌詞行がありません)")
        self._elapsed_label.setText("00:00.00")

    def open_lrc_dialog(self) -> None:
        path_str, _ = QFileDialog.getOpenFileName(
            self, "LRC ファイルを開く", "", "LRC Files (*.lrc);;All Files (*)"
        )
        if path_str:
            self.load_lrc_file(Path(path_str))

    def toggle_recording(self) -> None:
        if self.is_recording:
            self.stop_recording()
        else:
            self.start_recording()

    def start_recording(self) -> None:
        if self.is_recording:
            return
        if not self._lyrics:
            QMessageBox.information(
                self,
                "LRC 未読込",
                "先に Tab 1 で LRC を作成するか、「単体LRCを開く」から読み込んでください。",
            )
            return

        config = self._current_callgen_config()
        self._session = CallRecordingSession(config=config, lyrics=self._lyrics)
        self._last_recorded_events = []
        self._event_log.clear()
        self._count_label.setText("記録数: 0")
        self._export_btn.setEnabled(False)
        self._active_lyric_row = None
        self._clear_lyric_highlights()

        self.setFocus()
        if self._media_sync_check.isChecked():
            self._media_controller.send_play_pause()

        self._session.start()
        self._ui_timer.start()
        if self._global_hook_check.isChecked():
            self._global_hook.start()

        self._state_label.setText("🔴 記録中（1〜9 キーで打点 / Space で終了）")
        self._start_stop_btn.setText("記録停止 (Space)")
        self._start_stop_btn.setStyleSheet(
            "QPushButton { background-color: #dc2626; color: white; font-weight: 700; "
            "padding: 4px 14px; border-radius: 4px; }"
            "QPushButton:hover { background-color: #b91c1c; }"
        )
        self.status_message.emit("コール記録を開始しました。")

    def stop_recording(
        self,
        *,
        send_media_key: bool = True,
        auto_export: bool = True,
    ) -> None:
        was_recording = self.is_recording
        self._ui_timer.stop()
        self._global_hook.stop()

        if self._session is not None and was_recording:
            self._last_recorded_events = self._session.stop()
        if was_recording and send_media_key and self._media_sync_check.isChecked():
            self._media_controller.send_play_pause()

        self._start_stop_btn.setText("記録開始 (Space)")
        self._start_stop_btn.setStyleSheet(
            "QPushButton { background-color: #1a73e8; color: white; font-weight: 700; "
            "padding: 4px 14px; border-radius: 4px; }"
            "QPushButton:hover { background-color: #1557b0; }"
        )

        has_events = len(self._last_recorded_events) > 0
        self._export_btn.setEnabled(has_events)
        if was_recording:
            self._state_label.setText(
                f"記録完了（{len(self._last_recorded_events)} 打点）"
            )
            if auto_export and has_events:
                self.export_recorded_events()
            else:
                self.status_message.emit("コール記録を停止しました（打点なし）。")

    def _on_global_hook_toggled(self, checked: bool) -> None:
        if not self.is_recording:
            return
        if checked:
            self._global_hook.start()
        else:
            self._global_hook.stop()

    def _handle_call_key(self, char: str) -> None:
        if not self.is_recording or self._session is None:
            return
        recorded = self._session.record_key(char)
        if recorded is None:
            return
        self._keypad.flash_key(char)
        tag = format_timestamp(recorded.timestamp)
        self._event_log.addItem(f"{tag}  [{char}] {recorded.call.label}")
        self._event_log.scrollToBottom()
        self._count_label.setText(f"記録数: {len(self._session.recorded_events)}")

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if self._global_hook.is_active:
            event.accept()
            return
        if event.isAutoRepeat():
            event.accept()
            return

        if event.key() == Qt.Key.Key_Space:
            self.toggle_recording()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape and self.is_recording:
            self.stop_recording()
            event.accept()
            return

        char = event.text()
        if self.is_recording and char:
            self._handle_call_key(char)
            event.accept()
            return

        super().keyPressEvent(event)

    def _clear_lyric_highlights(self) -> None:
        clear_bg = QBrush()
        default_fg = QBrush(QColor("#1e293b"))
        muted_fg = QBrush(QColor("#94a3b8"))
        for row in range(self._lyrics_list.count()):
            item = self._lyrics_list.item(row)
            if item is not None:
                is_blank = row < len(self._lyrics) and not self._lyrics[row].text.strip()
                item.setBackground(clear_bg)
                item.setForeground(muted_fg if is_blank else default_fg)

    def _highlight_lyric_row(self, row: int) -> None:
        if self._active_lyric_row == row:
            return
        if self._active_lyric_row is not None:
            prev_item = self._lyrics_list.item(self._active_lyric_row)
            if prev_item is not None:
                prev_blank = (
                    self._active_lyric_row < len(self._lyrics)
                    and not self._lyrics[self._active_lyric_row].text.strip()
                )
                prev_item.setBackground(QBrush())
                prev_item.setForeground(
                    QBrush(QColor("#94a3b8") if prev_blank else QColor("#64748b"))
                )

        self._active_lyric_row = row
        curr_item: QListWidgetItem | None = self._lyrics_list.item(row)
        is_blank = row < len(self._lyrics) and not self._lyrics[row].text.strip()
        if curr_item is not None:
            curr_item.setBackground(QBrush(QColor("#dbeafe")))
            curr_item.setForeground(
                QBrush(QColor("#64748b") if is_blank else QColor("#1d4ed8"))
            )
            self._lyrics_list.scrollToItem(
                curr_item, QAbstractItemView.ScrollHint.PositionAtCenter
            )
            if is_blank:
                self._current_lyric_label.setText(
                    "<span style='color:#94a3b8; font-weight:400;'>(間奏 / 空白行)</span>"
                )
            else:
                self._current_lyric_label.setText(html.escape(self._lyrics[row].text))

    def _on_tick(self) -> None:
        if self._session is None or not self._session.is_recording:
            return
        elapsed = self._session.elapsed()
        self._elapsed_label.setText(format_timestamp(elapsed)[1:-1])
        idx = self._session.current_lyric_index(elapsed)
        if idx is not None:
            self._highlight_lyric_row(idx)

    def export_recorded_events(self) -> tuple[Path, Path] | None:
        """記録済みイベントから MIDI とコール表テキストを書き出す"""
        events = self._last_recorded_events
        if not events or not self._lyrics:
            return None

        config = self._current_callgen_config()

        if self._project is not None:
            midi_target = self._project.midi_path
            txt_target = self._project.call_guide_path
            self._project.metadata.bpm = config.bpm
            self._project.metadata.offset_ms = config.offset_ms
            self._project.metadata.chars_per_beat = config.chars_per_beat
            self._project.save_metadata()
        elif self._lrc_path is not None:
            midi_target = self._lrc_path.with_suffix(".mid")
            txt_target = self._lrc_path.parent / f"{self._lrc_path.stem}_guided.txt"
        else:
            out_dir = QFileDialog.getExistingDirectory(self, "出力先フォルダを選択")
            if not out_dir:
                return None
            base = Path(out_dir) / "recorded"
            midi_target = base.with_suffix(".mid")
            txt_target = base.parent / "recorded_guided.txt"

        try:
            MidiExporter(config).save(events, midi_target)
            saved_txt = TextChartExporter(config, lrc_lines=self._lyrics).export(
                events, txt_target
            )
        except OSError as e:
            QMessageBox.warning(self, "出力エラー", f"ファイル出力に失敗しました:\n{e}")
            return None

        self._last_exported_guided_path = saved_txt
        self._proceed_btn.setEnabled(True)
        self.artifacts_updated.emit()
        self.status_message.emit(
            f"出力しました: {midi_target.name} / {saved_txt.name}"
        )
        return midi_target, saved_txt

    def _open_in_editor(self) -> None:
        if self._last_exported_guided_path is not None:
            self.proceed_to_editor.emit(self._last_exported_guided_path)
        elif self._project is not None and self._project.has_call_guide:
            self.proceed_to_editor.emit(self._project.call_guide_path)
