"""Translate a T3 child-task registry result into dispatch capabilities."""

from __future__ import annotations

from typing import Any, Optional

from agent_host import Provider


def select_provider(
    data: Any,
    driver: Optional[str],
    instance: Optional[str],
    requested: Optional[str] = None,
) -> Optional[Provider]:
    providers = data.get("providers") if isinstance(data, dict) else None
    if not isinstance(providers, list):
        raise ValueError("T3 capabilities require a providers list")

    if driver is None and instance is None:
        return None
    first_partial = None
    first_runnable = None
    first_unavailable = None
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
        if provider.runnable and not provider.disabled:
            if (
                instance is not None
                or requested is None
                or requested in provider.models
            ):
                return provider
            if provider.partial and first_partial is None:
                first_partial = provider
            if first_runnable is None:
                first_runnable = provider
        elif first_unavailable is None:
            first_unavailable = provider
    # A complete miss on one account cannot establish absence on a partial one.
    return first_partial or first_runnable or first_unavailable
