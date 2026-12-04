"""Interactively add LRC timestamps to a plain, line-broken lyrics file."""

from __future__ import annotations

import argparse
import msvcrt
from pathlib import Path

from call_generator.core.lrc_session import LrcSession
from call_generator.util.fname_resolver import FnameResolver
from call_generator.util.mediakey_controller import MediaKeyController


def _format_line(session: LrcSession, index: int) -> str:
    """行のプレビュー文字列を生成"""
    if index < 0 or index >= len(session.lines):
        return "(なし)"
    raw_text = session.lines[index]
    display_text = raw_text if raw_text.strip() else "(空白行)"
    prefix = session.formatted_tag(index)
    return f"{prefix}{display_text}"


def _show(session: LrcSession) -> None:
    # 画面を完全クリアしてカーソルを左上へ
    print("\033[2J\033[H", end="")

    if session.started_at is None:
        print(
            "【状態: 再生開始待ち】(スペース押下: 再生開始 & 1行目のスタンプ待機 / q: 終了)"
        )
    elif session.is_completed:
        print(
            "【状態: 完了】全ての行にタイムスタンプを付けました。(Backspace: 1行戻る / q: 保存して終了)"
        )
    else:
        print(
            f"【経過時間: {session.elapsed():.2f}秒】"
            "(スペース: スタンプ / Backspace: 1行戻る / q: 終了)"
        )

    print("-" * 50)

    # 確定行 (-2)
    print(f"   {_format_line(session, session.position - 2)}")

    # 確定行 (-1)
    print(f"   {_format_line(session, session.position - 1)}")

    # スタンプ待ち行 (0)
    if not session.is_completed:
        curr_text = session.lines[session.position]
        disp_curr = curr_text if curr_text.strip() else "(空白行)"
        print(f"> : {disp_curr}")
    else:
        print("> : (全行スタンプ完了)")

    print("-" * 50)


def make_lrc(source: Path, lrc_out: Path) -> None:
    lines = source.read_text(encoding="utf-8-sig").splitlines()
    session = LrcSession(lines)
    media_key_controller = MediaKeyController()

    _show(session)
    while True:
        key = msvcrt.getwch()
        if key.lower() == "q" or key == "\x1b":
            break
        if key == "\x08":
            session.undo()
            _show(session)
            continue
        if key != " ":
            continue

        if session.started_at is None:
            # 初回スペース: 再生開始
            media_key_controller.send_play_pause()
            session.start()
        else:
            # 空白行であっても現在位置にタイムスタンプを付与
            session.stamp_current()

        _show(session)

    session.stop()
    session.save(lrc_out)
    print(f"\n保存しました: {lrc_out}")
    if session.started_at is not None:
        media_key_controller.send_play_pause()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="歌詞テキストにLRCタイムスタンプを付けます"
    )
    parser.add_argument("lyrics", help="時刻無しの歌詞テキスト")
    parser.add_argument(
        "-o",
        "--output",
        help="出力ファイル (既定: 入力フォルダ内/[入力ファイル名]_timed.lrc)",
    )
    args = parser.parse_args()

    source_path = Path(args.lyrics)
    lrc_out = FnameResolver.resolve_output_path(source_path, args.output)

    make_lrc(source_path, lrc_out)


if __name__ == "__main__":
    main()
