"""Transport behaviour under failure — this file is where ADR-0013 lives.

The rule under test throughout: whatever Anvil does, the host app is unaffected.
No blocking, no exceptions, bounded memory.
"""

import logging

import anvil_sdk as anvil
import httpx
import pytest
import respx
from anvil_sdk._client import BACKOFF_MAX, AnvilClient
from anvil_sdk._wire import MAX_FIELD_BYTES

INGEST = "https://anvil.test/v1/ingest/traces"


def emit(name="t", n=1):
    for i in range(n):
        with anvil.trace(f"{name}-{i}"):
            pass


@respx.mock
def test_batches_and_sends(client):
    route = respx.post(INGEST).mock(return_value=httpx.Response(202, json={"accepted": 3}))
    emit(n=3)
    client.flush()

    assert route.call_count == 1, "one request for the whole batch, not one per trace"
    body = route.calls[0].request
    assert b'"traces"' in body.content
    assert body.headers["authorization"] == "Bearer ak_test"
    assert client.stats.sent == 3
    assert client.stats.queued == 0


@respx.mock
def test_full_queue_drops_oldest_and_counts(validate_batch):
    small = AnvilClient(
        api_key="ak_test", base_url="https://anvil.test", max_queue=5, start_worker=False
    )
    anvil.set_client(small)
    route = respx.post(INGEST).mock(return_value=httpx.Response(202))
    try:
        emit(name="trace", n=8)
        assert len(small._queue) == 5, "queue is bounded — memory can't run away"
        assert small.stats.dropped == 3

        small.flush()
        sent = route.calls[0].request.read()
        names = [t["name"] for t in __import__("json").loads(sent)["traces"]]
        # Oldest dropped, newest kept: recent traces are the ones you need when
        # you're debugging the incident that caused the backlog.
        assert names == ["trace-3", "trace-4", "trace-5", "trace-6", "trace-7"]
    finally:
        anvil.set_client(None)


@respx.mock
def test_api_down_never_raises_into_host_code(client):
    """The prime directive. Anvil is unreachable; the host app must not notice."""
    respx.post(INGEST).mock(side_effect=httpx.ConnectError("connection refused"))

    with anvil.trace("business-critical") as t:
        with anvil.span("work", type="tool") as s:
            s.output = "done"
        t.output = "done"
    client.flush()

    assert client.stats.failed_batches >= 1
    assert client.stats.sent == 0
    assert len(client._queue) == 1, "kept for retry, not lost on the first failure"


@respx.mock
def test_server_error_retries_then_succeeds(client):
    route = respx.post(INGEST).mock(
        side_effect=[httpx.Response(503), httpx.Response(202)]
    )
    emit(n=2)

    client._flush_once()
    assert client.stats.sent == 0
    assert client._backoff > 0, "backs off rather than hammering a sick API"
    assert len(client._queue) == 2, "batch requeued intact"

    client._flush_once()
    assert client.stats.sent == 2
    assert client._backoff == 0, "backoff resets after a success"
    assert route.call_count == 2


@respx.mock
def test_rate_limit_honours_retry_after(client):
    respx.post(INGEST).mock(
        return_value=httpx.Response(429, headers={"Retry-After": "5"}, json={})
    )
    emit(n=1)
    client._flush_once()

    assert client._backoff == 5.0
    assert len(client._queue) == 1


@respx.mock
def test_backoff_grows_and_is_capped(client):
    respx.post(INGEST).mock(return_value=httpx.Response(500))
    emit(n=1)

    seen = []
    for _ in range(12):
        client._flush_once()
        seen.append(client._backoff)

    assert seen[0] < seen[3], "exponential, not flat"
    assert all(b <= BACKOFF_MAX for b in seen), "capped so retries stay sane"
    assert len(set(seen)) > 1, "jittered — instances must not retry in lockstep"


@respx.mock
def test_queued_counts_in_flight_traces(client):
    """`queued` must never under-report while a batch is in flight.

    Found live: polling stats() during an outage intermittently showed 0 queued
    while six traces were buffered and retrying, because the count was taken
    after the batch left the deque and before the failure put it back. A
    customer diagnosing "is Anvil losing my data?" reads exactly this number.
    """
    observed = []

    def spy(request):
        observed.append(client.stats.queued)
        return httpx.Response(503)

    respx.post(INGEST).mock(side_effect=spy)
    emit(n=6)
    assert client.stats.queued == 6

    client._flush_once()
    assert observed == [6], "in-flight traces still count as queued"
    assert client.stats.queued == 6, "and still do once requeued"


@respx.mock
def test_unretryable_rejection_is_dropped_not_looped(client):
    """A 422 means the batch will never be accepted; retrying it forever would
    wedge the queue behind poison data."""
    route = respx.post(INGEST).mock(
        return_value=httpx.Response(422, json={"detail": {"code": "invalid_payload"}})
    )
    emit(n=2)

    client._flush_once()
    assert client.stats.rejected == 2
    assert len(client._queue) == 0

    client._flush_once()
    assert route.call_count == 1, "not resent"


@respx.mock
def test_requeue_respects_the_bound(validate_batch):
    """A failed batch coming back must not let the queue exceed max_queue."""
    small = AnvilClient(
        api_key="ak_test", base_url="https://anvil.test", max_queue=4, start_worker=False
    )
    anvil.set_client(small)
    respx.post(INGEST).mock(return_value=httpx.Response(503))
    try:
        emit(n=4)
        small._flush_once()
        assert len(small._queue) <= 4
        emit(n=4)
        assert len(small._queue) <= 4
        assert small.stats.dropped > 0
    finally:
        anvil.set_client(None)


@respx.mock
def test_shutdown_flushes_best_effort(validate_batch):
    instance = AnvilClient(
        api_key="ak_test", base_url="https://anvil.test", start_worker=False
    )
    anvil.set_client(instance)
    route = respx.post(INGEST).mock(return_value=httpx.Response(202))
    try:
        emit(n=2)
        instance.shutdown()
        assert route.call_count == 1
        assert instance.stats.sent == 2
    finally:
        anvil.set_client(None)


@respx.mock
def test_shutdown_with_a_dead_api_still_returns(validate_batch):
    """Exit must not hang on an unreachable Anvil."""
    instance = AnvilClient(
        api_key="ak_test", base_url="https://anvil.test", start_worker=False
    )
    anvil.set_client(instance)
    respx.post(INGEST).mock(side_effect=httpx.ConnectError("nope"))
    try:
        emit(n=2)
        instance.shutdown()  # must return, not raise or block
        assert instance.stats.sent == 0
    finally:
        anvil.set_client(None)


def test_no_client_configured_is_a_no_op():
    """Import and instrument before init() — a common ordering mistake that
    must not explode."""
    anvil.set_client(None)
    with anvil.trace("orphan") as t:
        with anvil.span("step", type="tool"):
            pass
        t.output = "fine"
    assert anvil.stats() == {}


def test_init_with_a_bad_url_disables_tracing_quietly():
    assert anvil.init(api_key="k", base_url="http://localhost:9", flush_interval=0.01)
    anvil.shutdown()


# ---- redact (checklist row 15) -----------------------------------------


@respx.mock
def test_redact_scrubs_before_anything_leaves_the_process(validate_batch):
    def scrub(obj):
        if getattr(obj, "input", None) and isinstance(obj.input, dict):
            obj.input = {**obj.input, "email": "[redacted]"}
        return obj

    instance = AnvilClient(
        api_key="ak_test",
        base_url="https://anvil.test",
        redact=scrub,
        start_worker=False,
    )
    anvil.set_client(instance)
    route = respx.post(INGEST).mock(return_value=httpx.Response(202))
    try:
        with anvil.trace("signup", input={"email": "a@b.com", "plan": "pro"}) as t:
            with anvil.span("verify", type="tool") as s:
                s.input = {"email": "a@b.com"}
            t.output = "ok"
        instance.flush()

        sent = route.calls[0].request.read().decode()
        assert "a@b.com" not in sent
        assert sent.count("[redacted]") == 2, "trace and span both scrubbed"
    finally:
        anvil.set_client(None)


def test_redact_returning_none_drops_the_trace(client):
    client.redact = lambda obj: None
    emit(n=1)
    assert len(client._queue) == 0


def test_redact_that_raises_drops_rather_than_leaks(client):
    """A buggy scrubber must not ship the data it failed to scrub — and must
    not crash the host either."""

    def broken(obj):
        raise RuntimeError("bad regex")

    client.redact = broken
    emit(n=1)
    assert len(client._queue) == 0


# ---- redact_keys -------------------------------------------------------


@pytest.fixture
def make_client():
    def make(**options):
        instance = AnvilClient(
            api_key="ak_test", base_url="https://anvil.test", start_worker=False, **options
        )
        anvil.set_client(instance)
        return instance

    yield make
    anvil.set_client(None)


def test_redact_keys_masks_every_payload_field_at_any_depth(make_client, validate_batch):
    client = make_client(redact_keys=["password", "authorization"])
    with anvil.trace(
        "login",
        input={"user": "ana", "password": "s3cret"},
        metadata={"headers": {"Authorization": "Bearer s3cret"}},
    ) as t:
        with anvil.span("call", input=[{"password": "s3cret"}]) as s:
            s.output = {"accounts": [{"id": 1, "PASSWORD": {"old": "s3cret"}}]}
            s.attributes["authorization"] = "s3cret"
        t.output = {"password": "s3cret", "ok": True}

    [sent] = client._queue
    span = sent["spans"][0]
    assert "s3cret" not in str(sent)
    assert sent["input"] == {"user": "ana", "password": "[REDACTED]"}
    assert sent["output"] == {"password": "[REDACTED]", "ok": True}
    assert sent["metadata"] == {"headers": {"Authorization": "[REDACTED]"}}
    assert span["input"] == [{"password": "[REDACTED]"}]
    assert span["output"] == {"accounts": [{"id": 1, "PASSWORD": "[REDACTED]"}]}
    assert span["attributes"] == {"authorization": "[REDACTED]"}
    validate_batch([sent])


def test_redact_keys_masks_before_truncating(make_client):
    """An oversized field is sent as a text preview, which has no keys left to match."""
    client = make_client(redact_keys=["password"])
    with anvil.trace("big", input={"password": "s3cret", "doc": "x" * MAX_FIELD_BYTES}):
        pass

    preview = client._queue[0]["input"]["preview"]
    assert "s3cret" not in preview
    assert "[REDACTED]" in preview


def test_redact_keys_covers_objects_and_observed_arguments(make_client):
    class Login:
        def model_dump(self):
            return {"user": "ana", "password": "s3cret"}

    @anvil.observe
    def sign_in(login, password):
        return "ok"

    client = make_client(redact_keys=["password"])
    sign_in(Login(), password="s3cret")

    assert client._queue[0]["spans"][0]["input"] == {
        "login": {"user": "ana", "password": "[REDACTED]"},
        "password": "[REDACTED]",
    }


def test_redact_keys_leaves_host_objects_and_similar_keys_alone(make_client):
    client = make_client(redact_keys=["token"])
    payload = {"token": "abc", "token_count": 12}
    with anvil.trace("t", input=payload):
        pass

    assert client._queue[0]["input"] == {"token": "[REDACTED]", "token_count": 12}
    assert payload == {"token": "abc", "token_count": 12}


def test_redact_keys_accepts_a_single_string(make_client):
    client = make_client(redact_keys="password")
    with anvil.trace("t", input={"password": "s3cret", "p": 1}):
        pass
    assert client._queue[0]["input"] == {"password": "[REDACTED]", "p": 1}


# ---- before_send -------------------------------------------------------


@respx.mock
def test_before_send_edits_what_is_sent_but_not_host_objects(make_client):
    def hook(payload):
        assert payload["input"]["password"] == "[REDACTED]", "runs after redact_keys"
        payload["input"]["email"] = "hidden"
        return payload

    client = make_client(before_send=hook, redact_keys=["password"])
    route = respx.post(INGEST).mock(return_value=httpx.Response(202))
    host = {"email": "a@b.com", "password": "s3cret"}
    with anvil.trace("signup", input=host):
        pass
    client.flush()

    sent = route.calls[0].request.read().decode()
    assert "hidden" in sent
    assert "a@b.com" not in sent
    assert host == {"email": "a@b.com", "password": "s3cret"}


def test_before_send_copies_even_without_redact_keys(make_client):
    def hook(payload):
        payload["input"]["email"] = "hidden"
        return payload

    client = make_client(before_send=hook)
    host = {"email": "a@b.com"}
    with anvil.trace("signup", input=host):
        pass
    assert client._queue[0]["input"] == {"email": "hidden"}
    assert host == {"email": "a@b.com"}


def test_before_send_returning_none_drops_only_that_trace(make_client):
    client = make_client(before_send=lambda p: None if p["name"] == "t-0" else p)
    emit(n=2)
    assert [t["name"] for t in client._queue] == ["t-1"]


def test_before_send_that_raises_drops_the_trace_without_logging_its_data(make_client, caplog):
    def broken(payload):
        raise ValueError(f"cannot parse {payload['input']}")

    client = make_client(before_send=broken)
    with caplog.at_level(logging.DEBUG, logger="anvil_sdk"), anvil.trace("t", input="s3cret"):
        pass

    assert len(client._queue) == 0
    assert "before_send failed (ValueError)" in caplog.text
    assert "s3cret" not in caplog.text


@pytest.mark.parametrize("bad", ["text", {"input": object()}, {"input": float("nan")}])
def test_before_send_returning_something_unsendable_drops_the_trace(make_client, bad):
    """Queued, it would fail to encode on every flush and hold up the traces behind it."""
    client = make_client(before_send=lambda payload: bad)
    emit(n=1)
    assert len(client._queue) == 0


def test_init_passes_the_scrubbing_options_through():
    def hook(payload):
        return payload

    client = anvil.init(api_key="k", before_send=hook, redact_keys=["SSN"])
    try:
        assert client.before_send is hook
        assert client.redact_keys == {"ssn"}
    finally:
        anvil.shutdown()
