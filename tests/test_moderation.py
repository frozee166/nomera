"""Проверки чистой модерации текста."""
import config
from services.moderation import check_text


def test_check_text_accepts_plain_text_and_limits_length():
    assert check_text("Хороший номер") == (True, None)
    assert check_text(" ")[0] is False
    assert check_text("x" * 501)[0] is False


def test_check_text_rejects_control_repeats_links_and_mentions():
    for text in ("a\x00b", "x" * 13, "https://example.com", "www.example.com",
                 "t.me/channel", "example.ru", "example.uk", "@someone"):
        assert check_text(text)[0] is False, text


def test_stop_words_are_configurable(monkeypatch):
    monkeypatch.setattr(config, "STOP_WORDS", ("запрещено",))
    assert check_text("Здесь запрещено") == (False, "Сообщение содержит запрещённое слово.")


def test_links_can_be_enabled(monkeypatch):
    monkeypatch.setattr(config, "ALLOW_LINKS", True)
    assert check_text("https://example.com") == (True, None)
