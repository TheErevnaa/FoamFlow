"""Explicit live-run intents exposed by the V1 Run page."""

from enum import Enum


class RunMode(Enum):
    """A user-visible run action, not an implementation flag combination."""

    GENERATE_AND_RUN = "GENERATE_AND_RUN"
    RUN_EXISTING_CASE = "RUN_EXISTING_CASE"
    CONTINUE_LATEST = "CONTINUE_LATEST"

