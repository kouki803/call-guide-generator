from __future__ import annotations

import io
from pathlib import Path

from PIL import Image

from call_generator.core.lrc_parser import (
    LrcLine,
    format_timestamp,
    parse_lrc_text,
    serialize_lrc,
)
from call_generator.core.lrc_session import LrcSession
from call_generator.core.recording_session import CallRecordingSession
from call_generator.guide_txt_formatter import GuideTxtFormatter
from call_generator.text_exporter import TextChartExporter
from call_generator.type.call_event import CallEvent
from call_generator.type.configs import CallgenConfig, UserProfile
from call_generator.type.html_rendar_config import RenderConfig
from call_generator.type.record_event import RecordedEvent


class FakeClock:
    def __init__(self, current: float = 0.0) -> None:
        self.current = current

    def __call__(self) -> float:
        return self.current

    def advance(self, seconds: float) -> None:
        self.current += seconds


class DummyPngRenderer:
    def __init__(self) -> None:
        self.last_html: str = ""

    def render_to_png_bytes(
        self,
        html_content: str,
        clip_card: bool = True,
    ) -> bytes:
        self.last_html = html_content
        buf = io.BytesIO()
        Image.new("RGB", (32, 32), color=(255, 255, 255)).save(buf, format="PNG")
        return buf.getvalue()


def test_lrc_parser_round_trip() -> None:
    raw = "[00:10.50]2行目\n[00:02]1行目\n無効な行\n"
    parsed = parse_lrc_text(raw)
    assert parsed == [LrcLine(2.0, "1行目"), LrcLine(10.5, "2行目")]
    assert format_timestamp(65.23) == "[01:05.23]"
    assert serialize_lrc(parsed) == "[00:02.00]1行目\n[00:10.50]2行目\n"


def test_lrc_session_stamp_undo_and_adjust(tmp_path: Path) -> None:
    clock = FakeClock(100.0)
    session = LrcSession(["1行目", "2行目"], clock=clock)
    session.start()

    clock.advance(1.5)
    assert session.stamp_current() == 1.5
    clock.advance(2.0)
    assert session.stamp_current() == 3.5
    assert session.is_completed is True

    # 1行戻して再打点
    assert session.undo() is True
    assert session.position == 1
    clock.advance(0.5)
    assert session.stamp_current() == 4.0

    # 微調整
    assert session.adjust_timestamp(0, -0.25) == 1.25

    out = session.save(tmp_path / "song.lrc")
    assert out.read_text(encoding="utf-8") == "[00:01.25]1行目\n[00:04.00]2行目\n"


def test_lrc_session_insert_blank_and_undo() -> None:
    clock = FakeClock(0.0)
    session = LrcSession(["Aメロ", "Bメロ"], clock=clock)
    session.start()

    clock.advance(1.0)
    session.stamp_current()
    clock.advance(3.0)
    # 空白行なしテキストに間奏（空白行＋タイムスタンプ）を差し込む
    assert session.insert_blank_at_current() == 4.0
    assert session.lines == ["Aメロ", "", "Bメロ"]
    assert session.position == 2

    # Undo すると挿入した空白行自体も元に戻る
    assert session.undo() is True
    assert session.lines == ["Aメロ", "Bメロ"]
    assert session.position == 1

    # 再度挿入して続きをスタンプ
    clock.advance(0.5)
    assert session.insert_blank_at_current() == 4.5
    clock.advance(2.0)
    assert session.stamp_current() == 6.5
    assert session.to_lrc_text() == "[00:01.00]Aメロ\n[00:04.50]\n[00:06.50]Bメロ\n"

    # オフセット付きアクティブ行判定 & 全行シフト
    assert session.active_index_at(0.8, offset_seconds=-0.3) == 0
    assert session.active_index_at(5.0, offset_seconds=0.0) == 1
    assert session.shift_all_timestamps(-1.5) == 3
    assert session.marked[0] == 0.0
    assert session.marked[1] == 3.0
    assert session.marked[2] == 5.0


def test_recording_session_with_offset_and_lyric_tracking() -> None:
    clock = FakeClock(50.0)
    profile = UserProfile([("1", CallEvent("fu", 60, Path("fu.wav")))])
    config = CallgenConfig(bpm=120.0, offset_ms=-100, profile=profile)
    lyrics = [LrcLine(0.0, "Aメロ"), LrcLine(5.0, "Bメロ")]
    session = CallRecordingSession(config, lyrics, clock=clock)

    session.start()
    clock.advance(2.5)
    event = session.record_key("1")
    assert event is not None
    assert event.timestamp == 2.4
    assert session.current_lyric_index() == 0

    clock.advance(3.0)
    assert session.current_lyric_index() == 1
    assert session.record_key("z") is None
    assert len(session.stop()) == 1


def test_text_chart_exporter_in_memory_aggregation() -> None:
    hi = CallEvent("hi", 67, Path("hi.wav"))
    config = CallgenConfig(bpm=120.0, chars_per_beat=1)
    exporter = TextChartExporter(
        config,
        lrc_lines=[LrcLine(0.0, "間奏"), LrcLine(10.0, "コールなし行")],
    )
    events = [RecordedEvent(i * 0.5, hi) for i in range(6)]

    chart = exporter.build_chart_text(events)
    assert chart.splitlines() == ["間奏", "(hi)x6", "コールなし行"]


def test_guide_txt_formatter_in_memory_html_and_png(tmp_path: Path) -> None:
    renderer = DummyPngRenderer()
    formatter = GuideTxtFormatter(config=RenderConfig(), renderer=renderer)

    sample = "歌詞テスト\n　　(fufuu!)☆\n"
    html_out = formatter.build_html_from_text(sample, title="テスト曲")
    assert "テスト曲" in html_out
    assert "演者さん希望" in html_out
    assert "call-orange" in html_out

    png_path = formatter.render_png_from_text(
        sample, title="テスト曲", out_file=tmp_path / "テスト曲.png"
    )
    assert png_path.exists()
    with Image.open(png_path) as im:
        assert "Creation Time" in im.text
        assert "Last Modification Time" in im.text
