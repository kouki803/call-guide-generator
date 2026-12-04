from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from pathvalidate import sanitize_filename
from pydantic import TypeAdapter

from call_generator.core.paths import get_default_export_root
from call_generator.type.html_rendar_config import RenderConfig

SONG_METADATA_FILENAME = "song.json"
SONG_SCHEMA_VERSION = 1


def sanitize_song_name(name: str) -> str:
    """ファイル名・ディレクトリ名として安全な曲名へサニタイズする"""
    cleaned = sanitize_filename(name.strip())
    if not cleaned:
        raise ValueError("曲名が空、またはファイル名として使用できない文字のみです。")
    return cleaned


@dataclass
class SongFiles:
    """楽曲ディレクトリ内の各成果物ファイル名（ディレクトリからの相対名）"""

    lyrics: str
    lrc: str
    call_guide: str
    midi: str
    html: str
    png: str

    @classmethod
    def for_song_name(cls, safe_name: str) -> SongFiles:
        """標準命名規約に基づくファイル名セットを生成する"""
        return cls(
            lyrics=f"{safe_name}.txt",
            lrc=f"{safe_name}.lrc",
            call_guide=f"{safe_name}_guided.txt",
            midi=f"{safe_name}.mid",
            html=f"{safe_name}.html",
            png=f"{safe_name}.png",
        )


@dataclass
class SongMetadata:
    """export/{曲名}/song.json に対応する楽曲メタデータ"""

    title: str
    files: SongFiles
    bpm: float = 120.0
    meter: str = "4/4"
    offset_ms: int = -30
    chars_per_beat: int = 1
    card_max_width: str | None = None
    title_font_size: str | None = None
    created_at: str = ""
    updated_at: str = ""
    schema_version: int = SONG_SCHEMA_VERSION

    def __post_init__(self) -> None:
        now_iso = datetime.now().astimezone().isoformat(timespec="seconds")
        if not self.created_at:
            self.created_at = now_iso
        if not self.updated_at:
            self.updated_at = self.created_at


_SONG_METADATA_ADAPTER = TypeAdapter(SongMetadata)


class SongProject:
    """1 楽曲ディレクトリ（song.json 前提）を表すドメインモデル"""

    def __init__(self, directory: Path, metadata: SongMetadata) -> None:
        self.directory = directory
        self.metadata = metadata

    @property
    def metadata_path(self) -> Path:
        return self.directory / SONG_METADATA_FILENAME

    @property
    def lyrics_path(self) -> Path:
        return self.directory / self.metadata.files.lyrics

    @property
    def lrc_path(self) -> Path:
        return self.directory / self.metadata.files.lrc

    @property
    def call_guide_path(self) -> Path:
        return self.directory / self.metadata.files.call_guide

    @property
    def midi_path(self) -> Path:
        return self.directory / self.metadata.files.midi

    @property
    def html_path(self) -> Path:
        return self.directory / self.metadata.files.html

    @property
    def png_path(self) -> Path:
        return self.directory / self.metadata.files.png

    @property
    def has_lyrics(self) -> bool:
        return self.lyrics_path.exists()

    @property
    def has_lrc(self) -> bool:
        return self.lrc_path.exists()

    @property
    def has_call_guide(self) -> bool:
        return self.call_guide_path.exists()

    @property
    def has_midi(self) -> bool:
        return self.midi_path.exists()

    @property
    def has_png(self) -> bool:
        return self.png_path.exists()

    def save_metadata(self, now: datetime | None = None) -> Path:
        """updated_at を更新して song.json を上書き保存する"""
        current = now or datetime.now().astimezone()
        self.metadata.updated_at = current.isoformat(timespec="seconds")
        self.directory.mkdir(parents=True, exist_ok=True)
        serialized = _SONG_METADATA_ADAPTER.dump_json(
            self.metadata, indent=2, exclude_none=True
        ).decode("utf-8")
        self.metadata_path.write_text(serialized + "\n", encoding="utf-8")
        return self.metadata_path

    def apply_render_overrides(self, base_config: RenderConfig) -> RenderConfig:
        """曲固有のレイアウト設定（card_max_width / title_font_size）を RenderConfig に適用する"""
        config = base_config
        if self.metadata.card_max_width is not None:
            config = replace(config, card_max_width=self.metadata.card_max_width)
        if self.metadata.title_font_size is not None:
            config = replace(config, title_font_size=self.metadata.title_font_size)
        return config

    @classmethod
    def open(cls, directory: Path) -> SongProject:
        """song.json を持つ楽曲ディレクトリを開く"""
        meta_path = directory / SONG_METADATA_FILENAME
        if not meta_path.exists():
            raise FileNotFoundError(f"song.json が見つかりません: {meta_path}")
        metadata = _SONG_METADATA_ADAPTER.validate_json(meta_path.read_bytes())
        return cls(directory=directory, metadata=metadata)


class SongRepository:
    """export/ 配下の楽曲ディレクトリ（song.json を持つもの）を管理するリポジトリ"""

    def __init__(self, export_root: Path | None = None) -> None:
        self.export_root = export_root or get_default_export_root()

    def list_songs(self) -> list[SongProject]:
        """export_root 直下の song.json を持つ楽曲プロジェクト一覧を返す"""
        if not self.export_root.exists():
            return []

        projects: list[SongProject] = []
        for entry in sorted(self.export_root.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_dir():
                continue
            if not (entry / SONG_METADATA_FILENAME).exists():
                continue
            projects.append(SongProject.open(entry))
        return projects

    def get(self, name_or_dir: str | Path) -> SongProject:
        """曲ディレクトリ名またはパスから SongProject を取得する"""
        candidate = Path(name_or_dir)
        if candidate.is_dir() and (candidate / SONG_METADATA_FILENAME).exists():
            return SongProject.open(candidate)

        safe_name = sanitize_song_name(str(name_or_dir))
        return SongProject.open(self.export_root / safe_name)

    def create(
        self,
        title: str,
        *,
        bpm: float = 120.0,
        meter: str = "4/4",
        offset_ms: int = -30,
        chars_per_beat: int = 1,
        dir_name: str | None = None,
        initial_lyrics: str | None = None,
        exist_ok: bool = False,
    ) -> SongProject:
        """新規楽曲ディレクトリと song.json を作成する"""
        safe_name = sanitize_song_name(dir_name or title)
        song_dir = self.export_root / safe_name
        meta_path = song_dir / SONG_METADATA_FILENAME

        if meta_path.exists():
            if exist_ok:
                return SongProject.open(song_dir)
            raise FileExistsError(f"楽曲プロジェクトは既に存在します: {song_dir}")

        metadata = SongMetadata(
            title=title.strip() or safe_name,
            files=SongFiles.for_song_name(safe_name),
            bpm=bpm,
            meter=meter,
            offset_ms=offset_ms,
            chars_per_beat=chars_per_beat,
        )
        project = SongProject(directory=song_dir, metadata=metadata)
        project.save_metadata()

        if initial_lyrics is not None:
            project.lyrics_path.write_text(initial_lyrics, encoding="utf-8")

        return project
