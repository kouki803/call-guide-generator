"""既存の export/ 配下ディレクトリへ song.json を付与する移行スクリプト。

既定では --dry-run モードとして動作し、ファイル変更は行いません。
実際に書き込むには --apply を指定してください。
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
GENERATED_TXT_PATTERN = re.compile(r"(?:_timed(?:_\d+)?_\d{12}|_guided)$", re.IGNORECASE)
CALL_LINE_PATTERN = re.compile(r"^[ \u3000]+|^[ \u3000]*[*＊]+")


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
    renames: list[RenameAction] = field(default_factory=list)
    skipped_reason: str | None = None


def _latest_file(paths: list[Path]) -> Path | None:
    if not paths:
        return None
    return max(paths, key=lambda p: (p.stat().st_mtime, p.name))


def _looks_like_call_guide_txt(path: Path) -> bool:
    """テキストファイルがコールガイド記入済みテキストか判定する"""
    if GENERATED_TXT_PATTERN.search(path.stem):
        return True
    try:
        content = path.read_text(encoding="utf-8-sig")
    except OSError:
        return False
    for line in content.splitlines():
        if CALL_LINE_PATTERN.match(line) and "(" in line and ")" in line:
            return True
    return False


def _infer_title(directory: Path, png_files: list[Path]) -> str:
    """ディレクトリ名と既存 PNG 名から楽曲タイトルを推定する"""
    if len(png_files) == 1:
        return png_files[0].stem
    cleaned = TIMED_SUFFIX_PATTERN.sub("", directory.name).strip()
    return cleaned or directory.name


def inspect_directory(
    directory: Path,
    *,
    rename: bool = False,
    force: bool = False,
) -> MigrationPlan:
    """単一楽曲ディレクトリを解析して MigrationPlan を作成する"""
    meta_path = directory / SONG_METADATA_FILENAME
    if meta_path.exists() and not force:
        existing = SongProject.open(directory)
        return MigrationPlan(
            directory=directory,
            title=existing.metadata.title,
            safe_stem=sanitize_song_name(existing.metadata.title),
            files=existing.metadata.files,
            skipped_reason="既に song.json が存在します (--force で再生成可能)",
        )

    entries = [p for p in directory.iterdir() if p.is_file()]
    png_files = [p for p in entries if p.suffix.lower() == ".png"]
    lrc_files = [p for p in entries if p.suffix.lower() == ".lrc"]
    mid_files = [p for p in entries if p.suffix.lower() == ".mid"]
    html_files = [p for p in entries if p.suffix.lower() == ".html"]
    txt_files = [p for p in entries if p.suffix.lower() == ".txt"]

    title = _infer_title(directory, png_files)
    safe_stem = sanitize_song_name(title)
    standard = SongFiles.for_song_name(safe_stem)

    guided_candidates = [p for p in txt_files if _looks_like_call_guide_txt(p)]
    plain_candidates = [p for p in txt_files if p not in guided_candidates]

    # txt が1種類しかない場合、コールガイド記入済みとして扱う（既存 export/ は原則コール表）
    selected_guided = _latest_file(guided_candidates)
    if selected_guided is None and plain_candidates:
        selected_guided = _latest_file(plain_candidates)
        plain_candidates = [p for p in plain_candidates if p != selected_guided]

    selected_lyrics = _latest_file(plain_candidates)
    selected_lrc = _latest_file(lrc_files)
    selected_mid = _latest_file(mid_files)
    selected_html = _latest_file(html_files)
    selected_png = _latest_file(png_files)

    renames: list[RenameAction] = []

    def _resolve_target(selected: Path | None, standard_name: str) -> str:
        if selected is None:
            return standard_name
        if not rename or selected.name == standard_name:
            return selected.name
        dest = directory / standard_name
        renames.append(RenameAction(source=selected, destination=dest))
        return standard_name

    call_guide_name = _resolve_target(selected_guided, standard.call_guide)
    lyrics_name = _resolve_target(selected_lyrics, standard.lyrics)
    # 非破壊モードで既存コールガイドが {曲名}.txt の場合、未作成 lyrics との上書き衝突を防止
    if selected_lyrics is None and lyrics_name == call_guide_name:
        lyrics_name = f"{safe_stem}_lyrics.txt"

    files = SongFiles(
        lyrics=lyrics_name,
        lrc=_resolve_target(selected_lrc, standard.lrc),
        call_guide=call_guide_name,
        midi=_resolve_target(selected_mid, standard.midi),
        html=_resolve_target(selected_html, standard.html),
        png=_resolve_target(selected_png, standard.png),
    )

    return MigrationPlan(
        directory=directory,
        title=title,
        safe_stem=safe_stem,
        files=files,
        renames=renames,
    )


def plan_export_migration(
    export_root: Path,
    *,
    exclude: set[str] | None = None,
    rename: bool = False,
    force: bool = False,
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
        plans.append(inspect_directory(entry, rename=rename, force=force))
    return plans


def execute_migration(plans: list[MigrationPlan], *, apply: bool = False) -> int:
    """移行計画を実行し、song.json を作成したディレクトリ数を返す"""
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

        metadata = SongMetadata(title=plan.title, files=plan.files)
        project = SongProject(directory=plan.directory, metadata=metadata)
        project.save_metadata()
        applied_count += 1

    return applied_count


def main() -> None:
    parser = argparse.ArgumentParser(
        description="既存の export/ 配下ディレクトリに song.json を付与します（既定は --dry-run）"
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
        "--exclude",
        action="append",
        default=["test"],
        help="移行対象外とするディレクトリ名（複数指定可、既定: test）",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="既に song.json があるディレクトリも再生成する",
    )
    args = parser.parse_args()

    plans = plan_export_migration(
        args.export_root,
        exclude=set(args.exclude),
        rename=args.rename,
        force=args.force,
    )

    mode_label = "APPLY" if args.apply else "DRY-RUN"
    print(f"=== export 移行ツール [{mode_label}] : {args.export_root} ===")
    for plan in plans:
        if plan.skipped_reason:
            print(f"[SKIP] {plan.directory.name}: {plan.skipped_reason}")
            continue
        print(f"[MIGRATE] {plan.directory.name} -> title='{plan.title}'")
        print(
            f"  files: lyrics={plan.files.lyrics}, lrc={plan.files.lrc}, "
            f"call_guide={plan.files.call_guide}, midi={plan.files.midi}, png={plan.files.png}"
        )
        for action in plan.renames:
            print(f"  rename: {action.source.name} -> {action.destination.name}")

    count = execute_migration(plans, apply=args.apply)
    if args.apply:
        print(f"\n完了: {count} 件の楽曲ディレクトリに song.json を書き込みました。")
    else:
        print(
            f"\n[DRY-RUN] {count} 件が移行対象です。実行するには --apply を付けてください。"
        )


if __name__ == "__main__":
    main()
