from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from call_generator.core.song_project import (
    SONG_METADATA_FILENAME,
    SongProject,
    SongRepository,
)
from call_generator.type.html_rendar_config import RenderConfig


def test_create_and_list_songs_uses_standard_naming(tmp_path: Path) -> None:
    repo = SongRepository(export_root=tmp_path)

    # song.json が無い作業用フォルダは list_songs で無視される
    (tmp_path / "test").mkdir()
    (tmp_path / "test" / "memo.txt").write_text("ignored", encoding="utf-8")

    project = repo.create(
        "キラッ！満開スマイル",
        bpm=172.0,
        initial_lyrics="1行目の歌詞\n2行目の歌詞\n",
    )

    assert project.directory == tmp_path / "キラッ！満開スマイル"
    assert project.metadata_path.name == SONG_METADATA_FILENAME
    assert project.lyrics_path.name == "キラッ！満開スマイル.txt"
    assert project.lrc_path.name == "キラッ！満開スマイル.lrc"
    assert project.call_guide_path.name == "キラッ！満開スマイル_guided.txt"
    assert project.midi_path.name == "キラッ！満開スマイル.mid"
    assert project.html_path.name == "キラッ！満開スマイル.html"
    assert project.png_path.name == "キラッ！満開スマイル.png"
    assert project.has_lyrics is True
    assert project.has_lrc is False
    assert project.has_call_guide is False
    assert project.has_png is False

    songs = repo.list_songs()
    assert len(songs) == 1
    assert songs[0].metadata.title == "キラッ！満開スマイル"
    assert songs[0].metadata.bpm == 172.0


def test_open_without_song_json_raises(tmp_path: Path) -> None:
    empty_dir = tmp_path / "unmanaged"
    empty_dir.mkdir()
    with pytest.raises(FileNotFoundError):
        SongProject.open(empty_dir)


def test_apply_render_overrides(tmp_path: Path) -> None:
    repo = SongRepository(export_root=tmp_path)
    project = repo.create("Star!!")
    project.metadata.card_max_width = "620px"
    project.metadata.title_font_size = "20px"
    project.save_metadata()

    saved_json = project.metadata_path.read_text(encoding="utf-8")
    assert '"card_max_width": "620px"' in saved_json
    assert '"title_font_size": "20px"' in saved_json

    reopened = repo.get("Star!!")
    overridden = reopened.apply_render_overrides(RenderConfig())
    assert overridden.card_max_width == "620px"
    assert overridden.title_font_size == "20px"
    assert overridden.lyrics_color == RenderConfig().lyrics_color


def test_open_invalid_song_json_raises_validation_error(tmp_path: Path) -> None:
    bad_dir = tmp_path / "broken"
    bad_dir.mkdir()
    (bad_dir / SONG_METADATA_FILENAME).write_text(
        '{"title": "Broken", "bpm": "not-a-number"}', encoding="utf-8"
    )
    with pytest.raises(ValidationError):
        SongProject.open(bad_dir)
