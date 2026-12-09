"""Shared `POST /chat/completions` retry loop for the direct-API (httpx2) clients.

Used by `rag.answer.DeepSeekAnswerer` and `rag.faithfulness.DeepSeekJudge`. Transient
failures (429/5xx and transport errors) are retried with exponential backoff + jitter,
honouring `Retry-After` when present and capped at `_MAX_RETRY_DELAY_S`.
"""

from collections.abc import Callable
from typing import Any

_RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
_MAX_RETRY_DELAY_S = 30.0


def post_chat(
    client: Any,
    payload: dict[str, Any],
    *,
    max_retries: int,
    sleep: Callable[[float], None],
    jitter: Callable[[float], float],
) -> Any:
    """POST `/chat/completions` with retries on transient failures; returns the decoded JSON."""
    import httpx2

    response: Any = None
    for attempt in range(max_retries + 1):
        try:
            response = client.post("/chat/completions", json=payload)
        except (httpx2.TimeoutException, httpx2.TransportError):
            if attempt >= max_retries:
                raise
            sleep(min(jitter(float(2**attempt)), _MAX_RETRY_DELAY_S))
            continue
        if response.status_code not in _RETRY_STATUSES or attempt >= max_retries:
            break
        retry_after = response.headers.get("Retry-After", "")
        delay = (
            min(float(retry_after), _MAX_RETRY_DELAY_S)
            if retry_after.isdigit()
            else min(jitter(float(2**attempt)), _MAX_RETRY_DELAY_S)
        )
        sleep(delay)
    response.raise_for_status()
    return response.json()
