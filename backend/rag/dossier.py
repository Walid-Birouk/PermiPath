"""Persistent `Dossier`: structured cross-turn profile state for a conversation.

The graph keeps per-request fields (`nationality`, `regime_id`, `permit_type`, ...) in
`AskState`; the `Dossier` is the structured, client-carried view of the same facts that
survives across turns. `merge` is deterministic and never clobbers a known fact with an
empty/absent one: a follow-up that omits the nationality keeps the nationality established
on turn 1.

Field mapping to the legacy `AskState` keys (kept authoritative for existing logic):
`permit` <-> `permit_type`, `journey_stage` <-> `stage`, `city` <-> `commune_code`,
`department` <-> `region_code`, `occupation` <-> `job_query`, `salary_eur` <-> `salary_gross`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, fields, replace
from typing import Any


@dataclass(frozen=True)
class Dossier:
    """Known personal/journey facts. Every field is optional; `None` means "not known yet"."""

    nationality: str | None = None
    regime_id: str | None = None
    permit: str | None = None
    journey_stage: str | None = None
    city: str | None = None
    department: str | None = None
    occupation: str | None = None
    salary_eur: float | None = None

    def merged(self, updates: Dossier) -> Dossier:
        """Deterministic merge: only non-empty update fields win; known facts are preserved."""
        changes: dict[str, Any] = {}
        for f in fields(self):
            new = getattr(updates, f.name)
            if new is not None and new != "":
                changes[f.name] = new
        if not changes:
            return self
        return replace(self, **changes)

    def is_empty(self) -> bool:
        return all(getattr(self, f.name) in (None, "") for f in fields(self))

    def to_mapping(self) -> dict[str, Any]:
        """JSON-serialisable view for the API (`/ask` request/response round-trip)."""
        return {
            f.name: getattr(self, f.name) for f in fields(self) if getattr(self, f.name) is not None
        }

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any] | Dossier | None) -> Dossier:
        """Build from a client-supplied mapping (unknown keys ignored, bad types -> None)."""
        if data is None:
            return cls()
        if isinstance(data, Dossier):
            return data
        known = {f.name for f in fields(cls)}
        kwargs: dict[str, Any] = {}
        for key in known:
            value = data.get(key)
            if key == "salary_eur":
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    kwargs[key] = float(value)
            elif isinstance(value, str) and value:
                kwargs[key] = value
        return cls(**kwargs)

    @classmethod
    def from_state(cls, state: Mapping[str, Any]) -> Dossier:
        """Read the legacy `AskState` personal-fact keys into a `Dossier`."""
        salary = state.get("salary_gross")
        return cls(
            nationality=state.get("nationality") if state.get("nationality") != "unknown" else None,
            regime_id=state.get("regime_id"),
            permit=state.get("permit_type"),
            journey_stage=state.get("stage"),
            city=state.get("commune_code"),
            department=state.get("region_code"),
            occupation=state.get("job_query") or state.get("employer_query"),
            salary_eur=float(salary) if isinstance(salary, (int, float)) else None,
        )

    def to_state_updates(self) -> dict[str, Any]:
        """Legacy `AskState` keys for the known fields (used to keep old logic in sync)."""
        updates: dict[str, Any] = {}
        if self.nationality:
            updates["nationality"] = self.nationality
        if self.regime_id:
            updates["regime_id"] = self.regime_id
        if self.permit:
            updates["permit_type"] = self.permit
        if self.journey_stage:
            updates["stage"] = self.journey_stage
        if self.city:
            updates["commune_code"] = self.city
        if self.department:
            updates["region_code"] = self.department
        if self.occupation:
            updates["job_query"] = self.occupation
        if self.salary_eur is not None:
            updates["salary_gross"] = self.salary_eur
        return updates


def merge_dossier(
    current: Dossier | Mapping[str, Any] | None, updates: Dossier | Mapping[str, Any] | None
) -> Dossier:
    """Merge `updates` into `current` (either may be None or a plain mapping, e.g. the
    JSON-decoded dossier a client sends back) without clobbering known facts."""
    base = Dossier.from_mapping(current)
    if updates is None:
        return base
    return base.merged(Dossier.from_mapping(updates))
