from __future__ import annotations

from pathlib import Path

from PIL import Image
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from call_generator.core.config_store import AppSettings, ConfigStore
from call_generator.core.emoji_font import (
    DEFAULT_EMOJI_FONT,
    EmojiFontPolicy,
    EmojiFontSpec,
    normalize_emoji_font_chars,
)
from call_generator.gui.emoji_font_adapter import (
    QtEmojiFontAdapter,
    get_shared_emoji_font_adapter,
)
from call_generator.gui.main_window import MainWindow
from call_generator.gui.qt_renderer import QtWebEngineRenderer
from call_generator.gui.widgets.code_editor import CallGuideEditor
from call_generator.gui.widgets.emoji_font_widgets import EmojiFontListWidget
from call_generator.gui.widgets.keypad_widget import CallKeypadWidget
from call_generator.guide_txt_formatter import GuideTxtFormatter
from call_generator.type.call_event import CallEvent
from call_generator.type.configs import UserProfile
from call_generator.type.html_rendar_config import RenderConfig


def _count_color_pixels(img: Image.Image) -> tuple[int, int, int]:
    """RGB 画像内の青系・赤系・黄色系ピクセル数を数える"""
    rgb = img.convert("RGB")
    blue = red = yellow = 0
    for r, g, b in rgb.get_flattened_data():
        if b > r + 30 and b > g + 15:
            blue += 1
        elif r > b + 35 and g < r - 35:
            red += 1
        elif r > b + 30 and g > b + 25 and abs(r - g) < 60:
            yellow += 1
    return blue, red, yellow


def test_emoji_font_spec_and_adapter_normalization(qapp: QApplication) -> None:
    _ = qapp
    assert normalize_emoji_font_chars(" 👏 🔥\uFE0F 👏 ") == "👏🔥"
    assert normalize_emoji_font_chars("   ") == ""

    assert DEFAULT_EMOJI_FONT.resolve_bundled_path() is not None
    adapter = QtEmojiFontAdapter(target_chars="👏あ🔥")
    assert adapter.loaded_family == DEFAULT_EMOJI_FONT.family
    # グリフを持たない日本語文字は除外され、対応絵文字のみ残ること
    assert adapter.supported_chars == "👏🔥"
    assert adapter.format_display_text("テスト👏x4") == "テスト👏\uFE0Ex4"
    assert adapter.format_display_text("👏\uFE0F") == "👏\uFE0E"


def test_emoji_font_policy_switches_font_spec_without_formatter_changes(
    tmp_path: Path,
) -> None:
    # 1. 既定仕様 (Noto Emoji) の Google Fonts リンク
    html_default = GuideTxtFormatter(config=RenderConfig()).build_html_from_text(
        "歌詞\n　(👏)", title="曲名"
    )
    assert "family=Noto+Emoji:wght@300..700&text=%F0%9F%91%8F&display=swap" in html_default
    assert 'font-family: "Noto Emoji",' in html_default

    # 2. ローカル優先ポリシー時は @font-face + unicode-range を出力し外部リンクを使わないこと
    local_policy = EmojiFontPolicy(target_chars="👏🔥", prefer_local=True)
    html_local = GuideTxtFormatter(
        config=RenderConfig(emoji_font_chars="👏🔥"),
        emoji_font_policy=local_policy,
    ).build_html_from_text("歌詞\n　(👏)", title="曲名")
    assert "@font-face" in html_local
    assert "unicode-range: U+1F44F, U+1F525;" in html_local
    assert "fonts.googleapis.com" not in html_local

    # 3. 別の EmojiFontSpec に差し替えるだけで、Formatter 無改修で別フォントを出力できること
    dummy_woff2 = tmp_path / "CustomEmoji.woff2"
    dummy_woff2.write_bytes(b"dummy")
    custom_spec = EmojiFontSpec(
        family="Custom Emoji",
        bundled_filename="CustomEmoji.woff2",
        weight_range="400 700",
        google_fonts_family=None,
    )
    custom_policy = EmojiFontPolicy(
        target_chars="🔥",
        spec=custom_spec,
        prefer_local=True,
        fonts_dir=tmp_path,
    )
    html_custom = GuideTxtFormatter(
        config=RenderConfig(emoji_font_chars="🔥"),
        emoji_font_policy=custom_policy,
    ).build_html_from_text("歌詞\n　(🔥)", title="曲名")
    assert 'font-family: "Custom Emoji";' in html_custom
    assert 'src: url("CustomEmoji.woff2") format("woff2");' in html_custom
    assert "unicode-range: U+1F525;" in html_custom
    assert "Noto Emoji" not in html_custom

    # 4. 空指定時は絵文字フォントを読み込まないこと
    html_disabled = GuideTxtFormatter(
        config=RenderConfig(emoji_font_chars="")
    ).build_html_from_text("歌詞\n　(👏)", title="曲名")
    assert "Noto Emoji" not in html_disabled
    assert "fonts.googleapis.com" not in html_disabled


def test_config_store_round_trip_and_legacy_json_default(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "config.json")
    custom = AppSettings(render_config=RenderConfig(emoji_font_chars="👏🔥"))
    store.save(custom)
    loaded = store.load()
    assert loaded.render_config.emoji_font_chars == "👏🔥"

    # emoji_font_chars キーを持たない旧 JSON でも既定値 "👏" で読み込めること
    raw = store.config_path.read_text(encoding="utf-8")
    legacy_lines = [line for line in raw.splitlines() if "emoji_font_chars" not in line]
    store.config_path.write_text("\n".join(legacy_lines) + "\n", encoding="utf-8")
    loaded_legacy = store.load()
    assert loaded_legacy.render_config.emoji_font_chars == "👏"


def test_code_editor_applies_emoji_font_only_to_target_chars_with_colors(
    qapp: QApplication,
) -> None:
    editor = CallGuideEditor(config=RenderConfig(emoji_font_chars="👏"))
    editor.resize(360, 120)
    editor.setPlainText("歌詞123\n　(👏)　(👏)☆　(123)\n")
    editor.show()
    qapp.processEvents()

    try:
        block = editor.document().findBlockByNumber(1)
        formats = block.layout().formats()

        emoji_spans = [
            fr
            for fr in formats
            if DEFAULT_EMOJI_FONT.family in (fr.format.fontFamilies() or [])
        ]
        assert len(emoji_spans) == 2
        for fr in emoji_spans:
            assert fr.length == 2
            assert fr.format.fontStyleStrategy() == QFont.StyleStrategy.NoFontMerging

        assert emoji_spans[0].format.foreground().color().name() == "#1a73e8"
        assert emoji_spans[1].format.foreground().color().name() == "#e43434"

        # 歌詞行の数字 '123' には絵文字フォントが適用されていないこと
        lyric_block = editor.document().findBlockByNumber(0)
        assert not any(
            DEFAULT_EMOJI_FONT.family in (fr.format.fontFamilies() or [])
            for fr in lyric_block.layout().formats()
        )

        # コール行の実描画ピクセルでも青・赤で描画され、黄色カラー絵文字が出ないこと
        qimg = editor.viewport().grab().toImage()
        call_rect = editor.document().documentLayout().blockBoundingRect(block)
        y_start = max(0, int(call_rect.top()))
        y_end = min(qimg.height(), int(call_rect.bottom()) + 2)
        blue_px = red_px = yellow_px = 0
        for y in range(y_start, y_end):
            for x in range(qimg.width()):
                c = qimg.pixelColor(x, y)
                if c.blue() > c.red() + 30 and c.blue() > c.green() + 15:
                    blue_px += 1
                elif c.red() > c.blue() + 35 and c.green() < c.red() - 35:
                    red_px += 1
                elif c.red() > 180 and c.green() > 130 and c.blue() < 110:
                    yellow_px += 1
        assert blue_px > 50
        assert red_px > 50
        assert yellow_px == 0

        # 対象文字を空にすると即時再ハイライトで解除されること
        editor.set_render_config(RenderConfig(emoji_font_chars=""))
        qapp.processEvents()
        block_after = editor.document().findBlockByNumber(1)
        assert not any(
            DEFAULT_EMOJI_FONT.family in (fr.format.fontFamilies() or [])
            for fr in block_after.layout().formats()
        )
    finally:
        editor.close()


def test_keypad_widget_renders_emoji_font_and_updates_on_config(
    qapp: QApplication,
) -> None:
    adapter = QtEmojiFontAdapter(target_chars="👏")
    profile = UserProfile([
        ("1", CallEvent("fu", 60, Path("fu.wav"))),
        ("8", CallEvent("👏", 68, Path("clap.wav"))),
    ])
    keypad = CallKeypadWidget(profile=profile, emoji_font=adapter)
    keypad.resize(260, 100)
    keypad.show()
    qapp.processEvents()

    try:
        btn8 = keypad._buttons["8"]
        assert "\uFE0E" in btn8.text()
        assert DEFAULT_EMOJI_FONT.family in btn8.font().families()

        keypad.flash_key("8")
        qapp.processEvents()
        qimg = btn8.grab().toImage()
        yellow_px = white_px = 0
        for y in range(qimg.height()):
            for x in range(qimg.width()):
                c = qimg.pixelColor(x, y)
                if c.red() > 180 and c.green() > 130 and c.blue() < 110:
                    yellow_px += 1
                elif c.red() > 220 and c.green() > 220 and c.blue() > 220:
                    white_px += 1
        assert yellow_px == 0
        assert white_px > 40

        # ボタン再生成なしでアダプタの変更シグナルにより自動更新されること
        adapter.update_target_chars("")
        assert "\uFE0E" not in btn8.text()
        adapter.update_target_chars("👏")
        assert "\uFE0E" in btn8.text()
    finally:
        keypad.close()


def test_emoji_font_list_widget_auto_refreshes_existing_items(
    qapp: QApplication,
) -> None:
    _ = qapp
    adapter = QtEmojiFontAdapter(target_chars="👏")
    lst = EmojiFontListWidget(emoji_font=adapter)
    lst.addItem("[00:01.00]  [8] 👏")
    item = lst.item(0)
    assert item is not None
    assert "\uFE0E" in item.text()

    adapter.update_target_chars("")
    assert "\uFE0E" not in item.text()
    adapter.update_target_chars("👏")
    assert "\uFE0E" in item.text()


def test_qt_webengine_renderer_uses_local_emoji_font_with_colors(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    _ = qapp
    cfg = RenderConfig(emoji_font_chars="👏")
    policy = EmojiFontPolicy.from_render_config(cfg, prefer_local=True)
    assert policy.local_base_dir is not None

    renderer = QtWebEngineRenderer(scale_factor=1.5, base_dir=policy.local_base_dir)
    formatter = GuideTxtFormatter(
        config=cfg,
        renderer=renderer,
        emoji_font_policy=policy,
    )
    out_png = formatter.render_png_from_text(
        "テスト歌詞\n　(👏)　(👏)☆\n",
        title="拍手テスト",
        out_file=tmp_path / "clap.png",
    )
    assert out_png.exists()

    with Image.open(out_png) as im:
        blue, red, yellow = _count_color_pixels(im)
        assert blue > 100
        assert red > 100
        assert yellow == 0


def test_settings_view_emoji_font_chars_propagates_to_editor_and_keypad(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    _ = qapp
    store = ConfigStore(tmp_path / "config.json")
    window = MainWindow(
        config_store=store,
        settings=AppSettings(export_root=tmp_path / "export"),
    )
    try:
        sv = window._settings_view
        assert sv._emoji_font_chars_edit.text() == "👏"

        sv._emoji_font_chars_edit.setText("👏🔥")
        assert sv.save_and_apply() is True

        assert store.load().render_config.emoji_font_chars == "👏🔥"
        assert window._editor_view._base_config.emoji_font_chars == "👏🔥"
        assert "U+1F525" in window._editor_view._build_preview_html()
        assert get_shared_emoji_font_adapter().target_chars == "👏🔥"
        assert "\uFE0E" in window._recorder_view._keypad._buttons["8"].text()

        sv._emoji_font_chars_edit.setText("")
        assert sv.save_and_apply() is True
        assert "\uFE0E" not in window._recorder_view._keypad._buttons["8"].text()

        sv.reset_to_defaults()
        assert sv._emoji_font_chars_edit.text() == "👏"
        assert window._editor_view._base_config.emoji_font_chars == "👏"
        assert get_shared_emoji_font_adapter().target_chars == "👏"
        assert "\uFE0E" in window._recorder_view._keypad._buttons["8"].text()
    finally:
        window.close()
