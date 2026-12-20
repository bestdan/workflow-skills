"""Resolve a model against the capabilities of the eligible dispatch providers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Collection, Optional, Sequence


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
    providers: Optional[Sequence[Provider]],
    *,
    approved: Optional[str] = None,
    excluded: Collection[str] = (),
    searched: Optional[str] = None,
    pin_search: Optional[str] = None,
    catalog: Sequence[Provider] = (),
    pin_rejected: bool = False,
) -> dict[str, Any]:
    """Resolve using the current listing. Earlier choices are for display only."""
    out: dict[str, Any] = {"requested_model": requested, "model": None}
    runnable = {
        p.instance: p for p in (providers or ()) if p.runnable and not p.disabled
    }
    if providers is not None and not runnable:
        if not providers:
            return dict(
                out,
                status="provider_unavailable",
                disabled=False,
                detail="no matching provider instance on this route",
            )
        provider = providers[0]
        return dict(
            out,
            status="provider_unavailable",
            provider_instance=provider.instance,
            disabled=provider.disabled,
            detail=provider.detail or "provider unavailable for dispatch",
        )
    if requested in excluded:
        return dict(
            out, status="model_refused", detail=f"{requested} is excluded by the caller"
        )
    if providers is None:
        if pin_rejected:
            return dict(
                out,
                status="model_unavailable",
                available=[],
                eligible=[],
                detail="launcher rejected the pin; supply its available choices before retrying",
            )
        return dict(out, status="ok", model=requested, verified=False)

    if len(runnable) == 1:
        out["provider_instance"] = next(iter(runnable))
    elif pin_rejected:
        raise ValueError("a rejected launch needs --provider-instance for the retry")

    # Current listings alone authorize dispatch. The first serving account wins.
    owners: dict[str, str] = {}
    for provider in runnable.values():
        for model in provider.models:
            owners.setdefault(model, provider.instance)
    previous_choices = (
        model
        for p in catalog
        if p.instance in runnable and p.runnable and not p.disabled
        for model in p.models
    )
    choices = list(dict.fromkeys((*previous_choices, *owners)))
    partial = any(p.partial for p in runnable.values())
    out.update(
        available=choices,
        eligible=[m for m in choices if m != requested and m not in excluded],
        partial=partial,
    )

    def complete_for(term: str) -> bool:
        return not partial and searched in (None, term)

    def unconfirmed(term: str) -> dict[str, Any]:
        return dict(
            out,
            status="model_unconfirmed",
            search=term if searched != term else None,
            detail=f"the current listing does not establish whether {term} is served",
        )

    if requested in owners and not pin_rejected:
        return dict(
            out, status="ok", model=requested, provider_instance=owners[requested]
        )
    # A targeted replacement lookup follows confirmed absence of the pin.
    query = pin_search or requested
    if not (
        pin_rejected
        or complete_for(query)
        or (approved != requested and approved is not None and searched == approved)
    ):
        return unconfirmed(query)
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
    if approved in owners:
        return dict(
            out, status="replaced", model=approved, provider_instance=owners[approved]
        )
    if complete_for(approved):
        return dict(
            out,
            status="model_unavailable",
            detail=f"{requested} is not served, and neither is the approved {approved}",
        )
    return unconfirmed(approved)
