from __future__ import annotations

from pathlib import Path

from call_generator.core.song_project import SongRepository
from call_generator.tools.migrate_export import (
    execute_migration,
    plan_export_migration,
)


def _setup_legacy_export(export_root: Path) -> None:
    song_dir = export_root / "Star!!"
    song_dir.mkdir(parents=True)
    (song_dir / "star!!_timed_3_261009221912.txt").write_text(
        "歌詞1行目\n　　(fu)\n", encoding="utf-8"
    )
    (song_dir / "star!!_timed_3_261009221912.mid").write_bytes(b"MThd")
    (song_dir / "Star!!.png").write_bytes(b"\x89PNG")

    excluded_dir = export_root / "test"
    excluded_dir.mkdir()
    (excluded_dir / "debug.txt").write_text("debug", encoding="utf-8")


def test_migrate_export_dry_run_and_non_destructive_apply(tmp_path: Path) -> None:
    _setup_legacy_export(tmp_path)

    plans = plan_export_migration(tmp_path, exclude={"test"}, rename=False)
    assert len(plans) == 2

    # dry-run では書き込まれない
    dry_count = execute_migration(plans, apply=False)
    assert dry_count == 1
    assert not (tmp_path / "Star!!" / "song.json").exists()

    # apply で非破壊移行
    applied = execute_migration(plans, apply=True)
    assert applied == 1
    assert (tmp_path / "Star!!" / "song.json").exists()
    assert not (tmp_path / "test" / "song.json").exists()

    repo = SongRepository(export_root=tmp_path)
    songs = repo.list_songs()
    assert len(songs) == 1
    song = songs[0]
    assert song.metadata.title == "Star!!"
    assert song.call_guide_path.name == "star!!_timed_3_261009221912.txt"
    assert song.midi_path.name == "star!!_timed_3_261009221912.mid"
    assert song.png_path.name == "Star!!.png"


def test_migrate_export_with_rename_normalizes_filenames(tmp_path: Path) -> None:
    _setup_legacy_export(tmp_path)

    plans = plan_export_migration(tmp_path, exclude={"test"}, rename=True)
    execute_migration(plans, apply=True)

    repo = SongRepository(export_root=tmp_path)
    song = repo.get("Star!!")
    assert song.call_guide_path.name == "Star!!_guided.txt"
    assert song.call_guide_path.exists()
    assert song.midi_path.name == "Star!!.mid"
    assert song.midi_path.exists()
    assert song.png_path.name == "Star!!.png"
    assert song.png_path.exists()


def test_migrate_export_avoids_lyrics_collision_with_existing_guided_txt(
    tmp_path: Path,
) -> None:
    song_dir = tmp_path / "HOURGLASS"
    song_dir.mkdir()
    (song_dir / "HOURGLASS.txt").write_text("歌詞\n　　(fu)\n", encoding="utf-8")
    (song_dir / "HOURGLASS.png").write_bytes(b"\x89PNG")

    plans = plan_export_migration(tmp_path, rename=False)
    execute_migration(plans, apply=True)

    repo = SongRepository(export_root=tmp_path)
    song = repo.get("HOURGLASS")
    assert song.call_guide_path.name == "HOURGLASS.txt"
    assert song.lyrics_path.name != song.call_guide_path.name
