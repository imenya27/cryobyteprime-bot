"""Simple wall-clock timing utility."""

from __future__ import annotations

import time
from dataclasses import dataclass, field


@dataclass
class SessionTimer:
    """Track elapsed wall-clock time for sessions or pipeline phases."""

    started_at: float = field(default_factory=time.time)

    def reset(self) -> None:
        """Restart the timer from now."""
        self.started_at = time.time()

    def elapsed_seconds(self) -> float:
        """Return elapsed time in seconds."""
        return max(0.0, time.time() - self.started_at)

