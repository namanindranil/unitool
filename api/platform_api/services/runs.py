"""Queueing runs. The API records a queued run; a worker picks it up. The queue is an interface so the in-process
pilot queue and the separate worker process can be swapped without touching callers."""
from __future__ import annotations

from typing import Protocol


class RunQueue(Protocol):
    def submit(self, run_id: str, conversation_id: str) -> bool:
        """Queue a run. False if the conversation already has a run queued or in progress."""

    def is_busy(self, conversation_id: str) -> bool:
        """True while the conversation has a run queued or in progress."""
