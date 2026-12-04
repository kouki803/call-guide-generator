from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from pathlib import Path

from call_generator.core.lrc_parser import LrcLine, parse_lrc_file
from call_generator.type import CallgenConfig, EventGroup, RecordedEvent


class TextChartExporter:
    """歌詞＋コール表のテキストを書き出すクラス"""

    def __init__(
        self,
        config: CallgenConfig,
        lrc_path: Path | None = None,
        *,
        lrc_lines: Sequence[tuple[float, str]] | None = None,
    ):
        self.config = config
        if lrc_lines is not None:
            self.lrc_lines: list[LrcLine] = sorted(
                [LrcLine(float(t), text) for t, text in lrc_lines],
                key=lambda x: x.timestamp,
            )
        elif lrc_path is not None:
            self.lrc_lines = self._lrc_to_lines(lrc_path)
        else:
            raise ValueError("lrc_path または lrc_lines のいずれかを指定してください。")

    def _zenkaku_width(self, text: str) -> int:
        return sum(2 if unicodedata.east_asian_width(c) in "FWA" else 1 for c in text)

    def _lrc_to_lines(self, lrc_path: Path) -> list[LrcLine]:
        return parse_lrc_file(lrc_path)

    def build_chart_text(self, events: Sequence[RecordedEvent]) -> str:
        """歌詞とコールのテキスト文字列を構築して返す（インメモリ）"""
        output: list[str] = []

        for i, (start_t, text) in enumerate(self.lrc_lines):
            # 歌詞区間に含まれるイベントを抽出
            next_t = (
                self.lrc_lines[i + 1][0]
                if i + 1 < len(self.lrc_lines)
                else start_t + 10.0
            )
            cur_events = sorted(
                [e for e in events if start_t <= e.timestamp < next_t],
                key=lambda x: x.timestamp,
            )

            # 歌詞行の追加
            output.append(text)

            # コールのキー入力がある場合のみコール行を追加
            if cur_events:
                call_row = ""
                last_v_pos = 0  # 行内の列位置
                aggregated: list[EventGroup] = []

                current_call_label = ""
                occur_count = 0
                first_pos = 0

                # 同一コールの縮約
                for e in cur_events:
                    pos = round(
                        (e.timestamp - start_t)
                        * (self.config.bpm / 60.0)
                        * self.config.chars_per_beat
                    )

                    if e.call.label == current_call_label:
                        occur_count += 1
                    else:
                        # ラベルが変わったのでリセット
                        current_call_label = e.call.label
                        occur_count = 1
                        first_pos = pos

                    # 判定
                    if occur_count == 5:
                        for _ in range(4):  # 4コ分を破棄
                            aggregated.pop()
                        aggregated.append(
                            EventGroup(call=e.call, count=5, pos=first_pos)
                        )
                    elif occur_count > 5:  # 6個目以降はカウントアップのみ
                        aggregated[-1].count += 1
                    else:
                        # 1〜4個目までは個別に打点どおり追加
                        aggregated.append(EventGroup(call=e.call, count=1, pos=pos))

                # コール行の構築
                for event in aggregated:
                    # 前のコールとの間を全角スペース2コで埋める
                    gap = max(0, event.pos - last_v_pos)
                    call_row += "　　" * gap

                    # ラベル生成 (例: (ﾊｲ!)x20 )
                    label = f"({event.call.label})"
                    if event.count > 1:
                        label += f"x{event.count}"

                    call_row += label

                    # 次の追加位置列算出
                    label_v_width = self._zenkaku_width(label) // 2
                    last_v_pos = event.pos + label_v_width

                output.append(call_row)

        return "\n".join(output)

    def export(self, events: Sequence[RecordedEvent], save_path: Path) -> Path:
        """歌詞とコールの生txtを出力し、保存先パスを返す"""
        chart_text = self.build_chart_text(events)

        save_path = save_path.with_suffix(".txt")
        save_path.parent.mkdir(parents=True, exist_ok=True)
        save_path.write_text(chart_text, encoding="utf-8")
        print(f"Text Chart saved: {save_path}")
        return save_path
