"""Unit tests for the upstream `CircuitBreaker` in `app.ask`."""

from app.ask import CircuitBreaker


def test_circuit_breaker_opens_after_threshold_and_closes_on_recovery() -> None:
    now = [100.0]
    breaker = CircuitBreaker(failure_threshold=3, recovery_s=30.0, clock=lambda: now[0])

    assert breaker.retry_after() == 0
    breaker.record_failure()
    breaker.record_failure()
    assert breaker.retry_after() == 0

    breaker.record_failure()
    assert breaker.retry_after() == 30

    now[0] = 115.0
    assert breaker.retry_after() == 15

    # Half-open once cooldown elapses; a successful probe closes the circuit.
    now[0] = 130.0
    assert breaker.retry_after() == 0
    breaker.record_success()
    breaker.record_failure()
    assert breaker.retry_after() == 0
