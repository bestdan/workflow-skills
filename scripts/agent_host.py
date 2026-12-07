"""Resolve a model against the capabilities of one dispatch provider."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Collection, Optional


@dataclass(frozen=True)
class Provider:
    instance: str
    models: tuple[str, ...]
    runnable: bool
    partial: bool = False
    disabled: bool = False
    detail: str = ""

    @classmethod
    def from_snapshot(cls, data: Any) -> Provider:
        """Read a host's normalized JSON snapshot of the selected provider."""
        if not isinstance(data, dict):
            raise ValueError("expected a provider snapshot")
        instance = data.get("instance")
        models = data.get("models")
        if not isinstance(instance, str) or not instance:
            raise ValueError("snapshot requires a nonempty provider instance")
        if not isinstance(models, list) or not all(isinstance(m, str) for m in models):
            raise ValueError("snapshot requires a list of model IDs")
        if "runnable" not in data:
            raise ValueError("snapshot requires runnable")
        for key in ("runnable", "partial", "disabled"):
            if not isinstance(data.get(key, False), bool):
                raise ValueError(f"snapshot requires a boolean {key}")
        detail = data.get("detail", "")
        if not isinstance(detail, str):
            raise ValueError("snapshot detail must be a string")
        return cls(
            instance,
            tuple(models),
            data["runnable"],
            data.get("partial", False),
            data.get("disabled", False),
            detail,
        )


def resolve_model(
    requested: str,
    provider: Optional[Provider],
    *,
    approved: Optional[str] = None,
    excluded: Collection[str] = (),
    searched: Optional[str] = None,
    catalog: Optional[Provider] = None,
    pin_rejected: bool = False,
) -> dict[str, Any]:
    """Resolve using the current listing. Earlier choices are for display only."""
    out: dict[str, Any] = {"requested_model": requested, "model": None}
    if provider is None:
        return dict(
            out,
            status="provider_unavailable",
            disabled=False,
            detail="no matching provider instance on this route",
        )
    out["provider_instance"] = provider.instance
    if provider.disabled or not provider.runnable:
        return dict(
            out,
            status="provider_unavailable",
            disabled=provider.disabled,
            detail=provider.detail or "provider unavailable for dispatch",
        )

    choices = list(provider.models)
    if (
        catalog
        and catalog.instance == provider.instance
        and catalog.runnable
        and not catalog.disabled
    ):
        choices = list(dict.fromkeys((*catalog.models, *provider.models)))
    out.update(
        available=choices,
        eligible=[m for m in choices if m != requested and m not in excluded],
        partial=provider.partial,
    )

    partial = provider.partial

    def complete_for(term: str) -> bool:
        return not partial and searched in (None, term)

    def unconfirmed(term: str) -> dict[str, Any]:
        return dict(
            out,
            status="model_unconfirmed",
            search=term if searched != term else None,
            detail=f"the current listing does not establish whether {term} is served",
        )

    if requested in excluded:
        return dict(
            out, status="model_refused", detail=f"{requested} is excluded by the caller"
        )
    if requested in provider.models and not pin_rejected:
        return dict(out, status="ok", model=requested)
    # A targeted replacement lookup follows confirmed absence of the pin.
    if not (
        pin_rejected
        or complete_for(requested)
        or (approved != requested and approved is not None and searched == approved)
    ):
        return unconfirmed(requested)
    if not approved or approved == requested:
        return dict(
            out,
            status="model_unavailable",
            detail=f"{requested} is not served on this route",
        )
    if approved in excluded:
        return dict(
            out,
            status="replacement_refused",
            detail=f"{approved} is excluded by the caller",
        )
    if approved in provider.models:
        return dict(out, status="replaced", model=approved)
    if complete_for(approved):
        return dict(
            out,
            status="model_unavailable",
            detail=f"{requested} is not served, and neither is the approved {approved}",
        )
    return unconfirmed(approved)
