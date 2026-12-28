"""Translate a T3 child-task registry result into dispatch capabilities."""

from __future__ import annotations

import re
from typing import Any, Optional

from agent_host import Provider


def _partial(data: dict, row: dict) -> bool:
    return bool(row.get("omittedModels") or data.get("omittedModels"))


# T3 can list copilot twice: under its own driver, and as an ACP Registry agent.
# Every registry agent shares the driver `acpRegistry`, and the listing omits the
# agent's name in the registry. T3 does build the instance ID from the agent's
# label, adding `_2` and so on when that ID is taken.
_REGISTRY_COPILOT = re.compile(r"^acpRegistry_github_copilot(_[0-9]+)?$")


def _row_matches(row: dict, driver: Optional[str], instance: Optional[str]) -> bool:
    owner, kind = row.get("providerInstanceId"), row.get("driverKind")
    if instance is not None and instance != owner:
        return False
    if driver is None or driver == kind:
        return True
    if driver != "githubCopilot" or kind != "acpRegistry":
        return False
    # The user can relabel a registry agent, so an ID they name is trusted.
    return instance is not None or bool(_REGISTRY_COPILOT.match(str(owner)))


def single_provider_problem(providers: list[Provider]) -> Optional[str]:
    """Why `providers` does not settle on one that can run a child, or None."""
    runnable = [p for p in providers if p.runnable and not p.disabled]
    if len(runnable) == 1:
        return None
    if not providers:
        return "T3 lists no matching provider"
    found = "; ".join(
        f"{p.instance} ("
        + ("can run" if p in runnable else p.detail or "cannot run a child task")
        + ")"
        for p in providers
    )
    count = "more than one provider" if runnable else "no provider"
    return f"{count} can run a child task: {found}"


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
        if not _row_matches(row, driver, instance):
            continue
        listed = row.get("models", [])
        if not isinstance(listed, list):
            raise ValueError("expected a T3 models list")
        models = [m.get("id") if isinstance(m, dict) else m for m in listed]
        constraints = [str(c) for c in row.get("constraints") or []]
        provider = Provider.from_snapshot(
            {
                "instance": row.get("providerInstanceId"),
                "runnable": row.get("canRunChildTask", False),
                "disabled": any("disabled" in c.lower() for c in constraints),
                "detail": "; ".join(constraints),
                "models": [m for m in models if isinstance(m, str)],
                "partial": _partial(data, row),
            }
        )
        matches.append(provider)
    return matches


_EFFORT_OPTIONS = {"reasoningEffort", "reasoning_effort", "effort", "thought_level"}
_NORMAL_OPTIONS: dict[str, str | bool] = {
    "serviceTier": "default",
    "fastMode": False,
    "ultracode": False,
}
_EFFORT_LEVELS = ("off", "none", "minimal", "low", "medium", "high", "xhigh")

# Non-medium bare-spec picks from skills/select-coder; test_co_review_route.py
# fails when they drift.
_BARE_SPEC_EFFORT = {
    "gpt-6.3-astra": "high",
    "claude-fable-5-2": "high",
    "claude-haiku-5-5": "high",
    "claude-opus-5-5": "xhigh",
    "claude-sonnet-5-5": "xhigh",
}


def reviewer_options(
    data: dict, instance: str, model_id: str, pinned: dict[str, str]
) -> dict[str, str | bool] | str:
    """Set advertised options, or explain why this model cannot run as requested."""
    provider = next(
        row for row in data["providers"] if row.get("providerInstanceId") == instance
    )
    model = next(
        (
            model
            for model in provider.get("models") or []
            if isinstance(model, dict) and model.get("id") == model_id
        ),
        {},
    )
    # The Copilot registry spells Claude versions with a dot.
    spec = model_id.replace(".", "-") if model_id.startswith("claude-") else model_id
    effort = _BARE_SPEC_EFFORT.get(spec, "medium")
    ordered = _EFFORT_LEVELS[: _EFFORT_LEVELS.index(effort) + 1]
    options: dict[str, str | bool] = dict(pinned)
    for option in model.get("options") or []:
        if not isinstance(option, dict) or not isinstance(option.get("id"), str):
            continue
        name = option["id"]
        if name in options:
            continue
        values = option.get("values") or []
        if name in _EFFORT_OPTIONS:
            offered = {
                value.lower(): value for value in values if isinstance(value, str)
            }
            level = next(
                (offered[level] for level in reversed(ordered) if level in offered),
                None,
            )
            if level is None:
                return f"{model_id} offers no {name} at or below {effort}"
            options[name] = level
        elif name in _NORMAL_OPTIONS:
            normal = _NORMAL_OPTIONS[name]
            if normal not in values:
                return f"{model_id} offers no normal value for {name}"
            options[name] = normal
    return options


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
        if not _row_matches(row, driver, instance):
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
