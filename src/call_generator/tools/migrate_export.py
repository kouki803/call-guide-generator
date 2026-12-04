"""既存の export/ 配下ディレクトリへ song.json を付与・更新する移行スクリプト。

ファイル名に "_raw" を含む .txt をプレーン歌詞 (lyrics)、それ以外の .txt をコール表 (call_guide)
としてシンプルに識別し、同一種別の .txt が 2 件以上あるフォルダは警告を出してスキップします。
既定では --dry-run（確認のみ）、--apply 指定時に書き込みます。
"""

from __future__ import annotations

import argparse
import re
from dataclasses import dataclass, field
from pathlib import Path

from call_generator.core.paths import get_default_export_root
from call_generator.core.song_project import (
    SONG_METADATA_FILENAME,
    SongFiles,
    SongMetadata,
    SongProject,
    sanitize_song_name,
)

TIMED_SUFFIX_PATTERN = re.compile(r"_timed(?:_\d+)?$", re.IGNORECASE)


@dataclass
class RenameAction:
    source: Path
    destination: Path


@dataclass
class MigrationPlan:
    directory: Path
    title: str
    safe_stem: str
    files: SongFiles
    existing_metadata: SongMetadata | None = None
    renames: list[RenameAction] = field(default_factory=list)
    warning: str | None = None
    skipped_reason: str | None = None


def _latest_file(paths: list[Path]) -> Path | None:
    if not paths:
        return None
    return max(paths, key=lambda p: (p.stat().st_mtime, p.name))


def _is_raw_txt(path: Path) -> bool:
    """ファイル名に _raw を含むかでプレーン歌詞かどうかを判定する"""
    return "_raw" in path.stem.lower()


def _infer_title(directory: Path, png_files: list[Path]) -> str:
    if len(png_files) == 1:
        return png_files[0].stem
    cleaned = TIMED_SUFFIX_PATTERN.sub("", directory.name).strip()
    return cleaned or directory.name


def inspect_directory(
    directory: Path,
    *,
    rename: bool = False,
    force: bool = False,
    update_files: bool = False,
) -> MigrationPlan:
    """単一楽曲ディレクトリを解析して MigrationPlan を作成する"""
    meta_path = directory / SONG_METADATA_FILENAME
    existing_meta: SongMetadata | None = None
    if meta_path.exists():
        existing_meta = SongProject.open(directory).metadata
        if not force and not update_files:
            return MigrationPlan(
                directory=directory,
                title=existing_meta.title,
                safe_stem=sanitize_song_name(existing_meta.title),
                files=existing_meta.files,
                existing_metadata=existing_meta,
                skipped_reason=(
                    "既に song.json が存在します (--update-files または --force で更新可能)"
                ),
            )

    entries = [p for p in directory.iterdir() if p.is_file()]
    png_files = [p for p in entries if p.suffix.lower() == ".png"]
    lrc_files = [p for p in entries if p.suffix.lower() == ".lrc"]
    mid_files = [p for p in entries if p.suffix.lower() == ".mid"]
    html_files = [p for p in entries if p.suffix.lower() == ".html"]
    txt_files = [p for p in entries if p.suffix.lower() == ".txt"]

    title = (
        existing_meta.title
        if existing_meta is not None
        else _infer_title(directory, png_files)
    )
    safe_stem = sanitize_song_name(title)
    standard = SongFiles.for_song_name(safe_stem)

    raw_txts = [p for p in txt_files if _is_raw_txt(p)]
    guided_txts = [p for p in txt_files if not _is_raw_txt(p)]

    # 同一種別の .txt が 2 件以上ある場合は曖昧なため警告を出して移行しない
    if len(raw_txts) >= 2:
        names = ", ".join(p.name for p in raw_txts)
        return MigrationPlan(
            directory=directory,
            title=title,
            safe_stem=safe_stem,
            files=existing_meta.files if existing_meta else standard,
            existing_metadata=existing_meta,
            warning=f"_raw を含む txt が {len(raw_txts)} 件あります ({names}) — 移行をスキップします",
            skipped_reason="raw txt が 2 件以上",
        )
    if len(guided_txts) >= 2:
        names = ", ".join(p.name for p in guided_txts)
        return MigrationPlan(
            directory=directory,
            title=title,
            safe_stem=safe_stem,
            files=existing_meta.files if existing_meta else standard,
            existing_metadata=existing_meta,
            warning=f"コール表 txt が {len(guided_txts)} 件あります ({names}) — 移行をスキップします",
            skipped_reason="txt が 2 件以上",
        )

    selected_lyrics = raw_txts[0] if raw_txts else None
    selected_guided = guided_txts[0] if guided_txts else None
    selected_lrc = _latest_file(lrc_files)
    selected_mid = _latest_file(mid_files)
    selected_html = _latest_file(html_files)
    selected_png = _latest_file(png_files)

    renames: list[RenameAction] = []

    def _resolve_target(
        selected: Path | None,
        standard_name: str,
        existing_name: str | None,
    ) -> str:
        if (
            update_files
            and not force
            and existing_name
            and (directory / existing_name).exists()
        ):
            return existing_name
        if selected is None:
            return existing_name or standard_name
        if not rename or selected.name == standard_name:
            return selected.name
        dest = directory / standard_name
        if dest != selected:
            renames.append(RenameAction(source=selected, destination=dest))
        return standard_name

    existing_files = existing_meta.files if existing_meta is not None else None
    call_guide_name = _resolve_target(
        selected_guided,
        standard.call_guide,
        existing_files.call_guide if existing_files else None,
    )
    lyrics_name = _resolve_target(
        selected_lyrics,
        standard.lyrics,
        existing_files.lyrics if existing_files else None,
    )
    if selected_lyrics is None and lyrics_name == call_guide_name:
        lyrics_name = f"{safe_stem}_lyrics.txt"

    files = SongFiles(
        lyrics=lyrics_name,
        lrc=_resolve_target(
            selected_lrc,
            standard.lrc,
            existing_files.lrc if existing_files else None,
        ),
        call_guide=call_guide_name,
        midi=_resolve_target(
            selected_mid,
            standard.midi,
            existing_files.midi if existing_files else None,
        ),
        html=_resolve_target(
            selected_html,
            standard.html,
            existing_files.html if existing_files else None,
        ),
        png=_resolve_target(
            selected_png,
            standard.png,
            existing_files.png if existing_files else None,
        ),
    )

    if (
        update_files
        and not force
        and existing_files is not None
        and files == existing_files
        and not renames
    ):
        return MigrationPlan(
            directory=directory,
            title=title,
            safe_stem=safe_stem,
            files=files,
            existing_metadata=existing_meta,
            skipped_reason="更新対象の新規ファイルはありません",
        )

    return MigrationPlan(
        directory=directory,
        title=title,
        safe_stem=safe_stem,
        files=files,
        existing_metadata=existing_meta,
        renames=renames,
    )


def plan_export_migration(
    export_root: Path,
    *,
    exclude: set[str] | None = None,
    rename: bool = False,
    force: bool = False,
    update_files: bool = False,
) -> list[MigrationPlan]:
    """export_root 配下の全サブディレクトリに対する移行計画を作成する"""
    excluded = {name.lower() for name in (exclude or set())}
    if not export_root.exists():
        return []

    plans: list[MigrationPlan] = []
    for entry in sorted(export_root.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_dir():
            continue
        if entry.name.lower() in excluded:
            plans.append(
                MigrationPlan(
                    directory=entry,
                    title=entry.name,
                    safe_stem=entry.name,
                    files=SongFiles.for_song_name(sanitize_song_name(entry.name)),
                    skipped_reason="除外対象 (--exclude)",
                )
            )
            continue
        plans.append(
            inspect_directory(
                entry,
                rename=rename,
                force=force,
                update_files=update_files,
            )
        )
    return plans


def execute_migration(plans: list[MigrationPlan], *, apply: bool = False) -> int:
    """移行計画を実行し、song.json を作成・更新したディレクトリ数を返す"""
    applied_count = 0
    for plan in plans:
        if plan.skipped_reason:
            continue
        if not apply:
            applied_count += 1
            continue

        for action in plan.renames:
            if action.source.exists() and not action.destination.exists():
                action.source.rename(action.destination)

        if plan.existing_metadata is not None:
            metadata = SongMetadata(
                title=plan.existing_metadata.title,
                files=plan.files,
                bpm=plan.existing_metadata.bpm,
                meter=plan.existing_metadata.meter,
                offset_ms=plan.existing_metadata.offset_ms,
                chars_per_beat=plan.existing_metadata.chars_per_beat,
                card_max_width=plan.existing_metadata.card_max_width,
                title_font_size=plan.existing_metadata.title_font_size,
                created_at=plan.existing_metadata.created_at,
                updated_at=plan.existing_metadata.updated_at,
                schema_version=plan.existing_metadata.schema_version,
            )
        else:
            metadata = SongMetadata(title=plan.title, files=plan.files)

        project = SongProject(directory=plan.directory, metadata=metadata)
        project.save_metadata()
        applied_count += 1

    return applied_count


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "export/ 配下の楽曲ディレクトリにある _raw.txt・.lrc・コール表 .txt・.mid・.png を "
            "song.json に登録します（既定は --dry-run）"
        )
    )
    parser.add_argument(
        "--export-root",
        type=Path,
        default=get_default_export_root(),
        help="対象の export ルートディレクトリ（既定: ./export）",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="実際に song.json を書き込む（未指定時は確認のみ）",
    )
    parser.add_argument(
        "--rename",
        action="store_true",
        help="既存ファイルを標準命名 ({曲名}.{ext} / {曲名}_guided.txt) にリネームする",
    )
    parser.add_argument(
        "--update-files",
        action="store_true",
        help="既に song.json がある場合でも、未登録スロットへ新規配置された lrc / _raw.txt を補完登録する",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=["test"],
        help="移行対象外とするディレクトリ名（複数指定可、既定: test）",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="既に song.json があるディレクトリも files を再生成する（既存設定は維持）",
    )
    args = parser.parse_args()

    plans = plan_export_migration(
        args.export_root,
        exclude=set(args.exclude),
        rename=args.rename,
        force=args.force,
        update_files=args.update_files,
    )

    mode_label = "APPLY" if args.apply else "DRY-RUN"
    print(f"=== export 移行ツール [{mode_label}] : {args.export_root} ===")
    for plan in plans:
        if plan.warning:
            print(f"[WARN] {plan.directory.name}: {plan.warning}")
            continue
        if plan.skipped_reason:
            print(f"[SKIP] {plan.directory.name}: {plan.skipped_reason}")
            continue
        action_label = "UPDATE" if plan.existing_metadata is not None else "MIGRATE"
        print(f"[{action_label}] {plan.directory.name} -> title='{plan.title}'")
        print(
            f"  files: lyrics={plan.files.lyrics}, lrc={plan.files.lrc}, "
            f"call_guide={plan.files.call_guide}, midi={plan.files.midi}, png={plan.files.png}"
        )
        for action in plan.renames:
            print(f"  rename: {action.source.name} -> {action.destination.name}")

    count = execute_migration(plans, apply=args.apply)
    if args.apply:
        print(f"\n完了: {count} 件の楽曲ディレクトリへ song.json を書き込みました。")
    else:
        print(
            f"\n[DRY-RUN] {count} 件が移行・更新対象です。実行するには --apply を付けてください。"
        )


if __name__ == "__main__":
    main()
