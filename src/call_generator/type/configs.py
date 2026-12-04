from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from call_generator.core.paths import get_app_root

from .call_event import CallEvent


@dataclass
class UserProfile:
    """CallEventとキーバインド設定を保持するコンテナ"""

    mappings: list[tuple[str, CallEvent]] = field(default_factory=list)

    def __iter__(self):
        return iter(self.mappings)

    def __len__(self) -> int:
        return len(self.mappings)

    def find_by_key(self, char: str) -> tuple[int, CallEvent] | None:
        for i, (key, event) in enumerate(self.mappings):
            if key == char:
                return i, event
        return None

    @classmethod
    def default(cls) -> UserProfile:
        """既定のコールキーバインド（1〜9キー）を返す"""
        return cls([
            ("1", CallEvent("fu", 60, Path(".sounds/fu.wav"))),
            ("2", CallEvent("fufuu!", 62, Path(".sounds/fufuu.wav"))),
            ("3", CallEvent("fwfw", 64, Path(".sounds/fwfw.wav"))),
            ("4", CallEvent("PPPH", 65, Path(".sounds/PPPH.wav"))),
            ("5", CallEvent("Yeah!", 66, Path(".sounds/yeah.wav"))),
            ("6", CallEvent("hi", 67, Path(".sounds/hi.wav"))),
            (
                "7",
                CallEvent(
                    "はーい！はーい！はいはいはいはい！", 67, Path(".sounds/keiho.wav")
                ),
            ),
            ("8", CallEvent("👏", 68, Path(".sounds/clap.wav"))),
            ("9", CallEvent("○○", 69, Path(".sounds/waah.wav"))),
        ])


@dataclass
class CallgenConfig:
    bpm: float = 120.0
    meter: str = "4/4"
    resolution: int = 480
    chars_per_beat: int = 1
    offset_ms: int = -30
    profile: UserProfile = field(default_factory=UserProfile.default)
    pj_root_path: Path = field(default_factory=get_app_root)


if __name__ == "__main__":
    config = CallgenConfig()
    print(config)
