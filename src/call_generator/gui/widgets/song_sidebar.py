from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from call_generator.core.song_project import SongProject, SongRepository


def open_in_file_manager(path: Path) -> None:
    """OS のファイルマネージャ（Windows ではエクスプローラ）でフォルダを開く"""
    target = path if path.is_dir() else path.parent
    target.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        os.startfile(str(target))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(target)])
    else:
        subprocess.Popen(["xdg-open", str(target)])


class NewSongDialog(QDialog):
    """新規楽曲プロジェクト作成ダイアログ"""

    def __init__(self, default_bpm: float = 120.0, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("新規楽曲プロジェクト作成")
        self.setMinimumWidth(400)

        self.title_edit = QLineEdit()
        self.title_edit.setPlaceholderText("例: キラッ！満開スマイル")

        self.bpm_spin = QDoubleSpinBox()
        self.bpm_spin.setRange(30.0, 350.0)
        self.bpm_spin.setDecimals(1)
        self.bpm_spin.setValue(default_bpm)

        self.lyrics_path_edit = QLineEdit()
        self.lyrics_path_edit.setPlaceholderText("省略可（タイムスタンプ無し歌詞 .txt）")
        browse_btn = QPushButton("参照...")
        browse_btn.clicked.connect(self._browse_lyrics)

        lyrics_row = QHBoxLayout()
        lyrics_row.addWidget(self.lyrics_path_edit)
        lyrics_row.addWidget(browse_btn)

        form = QFormLayout()
        form.addRow("曲タイトル:", self.title_edit)
        form.addRow("BPM:", self.bpm_spin)
        form.addRow("初期歌詞(.txt):", lyrics_row)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)

    def _browse_lyrics(self) -> None:
        path_str, _ = QFileDialog.getOpenFileName(
            self, "初期歌詞ファイルを選択", "", "Text Files (*.txt);;All Files (*)"
        )
        if path_str:
            self.lyrics_path_edit.setText(path_str)
            if not self.title_edit.text().strip():
                self.title_edit.setText(Path(path_str).stem)

    def _on_accept(self) -> None:
        if not self.title_edit.text().strip():
            QMessageBox.warning(self, "入力エラー", "曲タイトルを入力してください。")
            return
        self.accept()

    def initial_lyrics_text(self) -> str | None:
        raw = self.lyrics_path_edit.text().strip()
        if not raw:
            return None
        path = Path(raw)
        if not path.exists():
            return None
        return path.read_text(encoding="utf-8-sig")


class SongSidebar(QWidget):
    """export/ 配下の楽曲プロジェクト一覧を表示・操作する左サイドバー"""

    song_selected = Signal(object)
    song_created = Signal(object)

    def __init__(
        self,
        repository: SongRepository,
        default_bpm: float = 120.0,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._repository = repository
        self._default_bpm = default_bpm
        self._projects: list[SongProject] = []

        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        header = QLabel("楽曲一覧 (export/)")
        header.setStyleSheet("font-weight: 700; font-size: 13px;")
        layout.addWidget(header)

        btn_row = QHBoxLayout()
        self._new_btn = QPushButton("＋ 新規楽曲")
        self._new_btn.clicked.connect(self.create_new_song)
        self._refresh_btn = QPushButton("更新")
        self._refresh_btn.setFixedWidth(56)
        self._refresh_btn.clicked.connect(self.refresh)
        btn_row.addWidget(self._new_btn)
        btn_row.addWidget(self._refresh_btn)
        layout.addLayout(btn_row)

        self._search_edit = QLineEdit()
        self._search_edit.setPlaceholderText("曲名で絞り込み...")
        self._search_edit.textChanged.connect(self._apply_filter)
        layout.addWidget(self._search_edit)

        self._list_widget = QListWidget()
        self._list_widget.currentItemChanged.connect(self._on_current_item_changed)
        layout.addWidget(self._list_widget, stretch=1)

        self._empty_hint = QLabel(
            "楽曲プロジェクトがありません。\n"
            "「＋ 新規楽曲」で作成するか、\n"
            "既存 export/ は uv run migrate_export --apply\n"
            "で取り込めます。"
        )
        self._empty_hint.setWordWrap(True)
        self._empty_hint.setStyleSheet("color: #64748b; font-size: 11px; padding: 4px;")
        layout.addWidget(self._empty_hint)

        self._open_dir_btn = QPushButton("フォルダをエクスプローラで開く")
        self._open_dir_btn.clicked.connect(self._open_selected_dir)
        layout.addWidget(self._open_dir_btn)

    @staticmethod
    def _format_item_label(project: SongProject) -> str:
        badges: list[str] = []
        if project.has_lrc:
            badges.append("LRC")
        if project.has_call_guide:
            badges.append("TXT")
        if project.has_png:
            badges.append("PNG")
        badge_str = f"  [{' '.join(badges)}]" if badges else ""
        return f"{project.metadata.title}{badge_str}"

    def set_repository(self, repository: SongRepository, default_bpm: float) -> None:
        """設定変更時に export_root リポジトリと既定 BPM を差し替えて一覧を再読込する"""
        self._repository = repository
        self._default_bpm = default_bpm
        self.refresh()

    def refresh(self, select_dir: Path | None = None) -> None:
        """export/ を再走査して一覧を更新する"""
        current_selected = select_dir
        if current_selected is None:
            current_proj = self.selected_project()
            if current_proj is not None:
                current_selected = current_proj.directory

        self._projects = self._repository.list_songs()
        self._empty_hint.setVisible(len(self._projects) == 0)
        self._populate_list(current_selected)

    def _populate_list(self, select_dir: Path | None = None) -> None:
        query = self._search_edit.text().strip().lower()
        self._list_widget.blockSignals(True)
        self._list_widget.clear()

        target_row = -1
        for project in self._projects:
            if query and query not in project.metadata.title.lower():
                continue
            item = QListWidgetItem(self._format_item_label(project))
            item.setData(Qt.ItemDataRole.UserRole, project)
            item.setToolTip(str(project.directory))
            self._list_widget.addItem(item)
            if select_dir is not None and project.directory == select_dir:
                target_row = self._list_widget.count() - 1

        if target_row >= 0:
            self._list_widget.setCurrentRow(target_row)
        self._list_widget.blockSignals(False)

    def _apply_filter(self) -> None:
        current_proj = self.selected_project()
        self._populate_list(current_proj.directory if current_proj else None)

    def selected_project(self) -> SongProject | None:
        item = self._list_widget.currentItem()
        if item is None:
            return None
        data = item.data(Qt.ItemDataRole.UserRole)
        return data if isinstance(data, SongProject) else None

    def _on_current_item_changed(
        self,
        current: QListWidgetItem | None,
        _previous: QListWidgetItem | None,
    ) -> None:
        if current is None:
            return
        project = current.data(Qt.ItemDataRole.UserRole)
        if isinstance(project, SongProject):
            self.song_selected.emit(project)

    def create_new_song(self) -> None:
        dialog = NewSongDialog(default_bpm=self._default_bpm, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        title = dialog.title_edit.text().strip()
        bpm = float(dialog.bpm_spin.value())
        try:
            lyrics_text = dialog.initial_lyrics_text()
            project = self._repository.create(
                title=title,
                bpm=bpm,
                initial_lyrics=lyrics_text,
            )
        except (ValueError, FileExistsError, OSError) as e:
            QMessageBox.warning(self, "作成エラー", str(e))
            return

        self.refresh(select_dir=project.directory)
        self.song_created.emit(project)
        self.song_selected.emit(project)

    def _open_selected_dir(self) -> None:
        project = self.selected_project()
        target = project.directory if project is not None else self._repository.export_root
        try:
            open_in_file_manager(target)
        except OSError as e:
            QMessageBox.warning(self, "フォルダを開けません", str(e))
