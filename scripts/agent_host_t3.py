"""Translate a T3 child-task registry result into dispatch capabilities."""

from __future__ import annotations

import re
from typing import Any, Optional

from agent_host import Provider


def matching_providers(
    data: Any,
    driver: Optional[str],
    instance: Optional[str],
) -> list[Provider]:
    providers = data.get("providers") if isinstance(data, dict) else None
    if not isinstance(providers, list):
        raise ValueError("T3 capabilities require a providers list")

    if driver is None and instance is None:
        return []
    matches = []
    for row in providers:
        if not isinstance(row, dict):
            raise ValueError("expected a T3 provider object")
        provider_id = row.get("providerInstanceId")
        if instance is not None and instance != provider_id:
            continue
        if driver is not None and driver != row.get("driverKind"):
            continue
        listed = row.get("models", [])
        if not isinstance(listed, list):
            raise ValueError("expected a T3 models list")
        models = [m.get("id") if isinstance(m, dict) else m for m in listed]
        constraints = [str(c) for c in row.get("constraints") or []]
        provider = Provider.from_snapshot(
            {
                "instance": provider_id,
                "runnable": row.get("canRunChildTask", False),
                "disabled": any("disabled" in c.lower() for c in constraints),
                "detail": "; ".join(constraints),
                "models": [m for m in models if isinstance(m, str)],
                "partial": bool(row.get("omittedModels") or data.get("omittedModels")),
            }
        )
        matches.append(provider)
    return matches


# A CLI pin such as "Gemini 4 Hydrogen (High)": a model label and its
# thinking level. T3 lists the same model as an ID with that label and a
# thought_level option, so the pin names a served model only when both match.
_LEVELED_PIN = re.compile(r"^(?P<label>.+?) \((?P<level>[A-Za-z]+)\)$")


def pin_equivalent(
    data: Any,
    driver: Optional[str],
    instance: Optional[str],
    pin: str,
) -> Optional[tuple[str, list[dict[str, str]], str]]:
    """The T3 model ID, options and provider instance that run `pin`, or None.

    Matches only a model on a runnable, enabled provider whose label is the
    pin's label and whose thought_level option offers the pin's level, in any
    letter case; the option carries the catalog's own spelling. A catalog
    without labels or options proves nothing, so the pin stays unmatched and
    the usual replacement approval applies.
    """
    m = _LEVELED_PIN.match(pin)
    providers = data.get("providers") if isinstance(data, dict) else None
    if (
        not m
        or not isinstance(providers, list)
        or (driver is None and instance is None)
    ):
        return None
    label, level = m.group("label"), m.group("level").lower()
    for row in providers:
        if not isinstance(row, dict):
            continue
        if instance is not None and instance != row.get("providerInstanceId"):
            continue
        if driver is not None and driver != row.get("driverKind"):
            continue
        owner = row.get("providerInstanceId")
        constraints = [str(c) for c in row.get("constraints") or []]
        if (
            not isinstance(owner, str)
            or not row.get("canRunChildTask", False)
            or any("disabled" in c.lower() for c in constraints)
        ):
            continue
        for model in row.get("models") or []:
            if not isinstance(model, dict) or model.get("label") != label:
                continue
            if not isinstance(model.get("id"), str):
                continue
            for option in model.get("options") or []:
                if not isinstance(option, dict) or option.get("id") != "thought_level":
                    continue
                for value in option.get("values") or []:
                    if isinstance(value, str) and value.lower() == level:
                        options = [{"id": "thought_level", "value": value}]
                        return model["id"], options, owner
    return None
