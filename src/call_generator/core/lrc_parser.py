from __future__ import annotations

import re
from pathlib import Path
from typing import NamedTuple

TIME_TAG_PATTERN = re.compile(r"^\[(\d+):(\d+(?:\.\d+)?)\](.*)$")


class LrcLine(NamedTuple):
    """LRC の 1 行分（秒数, 歌詞テキスト）"""

    timestamp: float
    text: str


def format_timestamp(seconds: float) -> str:
    """秒数を [MM:SS.cc] 形式のタイムタグ文字列に変換する"""
    clamped = max(0.0, seconds)
    centiseconds = round(clamped * 100)
    minutes, remainder = divmod(centiseconds, 6000)
    secs, centis = divmod(remainder, 100)
    return f"[{minutes:02d}:{secs:02d}.{centis:02d}]"


def parse_lrc_text(content: str) -> list[LrcLine]:
    """LRC テキストをパースして (秒数, 歌詞テキスト) の昇順リストを返す"""
    lyrics: list[LrcLine] = []
    for raw_line in content.splitlines():
        match = TIME_TAG_PATTERN.match(raw_line.strip())
        if match:
            minutes, seconds, text = match.groups()
            timestamp = int(minutes) * 60 + float(seconds)
            lyrics.append(LrcLine(timestamp, text.strip()))

    lyrics.sort(key=lambda item: item.timestamp)
    return lyrics


def parse_lrc_file(file_path: Path) -> list[LrcLine]:
    """LRC ファイルを読み込んでパースする"""
    if not file_path.exists():
        raise FileNotFoundError(f"LRCファイルが見つかりません: {file_path}")
    content = file_path.read_text(encoding="utf-8-sig")
    return parse_lrc_text(content)


def serialize_lrc(lines: list[LrcLine]) -> str:
    """LrcLine リストを LRC フォーマット文字列へシリアライズする"""
    return "\n".join(f"{format_timestamp(line.timestamp)}{line.text}" for line in lines) + "\n"
