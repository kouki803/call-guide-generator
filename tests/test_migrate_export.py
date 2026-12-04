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

    dry_count = execute_migration(plans, apply=False)
    assert dry_count == 1
    assert not (tmp_path / "Star!!" / "song.json").exists()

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


def test_migrate_export_separates_raw_lrc_and_guided_by_filename(
    tmp_path: Path,
) -> None:
    song_dir = tmp_path / "Star!!"
    song_dir.mkdir()
    (song_dir / "star!!_raw.txt").write_text("歌詞A\n歌詞B\n", encoding="utf-8")
    (song_dir / "star!!_timed_3.lrc").write_text(
        "[00:01.00]歌詞A\n[00:05.00]歌詞B\n", encoding="utf-8"
    )
    (song_dir / "star!!_timed_3_261009221912.txt").write_text(
        "歌詞A\n　　(fu)\n歌詞B\n", encoding="utf-8"
    )
    (song_dir / "Star!!.png").write_bytes(b"\x89PNG")

    plans = plan_export_migration(tmp_path, rename=False)
    assert execute_migration(plans, apply=True) == 1

    repo = SongRepository(export_root=tmp_path)
    song = repo.get("Star!!")
    assert song.lyrics_path.name == "star!!_raw.txt"
    assert song.lrc_path.name == "star!!_timed_3.lrc"
    assert song.call_guide_path.name == "star!!_timed_3_261009221912.txt"


def test_migrate_export_warns_and_skips_when_multiple_txts_exist(
    tmp_path: Path,
) -> None:
    song_dir = tmp_path / "Ambiguous"
    song_dir.mkdir()
    (song_dir / "chart_a.txt").write_text("歌詞1\n", encoding="utf-8")
    (song_dir / "chart_b.txt").write_text("歌詞2\n", encoding="utf-8")

    plans = plan_export_migration(tmp_path, rename=False)
    assert len(plans) == 1
    assert plans[0].warning is not None
    assert "2 件" in plans[0].warning
    assert execute_migration(plans, apply=True) == 0
    assert not (song_dir / "song.json").exists()


def test_migrate_export_update_files_preserves_metadata_and_registers_added_files(
    tmp_path: Path,
) -> None:
    repo = SongRepository(export_root=tmp_path)
    project = repo.create("既存曲", bpm=175.0)
    project.metadata.card_max_width = "600px"
    project.save_metadata()
    project.call_guide_path.write_text("歌詞\n　　(hi)\n", encoding="utf-8")

    (project.directory / "manual_raw.txt").write_text("歌詞\n", encoding="utf-8")
    (project.directory / "manual_timed.lrc").write_text(
        "[00:01.00]歌詞\n", encoding="utf-8"
    )

    plans = plan_export_migration(tmp_path, update_files=True)
    assert execute_migration(plans, apply=True) == 1

    reloaded = repo.get("既存曲")
    assert reloaded.metadata.bpm == 175.0
    assert reloaded.metadata.card_max_width == "600px"
    assert reloaded.lyrics_path.name == "manual_raw.txt"
    assert reloaded.lrc_path.name == "manual_timed.lrc"
    assert reloaded.call_guide_path.name == "既存曲_guided.txt"
