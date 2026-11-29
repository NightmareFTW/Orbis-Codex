"""A badge that keeps what matters on screen long enough to be read (SPEC D136).

The Skill reader's loop looks at the game many times a second and used to say "hold a skill icon" on every frame
without a popup, which wiped the line that said what had just been read before anyone could see it. This wrapper sits
between the watch and the badge: a message sent with `hold=` (a result, a problem) stays for that many seconds, and the
plain messages that arrive meanwhile (the idle hint, "Hold still...") wait and the last of them is shown when the hold
ends. A message with `urgent=True` (a new reading started) breaks the hold at once. Pure: it needs a clock only."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

HOLD: float = 6.0
"""Seconds a result stays on the badge."""


def overlay_log(paths: Any) -> Callable[[str], None]:
    """Writes each thing the badge was told, with the time, to `<home>/logs/overlay.log` (SPEC D139): when the badge is
    late, loops or hides what was done, the log says what was said and when. Emptied when it grows past 500 kB."""
    path = paths.logs_dir / "overlay.log"

    def write(line: str) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.is_file() and path.stat().st_size > 500_000:
                path.write_text("", encoding="utf-8")
            with path.open("a", encoding="utf-8") as handle:
                handle.write(f"{time.strftime('%H:%M:%S')} {line}\n")
        except OSError:
            pass

    return write


class StickyBadge:
    def __init__(self, inner: Any, clock: Callable[[], float], log: Callable[[str], None] | None = None) -> None:
        self._inner = inner
        self._clock = clock
        self._log = log or (lambda line: None)
        self._until = 0.0
        self._waiting: tuple[str, str, str] | None = None

    # --- what is said ---------------------------------------------------------------------------------------------

    def say(self, top: str, bottom: str, colour: str, *, hold: float = 0.0, urgent: bool = False) -> None:
        now = self._clock()
        self._log(f"say{' hold=' + str(hold) if hold else ''}{' urgent' if urgent else ''}: {top} | {bottom}")
        if hold > 0:
            self._until, self._waiting = now + hold, None
            self._inner.say(top, bottom, colour)
        elif urgent or now >= self._until:
            self._until, self._waiting = 0.0, None
            self._inner.say(top, bottom, colour)
        else:
            self._waiting = (top, bottom, colour)  # shown when the hold ends

    def settling(self) -> None:
        if self._clock() >= self._until:
            self._inner.settling()

    def tick(self) -> None:
        """Call on every look at the game: shows the message that waited, once the hold is over."""
        if self._waiting is not None and self._clock() >= self._until:
            top, bottom, colour = self._waiting
            self._waiting, self._until = None, 0.0
            self._inner.say(top, bottom, colour)

    # --- everything else goes straight through --------------------------------------------------------------------

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)
