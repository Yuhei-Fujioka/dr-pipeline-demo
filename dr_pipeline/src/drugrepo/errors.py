"""Errors that are safe to show: no values from the patient tables on screen or in logs."""

from __future__ import annotations

import traceback


class PipelineError(ValueError):
    """An error whose message we wrote ourselves. It must never hold a value from the patient
    tables: name the table and column and give counts instead."""


def describe_error(error: BaseException) -> str:
    """What may be printed about an error. Messages of other errors can quote a value from the
    data (`int("...")`, `pd.to_datetime`), so only their type and place are given."""
    if isinstance(error, PipelineError | FileNotFoundError):  # the latter holds only a path
        return f"error: {error}"
    lines = [f"error: {type(error).__name__} (message hidden: it may quote patient data)"]
    for frame in traceback.extract_tb(error.__traceback__):
        lines.append(f"  {frame.filename}:{frame.lineno} in {frame.name}")
    return "\n".join(lines)
