#!/usr/bin/env python3
"""Validate current blinded reconciler output before using its verdicts."""

import argparse
import json
import re
from pathlib import Path
from typing import Any, Collection, Optional

VERDICTS = ("high", "medium", "wrong", "not-applicable", "out-of-scope")
EVIDENCE = ("reproduced", "static", "hypothesis", "contradicted")
LABEL = re.compile(r"Reviewer [A-Z]{1,2}")


def citation_path(part: str) -> str:
    """A directory-qualified path, a dotted filename, or the usual Makefile."""
    return rf"(?:/?(?:{part}/)+{part}|/{part}|(?:{part})?\.[A-Za-z][\w-]*|Makefile)"


_BARE_PART = r"[\w.-]+"
_SPACED_PART = rf"{_BARE_PART}(?: +{_BARE_PART})*"
CITATION = re.compile(
    rf"`{citation_path(_SPACED_PART)}:[1-9][0-9]*`|"
    rf"(?<![^\s(\[{{<\"']){citation_path(_BARE_PART)}:[1-9][0-9]*"
    r"(?![\w:/`]|\.\w)"
)
COMMAND_RESULT = re.compile(
    r"^argv: (\[[^\n]*\])\nexit: -?[0-9]+\noutput: (\S[^\n]*)$", re.MULTILINE
)


def has_command_result(rationale: str) -> bool:
    for match in COMMAND_RESULT.finditer(rationale):
        try:
            argv = json.loads(match[1])
        except ValueError:
            continue
        if (
            argv
            and isinstance(argv[0], str)
            and argv[0].strip()
            and all(isinstance(arg, str) for arg in argv)
        ):
            return True
    return False


def validate_verdicts(
    data: object,
    labels: Optional[Collection[str]] = None,
    verdicts: Collection[str] = VERDICTS,
    *,
    allowed_evidence: Collection[str] = EVIDENCE,
) -> list[dict[str, Any]]:
    """Check the output contract without executing commands or verifying claims."""
    if not isinstance(data, list):
        raise ValueError("result is not a JSON array")
    for i, obj in enumerate(data):
        if not isinstance(obj, dict):
            raise ValueError(f"verdict {i} is not an object")
        verdict = obj.get("verdict")
        if verdict not in verdicts:
            raise ValueError(f"verdict {i} has an unknown verdict")
        sources = obj.get("sources")
        if (
            not isinstance(sources, list)
            or not sources
            or not all(
                isinstance(source, str)
                and LABEL.fullmatch(source)
                and (labels is None or source in labels)
                for source in sources
            )
        ):
            raise ValueError(f"verdict {i} has sources outside the packet")
        for key in ("issue", "recommended_fix", "rationale"):
            if not isinstance(obj.get(key), str):
                raise ValueError(f"verdict {i} has a bad {key}")
        if not obj["rationale"].strip():
            raise ValueError(f"verdict {i} has a bad rationale")
        file = obj.get("file")
        if "file" not in obj or (file is not None and not isinstance(file, str)):
            raise ValueError(f"verdict {i} has a bad file")
        line = obj.get("line")
        if "line" not in obj or (line is not None and type(line) is not int):
            raise ValueError(f"verdict {i} has a bad line")
        evidence = obj.get("evidence")
        if evidence not in EVIDENCE:
            raise ValueError(f"verdict {i} has missing or invalid evidence")
        if evidence not in allowed_evidence:
            raise ValueError(f"verdict {i} has disallowed evidence: {evidence}")
        if verdict == "high" and evidence not in ("reproduced", "static"):
            raise ValueError(
                f"verdict {i} needs reproduced or static evidence for high"
            )
        if evidence == "static" and not CITATION.search(obj["rationale"]):
            raise ValueError(
                f"verdict {i} needs a file:line citation for static evidence"
            )
        if evidence == "reproduced" and not has_command_result(obj["rationale"]):
            raise ValueError(
                f"verdict {i} needs argv, exit and output for reproduced evidence"
            )
        if verdict == "high" and not obj["recommended_fix"].strip():
            raise ValueError(f"verdict {i} needs a recommended fix for high")
        if evidence == "contradicted" and verdict != "wrong":
            raise ValueError(
                f"verdict {i} needs a wrong verdict for contradicted evidence"
            )
    return data


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("findings", type=Path)
    parser.add_argument("--label", action="append", default=[])
    args = parser.parse_args()
    try:
        validate_verdicts(
            json.loads(args.findings.read_text(encoding="utf-8")), args.label
        )
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print("VERDICTS: valid")


if __name__ == "__main__":
    main()
