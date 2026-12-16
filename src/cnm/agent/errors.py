"""Input errors the caller can fix, with messages that say how."""

from __future__ import annotations


class ToolInputError(ValueError):
    """A problem with a tool's inputs. The message names the problem and the fix."""
