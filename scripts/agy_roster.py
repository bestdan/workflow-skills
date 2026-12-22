#!/usr/bin/env python3
"""Resolve Antigravity CLI pins against the authenticated model roster."""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from typing import Optional

# Pins are model IDs: agy 1.6.1 renamed every display name and kept the IDs.
HYDROGEN = "gemini-4-hydrogen-high"


def _key(name: str) -> str:
    return " ".join(name.split()).casefold()


# The effort levels a model ID can end in; display labels spell them this way.
LEVELS = ("Low", "Medium", "High", "XHigh")

# Display names agy has used, before and since 1.6.1, for each model ID.
_LABEL_IDS = {
    _key(f"{prefix} {family} ({level})"): f"gemini-4-{family}-{level}".lower()
    for prefix in ("Gemini 4", "Gemini")
    for family in ("Hydrogen", "Neon", "Carbon")
    for level in LEVELS
}


class RosterError(Exception):
    """The roster was unavailable or did not serve the requested model."""


def roster(executable: str = "agy") -> set[str]:
    try:
        probe = subprocess.run(
            [executable, "models"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError, UnicodeError) as exc:
        raise RosterError(f"agy models failed: {exc}") from exc
    if probe.returncode:
        raise RosterError(f"agy models exited {probe.returncode}")

    entries: set[str] = set()
    in_roster = False
    for line in probe.stdout.splitlines():
        heading = line.strip().casefold()
        if heading in {"models", "models:", "available models:"}:
            in_roster = True
            continue
        if re.match(r"[^:]+:(?:\s|$)", line.strip()):
            if in_roster:
                break
            continue
        if heading.startswith("fetching available models...") or re.match(
            r"(?:debug|error|fatal|info|warn(?:ing)?)(?:\s|$)", heading
        ):
            continue
        # The headerless CLI report uses ID first, then the display name.
        # A malformed tabbed row must not fall through to legacy parsing.
        if "\t" in line:
            row = re.fullmatch(r"([a-z0-9][a-z0-9_.:/-]*)\t([^\t]+)", line)
            if row and row[2].strip():
                entries.update((row[1], row[2].strip()))
            continue
        # The older table puts the display name before a space-padded ID.
        row = re.fullmatch(r"(.+?) {2,}([A-Za-z0-9_.:/-]+)", line.strip())
        if row:
            entries.update(row.groups())
        elif in_roster and heading:
            if not line[0].isspace():
                break
            entries.add(line.strip())
    if not entries:
        raise RosterError("agy models returned no recognized roster")
    return entries


def canonical(name: str) -> str:
    """The model ID a known label names; any other name, normalized."""
    key = _key(name)
    return _LABEL_IDS.get(key, key)


def _served(requested: str, available: set[str]) -> Optional[str]:
    model_id = canonical(requested)
    listed = {_key(entry): entry for entry in available}
    if model_id in listed:
        return listed[model_id]
    # Only a roster of bare labels can stand in for the ID. Beside other IDs,
    # an unversioned label could name a newer model.
    if all(" " in key for key in listed) and model_id in map(canonical, listed):
        return model_id
    return None


def resolve(
    requested: str, available: set[str], *, fallback_approved: bool = False
) -> str:
    """The model to dispatch for an ID or a label, as an ID where one is known."""
    model = _served(requested, available)
    if model is None and fallback_approved:
        model = _served(HYDROGEN, available)
    if model is None:
        raise RosterError(f"agy model unavailable: {requested}")
    return model


def split_effort(model_id: str) -> tuple[str, str]:
    """A model ID as (family, effort): `gemini-4-hydrogen-high` is (`gemini-4-hydrogen`, `high`)."""
    family, _, effort = model_id.rpartition("-")
    effort = effort.lower()
    if not family or effort not in {level.lower() for level in LEVELS}:
        raise RosterError(f"agy model ID names no effort level: {model_id}")
    return family, effort


def lists_exactly(requested: str, available: set[str]) -> bool:
    """Whether agy accepts this very string, for a caller that dispatches it."""
    return requested in available


def change_note(requested: str, model: str) -> str:
    """How `resolve` changed the request: a respelling, or another model."""
    if canonical(requested) == canonical(model):
        return f"agy model: requested {requested}; its ID is {model}"
    return f"agy fallback: requested {requested}; selected {model}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model")
    parser.add_argument("--approve-fallback", action="store_true")
    args = parser.parse_args()
    try:
        model = resolve(args.model, roster(), fallback_approved=args.approve_fallback)
    except RosterError as exc:
        print(exc, file=sys.stderr)
        return 1
    if model != args.model:
        print(change_note(args.model, model), file=sys.stderr)
    print(model)
    return 0


if __name__ == "__main__":
    sys.exit(main())
