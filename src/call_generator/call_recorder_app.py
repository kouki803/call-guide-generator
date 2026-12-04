from __future__ import annotations

import threading
import time
from pathlib import Path

from pynput import keyboard

from call_generator.core.lrc_parser import LrcLine, parse_lrc_file
from call_generator.core.recording_session import CallRecordingSession
from call_generator.type import CallgenConfig, RecordedEvent
from call_generator.util.mediakey_controller import MediaKeyController


class CallRecorderApp:
    def __init__(self, config: CallgenConfig, lrc_path: Path):
        self.config = config
        self.lrc_path = lrc_path
        self.lyrics: list[LrcLine] = parse_lrc_file(self.lrc_path)
        self.session = CallRecordingSession(config=config, lyrics=self.lyrics)
        self.media_key_controller = MediaKeyController()
        self.display_thread: threading.Thread | None = None

    @property
    def recorded_events(self) -> list[RecordedEvent]:
        return self.session.recorded_events

    @property
    def is_recording(self) -> bool:
        return self.session.is_recording

    @property
    def start_time(self) -> float:
        return self.session.start_time or 0.0

    def _lyrics_display_loop(self) -> None:
        """再生時間に合わせて歌詞を逐次表示するループ"""
        lyric_idx = 0
        total_lyrics = len(self.lyrics)

        while self.session.is_recording:
            current_elapsed = self.session.elapsed()
            while (
                lyric_idx < total_lyrics
                and current_elapsed >= self.lyrics[lyric_idx].timestamp
            ):
                t, text = self.lyrics[lyric_idx]
                mins, secs = divmod(int(t), 60)
                print(f"\n🎵 [{mins:02d}:{secs:02d}] {text}")
                lyric_idx += 1

            time.sleep(0.05)

    def on_press(self, key):
        try:
            # 録音開始/停止のトグル (Space)
            if key == keyboard.Key.space:
                starting = not self.session.is_recording
                # メディア再生キー送出
                self.media_key_controller.send_play_pause()

                if starting:
                    self.session.start()
                    print("\n🔴 Recording Started...")

                    # 歌詞表示スレッド開始
                    self.display_thread = threading.Thread(
                        target=self._lyrics_display_loop, daemon=True
                    )
                    self.display_thread.start()
                else:
                    self.session.stop()
                    print("\n⏹️ Recording Stopped.")
                    return False  # リスナーを終了
                return None

            # コール入力の記録
            if self.session.is_recording and hasattr(key, "char") and key.char:
                recorded = self.session.record_key(key.char)
                if recorded is not None:
                    print(f"Captured: {recorded.call.label}")

        except (AttributeError, TypeError, ValueError) as e:
            print(f"Error in on_press: {e}")
        return None

    def run(self) -> None:
        """リスナーを起動し、完了するまで待機する"""
        print("--- Call Generator Prototype ---")
        print("1. 音楽プレイヤー（YouTube等）を準備してください。")
        print("2. [SPACE] を押すと再生と同時にレコーディング開始。")
        print("3. 数字キー [1]〜[0] 押下でコールを入力。")
        print("4. もう一度 [SPACE] を押すと終了し、ファイルを保存")

        with keyboard.Listener(on_press=self.on_press) as listener:
            listener.join()


# --- CLI Main ---
def main() -> None:
    from argparse import ArgumentParser

    from call_generator.midi_exporter import MidiExporter
    from call_generator.text_exporter import TextChartExporter
    from call_generator.type import UserProfile
    from call_generator.util.fname_resolver import FnameResolver

    arg_parser = ArgumentParser(description="Call Generator Prototype")
    arg_parser.add_argument("lrc", type=Path, help="LRCファイル")
    arg_parser.add_argument(
        "-o",
        "--output",
        type=Path,
        help="出力フォルダ（省略時は ./export/{曲名} に保存）",
    )
    arg_parser.add_argument("--bpm", type=float, default=120.0, help="楽曲のBPM")
    arg_parser.add_argument(
        "--offset-ms", type=int, default=-30, help="遅延相殺オフセット(ms)"
    )
    args = arg_parser.parse_args()

    config = CallgenConfig(
        bpm=args.bpm,
        offset_ms=args.offset_ms,
        profile=UserProfile.default(),
    )
    app = CallRecorderApp(config, lrc_path=args.lrc)
    app.run()

    # export
    if app.recorded_events:
        save_path = FnameResolver.out_file_path(
            args.lrc.stem, save_folder_path=args.output
        )
        MidiExporter(config).save(app.recorded_events, save_path)
        TextChartExporter(config, lrc_path=args.lrc).export(
            app.recorded_events, save_path
        )


if __name__ == "__main__":
    main()
