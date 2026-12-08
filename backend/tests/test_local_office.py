"""Unit tests for `rag.local_office` caching, serialization, and circuit-breaker behavior."""

from datetime import UTC, datetime, timedelta

from ingestion.annuaire.client import AnnuaireClient, AnnuaireError, LocalOffice, OfficeFallback
from rag.local_office import LocalOfficeTool, office_from_dict, office_to_dict


def _sample_office(code: str = "93066") -> LocalOffice:
    return LocalOffice(
        commune_code=code,
        commune_name="Saint-Denis",
        department="93",
        office_id="2048d1b6-749d-42e3-8149-523e75400caf",
        office_name="Sous-préfecture - Saint-Denis",
        office_type="sous_prefecture",
        address="2 rue Catulienne, 93200 Saint-Denis",
        opening_hours=("Lundi-Vendredi: 08:30-12:30, 13:30-16:00",),
        opening_hours_note="Accueil physique sur rendez vous uniquement.",
        phone="01 89 57 30 00",
        website_url="https://www.seine-saint-denis.gouv.fr",
        appointment_url=None,
        contact_form_url=None,
        service_public_url="https://lannuaire.service-public.gouv.fr/ile-de-france/seine-saint-denis/2048d1b6",
        source_updated_at="2026-11-26T12:00:15+00:00",
        fetched_at="2026-12-03",
        fallback_prefecture=OfficeFallback(
            name="Préfecture - Seine-Saint-Denis",
            service_public_url="https://lannuaire.service-public.gouv.fr/ile-de-france/seine-saint-denis/6cbec247",
        ),
    )


class _FakeClient(AnnuaireClient):
    def __init__(self, office: LocalOffice | None = None, *, fail: bool = False) -> None:
        self.office = office
        self.fail = fail
        self.calls = 0

    def resolve_local_office(
        self, commune_code: str, *, fetched_at: str | None = None
    ) -> LocalOffice | None:
        self.calls += 1
        if self.fail:
            raise AnnuaireError("upstream timeout")
        return self.office


class _FakeCache:
    def __init__(self) -> None:
        self.store: dict[str, tuple[datetime, LocalOffice]] = {}
        self.gets = 0
        self.puts = 0

    def get(self, commune_code: str, now: datetime) -> LocalOffice | None:
        self.gets += 1
        entry = self.store.get(commune_code)
        if entry is None or entry[0] <= now:
            return None
        return entry[1]

    def put(self, office: LocalOffice, now: datetime, expires_at: datetime) -> None:
        self.puts += 1
        self.store[office.commune_code] = (expires_at, office)


def test_office_dict_round_trip() -> None:
    office = _sample_office()
    restored = office_from_dict(office_to_dict(office))
    assert restored == office


def test_tool_caches_in_memory_and_backing_store() -> None:
    t0 = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
    now = [t0]
    client = _FakeClient(_sample_office())
    cache = _FakeCache()
    tool = LocalOfficeTool(client=client, cache=cache, ttl=timedelta(days=7), now_fn=lambda: now[0])

    first = tool.lookup("93066")
    second = tool.lookup("93066")
    assert first is not None and second == first
    assert client.calls == 1
    assert cache.puts == 1

    # Advance past TTL -> refreshes from client.
    now[0] = t0 + timedelta(days=8)
    third = tool.lookup("93066")
    assert third is not None
    assert client.calls == 2
    assert cache.puts == 2


def test_circuit_breaker_opens_and_recovers() -> None:
    clock = [100.0]
    client = _FakeClient(fail=True)
    tool = LocalOfficeTool(
        client=client,
        failure_threshold=2,
        recovery_s=30.0,
        monotonic_fn=lambda: clock[0],
    )

    assert tool.lookup("93066") is None
    assert tool.lookup("93066") is None
    assert client.calls == 2

    # Breaker is now open -> third call short-circuits without hitting client.
    assert tool.lookup("93066") is None
    assert client.calls == 2

    # After recovery window, breaker probes again and succeeds.
    clock[0] = 135.0
    client.fail = False
    client.office = _sample_office()
    recovered = tool.lookup("93066")
    assert recovered is not None
    assert client.calls == 3


def test_invalid_code_returns_none_without_calling_client() -> None:
    client = _FakeClient(_sample_office())
    tool = LocalOfficeTool(client=client)
    assert tool.lookup("not-a-code") is None
    assert client.calls == 0
