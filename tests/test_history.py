"""Follow-up history: per channel, thread and user; the last N exchanges only."""

from __future__ import annotations

from src.connectbot.history import History


def test_key_names_channel_thread_and_user() -> None:
    history = History()
    assert history.key("C1", None, "U1") == "C1:root:U1"
    assert history.key("C1", "171.5", "U1") == "C1:171.5:U1"


def test_keeps_only_the_last_window_exchanges() -> None:
    history = History(window=6)
    key = history.key("D1", None, "U1")
    for i in range(8):
        history.add(key, f"q{i}", f"a{i}")
    assert history.get(key) == [(f"q{i}", f"a{i}") for i in range(2, 8)]


def test_unknown_key_is_empty_and_get_returns_a_copy() -> None:
    history = History()
    assert history.get("nope") == []
    key = history.key("D1", None, "U1")
    history.add(key, "q", "a")
    history.get(key).append(("x", "y"))
    assert history.get(key) == [("q", "a")]
