from __future__ import annotations

import time
from collections.abc import Callable

from call_generator.core.lrc_parser import LrcLine
from call_generator.type.configs import CallgenConfig
from call_generator.type.record_event import RecordedEvent


class CallRecordingSession:
    """コール打点記録の UI 非依存ステートマシン（time.monotonic ベース・オフセット対応）"""

    def __init__(
        self,
        config: CallgenConfig,
        lyrics: list[LrcLine],
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.config = config
        self.lyrics: list[LrcLine] = list(lyrics)
        self._clock = clock
        self.recorded_events: list[RecordedEvent] = []
        self.is_recording: bool = False
        self.start_time: float | None = None

    def start(self) -> float:
        """記録を初期化して開始する"""
        self.recorded_events = []
        self.start_time = self._clock()
        self.is_recording = True
        return self.start_time

    def stop(self) -> list[RecordedEvent]:
        """記録を終了し、記録済みイベント一覧のコピーを返す"""
        self.is_recording = False
        return list(self.recorded_events)

    def elapsed(self) -> float:
        """記録開始からの経過秒数を返す"""
        if self.start_time is None:
            return 0.0
        return max(0.0, self._clock() - self.start_time)

    def record_key(self, char: str) -> RecordedEvent | None:
        """キー文字に対応するコールを現在時刻（オフセット補正済み）で記録する"""
        if not self.is_recording or self.start_time is None:
            return None

        found = self.config.profile.find_by_key(char)
        if found is None:
            return None

        _, event_def = found
        adjusted_timestamp = max(
            0.0, self.elapsed() + (self.config.offset_ms / 1000.0)
        )
        event = RecordedEvent(timestamp=adjusted_timestamp, call=event_def)
        self.recorded_events.append(event)
        return event

    def current_lyric_index(self, elapsed_sec: float | None = None) -> int | None:
        """経過時間に対応する現在の歌詞行インデックスを返す（該当なし時は None）"""
        if not self.lyrics:
            return None
        current = self.elapsed() if elapsed_sec is None else elapsed_sec
        active_idx: int | None = None
        for idx, line in enumerate(self.lyrics):
            if current >= line.timestamp:
                active_idx = idx
            else:
                break
        return active_idx
