"""
Follow-up history, kept in memory: the last few exchanges per channel, thread
and user, replayed as plain text at the start of the next question. One user
never sees another's turns, even in a shared thread. A restart forgets it all.
"""

from __future__ import annotations

import threading
from collections import deque


class History:
    def __init__(self, window: int = 6) -> None:
        self._window = max(0, window)
        self._turns: dict[str, deque[tuple[str, str]]] = {}
        self._lock = threading.Lock()

    def key(self, channel: str, thread_ts: str | None, user_id: str) -> str:
        return f"{channel}:{thread_ts or 'root'}:{user_id}"

    def get(self, key: str) -> list[tuple[str, str]]:
        with self._lock:
            return list(self._turns.get(key, ()))

    def add(self, key: str, question: str, answer_text: str) -> None:
        if self._window == 0:
            return
        with self._lock:
            self._turns.setdefault(key, deque(maxlen=self._window)).append((question, answer_text))
