from __future__ import annotations

import errno
import re
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QResizeEvent
from PySide6.QtWebEngineCore import QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from call_generator.core.emoji_font import EmojiFontPolicy
from call_generator.core.song_project import SongProject, sanitize_song_name
from call_generator.gui.emoji_font_adapter import path_to_base_url
from call_generator.gui.qt_renderer import QtWebEngineRenderer
from call_generator.gui.widgets.code_editor import CallGuideEditor
from call_generator.gui.widgets.song_sidebar import open_in_file_manager
from call_generator.guide_txt_formatter import GuideTxtFormatter
from call_generator.type.html_rendar_config import RenderConfig
from call_generator.util.fname_resolver import FnameResolver

_PX_VALUE_PATTERN = re.compile(r"(\d+)")


def _parse_px(value: str, fallback: int) -> int:
    match = _PX_VALUE_PATTERN.search(value)
    return int(match.group(1)) if match else fallback


class EditorPreviewView(QWidget):
    """Tab 3: コール表テキスト編集 + リアルタイムHTMLプレビュー + PNG/HTML出力画面"""

    status_message = Signal(str)
    artifacts_updated = Signal()

    def __init__(
        self,
        render_config: RenderConfig | None = None,
        scale_factor: float = 1.5,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._base_config = render_config or RenderConfig()
        self._scale_factor = scale_factor
        self._project: SongProject | None = None
        self._standalone_path: Path | None = None
        self._is_dirty = False
        self._saved_scroll_y = 0
        self._preview_loaded = False
        self._preview_revision = 0

        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(120)
        self._preview_timer.timeout.connect(self.update_preview)

        self._build_ui()
        self.update_preview()

    @property
    def is_dirty(self) -> bool:
        return self._is_dirty

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        # --- 上段: 入力・レイアウト設定（左上） / 保存・出力（右上） ---
        top_bar = QHBoxLayout()
        top_bar.setSpacing(8)

        open_btn = QPushButton("単体txtを開く")
        open_btn.clicked.connect(self.open_standalone_dialog)
        top_bar.addWidget(open_btn)

        top_bar.addWidget(QLabel("タイトル:"))
        self._title_edit = QLineEdit()
        self._title_edit.setPlaceholderText("曲タイトル（PNG内の見出しになります）")
        self._title_edit.textChanged.connect(self._on_controls_changed)
        top_bar.addWidget(self._title_edit, stretch=1)

        top_bar.addWidget(QLabel("カード幅:"))
        self._width_spin = QSpinBox()
        self._width_spin.setRange(300, 1400)
        self._width_spin.setSingleStep(10)
        self._width_spin.setSuffix(" px")
        self._width_spin.setValue(_parse_px(self._base_config.card_max_width, 500))
        self._width_spin.valueChanged.connect(self._on_controls_changed)
        top_bar.addWidget(self._width_spin)

        top_bar.addWidget(QLabel("見出し:"))
        self._title_size_spin = QSpinBox()
        self._title_size_spin.setRange(12, 48)
        self._title_size_spin.setSingleStep(1)
        self._title_size_spin.setSuffix(" px")
        self._title_size_spin.setValue(_parse_px(self._base_config.title_font_size, 24))
        self._title_size_spin.valueChanged.connect(self._on_controls_changed)
        top_bar.addWidget(self._title_size_spin)

        self._save_btn = QPushButton("保存")
        self._save_btn.clicked.connect(self.save_current_text)
        top_bar.addWidget(self._save_btn)

        html_btn = QPushButton("HTML出力")
        html_btn.clicked.connect(self.export_html)
        top_bar.addWidget(html_btn)

        self._png_btn = QPushButton("PNG出力")
        self._png_btn.setStyleSheet(
            "QPushButton { background-color: #1a73e8; color: white; font-weight: 700; "
            "padding: 4px 12px; border-radius: 4px; }"
            "QPushButton:hover { background-color: #1557b0; }"
            "QPushButton:disabled { background-color: #94a3b8; }"
        )
        self._png_btn.clicked.connect(self.export_png)
        top_bar.addWidget(self._png_btn)

        root.addLayout(top_bar)

        # エディタを先に初期化（ツールバーのシグナル接続から型安全に参照するため）
        self._editor = CallGuideEditor(config=self._base_config)
        self._editor.setPlaceholderText(
            "ここにコール表テキストを入力・編集すると、右側にリアルタイムでプレビューが表示されます。\n\n"
            "例:\n"
            "響き合う 願いが今、目醒めてく\n"
            "　　　　　　　　　　　　(fufuu!)☆\n"
        )
        self._editor.textChanged.connect(self._on_text_changed)

        # --- 2段目: 編集補助ツールバー（マーカー・行頭位置合わせ） ---
        helper_bar = QHBoxLayout()
        helper_bar.setSpacing(6)
        helper_bar.addWidget(QLabel("マーカー挿入:"))

        self._marker_btn_layout = QHBoxLayout()
        self._marker_btn_layout.setContentsMargins(0, 0, 0, 0)
        self._marker_btn_layout.setSpacing(6)
        helper_bar.addLayout(self._marker_btn_layout)
        self._rebuild_marker_buttons()

        helper_bar.addSpacing(8)
        helper_bar.addWidget(QLabel("位置合わせ:"))

        mask_btn = QPushButton("歌詞行頭空白")
        mask_btn.setToolTip("歌詞行の先頭に不可視インデント用の空白文字 '_' を追加")
        mask_btn.clicked.connect(lambda: self._editor.prepend_to_current_line("_"))
        helper_bar.addWidget(mask_btn)

        star_btn = QPushButton("コール行頭空白除去")
        star_btn.setToolTip("コール行の先頭に左詰め用の '*' を追加")
        star_btn.clicked.connect(lambda: self._editor.prepend_to_current_line("*"))
        helper_bar.addWidget(star_btn)

        helper_bar.addStretch(1)

        self._target_label = QLabel("対象: 未選択（自由に試書き・単体txt読み込み可能）")
        self._target_label.setStyleSheet("color: #64748b; font-size: 11px;")
        helper_bar.addWidget(self._target_label)

        root.addLayout(helper_bar)

        # --- 中央: 左右 2 ペイン（エディタ & リアルタイムプレビュー） ---
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self._editor)

        self._preview = QWebEngineView()
        preview_settings = self._preview.settings()
        preview_settings.setAttribute(
            QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True
        )
        preview_settings.setAttribute(
            QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, True
        )
        self._preview.loadFinished.connect(self._on_preview_load_finished)
        splitter.addWidget(self._preview)
        splitter.splitterMoved.connect(lambda _pos, _idx: self._update_preview_zoom())

        splitter.setSizes([520, 560])
        root.addWidget(splitter, stretch=1)

    def _rebuild_marker_buttons(self) -> None:
        while self._marker_btn_layout.count():
            item = self._marker_btn_layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()

        for rule in self._base_config.marker_rules:
            caption = (
                f"{rule.marker} {rule.description}" if rule.description else rule.marker
            )
            btn = QPushButton(caption)
            btn.setStyleSheet(f"color: {rule.color}; font-weight: 600;")
            btn.clicked.connect(
                lambda _checked=False, m=rule.marker: self._editor.insert_text_at_cursor(
                    m
                )
            )
            self._marker_btn_layout.addWidget(btn)

    def apply_settings(
        self,
        render_config: RenderConfig,
        scale_factor: float,
    ) -> None:
        """設定画面の変更（配色・マーカールール・出力スケール）を即時反映する"""
        self._base_config = render_config
        self._scale_factor = scale_factor
        self._editor.set_render_config(render_config)
        self._rebuild_marker_buttons()
        if self._project is None:
            for w in (self._width_spin, self._title_size_spin):
                w.blockSignals(True)
            self._width_spin.setValue(_parse_px(render_config.card_max_width, 500))
            self._title_size_spin.setValue(_parse_px(render_config.title_font_size, 24))
            for w in (self._width_spin, self._title_size_spin):
                w.blockSignals(False)
        self.update_preview()

    def _effective_render_config(self) -> RenderConfig:
        return replace(
            self._base_config,
            card_max_width=f"{self._width_spin.value()}px",
            title_font_size=f"{self._title_size_spin.value()}px",
        )

    def _effective_title(self) -> str:
        typed = self._title_edit.text().strip()
        if typed:
            return typed
        if self._project is not None:
            return self._project.metadata.title
        if self._standalone_path is not None:
            return FnameResolver.extract_title(self._standalone_path.stem)
        return "無題のコール表"

    def _update_target_label(self) -> None:
        dirty_mark = " *" if self._is_dirty else ""
        if self._project is not None:
            self._target_label.setText(
                f"プロジェクト: {self._project.call_guide_path.name}{dirty_mark}"
            )
        elif self._standalone_path is not None:
            self._target_label.setText(
                f"単体ファイル: {self._standalone_path.name}{dirty_mark}"
            )
        else:
            self._target_label.setText(f"未保存バッファ{dirty_mark}")

    def _on_text_changed(self) -> None:
        self._is_dirty = True
        self._update_target_label()
        self._preview_timer.start()

    def _on_controls_changed(self) -> None:
        self._is_dirty = True
        self._update_target_label()
        self._preview_timer.start()

    def _on_preview_load_finished(self, ok: bool) -> None:
        self._preview_loaded = ok
        self._update_preview_zoom()
        if ok and self._saved_scroll_y > 0:
            self._preview.page().runJavaScript(
                f"window.scrollTo(0, {self._saved_scroll_y});", 0
            )

    def _update_preview_zoom(self) -> None:
        """カード幅が右ペイン幅を超える場合、全体が見えるよう自動フィット縮小する"""
        preview_w = self._preview.width()
        if preview_w <= 0:
            return
        card_w = self._width_spin.value()
        # body 左右 padding (16px * 2) + スクロールバー余白を考慮
        needed_w = card_w + 56
        zoom = min(1.0, max(0.35, preview_w / needed_w))
        self._preview.setZoomFactor(zoom)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._update_preview_zoom()

    def _local_emoji_font_policy(self, cfg: RenderConfig) -> EmojiFontPolicy:
        return EmojiFontPolicy.from_render_config(cfg, prefer_local=True)

    def _build_preview_html(self) -> str:
        """プレビュー用に指定カード幅を厳密固定した HTML を生成する"""
        cfg = self._effective_render_config()
        formatter = GuideTxtFormatter(
            config=cfg,
            emoji_font_policy=self._local_emoji_font_policy(cfg),
        )
        html_content = formatter.build_html_from_text(
            self._editor.toPlainText(),
            title=self._effective_title(),
        )
        card_w = self._width_spin.value()
        # 右ペイン幅に潰されず指定ピクセル幅どおりの改行を再現するためのプレビュー補強CSS
        preview_override = (
            "<style>"
            "body { min-width: max-content; } "
            f".card {{ width: {card_w}px !important; max-width: {card_w}px !important; "
            "min-width: auto !important; flex-shrink: 0 !important; }"
            "</style>"
        )
        return html_content.replace("</head>", f"{preview_override}\n</head>", 1)

    def update_preview(self) -> None:
        """現在のテキスト・設定から HTML を生成して右ペインへ即時反映する"""
        cfg = self._effective_render_config()
        policy = self._local_emoji_font_policy(cfg)
        html_content = self._build_preview_html()
        base_url = path_to_base_url(policy.local_base_dir)
        self._preview_revision += 1
        rev = self._preview_revision
        self._update_preview_zoom()

        if not self._preview_loaded:
            self._preview.setHtml(html_content, base_url)
            return

        def _capture_and_set(scroll_y: object) -> None:
            if rev != self._preview_revision:
                return
            if isinstance(scroll_y, (int, float)):
                self._saved_scroll_y = int(scroll_y)
            self._preview.setHtml(html_content, base_url)

        self._preview.page().runJavaScript("window.scrollY || 0;", 0, _capture_and_set)

    def confirm_discard_if_dirty(self) -> bool:
        """未保存の変更がある場合に確認ダイアログを出す（続行可なら True）"""
        if not self._is_dirty:
            return True
        reply = QMessageBox.question(
            self,
            "未保存の変更",
            "現在のテキストに未保存の変更があります。保存してから切り替えますか？",
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if reply == QMessageBox.StandardButton.Save:
            return self.save_current_text()
        return reply == QMessageBox.StandardButton.Discard

    def load_project(self, project: SongProject, *, force: bool = False) -> None:
        """選択された SongProject のコール表テキストと曲設定を読み込む"""
        if (
            not force
            and self._project is not None
            and self._project.directory == project.directory
        ):
            return
        if not self.confirm_discard_if_dirty():
            return

        self._project = project
        self._standalone_path = None

        effective_cfg = project.apply_render_overrides(self._base_config)
        self._set_inputs_silently(
            title=project.metadata.title,
            width_px=_parse_px(effective_cfg.card_max_width, 500),
            title_size_px=_parse_px(effective_cfg.title_font_size, 24),
            text=(
                project.call_guide_path.read_text(encoding="utf-8-sig")
                if project.has_call_guide
                else (
                    project.lyrics_path.read_text(encoding="utf-8-sig")
                    if project.has_lyrics
                    else ""
                )
            ),
        )
        self._is_dirty = False
        self._saved_scroll_y = 0
        self._update_target_label()
        self.update_preview()
        self.status_message.emit(f"楽曲を読み込みました: {project.metadata.title}")

    def load_standalone_file(self, path: Path) -> None:
        """プロジェクト外の単体 .txt ファイルを読み込む"""
        if not path.exists():
            QMessageBox.warning(self, "読み込みエラー", f"ファイルが存在しません: {path}")
            return
        if not self.confirm_discard_if_dirty():
            return

        self._project = None
        self._standalone_path = path
        self._set_inputs_silently(
            title=FnameResolver.extract_title(path.stem),
            width_px=_parse_px(self._base_config.card_max_width, 500),
            title_size_px=_parse_px(self._base_config.title_font_size, 24),
            text=path.read_text(encoding="utf-8-sig"),
        )
        self._is_dirty = False
        self._saved_scroll_y = 0
        self._update_target_label()
        self.update_preview()
        self.status_message.emit(f"ファイルを読み込みました: {path}")

    def open_standalone_dialog(self) -> None:
        path_str, _ = QFileDialog.getOpenFileName(
            self, "コール表テキストを開く", "", "Text Files (*.txt);;All Files (*)"
        )
        if path_str:
            self.load_standalone_file(Path(path_str))

    def _set_inputs_silently(
        self,
        *,
        title: str,
        width_px: int,
        title_size_px: int,
        text: str,
    ) -> None:
        for widget in (self._title_edit, self._width_spin, self._title_size_spin, self._editor):
            widget.blockSignals(True)
        self._title_edit.setText(title)
        self._width_spin.setValue(width_px)
        self._title_size_spin.setValue(title_size_px)
        self._editor.setPlainText(text)
        for widget in (self._title_edit, self._width_spin, self._title_size_spin, self._editor):
            widget.blockSignals(False)

    def _sync_project_metadata(self) -> None:
        if self._project is None:
            return
        default_w = _parse_px(self._base_config.card_max_width, 500)
        default_ts = _parse_px(self._base_config.title_font_size, 24)
        cur_w = self._width_spin.value()
        cur_ts = self._title_size_spin.value()

        self._project.metadata.title = self._effective_title()
        self._project.metadata.card_max_width = (
            f"{cur_w}px" if cur_w != default_w else None
        )
        self._project.metadata.title_font_size = (
            f"{cur_ts}px" if cur_ts != default_ts else None
        )
        self._project.save_metadata()

    def save_current_text(self) -> bool:
        """現在のコール表テキスト（およびプロジェクト時は song.json）を上書き保存する"""
        text = self._editor.toPlainText()
        try:
            if self._project is not None:
                self._project.call_guide_path.parent.mkdir(parents=True, exist_ok=True)
                self._project.call_guide_path.write_text(text, encoding="utf-8")
                self._sync_project_metadata()
                saved_path = self._project.call_guide_path
            else:
                target = self._standalone_path
                if target is None:
                    suggested = f"{sanitize_song_name(self._effective_title())}_guided.txt"
                    chosen, _ = QFileDialog.getSaveFileName(
                        self,
                        "コール表テキストを保存",
                        suggested,
                        "Text Files (*.txt);;All Files (*)",
                    )
                    if not chosen:
                        return False
                    target = Path(chosen)
                    self._standalone_path = target
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text, encoding="utf-8")
                saved_path = target
        except OSError as e:
            QMessageBox.warning(self, "保存エラー", f"保存に失敗しました:\n{e}")
            return False

        self._is_dirty = False
        self._update_target_label()
        self.artifacts_updated.emit()
        self.status_message.emit(f"保存しました: {saved_path}")
        return True

    def _resolve_export_path(self, suffix: str) -> Path | None:
        if self._project is not None:
            return self._project.png_path if suffix == ".png" else self._project.html_path
        if self._standalone_path is not None:
            stem = (
                sanitize_song_name(self._effective_title())
                if suffix == ".png"
                else self._standalone_path.stem
            )
            return (self._standalone_path.parent / stem).with_suffix(suffix)

        suggested = f"{sanitize_song_name(self._effective_title())}{suffix}"
        filter_str = (
            "PNG Image (*.png)" if suffix == ".png" else "HTML File (*.html)"
        )
        chosen, _ = QFileDialog.getSaveFileName(
            self, f"{suffix.upper()} の保存先を選択", suggested, filter_str
        )
        return Path(chosen) if chosen else None

    def export_html(self) -> None:
        out_path = self._resolve_export_path(".html")
        if out_path is None:
            return

        formatter = GuideTxtFormatter(config=self._effective_render_config())
        html_content = formatter.build_html_from_text(
            self._editor.toPlainText(),
            title=self._effective_title(),
        )
        try:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(html_content, encoding="utf-8")
            self._sync_project_metadata()
        except OSError as e:
            QMessageBox.warning(self, "HTML出力エラー", str(e))
            return

        self.status_message.emit(f"HTMLを出力しました: {out_path}")

    def export_png(self) -> None:
        out_path = self._resolve_export_path(".png")
        if out_path is None:
            return

        self._png_btn.setEnabled(False)
        self.status_message.emit("PNG をレンダリング中...")
        QApplication.processEvents()

        try:
            cfg = self._effective_render_config()
            policy = self._local_emoji_font_policy(cfg)
            renderer = QtWebEngineRenderer(
                scale_factor=self._scale_factor,
                base_dir=policy.local_base_dir,
            )
            formatter = GuideTxtFormatter(
                config=cfg,
                renderer=renderer,
                emoji_font_policy=policy,
            )
            formatter.render_png_from_text(
                self._editor.toPlainText(),
                title=self._effective_title(),
                out_file=out_path,
            )
            self._sync_project_metadata()
        except (PermissionError, OSError) as e:
            if e.errno in (errno.EINVAL, errno.EACCES):
                QMessageBox.warning(
                    self,
                    "ファイルロックエラー",
                    f"出力先ファイル '{out_path.name}' が他のプログラム（画像ビューア等）で"
                    "開かれているため書き込めません。\n閉じてから再実行してください。",
                )
            else:
                QMessageBox.warning(self, "PNG出力エラー", f"保存に失敗しました:\n{e}")
            self.status_message.emit("PNG 出力に失敗しました。")
            return
        except RuntimeError as e:
            QMessageBox.warning(self, "レンダリングエラー", str(e))
            self.status_message.emit("PNG 出力に失敗しました。")
            return
        finally:
            self._png_btn.setEnabled(True)

        self.artifacts_updated.emit()
        self.status_message.emit(f"PNGを出力しました: {out_path}")

    def open_output_folder(self) -> None:
        if self._project is not None:
            open_in_file_manager(self._project.directory)
        elif self._standalone_path is not None:
            open_in_file_manager(self._standalone_path.parent)
