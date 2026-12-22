"""Translate a T3 child-task registry result into dispatch capabilities."""

from __future__ import annotations

import re
from typing import Any, Optional

from agent_host import Provider


def _partial(data: dict, row: dict) -> bool:
    return bool(row.get("omittedModels") or data.get("omittedModels"))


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
                "partial": _partial(data, row),
            }
        )
        matches.append(provider)
    return matches


# A CLI pin joins a model and its thinking level: an ID such as
# "gemini-4-hydrogen-high", or a label such as "Gemini 4 Hydrogen (High)". T3
# lists the model with a separate thought_level option, so the pin names a
# served model only when both match.
_LEVELED_ID = re.compile(
    r"^(?P<id>[a-z0-9][a-z0-9_.:/-]*)-(?P<level>low|medium|high|xhigh)$"
)
_LEVELED_PIN = re.compile(r"^(?P<label>.+?) \((?P<level>[A-Za-z]+)\)$")


def pin_search(pin: str) -> str:
    """T3 searches names and IDs, while thinking levels are separate options."""
    if match := _LEVELED_ID.fullmatch(pin):
        return match.group("id")
    match = _LEVELED_PIN.fullmatch(pin)
    return match.group("label") if match else pin


def pin_equivalent(
    data: Any,
    driver: Optional[str],
    instance: Optional[str],
    pin: str,
) -> Optional[tuple[str, dict[str, str], str]]:
    """The T3 model ID, options and provider instance that run `pin`, or None.

    Require one model identity and an explicit level on a runnable account.
    Keep the first such account and the catalog's spelling of the level.
    """
    by_id = _LEVELED_ID.fullmatch(pin)
    m = by_id or _LEVELED_PIN.match(pin)
    providers = data.get("providers") if isinstance(data, dict) else None
    if (
        not m
        or not isinstance(providers, list)
        or (driver is None and instance is None)
    ):
        return None
    level = m.group("level").lower()
    # An ID names its model whatever the label says. Antigravity dropped the
    # version from Hydrogen's display name, so that label pin accepts both
    # spellings and still requires the versioned ID.
    required_id = by_id.group("id") if by_id else None
    labels: Optional[tuple[str, ...]] = None
    if not by_id:
        label = m.group("label")
        labels = (label,)
        if driver == "antigravity" and label == "Gemini 4 Hydrogen":
            required_id = "gemini-4-hydrogen"
            labels = (label, "Gemini Hydrogen")
    matches: dict[str, tuple[str, dict[str, str], str]] = {}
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
        # An omitted model on any eligible account could share this label.
        if required_id is None and _partial(data, row):
            return None
        for model in row.get("models") or []:
            model_id = model.get("id") if isinstance(model, dict) else model
            if by_id and model_id == pin:
                return None  # The host lists the whole pin as a model ID.
            if not isinstance(model, dict):
                continue
            if labels is not None and model.get("label") not in labels:
                continue
            if not isinstance(model_id, str) or not model_id:
                continue
            if required_id is not None and model_id != required_id:
                continue
            for option in model.get("options") or []:
                if not isinstance(option, dict) or option.get("id") != "thought_level":
                    continue
                values = option.get("values")
                if not isinstance(values, list):
                    continue
                for value in values:
                    if isinstance(value, str) and value.lower() == level:
                        options = {"thought_level": value}
                        matches.setdefault(model_id, (model_id, options, owner))
    return next(iter(matches.values())) if len(matches) == 1 else None
