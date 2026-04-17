from __future__ import annotations


class ToolFailure(Exception):
    """Neutral tool-level failure that adapters can translate for the orchestrator."""

    def __init__(self, error: str, *, message: str | None = None):
        self.error = error
        self.message = message
        super().__init__(error)
