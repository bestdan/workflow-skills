"""Which model codex reviews a change with.

The one home of the mapping from a change's profile to codex's model. The agent that
leads the round scores the change, as skills/co-review/references/codex-model.md says.
co-review-round.py asks choose() for the model, and falls back to PIN when the account,
the host or the allow-rules cannot run it. coreview-dispatch.py reads PIN and EFFORT.
"""

from __future__ import annotations

import json
import os
import subprocess
from typing import Optional, Tuple

# codex's ordinary model, and the one for changes that demand more.
PIN = "gpt-6.1-terra"
STRONG = "gpt-6.3-astra"

# The effort a model always reviews at, whatever the user's codex config says. A model
# that is not here runs at the configured effort. skills/select-coder/matrix.md has why:
# below `high`, Astra scores under Sol for more money.
EFFORT = {STRONG: "high"}

# Every routing label of skills/assess-task/SKILL.md. A test holds the two together.
MODELS = {
    "verification-sensitive": STRONG,
    "architecture": STRONG,
    "long-horizon": STRONG,
    "whole-codebase": STRONG,
    "frontend-creative": PIN,
    "latency-loop": PIN,
    "mechanical-bulk": PIN,
    "standard-pr": PIN,
}

# Where a mistake is costly or hard to undo, whatever the label.
COSTLY = ("auth", "secrets", "money", "data")

# The pr-complexity.py bands that earn STRONG when there is no profile.
STRONG_BANDS = ("large", "very-large")

# What a model list in an unexpected shape raises.
BAD_SHAPE = (KeyError, TypeError, AttributeError)


def choose(
    label: Optional[str],
    runner_up: Optional[str] = None,
    costly: Optional[str] = None,
    band: Optional[str] = None,
) -> Tuple[str, str]:
    """The model for a change, and why. `runner_up` means the label was a close call."""
    said = [label] if label else []
    if runner_up:
        said.append(f"runner-up {runner_up}")
    if costly:
        said.append(f"costly: {costly}")
    if label or costly:
        strong = costly or STRONG in (
            MODELS.get(label or ""),
            MODELS.get(runner_up or ""),
        )
        return STRONG if strong else PIN, ", ".join(said)
    return (
        STRONG if band in STRONG_BANDS else PIN,
        f"no profile, {band} by size" if band else "no profile or size",
    )


def cli_obstacle() -> str:
    """Why codex's command line cannot review with STRONG here, or ""."""
    said = []
    try:
        for argv in (["debug", "models"], ["exec", "--help"]):
            run = subprocess.run(
                ["codex", *argv],
                # Not the reviewed checkout, whose own codex config would load.
                cwd=os.path.expanduser("~"),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=30,
                check=True,
            )
            said.append(run.stdout.decode("utf-8", "replace"))
        listed = [m.get("slug") for m in json.loads(said[0])["models"]]
    except (OSError, subprocess.SubprocessError, ValueError, *BAD_SHAPE) as exc:
        return (
            f"codex's command line could not say what it can run: {type(exc).__name__}"
        )
    if STRONG not in listed:
        return f"codex does not list {STRONG} for this account"
    if "--effort" not in said[1]:
        return "this codex has no --effort flag: update codex"
    return ""
