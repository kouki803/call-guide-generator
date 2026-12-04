from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from call_generator.core.lrc_parser import format_timestamp


class LrcSession:
    """LRC タイムスタンプ付与の UI 非依存ステートマシン"""

    def __init__(
        self,
        lines: list[str],
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.lines: list[str] = list(lines)
        self._clock = clock
        self.marked: dict[int, float] = {}
        self._inserted_blanks: set[int] = set()
        self.position: int = 0
        self.started_at: float | None = None
        self.is_running: bool = False

    @property
    def is_completed(self) -> bool:
        return self.position >= len(self.lines)

    def start(self) -> float:
        """タイムスタンプ計測を開始する"""
        self.started_at = self._clock()
        self.is_running = True
        return self.started_at

    def stop(self) -> None:
        """計測状態を停止する"""
        self.is_running = False

    def elapsed(self) -> float:
        """開始からの経過秒数を返す（未開始時は 0.0）"""
        if self.started_at is None:
            return 0.0
        return max(0.0, self._clock() - self.started_at)

    def stamp_current(self) -> float | None:
        """現在行に現在時刻を付与して次の行へ進む"""
        if self.started_at is None or self.is_completed:
            return None
        current_elapsed = self.elapsed()
        self.marked[self.position] = current_elapsed
        self.position += 1
        return current_elapsed

    def insert_blank_at_current(self) -> float | None:
        """現在位置にタイムスタンプ付きの空白行（間奏）を挿入して次の行へ進む"""
        if self.started_at is None:
            return None
        current_elapsed = self.elapsed()
        pos = self.position
        self.lines.insert(pos, "")
        self.marked = {
            (k + 1 if k >= pos else k): v for k, v in self.marked.items()
        }
        self._inserted_blanks = {
            (k + 1 if k >= pos else k) for k in self._inserted_blanks
        }
        self.marked[pos] = current_elapsed
        self._inserted_blanks.add(pos)
        self.position += 1
        return current_elapsed

    def undo(self) -> bool:
        """直前のスタンプ（または挿入した間奏空白行）を 1 行取り消す"""
        if self.position <= 0:
            return False
        self.position -= 1
        pos = self.position
        self.marked.pop(pos, None)
        if pos in self._inserted_blanks:
            self._inserted_blanks.remove(pos)
            self.lines.pop(pos)
            self.marked = {
                (k - 1 if k > pos else k): v for k, v in self.marked.items()
            }
            self._inserted_blanks = {
                (k - 1 if k > pos else k) for k in self._inserted_blanks
            }
        return True

    def set_timestamp(self, index: int, seconds: float) -> None:
        """指定行のタイムスタンプを直接設定する"""
        if index < 0 or index >= len(self.lines):
            raise IndexError(f"行インデックスが範囲外です: {index}")
        self.marked[index] = max(0.0, seconds)

    def adjust_timestamp(self, index: int, delta_seconds: float) -> float | None:
        """指定行のタイムスタンプを delta_seconds だけ微調整する"""
        if index not in self.marked:
            return None
        updated = max(0.0, self.marked[index] + delta_seconds)
        self.marked[index] = updated
        return updated

    def shift_all_timestamps(self, delta_seconds: float) -> int:
        """マーク済み全行のタイムスタンプを一括で delta_seconds だけシフトする（0.0 下限クランプ）"""
        if not self.marked:
            return 0
        for idx, sec in list(self.marked.items()):
            self.marked[idx] = max(0.0, sec + delta_seconds)
        return len(self.marked)

    def active_index_at(
        self,
        elapsed_seconds: float,
        *,
        offset_seconds: float = 0.0,
    ) -> int | None:
        """指定経過時間（およびオフセット）で再生中となる行インデックスを返す"""
        active_idx: int | None = None
        for idx in sorted(self.marked):
            effective_ts = max(0.0, self.marked[idx] + offset_seconds)
            if elapsed_seconds >= effective_ts:
                active_idx = idx
        return active_idx

    def formatted_tag(self, index: int) -> str:
        """指定行のフォーマット済みタイムタグ文字列を返す（未付与時は空文字）"""
        if index not in self.marked:
            return ""
        return format_timestamp(self.marked[index])

    def to_lrc_text(self) -> str:
        """現在のスタンプ状態を LRC テキストとして出力する"""
        output = [
            f"{format_timestamp(self.marked[i])}{line}" if i in self.marked else line
            for i, line in enumerate(self.lines)
        ]
        return "\n".join(output) + "\n"

    def save(self, lrc_out: Path) -> Path:
        """LRC テキストを指定パスへ保存する"""
        lrc_out.parent.mkdir(parents=True, exist_ok=True)
        lrc_out.write_text(self.to_lrc_text(), encoding="utf-8")
        return lrc_out
