"""Translate a T3 child-task registry result into dispatch capabilities."""

from __future__ import annotations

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
