from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QColorDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from call_generator.core.config_store import AppSettings, ConfigStore
from call_generator.core.emoji_font import normalize_emoji_font_chars
from call_generator.type.call_event import CallEvent
from call_generator.type.configs import UserProfile
from call_generator.type.html_rendar_config import MarkerRule

_PX_PATTERN = re.compile(r"(\d+)")


def _parse_px(value: str, fallback: int) -> int:
    match = _PX_PATTERN.search(value)
    return int(match.group(1)) if match else fallback


def _contrast_text_color(bg: QColor) -> str:
    luminance = 0.299 * bg.red() + 0.587 * bg.green() + 0.114 * bg.blue()
    return "#111827" if luminance > 150 else "#ffffff"


class _ColorButton(QPushButton):
    """カラーピッカーで #RRGGBB を選択・プレビューできるボタン"""

    def __init__(self, color_hex: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._color_hex = color_hex
        self.setFixedHeight(28)
        self.setMinimumWidth(96)
        self.clicked.connect(self._pick_color)
        self.set_color_hex(color_hex)

    def color_hex(self) -> str:
        return self._color_hex

    def set_color_hex(self, color_hex: str) -> None:
        color = QColor(color_hex)
        if not color.isValid():
            color = QColor("#1a73e8")
        self._color_hex = color.name()
        fg = _contrast_text_color(color)
        self.setText(self._color_hex)
        self.setStyleSheet(
            f"QPushButton {{ background-color: {self._color_hex}; color: {fg}; "
            "border: 1px solid #94a3b8; border-radius: 4px; font-family: Consolas, monospace; "
            "font-weight: 600; }"
        )

    def _pick_color(self) -> None:
        chosen = QColorDialog.getColor(QColor(self._color_hex), self, "色を選択")
        if chosen.isValid():
            self.set_color_hex(chosen.name())


class _SoundPathCell(QWidget):
    """キーバインド表の音声ファイルパス入力 + 「参照...」ボタン"""

    def __init__(self, initial_path: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 1, 2, 1)
        layout.setSpacing(4)

        self._edit = QLineEdit(initial_path)
        self._edit.setPlaceholderText("音声ファイル (.wav / .mp3 等)")
        browse_btn = QPushButton("参照...")
        browse_btn.setFixedWidth(56)
        browse_btn.clicked.connect(self._browse)

        layout.addWidget(self._edit, stretch=1)
        layout.addWidget(browse_btn)

    def path_text(self) -> str:
        return self._edit.text().strip()

    def set_path_text(self, text: str) -> None:
        self._edit.setText(text)

    def _browse(self) -> None:
        current = self.path_text()
        start_dir = ""
        if current:
            p = Path(current)
            if p.parent.exists():
                start_dir = str(p.parent)
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            "音声ファイルを選択",
            start_dir,
            "Audio Files (*.wav *.mp3 *.ogg *.flac *.m4a);;All Files (*)",
        )
        if chosen:
            self._edit.setText(chosen)


class SettingsView(QWidget):
    """Tab 4: アプリ全体設定（export_root / キーバインド / マーカールール / 配色）"""

    settings_saved = Signal(object)
    status_message = Signal(str)

    def __init__(
        self,
        config_store: ConfigStore,
        settings: AppSettings,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._config_store = config_store
        self._settings = settings

        self._build_ui()
        self.load_settings(settings)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(8)

        # --- 上段バー（左上: リセット・保存先表示 / 右上: 保存して適用） ---
        top_bar = QHBoxLayout()
        top_bar.setSpacing(8)

        reset_btn = QPushButton("既定値にリセット")
        reset_btn.clicked.connect(self.reset_to_defaults)
        top_bar.addWidget(reset_btn)

        path_label = QLabel(f"設定ファイル: {self._config_store.config_path}")
        path_label.setStyleSheet("color: #64748b; font-size: 11px;")
        top_bar.addWidget(path_label, stretch=1)

        save_btn = QPushButton("設定を保存して適用")
        save_btn.setStyleSheet(
            "QPushButton { background-color: #1a73e8; color: white; font-weight: 700; "
            "padding: 5px 14px; border-radius: 4px; }"
            "QPushButton:hover { background-color: #1557b0; }"
        )
        save_btn.clicked.connect(self.save_and_apply)
        top_bar.addWidget(save_btn)

        root.addLayout(top_bar)

        # --- 内部サブタブ ---
        sub_tabs = QTabWidget()
        sub_tabs.addTab(self._build_general_tab(), "基本・記録設定")
        sub_tabs.addTab(self._build_keybind_tab(), "キーバインド")
        sub_tabs.addTab(self._build_style_tab(), "マーカールール & 配色")
        root.addWidget(sub_tabs, stretch=1)

    def _build_general_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(12, 12, 12, 12)

        form = QFormLayout()
        form.setSpacing(10)

        export_row = QHBoxLayout()
        self._export_root_edit = QLineEdit()
        browse_btn = QPushButton("参照...")
        browse_btn.clicked.connect(self._browse_export_root)
        export_row.addWidget(self._export_root_edit, stretch=1)
        export_row.addWidget(browse_btn)
        form.addRow("成果物ルート (export/):", export_row)

        self._bpm_spin = QDoubleSpinBox()
        self._bpm_spin.setRange(30.0, 350.0)
        self._bpm_spin.setDecimals(1)
        form.addRow("既定 BPM:", self._bpm_spin)

        self._meter_edit = QLineEdit()
        self._meter_edit.setMaximumWidth(120)
        form.addRow("既定 拍子:", self._meter_edit)

        self._offset_spin = QSpinBox()
        self._offset_spin.setRange(-500, 500)
        self._offset_spin.setSingleStep(5)
        self._offset_spin.setSuffix(" ms")
        form.addRow("既定 遅延オフセット:", self._offset_spin)

        self._cpb_spin = QSpinBox()
        self._cpb_spin.setRange(1, 4)
        form.addRow("既定 拍あたり文字幅:", self._cpb_spin)

        self._resolution_spin = QSpinBox()
        self._resolution_spin.setRange(96, 1920)
        self._resolution_spin.setSingleStep(120)
        form.addRow("MIDI 解像度 (ticks/beat):", self._resolution_spin)

        self._scale_spin = QDoubleSpinBox()
        self._scale_spin.setRange(1.0, 3.0)
        self._scale_spin.setSingleStep(0.25)
        self._scale_spin.setDecimals(2)
        form.addRow("PNG 出力解像度倍率:", self._scale_spin)

        layout.addLayout(form)
        layout.addStretch(1)
        return widget

    def _build_keybind_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        self._keybind_table = QTableWidget(0, 4)
        self._keybind_table.setHorizontalHeaderLabels(
            ["キー", "コール表示名", "MIDIノート (0-127)", "音声ファイルパス"]
        )
        self._keybind_table.verticalHeader().setVisible(False)
        self._keybind_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        header = self._keybind_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)

        btn_row = QHBoxLayout()
        add_btn = QPushButton("＋ 行を追加")
        add_btn.clicked.connect(self._add_keybind_row)
        del_btn = QPushButton("選択行を削除")
        del_btn.clicked.connect(self._remove_keybind_row)
        up_btn = QPushButton("↑ 上へ")
        up_btn.clicked.connect(lambda: self._move_keybind_row(-1))
        down_btn = QPushButton("↓ 下へ")
        down_btn.clicked.connect(lambda: self._move_keybind_row(1))
        btn_row.addWidget(add_btn)
        btn_row.addWidget(del_btn)
        btn_row.addWidget(up_btn)
        btn_row.addWidget(down_btn)
        btn_row.addStretch(1)
        layout.addLayout(btn_row)
        layout.addWidget(self._keybind_table, stretch=1)
        return widget

    def _build_style_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(12)

        # --- マーカー装飾ルール ---
        marker_group = QGroupBox("マーカー装飾ルール（上から順に凡例へ表示）")
        marker_layout = QVBoxLayout(marker_group)

        m_btn_row = QHBoxLayout()
        add_m_btn = QPushButton("＋ ルール追加")
        add_m_btn.clicked.connect(self._add_marker_row)
        del_m_btn = QPushButton("選択行を削除")
        del_m_btn.clicked.connect(self._remove_marker_row)
        up_m_btn = QPushButton("↑ 上へ")
        up_m_btn.clicked.connect(lambda: self._move_marker_row(-1))
        down_m_btn = QPushButton("↓ 下へ")
        down_m_btn.clicked.connect(lambda: self._move_marker_row(1))
        m_btn_row.addWidget(add_m_btn)
        m_btn_row.addWidget(del_m_btn)
        m_btn_row.addWidget(up_m_btn)
        m_btn_row.addWidget(down_m_btn)
        m_btn_row.addStretch(1)
        marker_layout.addLayout(m_btn_row)

        self._marker_table = QTableWidget(0, 4)
        self._marker_table.setHorizontalHeaderLabels(
            ["記号", "文字色", "凡例ラベル", "凡例説明"]
        )
        self._marker_table.verticalHeader().setVisible(False)
        self._marker_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self._marker_table.setMinimumHeight(170)
        m_header = self._marker_table.horizontalHeader()
        m_header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        m_header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        m_header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        m_header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        marker_layout.addWidget(self._marker_table)
        layout.addWidget(marker_group)

        # --- 配色設定 ---
        color_group = QGroupBox("コール表の配色設定")
        color_form = QFormLayout(color_group)
        color_form.setSpacing(8)

        self._color_buttons: dict[str, _ColorButton] = {}
        color_fields = [
            ("lyrics_color", "歌詞文字色"),
            ("call_color", "コール文字色"),
            ("title_color", "タイトル文字色"),
            ("card_bg_color", "カード背景色"),
            ("body_bg_color", "全体背景色"),
            ("border_color", "区切り線色"),
            ("legend_desc_color", "凡例説明文字色"),
        ]
        for field_name, caption in color_fields:
            btn = _ColorButton("#000000")
            self._color_buttons[field_name] = btn
            color_form.addRow(f"{caption}:", btn)

        layout.addWidget(color_group)

        # --- レイアウト既定値 ---
        layout_group = QGroupBox("レイアウト既定値")
        layout_form = QFormLayout(layout_group)

        self._card_width_spin = QSpinBox()
        self._card_width_spin.setRange(300, 1400)
        self._card_width_spin.setSingleStep(10)
        self._card_width_spin.setSuffix(" px")
        layout_form.addRow("既定カード幅:", self._card_width_spin)

        self._title_size_spin = QSpinBox()
        self._title_size_spin.setRange(12, 48)
        self._title_size_spin.setSuffix(" px")
        layout_form.addRow("既定タイトル文字サイズ:", self._title_size_spin)

        self._line_size_spin = QSpinBox()
        self._line_size_spin.setRange(10, 32)
        self._line_size_spin.setSuffix(" px")
        layout_form.addRow("本文文字サイズ:", self._line_size_spin)

        self._line_height_spin = QDoubleSpinBox()
        self._line_height_spin.setRange(0.9, 2.5)
        self._line_height_spin.setSingleStep(0.1)
        self._line_height_spin.setDecimals(2)
        layout_form.addRow("行間 (line-height):", self._line_height_spin)

        self._emoji_font_chars_edit = QLineEdit()
        self._emoji_font_chars_edit.setPlaceholderText(
            "例: 👏（空欄で絵文字フォント適用を無効化）"
        )
        self._emoji_font_chars_edit.setToolTip(
            "エディタ・キーパッド・プレビュー・HTML/PNG で着色可能な絵文字フォントとして描画する文字を指定します"
        )
        layout_form.addRow("絵文字フォント対象文字:", self._emoji_font_chars_edit)

        layout.addWidget(layout_group)
        layout.addStretch(1)

        scroll.setWidget(content)
        return scroll

    def _browse_export_root(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, "成果物ルート (export/) フォルダを選択", self._export_root_edit.text()
        )
        if chosen:
            self._export_root_edit.setText(chosen)

    def load_settings(self, settings: AppSettings) -> None:
        """AppSettings の内容を UI フォームへ反映する"""
        self._settings = settings

        self._export_root_edit.setText(str(settings.export_root))
        self._bpm_spin.setValue(settings.default_bpm)
        self._meter_edit.setText(settings.default_meter)
        self._offset_spin.setValue(settings.default_offset_ms)
        self._cpb_spin.setValue(settings.default_chars_per_beat)
        self._resolution_spin.setValue(settings.resolution)
        self._scale_spin.setValue(settings.scale_factor)

        # キーバインド
        self._keybind_table.setRowCount(0)
        for key_char, event in settings.profile:
            self._append_keybind_row(
                key_char, event.label, event.midi_note, str(event.sound_path)
            )

        # マーカールール
        rc = settings.render_config
        self._marker_table.setRowCount(0)
        for rule in rc.marker_rules:
            self._append_marker_row(
                rule.marker, rule.color, rule.label, rule.description
            )

        # 配色 & レイアウト
        for field_name, btn in self._color_buttons.items():
            btn.set_color_hex(str(getattr(rc, field_name)))

        self._card_width_spin.setValue(_parse_px(rc.card_max_width, 500))
        self._title_size_spin.setValue(_parse_px(rc.title_font_size, 24))
        self._line_size_spin.setValue(_parse_px(rc.line_font_size, 16))
        self._line_height_spin.setValue(rc.line_height)
        self._emoji_font_chars_edit.setText(rc.emoji_font_chars)

    def _append_keybind_row(
        self, key_char: str, label: str, midi_note: int, sound_path: str
    ) -> None:
        row = self._keybind_table.rowCount()
        self._keybind_table.insertRow(row)
        self._keybind_table.setItem(row, 0, QTableWidgetItem(key_char))
        self._keybind_table.setItem(row, 1, QTableWidgetItem(label))
        self._keybind_table.setItem(row, 2, QTableWidgetItem(str(midi_note)))
        self._keybind_table.setCellWidget(row, 3, _SoundPathCell(sound_path))

    def _add_keybind_row(self) -> None:
        self._append_keybind_row("", "", 60, "")
        self._keybind_table.selectRow(self._keybind_table.rowCount() - 1)

    def _remove_keybind_row(self) -> None:
        row = self._keybind_table.currentRow()
        if row >= 0:
            self._keybind_table.removeRow(row)

    def _read_keybind_row(self, row: int) -> tuple[str, str, str, str]:
        k_item = self._keybind_table.item(row, 0)
        l_item = self._keybind_table.item(row, 1)
        n_item = self._keybind_table.item(row, 2)
        p_widget = self._keybind_table.cellWidget(row, 3)
        p_item = self._keybind_table.item(row, 3)

        if isinstance(p_widget, _SoundPathCell):
            sound_raw = p_widget.path_text()
        elif p_item is not None:
            sound_raw = p_item.text().strip()
        else:
            sound_raw = ""

        return (
            k_item.text().strip() if k_item else "",
            l_item.text().strip() if l_item else "",
            n_item.text().strip() if n_item else "60",
            sound_raw,
        )

    def _move_keybind_row(self, delta: int) -> None:
        row = self._keybind_table.currentRow()
        target = row + delta
        if row < 0 or target < 0 or target >= self._keybind_table.rowCount():
            return
        a_vals = self._read_keybind_row(row)
        b_vals = self._read_keybind_row(target)
        for r, vals in ((row, b_vals), (target, a_vals)):
            self._keybind_table.setItem(r, 0, QTableWidgetItem(vals[0]))
            self._keybind_table.setItem(r, 1, QTableWidgetItem(vals[1]))
            self._keybind_table.setItem(r, 2, QTableWidgetItem(vals[2]))
            self._keybind_table.setCellWidget(r, 3, _SoundPathCell(vals[3]))
        self._keybind_table.selectRow(target)

    def _append_marker_row(
        self, marker: str, color_hex: str, label: str, description: str
    ) -> None:
        row = self._marker_table.rowCount()
        self._marker_table.insertRow(row)
        self._marker_table.setItem(row, 0, QTableWidgetItem(marker))
        self._marker_table.setCellWidget(row, 1, _ColorButton(color_hex))
        self._marker_table.setItem(row, 2, QTableWidgetItem(label))
        self._marker_table.setItem(row, 3, QTableWidgetItem(description))

    def _add_marker_row(self) -> None:
        self._append_marker_row("★", "#9333ea", "紫字", "新規ルール")
        self._marker_table.selectRow(self._marker_table.rowCount() - 1)

    def _remove_marker_row(self) -> None:
        row = self._marker_table.currentRow()
        if row >= 0:
            self._marker_table.removeRow(row)

    def _move_marker_row(self, delta: int) -> None:
        row = self._marker_table.currentRow()
        target = row + delta
        if row < 0 or target < 0 or target >= self._marker_table.rowCount():
            return

        def _read_row(r: int) -> tuple[str, str, str, str]:
            m_item = self._marker_table.item(r, 0)
            c_btn = self._marker_table.cellWidget(r, 1)
            l_item = self._marker_table.item(r, 2)
            d_item = self._marker_table.item(r, 3)
            return (
                m_item.text() if m_item else "",
                c_btn.color_hex() if isinstance(c_btn, _ColorButton) else "#1a73e8",
                l_item.text() if l_item else "",
                d_item.text() if d_item else "",
            )

        a_vals = _read_row(row)
        b_vals = _read_row(target)
        for r, vals in ((row, b_vals), (target, a_vals)):
            self._marker_table.setItem(r, 0, QTableWidgetItem(vals[0]))
            self._marker_table.setCellWidget(r, 1, _ColorButton(vals[1]))
            self._marker_table.setItem(r, 2, QTableWidgetItem(vals[2]))
            self._marker_table.setItem(r, 3, QTableWidgetItem(vals[3]))
        self._marker_table.selectRow(target)

    def build_settings(self) -> AppSettings:
        """現在のフォーム入力から AppSettings を構築する（不正時は ValueError）"""
        export_raw = self._export_root_edit.text().strip()
        if not export_raw:
            raise ValueError("成果物ルート (export/) を入力してください。")

        # キーバインド検証
        mappings: list[tuple[str, CallEvent]] = []
        seen_keys: set[str] = set()
        for row in range(self._keybind_table.rowCount()):
            key_char, label, note_raw, sound_raw = self._read_keybind_row(row)

            if not key_char and not label:
                continue
            if not key_char or not label:
                raise ValueError(
                    f"キーバインド {row + 1} 行目: キーとコール表示名の両方を入力してください。"
                )
            if key_char in seen_keys:
                raise ValueError(f"キー '{key_char}' が重複しています。")
            seen_keys.add(key_char)

            try:
                midi_note = int(note_raw)
            except ValueError as exc:
                raise ValueError(
                    f"キーバインド {row + 1} 行目: MIDIノートは整数で入力してください。"
                ) from exc
            if not (0 <= midi_note <= 127):
                raise ValueError(
                    f"キーバインド {row + 1} 行目: MIDIノートは 0〜127 の範囲で指定してください。"
                )
            mappings.append((key_char, CallEvent(label, midi_note, Path(sound_raw))))

        # マーカールール検証
        rules: list[MarkerRule] = []
        seen_markers: set[str] = set()
        for row in range(self._marker_table.rowCount()):
            m_item = self._marker_table.item(row, 0)
            c_btn = self._marker_table.cellWidget(row, 1)
            l_item = self._marker_table.item(row, 2)
            d_item = self._marker_table.item(row, 3)

            marker = m_item.text().strip() if m_item else ""
            color_hex = (
                c_btn.color_hex() if isinstance(c_btn, _ColorButton) else "#1a73e8"
            )
            label = l_item.text().strip() if l_item else ""
            desc = d_item.text().strip() if d_item else ""

            if not marker:
                continue
            if marker in seen_markers:
                raise ValueError(f"マーカー記号 '{marker}' が重複しています。")
            seen_markers.add(marker)
            rules.append(
                MarkerRule(
                    marker=marker,
                    color=color_hex,
                    label=label,
                    description=desc,
                )
            )

        render_config = replace(
            self._settings.render_config,
            lyrics_color=self._color_buttons["lyrics_color"].color_hex(),
            call_color=self._color_buttons["call_color"].color_hex(),
            title_color=self._color_buttons["title_color"].color_hex(),
            card_bg_color=self._color_buttons["card_bg_color"].color_hex(),
            body_bg_color=self._color_buttons["body_bg_color"].color_hex(),
            border_color=self._color_buttons["border_color"].color_hex(),
            legend_desc_color=self._color_buttons["legend_desc_color"].color_hex(),
            marker_rules=tuple(rules),
            card_max_width=f"{self._card_width_spin.value()}px",
            title_font_size=f"{self._title_size_spin.value()}px",
            line_font_size=f"{self._line_size_spin.value()}px",
            line_height=float(self._line_height_spin.value()),
            emoji_font_chars=normalize_emoji_font_chars(
                self._emoji_font_chars_edit.text()
            ),
        )

        return AppSettings(
            export_root=Path(export_raw),
            default_bpm=float(self._bpm_spin.value()),
            default_meter=self._meter_edit.text().strip() or "4/4",
            default_offset_ms=self._offset_spin.value(),
            default_chars_per_beat=self._cpb_spin.value(),
            resolution=self._resolution_spin.value(),
            scale_factor=float(self._scale_spin.value()),
            profile=UserProfile(mappings),
            render_config=render_config,
        )

    def save_and_apply(self) -> bool:
        """入力値を検証して保存し、全タブへ反映する"""
        try:
            new_settings = self.build_settings()
            self._config_store.save(new_settings)
        except (ValueError, OSError) as e:
            QMessageBox.warning(self, "設定エラー", str(e))
            return False

        self._settings = new_settings
        self.settings_saved.emit(new_settings)
        self.status_message.emit("設定を保存して各画面へ反映しました。")
        return True

    def reset_to_defaults(self) -> None:
        """既定の AppSettings へ戻して保存・反映する"""
        defaults = self._config_store.reset()
        self.load_settings(defaults)
        self.settings_saved.emit(defaults)
        self.status_message.emit("設定を既定値にリセットしました。")
