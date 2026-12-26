"""How urgent a sale is, read back from the reason that every order stores."""

from __future__ import annotations

from enum import IntEnum

GUARD_PREFIX = "position_guard"


class ExitUrgency(IntEnum):
    """Order matters: a higher one still sells after a person cancelled a lower one."""

    RULE = 1
    TAKE_PROFIT = 2
    TRAILING_STOP = 3
    STOP_LOSS = 4


def guard_rationale(trigger: str, detail: str) -> str:
    return f"{GUARD_PREFIX} {trigger} triggered ({detail})"


def exit_urgency(rationale: str) -> ExitUrgency:
    """The stop that caused a sale. A guard behind a gate or an AI review keeps its words."""
    for urgency in (ExitUrgency.STOP_LOSS, ExitUrgency.TRAILING_STOP, ExitUrgency.TAKE_PROFIT):
        if f"{GUARD_PREFIX} {urgency.name.lower()} triggered" in rationale:
            return urgency
    return ExitUrgency.RULE
