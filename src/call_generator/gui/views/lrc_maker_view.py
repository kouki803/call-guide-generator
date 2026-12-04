from __future__ import annotations

import html
import re
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QKeyEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from call_generator.core.lrc_parser import (
    format_timestamp,
    parse_lrc_file,
)
from call_generator.core.lrc_session import LrcSession
from call_generator.core.song_project import SongProject
from call_generator.gui.widgets.global_key_hook import GlobalKeyHook
from call_generator.util.mediakey_controller import MediaKeyController

_TIMESTAMP_INPUT_PATTERN = re.compile(r"^\[?(\d+):(\d+(?:\.\d+)?)\]?$")
_BLANK_PLACEHOLDER = "(間奏 / 空白行)"
_MUTED_BLANK_COLOR = QColor("#94a3b8")
_NORMAL_TEXT_COLOR = QColor("#1e293b")
_PREVIEW_ROW_BG = QColor("#dbeafe")


def _parse_user_timestamp(raw: str) -> float | None:
    """[MM:SS.cc] または秒数文字列を秒 (float) に変換する"""
    text = raw.strip()
    if not text:
        return None
    match = _TIMESTAMP_INPUT_PATTERN.match(text)
    if match:
        return int(match.group(1)) * 60 + float(match.group(2))
    try:
        return max(0.0, float(text))
    except ValueError:
        return None


class LrcMakerView(QWidget):
    """Tab 1: 歌詞へのタイムスタンプ付与（LRC作成）＆再生プレビュー画面"""

    status_message = Signal(str)
    artifacts_updated = Signal()
    proceed_to_recorder = Signal(object)

    def __init__(
        self,
        media_controller: MediaKeyController | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._media_controller = media_controller or MediaKeyController()
        self._project: SongProject | None = None
        self._standalone_source: Path | None = None
        self._session = LrcSession([])
        self._updating_table = False

        # 再生プレビュー状態
        self._is_previewing = False
        self._preview_started_at: float | None = None
        self._preview_active_row: int | None = None

        self._global_hook = GlobalKeyHook(self)
        self._global_hook.space_pressed.connect(self._on_space_action)
        self._global_hook.backspace_pressed.connect(self._on_undo_action)
        self._global_hook.escape_pressed.connect(self._on_escape_action)
        self._global_hook.char_pressed.connect(self._on_global_char)

        self._ui_timer = QTimer(self)
        self._ui_timer.setInterval(33)
        self._ui_timer.timeout.connect(self._refresh_elapsed_label)

        self._preview_timer = QTimer(self)
        self._preview_timer.setInterval(33)
        self._preview_timer.timeout.connect(self._on_preview_tick)

        self._build_ui()
        self._refresh_prompter()

    @property
    def session(self) -> LrcSession:
        return self._session

    @property
    def is_recording(self) -> bool:
        return self._session.is_running

    @property
    def is_previewing(self) -> bool:
        return self._is_previewing

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        # --- 上段コントロールバー（左上: 記録開始・入力系 / 右上: 保存・次ステップ） ---
        top_bar = QHBoxLayout()
        top_bar.setSpacing(8)

        self._start_stop_btn = QPushButton("記録開始 (Space)")
        self._start_stop_btn.setStyleSheet(
            "QPushButton { background-color: #1a73e8; color: white; font-weight: 700; "
            "padding: 4px 12px; border-radius: 4px; }"
            "QPushButton:hover { background-color: #1557b0; }"
        )
        self._start_stop_btn.clicked.connect(self.toggle_recording)
        top_bar.addWidget(self._start_stop_btn)

        open_btn = QPushButton("歌詞txt読込")
        open_btn.clicked.connect(self.open_lyrics_dialog)
        top_bar.addWidget(open_btn)

        reset_btn = QPushButton("リセット")
        reset_btn.clicked.connect(self.reset_session)
        top_bar.addWidget(reset_btn)

        self._media_sync_check = QCheckBox("外部プレイヤー連動")
        self._media_sync_check.setChecked(True)
        self._media_sync_check.setToolTip(
            "記録・再生プレビューの開始/停止時にメディアキー（再生/一時停止）を送信"
        )
        top_bar.addWidget(self._media_sync_check)

        self._global_hook_check = QCheckBox("グローバル監視")
        self._global_hook_check.setToolTip(
            "他のウィンドウ（ブラウザ・音楽プレイヤー等）にフォーカス中でも Space / B / Backspace を受け付けます"
        )
        self._global_hook_check.toggled.connect(self._on_global_hook_toggled)
        top_bar.addWidget(self._global_hook_check)

        top_bar.addStretch(1)

        save_btn = QPushButton("LRC保存")
        save_btn.clicked.connect(self.save_lrc)
        top_bar.addWidget(save_btn)

        next_btn = QPushButton("保存してコール記録へ →")
        next_btn.setStyleSheet(
            "QPushButton { background-color: #0f766e; color: white; font-weight: 700; "
            "padding: 4px 12px; border-radius: 4px; }"
            "QPushButton:hover { background-color: #115e59; }"
        )
        next_btn.clicked.connect(self._save_and_proceed)
        top_bar.addWidget(next_btn)

        root.addLayout(top_bar)

        # --- 中央スプリッタ（左: プレーン歌詞 / 右: テレプロンプター＋タイムスタンプ表） ---
        main_splitter = QSplitter(Qt.Orientation.Horizontal)

        # 左ペイン: プレーン歌詞入力
        left_panel = QWidget()
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(4)

        left_header = QLabel("1. プレーン歌詞（改行区切り・記録前に貼り付け/編集）")
        left_header.setStyleSheet("font-weight: 700; color: #334155;")
        left_layout.addWidget(left_header)

        self._lyrics_edit = QPlainTextEdit()
        self._lyrics_edit.setPlaceholderText(
            "ここに改行区切りの歌詞テキストを貼り付けるか、「歌詞txt読込」から読み込んでください。\n"
            "音楽を 0.0 秒で一時停止したら「記録開始」を押し、歌い出しに合わせて Space、間奏では B を押します。"
        )
        self._lyrics_edit.textChanged.connect(self._on_lyrics_edited)
        left_layout.addWidget(self._lyrics_edit, stretch=1)

        main_splitter.addWidget(left_panel)

        # 右ペイン: 上部テレプロンプター + 下部タイムスタンプ一覧＆再生プレビュー
        right_splitter = QSplitter(Qt.Orientation.Vertical)

        # テレプロンプターカード
        prompter_frame = QFrame()
        prompter_frame.setFrameShape(QFrame.Shape.StyledPanel)
        prompter_frame.setStyleSheet(
            "QFrame { background-color: #ffffff; border: 1px solid #cbd5e1; border-radius: 8px; }"
        )
        prompter_layout = QVBoxLayout(prompter_frame)
        prompter_layout.setContentsMargins(16, 12, 16, 12)
        prompter_layout.setSpacing(8)

        status_row = QHBoxLayout()
        self._state_label = QLabel("待機中")
        self._state_label.setStyleSheet(
            "font-weight: 700; font-size: 13px; color: #475569; border: none;"
        )
        self._elapsed_label = QLabel("00:00.00")
        self._elapsed_label.setStyleSheet(
            "font-family: Consolas, monospace; font-size: 20px; font-weight: 700; color: #1e293b; border: none;"
        )
        status_row.addWidget(self._state_label)
        status_row.addStretch(1)
        status_row.addWidget(self._elapsed_label)
        prompter_layout.addLayout(status_row)

        self._progress_bar = QProgressBar()
        self._progress_bar.setTextVisible(True)
        self._progress_bar.setMaximumHeight(16)
        prompter_layout.addWidget(self._progress_bar)

        self._prev2_label = QLabel("")
        self._prev2_label.setTextFormat(Qt.TextFormat.RichText)
        self._prev2_label.setStyleSheet("color: #94a3b8; font-size: 12px; border: none;")

        # 直前にスタンプ済みの行（いま耳で聞いている歌詞）を大きく強調表示
        self._prev1_label = QLabel("")
        self._prev1_label.setTextFormat(Qt.TextFormat.RichText)
        self._prev1_label.setStyleSheet(
            "background-color: #ecfdf5; color: #065f46; font-size: 16px; font-weight: 700; "
            "padding: 9px 12px; border-radius: 6px; border: 1px solid #a7f3d0;"
        )
        self._prev1_label.setWordWrap(True)

        # 次にスタンプする行
        self._curr_label = QLabel("")
        self._curr_label.setTextFormat(Qt.TextFormat.RichText)
        self._curr_label.setStyleSheet(
            "background-color: #eff6ff; color: #1d4ed8; font-size: 16px; font-weight: 700; "
            "padding: 9px 12px; border-radius: 6px; border: 1px solid #bfdbfe;"
        )
        self._curr_label.setWordWrap(True)

        self._next1_label = QLabel("")
        self._next1_label.setTextFormat(Qt.TextFormat.RichText)
        self._next1_label.setStyleSheet("color: #64748b; font-size: 13px; border: none;")

        prompter_layout.addWidget(self._prev2_label)
        prompter_layout.addWidget(self._prev1_label)
        prompter_layout.addWidget(self._curr_label)
        prompter_layout.addWidget(self._next1_label)

        action_row = QHBoxLayout()
        self._stamp_btn = QPushButton("現在行にスタンプ (Space)")
        self._stamp_btn.setMinimumHeight(34)
        self._stamp_btn.clicked.connect(self._on_space_action)

        self._interlude_btn = QPushButton("間奏を挿入 (B)")
        self._interlude_btn.setMinimumHeight(34)
        self._interlude_btn.setToolTip(
            "現在位置にタイムスタンプ付きの空白行（間奏）を挿入します"
        )
        self._interlude_btn.clicked.connect(self._on_insert_blank_action)

        self._undo_btn = QPushButton("1行戻す (Backspace)")
        self._undo_btn.setMinimumHeight(34)
        self._undo_btn.clicked.connect(self._on_undo_action)

        action_row.addWidget(self._stamp_btn, stretch=2)
        action_row.addWidget(self._interlude_btn, stretch=1)
        action_row.addWidget(self._undo_btn, stretch=1)
        prompter_layout.addLayout(action_row)

        right_splitter.addWidget(prompter_frame)

        # タイムスタンプ一覧テーブル ＋ 再生プレビュー・オフセット操作バー
        table_container = QWidget()
        table_layout = QVBoxLayout(table_container)
        table_layout.setContentsMargins(0, 4, 0, 0)
        table_layout.setSpacing(6)

        preview_bar = QHBoxLayout()
        preview_bar.setSpacing(8)

        table_header = QLabel("2. タイムスタンプ一覧")
        table_header.setStyleSheet("font-weight: 700; color: #334155;")
        preview_bar.addWidget(table_header)

        self._preview_btn = QPushButton("▶ 再生プレビュー")
        self._preview_btn.setToolTip(
            "音楽を再生しながらタイムスタンプ一覧の切り替わりタイミングを確認します"
        )
        self._preview_btn.setStyleSheet(
            "QPushButton { background-color: #059669; color: white; font-weight: 700; "
            "padding: 3px 10px; border-radius: 4px; }"
            "QPushButton:hover { background-color: #047857; }"
        )
        self._preview_btn.clicked.connect(self.toggle_preview)
        preview_bar.addWidget(self._preview_btn)

        preview_bar.addSpacing(6)
        preview_bar.addWidget(QLabel("オフセット:"))

        self._offset_spin = QSpinBox()
        self._offset_spin.setRange(-2000, 2000)
        self._offset_spin.setSingleStep(10)
        self._offset_spin.setSuffix(" ms")
        self._offset_spin.setValue(0)
        self._offset_spin.setToolTip(
            "再生プレビュー時に全行のタイミングへリアルタイム加算されます（負値で早め、正値で遅め）"
        )
        preview_bar.addWidget(self._offset_spin)

        self._apply_offset_btn = QPushButton("全行にオフセット適用")
        self._apply_offset_btn.setToolTip(
            "現在のオフセット値をスタンプ済み全行のタイムスタンプへ一括反映します"
        )
        self._apply_offset_btn.clicked.connect(self.apply_offset_to_all)
        preview_bar.addWidget(self._apply_offset_btn)

        preview_bar.addStretch(1)
        table_layout.addLayout(preview_bar)

        self._table = QTableWidget(0, 3)
        self._table.setHorizontalHeaderLabels(["行", "タイムタグ", "歌詞"])
        self._table.verticalHeader().setVisible(False)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self._table.itemChanged.connect(self._on_table_item_changed)
        table_layout.addWidget(self._table, stretch=1)

        right_splitter.addWidget(table_container)
        right_splitter.setSizes([310, 390])

        main_splitter.addWidget(right_splitter)
        main_splitter.setSizes([380, 680])
        root.addWidget(main_splitter, stretch=1)

    def _sync_lyrics_edit_from_session(self) -> None:
        self._lyrics_edit.blockSignals(True)
        self._lyrics_edit.setPlainText("\n".join(self._session.lines))
        self._lyrics_edit.blockSignals(False)

    def _on_lyrics_edited(self) -> None:
        if self._session.is_running or self._is_previewing:
            return
        lines = self._lyrics_edit.toPlainText().splitlines()
        old_marked = dict(self._session.marked)
        self._session = LrcSession(lines)
        for idx, sec in old_marked.items():
            if idx < len(lines):
                self._session.marked[idx] = sec
        self._rebuild_table()
        self._refresh_prompter()

    def load_project(self, project: SongProject) -> None:
        """SongProject からプレーン歌詞と既存 LRC を読み込む"""
        self.stop_all_playback(send_media_key=False)
        self._project = project
        self._standalone_source = None

        plain_lines: list[str] = []
        existing_timestamps: dict[int, float] = {}

        if project.has_lyrics:
            plain_lines = project.lyrics_path.read_text(encoding="utf-8-sig").splitlines()

        if project.has_lrc:
            parsed = parse_lrc_file(project.lrc_path)
            if not plain_lines:
                plain_lines = [line.text for line in parsed]
                existing_timestamps = {i: line.timestamp for i, line in enumerate(parsed)}
            else:
                for i, lrc_line in enumerate(parsed):
                    if i < len(plain_lines):
                        existing_timestamps[i] = lrc_line.timestamp

        self._lyrics_edit.blockSignals(True)
        self._lyrics_edit.setPlainText("\n".join(plain_lines))
        self._lyrics_edit.blockSignals(False)

        self._session = LrcSession(plain_lines)
        self._session.marked.update(existing_timestamps)
        if existing_timestamps:
            self._session.position = min(len(plain_lines), max(existing_timestamps) + 1)

        self._offset_spin.setValue(0)
        self._rebuild_table()
        self._refresh_prompter()

    def load_lyrics_file(self, path: Path) -> None:
        """単体のプレーン歌詞テキストを読み込む"""
        if not path.exists():
            QMessageBox.warning(self, "読み込みエラー", f"ファイルが存在しません: {path}")
            return
        self.stop_all_playback(send_media_key=False)
        self._standalone_source = path
        content = path.read_text(encoding="utf-8-sig")
        self._lyrics_edit.blockSignals(True)
        self._lyrics_edit.setPlainText(content)
        self._lyrics_edit.blockSignals(False)
        self._session = LrcSession(content.splitlines())
        self._offset_spin.setValue(0)
        self._rebuild_table()
        self._refresh_prompter()
        self.status_message.emit(f"歌詞を読み込みました: {path}")

    def open_lyrics_dialog(self) -> None:
        path_str, _ = QFileDialog.getOpenFileName(
            self, "プレーン歌詞ファイルを開く", "", "Text Files (*.txt);;All Files (*)"
        )
        if path_str:
            self.load_lyrics_file(Path(path_str))

    def reset_session(self) -> None:
        """タイムスタンプをすべてクリアして先頭へ戻す"""
        self.stop_all_playback(send_media_key=False)
        lines = self._lyrics_edit.toPlainText().splitlines()
        self._session = LrcSession(lines)
        self._offset_spin.setValue(0)
        self._elapsed_label.setText("00:00.00")
        self._rebuild_table()
        self._refresh_prompter()
        self.status_message.emit("LRC タイムスタンプをリセットしました。")

    def stop_all_playback(self, *, send_media_key: bool = False) -> None:
        """記録・再生プレビューの両方を安全停止する"""
        if self._session.is_running:
            self.stop_recording(send_media_key=send_media_key)
        if self._is_previewing:
            self.stop_preview(send_media_key=send_media_key)

    def toggle_recording(self) -> None:
        if self._session.is_running:
            self.stop_recording()
        else:
            self.start_recording()

    def start_recording(self) -> None:
        if self._session.is_running:
            return
        if self._is_previewing:
            self.stop_preview(send_media_key=False)

        lines = self._lyrics_edit.toPlainText().splitlines()
        if not lines:
            QMessageBox.information(
                self, "歌詞が空です", "先にプレーン歌詞を入力または読み込んでください。"
            )
            return

        if len(self._session.lines) != len(lines) or self._session.is_completed:
            self._session = LrcSession(lines)
            self._rebuild_table()

        self._lyrics_edit.setReadOnly(True)
        self.setFocus()

        if self._media_sync_check.isChecked():
            self._media_controller.send_play_pause()

        self._session.start()
        self._ui_timer.start()
        if self._global_hook_check.isChecked():
            self._global_hook.start()

        self._start_stop_btn.setText("記録停止 (Esc)")
        self._start_stop_btn.setStyleSheet(
            "QPushButton { background-color: #dc2626; color: white; font-weight: 700; "
            "padding: 4px 12px; border-radius: 4px; }"
            "QPushButton:hover { background-color: #b91c1c; }"
        )
        self._refresh_prompter()
        self.status_message.emit(
            "LRC 記録を開始しました（Space: スタンプ / B: 間奏挿入 / Backspace: 1行戻す / Esc: 停止）"
        )

    def stop_recording(self, *, send_media_key: bool = True) -> None:
        was_running = self._session.is_running
        self._ui_timer.stop()
        self._global_hook.stop()
        self._session.stop()
        self._lyrics_edit.setReadOnly(False)

        if was_running and send_media_key and self._media_sync_check.isChecked():
            self._media_controller.send_play_pause()

        self._start_stop_btn.setText("記録開始 (Space)")
        self._start_stop_btn.setStyleSheet(
            "QPushButton { background-color: #1a73e8; color: white; font-weight: 700; "
            "padding: 4px 12px; border-radius: 4px; }"
            "QPushButton:hover { background-color: #1557b0; }"
        )
        self._refresh_prompter()
        if was_running:
            self.status_message.emit("LRC 記録を停止しました。")

    # --- 再生プレビュー & オフセット調整 ---
    def toggle_preview(self) -> None:
        if self._is_previewing:
            self.stop_preview()
        else:
            self.start_preview()

    def start_preview(self) -> None:
        if self._is_previewing:
            return
        if self._session.is_running:
            self.stop_recording(send_media_key=False)
        if not self._session.marked:
            QMessageBox.information(
                self,
                "タイムスタンプなし",
                "再生プレビューするタイムスタンプがまだありません。",
            )
            return

        self._lyrics_edit.setReadOnly(True)
        self._clear_preview_highlight()
        self._preview_active_row = None

        if self._media_sync_check.isChecked():
            self._media_controller.send_play_pause()

        self._is_previewing = True
        self._preview_started_at = time.monotonic()
        self._preview_timer.start()

        self._preview_btn.setText("■ プレビュー停止")
        self._preview_btn.setStyleSheet(
            "QPushButton { background-color: #d97706; color: white; font-weight: 700; "
            "padding: 3px 10px; border-radius: 4px; }"
            "QPushButton:hover { background-color: #b45309; }"
        )
        self._state_label.setText("▶ 再生プレビュー中（オフセットでリアルタイム調整可 / Esc で停止）")
        self.status_message.emit("LRC 再生プレビューを開始しました。")

    def stop_preview(self, *, send_media_key: bool = True) -> None:
        was_previewing = self._is_previewing
        self._preview_timer.stop()
        self._is_previewing = False
        self._preview_started_at = None
        self._lyrics_edit.setReadOnly(False)
        self._clear_preview_highlight()
        self._preview_active_row = None

        if was_previewing and send_media_key and self._media_sync_check.isChecked():
            self._media_controller.send_play_pause()

        self._preview_btn.setText("▶ 再生プレビュー")
        self._preview_btn.setStyleSheet(
            "QPushButton { background-color: #059669; color: white; font-weight: 700; "
            "padding: 3px 10px; border-radius: 4px; }"
            "QPushButton:hover { background-color: #047857; }"
        )
        self._refresh_prompter()
        if was_previewing:
            self.status_message.emit("LRC 再生プレビューを停止しました。")

    def _on_preview_tick(self) -> None:
        if not self._is_previewing or self._preview_started_at is None:
            return
        elapsed = max(0.0, time.monotonic() - self._preview_started_at)
        self._elapsed_label.setText(format_timestamp(elapsed)[1:-1])

        offset_sec = self._offset_spin.value() / 1000.0
        active_idx = self._session.active_index_at(elapsed, offset_seconds=offset_sec)
        if active_idx is not None:
            self._highlight_preview_row(active_idx)

    def _clear_preview_highlight(self) -> None:
        clear_bg = QBrush()
        self._updating_table = True
        try:
            for row in range(self._table.rowCount()):
                for col in range(self._table.columnCount()):
                    item = self._table.item(row, col)
                    if item is not None:
                        item.setBackground(clear_bg)
        finally:
            self._updating_table = False

    def _highlight_preview_row(self, row: int) -> None:
        if self._preview_active_row == row:
            return

        self._updating_table = True
        try:
            if self._preview_active_row is not None:
                clear_bg = QBrush()
                for col in range(self._table.columnCount()):
                    prev_item = self._table.item(self._preview_active_row, col)
                    if prev_item is not None:
                        prev_item.setBackground(clear_bg)

            self._preview_active_row = row
            active_bg = QBrush(_PREVIEW_ROW_BG)
            for col in range(self._table.columnCount()):
                curr_item = self._table.item(row, col)
                if curr_item is not None:
                    curr_item.setBackground(active_bg)
        finally:
            self._updating_table = False

        target_item = self._table.item(row, 0)
        if target_item is not None:
            self._table.scrollToItem(
                target_item, QAbstractItemView.ScrollHint.PositionAtCenter
            )
        self._refresh_prompter(preview_index=row)

    def apply_offset_to_all(self) -> int:
        """現在のオフセット(ms)を全マーク済み行のタイムスタンプへ一括反映する"""
        delta_ms = self._offset_spin.value()
        if delta_ms == 0 or not self._session.marked:
            return 0
        count = self._session.shift_all_timestamps(delta_ms / 1000.0)
        self._offset_spin.setValue(0)
        for idx in self._session.marked:
            self._update_table_row(idx)
        self._refresh_prompter(
            preview_index=self._preview_active_row if self._is_previewing else None
        )
        self.status_message.emit(
            f"全 {count} 行のタイムスタンプにオフセット ({delta_ms:+d} ms) を適用しました。"
        )
        return count

    def _on_global_hook_toggled(self, checked: bool) -> None:
        if not self._session.is_running:
            return
        if checked:
            self._global_hook.start()
        else:
            self._global_hook.stop()

    def _on_global_char(self, char: str) -> None:
        if self._session.is_running and char.lower() == "b":
            self._on_insert_blank_action()

    def _on_escape_action(self) -> None:
        if self._session.is_running:
            self.stop_recording()
        elif self._is_previewing:
            self.stop_preview()

    def _on_space_action(self) -> None:
        if self._is_previewing:
            self.stop_preview()
            return
        if not self._session.is_running:
            self.start_recording()
            return
        stamped = self._session.stamp_current()
        if stamped is not None:
            stamped_idx = self._session.position - 1
            self._update_table_row(stamped_idx)
            self._table.selectRow(
                min(self._session.position, max(0, len(self._session.lines) - 1))
            )
        self._refresh_prompter()

    def _on_insert_blank_action(self) -> None:
        """現在位置にタイムスタンプ付き空白行（間奏）を挿入する (Bキー)"""
        if not self._session.is_running:
            return
        inserted = self._session.insert_blank_at_current()
        if inserted is not None:
            self._sync_lyrics_edit_from_session()
            self._rebuild_table()
            self._table.selectRow(
                min(self._session.position, max(0, len(self._session.lines) - 1))
            )
            self._refresh_prompter()

    def _on_undo_action(self) -> None:
        if self._is_previewing:
            return
        prev_len = len(self._session.lines)
        if self._session.undo():
            if len(self._session.lines) != prev_len:
                self._sync_lyrics_edit_from_session()
                self._rebuild_table()
            else:
                self._update_table_row(self._session.position)
            if self._session.lines:
                self._table.selectRow(
                    min(self._session.position, len(self._session.lines) - 1)
                )
            self._refresh_prompter()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if self._global_hook.is_active:
            event.accept()
            return

        if (
            not self._session.is_running
            and not self._is_previewing
            and self._lyrics_edit.hasFocus()
        ):
            super().keyPressEvent(event)
            return

        if event.isAutoRepeat():
            event.accept()
            return

        key = event.key()
        if key == Qt.Key.Key_Space:
            self._on_space_action()
            event.accept()
            return
        if key == Qt.Key.Key_B and self._session.is_running:
            self._on_insert_blank_action()
            event.accept()
            return
        if key == Qt.Key.Key_Backspace and self._session.is_running:
            self._on_undo_action()
            event.accept()
            return
        if key == Qt.Key.Key_Escape and (self._session.is_running or self._is_previewing):
            self._on_escape_action()
            event.accept()
            return
        super().keyPressEvent(event)

    def _refresh_elapsed_label(self) -> None:
        sec = self._session.elapsed()
        self._elapsed_label.setText(format_timestamp(sec)[1:-1])

    def _format_line_html(self, idx: int) -> str:
        """プロンプター用の HTML 文字列を返す（空白行は薄いグレー表示）"""
        if idx < 0 or idx >= len(self._session.lines):
            return ""
        raw = self._session.lines[idx]
        tag = html.escape(self._session.formatted_tag(idx))
        prefix = f"{tag} " if tag else ""
        if raw.strip():
            return f"{prefix}{html.escape(raw)}"
        return (
            f"{prefix}<span style='color:#94a3b8; font-weight:400;'>"
            f"{html.escape(_BLANK_PLACEHOLDER)}</span>"
        )

    def _refresh_prompter(self, *, preview_index: int | None = None) -> None:
        total = len(self._session.lines)
        pos = (preview_index + 1) if preview_index is not None else self._session.position

        self._progress_bar.setRange(0, max(1, total))
        self._progress_bar.setValue(min(pos, total))
        self._progress_bar.setFormat(f"{min(pos, total)} / {total} 行")

        if preview_index is not None:
            self._state_label.setText(
                "▶ 再生プレビュー中（オフセットでリアルタイム調整可 / Esc で停止）"
            )
        elif total == 0:
            self._state_label.setText("歌詞未入力")
        elif self._session.is_running and self._session.is_completed:
            self._state_label.setText("全行完了（B でアウトロ間奏挿入可 / Esc で停止）")
        elif self._session.is_running:
            self._state_label.setText("🔴 記録中（Space: スタンプ / B: 間奏挿入）")
        elif self._session.is_completed:
            self._state_label.setText("完了（再生プレビュー・保存可能）")
        else:
            self._state_label.setText("待機中（曲の 0.0 秒で一時停止し開始）")

        self._prev2_label.setText(self._format_line_html(pos - 2))

        prev1_html = self._format_line_html(pos - 1)
        if prev1_html:
            self._prev1_label.setText(f"♪ 再生中: {prev1_html}")
        else:
            self._prev1_label.setText(
                "♪ 再生中: <span style='color:#94a3b8; font-weight:400;'>(まだスタンプされていません)</span>"
            )

        if total == 0:
            self._curr_label.setText("▶ 次 (Space): (左ペインに歌詞を入力してください)")
        elif pos < total:
            next_prefix = "▶ 次:" if preview_index is not None else "▶ 次 (Space):"
            self._curr_label.setText(f"{next_prefix} {self._format_line_html(pos)}")
        else:
            self._curr_label.setText("✓ 全行のタイムスタンプが完了しました")

        self._next1_label.setText(self._format_line_html(pos + 1))

    def _rebuild_table(self) -> None:
        self._updating_table = True
        try:
            self._table.setRowCount(len(self._session.lines))
            for idx, text in enumerate(self._session.lines):
                num_item = QTableWidgetItem(str(idx + 1))
                num_item.setFlags(num_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                num_item.setTextAlignment(
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                )
                self._table.setItem(idx, 0, num_item)

                tag_item = QTableWidgetItem(self._session.formatted_tag(idx))
                self._table.setItem(idx, 1, tag_item)

                is_blank = not text.strip()
                lyric_item = QTableWidgetItem(
                    _BLANK_PLACEHOLDER if is_blank else text
                )
                lyric_item.setFlags(lyric_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                lyric_item.setForeground(
                    QBrush(_MUTED_BLANK_COLOR if is_blank else _NORMAL_TEXT_COLOR)
                )
                self._table.setItem(idx, 2, lyric_item)
        finally:
            self._updating_table = False

    def _update_table_row(self, idx: int) -> None:
        if idx < 0 or idx >= self._table.rowCount():
            return
        self._updating_table = True
        try:
            item = self._table.item(idx, 1)
            if item is not None:
                item.setText(self._session.formatted_tag(idx))
        finally:
            self._updating_table = False

    def _on_table_item_changed(self, item: QTableWidgetItem) -> None:
        if self._updating_table or item.column() != 1:
            return
        row = item.row()
        raw = item.text().strip()
        if not raw:
            self._session.marked.pop(row, None)
            self._refresh_prompter()
            return
        parsed = _parse_user_timestamp(raw)
        if parsed is None:
            self._update_table_row(row)
            return
        self._session.set_timestamp(row, parsed)
        self._update_table_row(row)
        self._refresh_prompter()

    def save_lrc(self) -> Path | None:
        """LRC（およびプロジェクト時はプレーン歌詞 .txt）を上書き保存する"""
        self.stop_all_playback(send_media_key=False)
        if not self._session.lines:
            QMessageBox.information(self, "保存不可", "保存する歌詞がありません。")
            return None

        try:
            if self._project is not None:
                self._project.lyrics_path.parent.mkdir(parents=True, exist_ok=True)
                self._project.lyrics_path.write_text(
                    self._lyrics_edit.toPlainText(), encoding="utf-8"
                )
                saved_lrc = self._session.save(self._project.lrc_path)
                self._project.save_metadata()
            else:
                default_name = (
                    f"{self._standalone_source.stem}.lrc"
                    if self._standalone_source is not None
                    else "lyrics.lrc"
                )
                chosen, _ = QFileDialog.getSaveFileName(
                    self,
                    "LRC ファイルを保存",
                    default_name,
                    "LRC Files (*.lrc);;All Files (*)",
                )
                if not chosen:
                    return None
                saved_lrc = self._session.save(Path(chosen))
        except OSError as e:
            QMessageBox.warning(self, "保存エラー", f"保存に失敗しました:\n{e}")
            return None

        self.artifacts_updated.emit()
        self.status_message.emit(f"LRC を保存しました: {saved_lrc}")
        return saved_lrc

    def _save_and_proceed(self) -> None:
        saved = self.save_lrc()
        if saved is not None:
            self.proceed_to_recorder.emit(saved)
