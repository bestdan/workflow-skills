#!/usr/bin/env python3
"""Resolve Antigravity CLI pins against the authenticated model roster."""

from __future__ import annotations

import argparse
import re
import subprocess
import sys

HYDROGEN = "Gemini 4 Hydrogen (High)"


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
        # The headerless CLI report uses ID first, then the display name.
        # A malformed tabbed row must not fall through to the legacy formats.
        if "\t" in line:
            row = re.fullmatch(r"([a-z0-9][a-z0-9_.:/-]*)\t([^\t]+)", line)
            if (
                row
                and row[2].strip()
                and row[1]
                not in {
                    "debug",
                    "error",
                    "fatal",
                    "info",
                    "warn",
                    "warning",
                }
            ):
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


def resolve(
    requested: str, available: set[str], *, fallback_approved: bool = False
) -> str:
    if requested in available:
        return requested
    if fallback_approved and HYDROGEN in available:
        return HYDROGEN
    raise RosterError(f"agy model unavailable: {requested}")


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
        print(
            f"agy fallback: requested {args.model}; selected {model}", file=sys.stderr
        )
    print(model)
    return 0


if __name__ == "__main__":
    sys.exit(main())
