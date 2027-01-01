"""Client tests against the independent mock amplifier over real loopback TCP.

These prove the client handles the behaviours we *model*; they do not prove
the real CXA81 behaves the same way. See docs/hardware-validation.md.
"""

from __future__ import annotations

import asyncio
import logging
import os
import socket
import sys
import traceback
from collections.abc import AsyncIterator

import pytest
import serialx

from custom_components.cambridge_cxa_home import protocol as p
from custom_components.cambridge_cxa_home.client import (
    AmplifierState,
    CXAClient,
    CXAConnectError,
    CXAConnection,
    CXAConnectionLostError,
    CXANotConfirmedError,
    CXANotConnectedError,
    CXARejectedError,
    CXATimeoutError,
    SerialEndpoint,
    TcpEndpoint,
    fetch_device_info,
)
from tools.mock_amplifier import MockAmplifier, MockState

from .conftest import HOST, WRITE_PREFIXES, wait_for

# Real loopback TCP is the point of these tests; the HA plugin still restricts
# connections to 127.0.0.1.
pytestmark = pytest.mark.usefixtures("socket_enabled")

FAST = {
    "connect_timeout": 1.0,
    "request_timeout": 0.3,
    "power_timeout": 0.5,
    "backoff_initial": 0.02,
    "backoff_max": 0.1,
}


def _client(amp: MockAmplifier, **kwargs: object) -> CXAClient:
    return CXAClient(TcpEndpoint(HOST, amp.port), **{**FAST, **kwargs})  # type: ignore[arg-type,attr-defined]


@pytest.fixture
async def client(amp: MockAmplifier) -> AsyncIterator[CXAClient]:
    c = _client(amp)
    await c.start()
    yield c
    await c.stop()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind((HOST, 0))
        return s.getsockname()[1]


def _writes(amp: MockAmplifier) -> list[bytes]:
    return [line for line in amp.received if line.startswith(WRITE_PREFIXES)]


def _our_tasks() -> list[asyncio.Task[object]]:
    return [
        t for t in asyncio.all_tasks() if t.get_name().startswith("cambridge_cxa") and not t.done()
    ]


# --- read-only connection test (config flow validation) --------------------------


async def test_fetch_device_info_is_read_only(amp: MockAmplifier) -> None:
    amp.state = MockState(power=False, muted=True, source="03")
    info = await fetch_device_info(TcpEndpoint(HOST, amp.port))  # type: ignore[attr-defined]
    assert info.power is False
    assert info.protocol_version == "1.0"
    assert info.firmware_version == "SYNTHETIC-0.0"
    assert amp.received == [b"#1,01", b"#13,01", b"#13,02"]
    assert amp.state == MockState(power=False, muted=True, source="03")
    await wait_for(lambda: amp.client_count == 0)


async def test_fetch_device_info_unreachable() -> None:
    with pytest.raises(CXAConnectError):
        await fetch_device_info(TcpEndpoint(HOST, _free_port()), connect_timeout=0.5)


async def test_fetch_device_info_bridge_up_amplifier_silent(amp: MockAmplifier) -> None:
    amp.behaviour.unresponsive = True
    with pytest.raises(CXATimeoutError):
        await fetch_device_info(TcpEndpoint(HOST, amp.port), request_timeout=0.2)  # type: ignore[attr-defined]


async def test_group_format_rejected_is_reported(amp: MockAmplifier) -> None:
    """If firmware only accepts padded groups, the unpadded probe gets 00,01."""
    amp.behaviour.accept_group_format = "padded"
    with pytest.raises(CXARejectedError) as err:
        await fetch_device_info(TcpEndpoint(HOST, amp.port))  # type: ignore[attr-defined]
    assert err.value.error.code is p.ErrorCode.GROUP_UNKNOWN
    info = await fetch_device_info(
        TcpEndpoint(HOST, amp.port),  # type: ignore[attr-defined]
        group_format=p.GroupFormat.PADDED,
    )
    assert info.power is True
    assert amp.received[-3:] == [b"#01,01", b"#13,01", b"#13,02"]


async def test_version_queries_optional(amp: MockAmplifier) -> None:
    """Some firmware might reject version queries; that must not fail setup."""
    original = amp._process

    def no_versions(line: bytes) -> list[str] | None:
        return ["#00,02"] if line.startswith(b"#13") else original(line)

    amp._process = no_versions  # type: ignore[method-assign]
    info = await fetch_device_info(TcpEndpoint(HOST, amp.port))  # type: ignore[attr-defined]
    assert info.protocol_version is None
    assert info.firmware_version is None


# --- startup and sync -----------------------------------------------------------------


async def test_start_syncs_state(client: CXAClient) -> None:
    assert client.state == AmplifierState(
        available=True,
        power=True,
        muted=False,
        source="20",
        protocol_version="1.0",
        firmware_version="SYNTHETIC-0.0",
    )


async def test_startup_never_writes(amp: MockAmplifier, client: CXAClient) -> None:
    assert _writes(amp) == []


async def test_start_failure_leaves_nothing_running() -> None:
    c = CXAClient(TcpEndpoint(HOST, _free_port()), **FAST)  # type: ignore[arg-type]
    with pytest.raises(CXAConnectError):
        await c.start()
    assert _our_tasks() == []
    assert c.state.available is False


async def test_start_in_standby_with_silent_queries(amp: MockAmplifier) -> None:
    """Unknown stays unknown: no invented mute/source defaults."""
    amp.state.power = False
    amp.behaviour.standby_mode = "silent"
    c = _client(amp)
    await c.start()
    try:
        assert c.state.available is True
        assert c.state.power is False
        assert c.state.muted is None
        assert c.state.source is None
    finally:
        await c.stop()


async def test_start_in_standby_with_rejected_queries(amp: MockAmplifier) -> None:
    amp.state.power = False
    amp.behaviour.standby_mode = "reject_all_but_power"
    c = _client(amp)
    await c.start()
    try:
        assert (c.state.available, c.state.power, c.state.muted, c.state.source) == (
            True,
            False,
            None,
            None,
        )
    finally:
        await c.stop()


async def test_start_in_standby_like_observed_cxa81(amp: MockAmplifier) -> None:
    """The behaviour seen on a real CXA81: versions answered, mute/source rejected."""
    amp.state = MockState(power=False, muted=True, source="04")
    amp.behaviour.standby_mode = "observed_cxa81"
    c = _client(amp)
    await c.start()
    try:
        assert (c.state.available, c.state.power, c.state.muted, c.state.source) == (
            True,
            False,
            None,
            None,
        )
        assert c.state.protocol_version is not None
        assert c.state.firmware_version is not None
        await c.async_set_power(True)
        assert (c.state.power, c.state.muted, c.state.source) == (True, True, "04")
    finally:
        await c.stop()


async def test_double_start_rejected(client: CXAClient) -> None:
    with pytest.raises(RuntimeError):
        await client.start()


# --- commands ------------------------------------------------------------------------


async def test_set_power(amp: MockAmplifier, client: CXAClient) -> None:
    await client.async_set_power(False)
    assert client.state.power is False
    assert amp.state.power is False
    await client.async_set_power(True)
    assert client.state.power is True
    assert _writes(amp) == [b"#1,02,0", b"#1,02,1"]


async def test_power_on_refreshes_mute_and_source(amp: MockAmplifier) -> None:
    amp.state = MockState(power=False, muted=False, source="20")
    amp.behaviour.standby_mode = "silent"
    c = _client(amp)
    await c.start()
    try:
        assert c.state.source is None
        await c.async_set_power(True)
        assert c.state.source == "20"
        assert c.state.muted is False
    finally:
        await c.stop()


async def test_slow_wake_uses_power_timeout(amp: MockAmplifier, client: CXAClient) -> None:
    """Waking may take longer than a normal request; power has its own timeout."""
    await client.async_set_power(False)
    amp.behaviour.power_on_delay = 0.4  # > request_timeout 0.3, < power_timeout 0.5
    await client.async_set_power(True)
    assert client.state.power is True


async def test_wake_slower_than_power_timeout(amp: MockAmplifier, client: CXAClient) -> None:
    await client.async_set_power(False)
    amp.behaviour.power_on_delay = 0.8
    with pytest.raises(CXATimeoutError):
        await client.async_set_power(True)
    await wait_for(lambda: client.state.power is True)  # late reply still counts


async def test_set_mute(amp: MockAmplifier, client: CXAClient) -> None:
    await client.async_set_mute(True)
    assert client.state.muted is True
    assert amp.state.muted is True
    await client.async_set_mute(False)
    assert client.state.muted is False


@pytest.mark.parametrize("code", ["00", "20", "14", "16", "2"])
async def test_set_source(amp: MockAmplifier, client: CXAClient, code: str) -> None:
    await client.async_set_source(code)
    expected = p.normalize_source_code(code)
    assert client.state.source == expected
    assert amp.state.source == expected
    assert _writes(amp) == [f"#3,04,{expected}".encode()]


async def test_set_undocumented_source_refused_locally(
    amp: MockAmplifier, client: CXAClient
) -> None:
    with pytest.raises(ValueError):
        await client.async_set_source("10")  # MP3 exists on CXA61 only
    assert _writes(amp) == []


async def test_next_previous_source(amp: MockAmplifier, client: CXAClient) -> None:
    await client.async_next_source()
    assert client.state.source == "00"  # 20 is last in the mock's order; wraps
    await client.async_previous_source()
    assert client.state.source == "20"


async def test_device_error_rejects_command(amp: MockAmplifier, client: CXAClient) -> None:
    await client.async_set_power(False)
    with pytest.raises(CXARejectedError) as err:
        await client.async_set_mute(True)  # mock rejects mute in standby
    assert err.value.error.code is p.ErrorCode.NOT_AVAILABLE
    assert client.state.muted is False
    assert client.state.available is True


async def test_not_confirmed_when_reply_disagrees(amp: MockAmplifier, client: CXAClient) -> None:
    original = amp._process

    def stuck_mute(line: bytes) -> list[str] | None:
        return ["#02,03,0"] if line.startswith(b"#1,04") else original(line)

    amp._process = stuck_mute  # type: ignore[method-assign]
    with pytest.raises(CXANotConfirmedError):
        await client.async_set_mute(True)
    assert client.state.muted is False  # we believe the amplifier, not the request


async def test_command_timeout_and_late_reply(amp: MockAmplifier, client: CXAClient) -> None:
    amp.behaviour.reply_delay = 0.5
    with pytest.raises(CXATimeoutError):
        await client.async_set_mute(True)
    # The late reply is still authoritative state.
    await wait_for(lambda: client.state.muted is True)
    assert client.state.available is True


async def test_commands_are_serialized(amp: MockAmplifier, client: CXAClient) -> None:
    amp.behaviour.reply_delay = 0.02
    await asyncio.gather(
        client.async_set_mute(True),
        client.async_set_source("01"),
        client.async_refresh(),
        client.async_set_mute(False),
    )
    assert client.state.muted is False
    assert client.state.source == "01"


async def test_command_when_unavailable_is_not_sent(amp: MockAmplifier) -> None:
    c = _client(amp)
    with pytest.raises(CXANotConnectedError):
        await c.async_set_power(True)
    assert amp.received == []


# --- unsolicited events and stream robustness --------------------------------------------


async def test_unsolicited_front_panel_changes(amp: MockAmplifier, client: CXAClient) -> None:
    seen: list[AmplifierState] = []
    remove = client.add_listener(seen.append)
    await amp.front_panel(source="04")
    await amp.front_panel(muted=True)
    await amp.front_panel(power=False)
    await wait_for(lambda: client.state.power is False)
    assert client.state.source == "04"
    assert client.state.muted is True
    assert [s.source for s in seen][:1] == ["04"]
    remove()
    await amp.front_panel(power=True)
    await wait_for(lambda: client.state.power is True)
    assert seen[-1].power is False  # removed listener no longer called


async def test_unsolicited_event_during_request(amp: MockAmplifier, client: CXAClient) -> None:
    """An unrelated push arriving mid-request must not satisfy the request."""
    original = amp._process

    def push_then_reply(line: bytes) -> list[str] | None:
        if line.startswith(b"#3,04"):
            return ["#02,03,1", "#04,01,05"]
        return original(line)

    amp._process = push_then_reply  # type: ignore[method-assign]
    await client.async_set_source("05")
    assert client.state.muted is True
    assert client.state.source == "05"


async def test_fragmented_replies_and_crlf(amp: MockAmplifier) -> None:
    amp.behaviour.fragment_size = 1
    amp.behaviour.line_ending = b"\r\n"
    c = _client(amp, request_timeout=1.0)
    await c.start()
    try:
        assert c.state.source == "20"
        await c.async_set_source("02")
        assert c.state.source == "02"
    finally:
        await c.stop()


async def test_coalesced_and_noisy_stream(amp: MockAmplifier, client: CXAClient) -> None:
    await amp.send_raw(b"junk\r\x00#02,03,1\r#04,01,05\r#99,01,1\r#04,01,77\r")
    await wait_for(lambda: client.state.source == "77")
    assert client.state.muted is True
    assert client.state.available is True
    await client.async_set_mute(False)  # stream still in sync afterwards


async def test_duplicate_notifications(amp: MockAmplifier, client: CXAClient) -> None:
    amp.behaviour.duplicate_notifications = True
    await client.async_set_source("01")
    await client.async_set_mute(True)
    await client.async_set_source("02")
    assert client.state.source == "02"
    assert client.state.muted is True


async def test_unsolicited_error_is_ignored(amp: MockAmplifier, client: CXAClient) -> None:
    await amp.send_raw(b"#00,04\r")
    await asyncio.sleep(0.05)
    assert client.state.available is True
    await client.async_set_mute(True)


async def test_listener_exception_does_not_break_client(
    amp: MockAmplifier, client: CXAClient
) -> None:
    def broken(_: AmplifierState) -> None:
        raise RuntimeError("boom")

    client.add_listener(broken)
    await client.async_set_mute(True)
    assert client.state.muted is True


# --- disconnects and reconnection -------------------------------------------------------


async def test_disconnect_marks_unavailable_then_resyncs(
    amp: MockAmplifier, client: CXAClient
) -> None:
    availability: list[bool] = []
    client.add_listener(lambda s: availability.append(s.available))
    await amp.drop_clients()
    await wait_for(lambda: client.state.available is False)
    amp.state.source = "05"  # changed while we were disconnected
    await wait_for(lambda: client.state.available is True)
    assert client.state.source == "05"
    assert False in availability
    assert client.reconnect_count == 1


async def test_in_flight_command_fails_on_disconnect(amp: MockAmplifier, client: CXAClient) -> None:
    amp.behaviour.unresponsive = True
    task = asyncio.create_task(client.async_set_mute(True))
    await wait_for(lambda: any(line.startswith(b"#1,04") for line in amp.received))
    await amp.drop_clients()
    with pytest.raises(CXAConnectionLostError):
        await task


async def test_no_write_replay_after_reconnect(amp: MockAmplifier, client: CXAClient) -> None:
    amp.behaviour.unresponsive = True
    task = asyncio.create_task(client.async_set_power(False))
    await wait_for(lambda: len(_writes(amp)) == 1)
    await amp.drop_clients()
    with pytest.raises(CXAConnectionLostError):
        await task
    amp.behaviour.unresponsive = False
    await wait_for(lambda: client.state.available is True)
    await asyncio.sleep(0.1)
    assert _writes(amp) == [b"#1,02,0"]


async def test_command_during_outage_fails_fast(amp: MockAmplifier, client: CXAClient) -> None:
    await amp.stop()
    await wait_for(lambda: client.state.available is False)
    with pytest.raises(CXANotConnectedError):
        await client.async_set_power(True)


async def test_reconnects_after_bridge_restart(amp: MockAmplifier, client: CXAClient) -> None:
    port = amp.port  # type: ignore[attr-defined]
    await amp.stop()
    await wait_for(lambda: client.state.available is False)
    await asyncio.sleep(0.3)  # a few failed attempts with backoff
    assert client.state.available is False
    assert client.last_error
    amp.state.muted = True
    await amp.start(HOST, port)
    await wait_for(lambda: client.state.available is True, timeout=3)
    assert client.state.muted is True


async def test_liveness_poll_detects_dead_link(amp: MockAmplifier) -> None:
    """Half-open TCP: socket stays up but nothing answers."""
    c = _client(amp, poll_interval=0.1, request_timeout=0.1)
    await c.start()
    try:
        amp.behaviour.unresponsive = True
        await wait_for(lambda: c.state.available is False, timeout=3)
        amp.behaviour.unresponsive = False
        await wait_for(lambda: c.state.available is True, timeout=3)
    finally:
        await c.stop()


async def test_liveness_poll_tolerates_single_miss(amp: MockAmplifier) -> None:
    c = _client(amp, poll_interval=0.1, request_timeout=0.1)
    await c.start()
    try:
        original = amp._process
        dropped: list[bytes] = []

        def drop_one(line: bytes) -> list[str] | None:
            if line == b"#1,01" and not dropped:
                dropped.append(line)
                return None
            return original(line)

        amp._process = drop_one  # type: ignore[method-assign]
        await wait_for(lambda: len(dropped) == 1)
        await asyncio.sleep(0.4)
        assert c.state.available is True
        assert c.reconnect_count == 0
    finally:
        await c.stop()


# --- teardown ---------------------------------------------------------------------------


async def test_stop_cleans_up(amp: MockAmplifier) -> None:
    c = _client(amp)
    await c.start()
    assert _our_tasks()
    await c.stop()
    assert _our_tasks() == []
    assert c.state.available is False
    await wait_for(lambda: amp.client_count == 0)
    await c.stop()  # idempotent


async def test_stop_during_reconnect(amp: MockAmplifier, client: CXAClient) -> None:
    await amp.stop()
    await wait_for(lambda: client.state.available is False)
    await client.stop()
    assert _our_tasks() == []


async def test_connection_close_is_idempotent(amp: MockAmplifier) -> None:
    conn = await CXAConnection.open(TcpEndpoint(HOST, amp.port))  # type: ignore[attr-defined]
    await conn.close()
    await conn.close()
    with pytest.raises(CXANotConnectedError):
        await conn.request(p.GET_POWER, 0.1)


async def test_reader_crash_triggers_reconnect(
    amp: MockAmplifier, client: CXAClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unexpected bug in frame handling must not leave a zombie 'available' client."""
    conn = client._conn
    assert conn is not None

    def explode(_: object) -> None:
        raise ValueError("boom")

    monkeypatch.setattr(conn, "_dispatch", explode)
    await amp.front_panel(muted=True)
    await wait_for(lambda: client.state.available is False)
    await wait_for(lambda: client.state.available is True)
    assert client.state.muted is True


# --- a second TCP client on the bridge (H13: not supported, but must not mislead) ----
# The mock forwards every reply to every client, like one shared serial line. Whether
# the real W610 does the same is untested; these tests pin down our side only.


async def _second_client(amp: MockAmplifier) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    return await asyncio.open_connection(HOST, amp.port)  # type: ignore[attr-defined]


async def test_second_client_queries_do_not_disturb_state(
    amp: MockAmplifier, client: CXAClient
) -> None:
    _, writer = await _second_client(amp)
    try:
        for query in (b"#1,01\r", b"#1,03\r", b"#3,01\r", b"#13,02\r"):
            writer.write(query)
        await writer.drain()
        await asyncio.sleep(0.1)  # the replies reach our client as unsolicited frames
        assert client.state == AmplifierState(
            available=True,
            power=True,
            muted=False,
            source="20",
            protocol_version="1.0",
            firmware_version="SYNTHETIC-0.0",
        )
        await client.async_set_mute(True)  # and our own commands still work
        assert client.state.muted is True
    finally:
        writer.close()


async def test_second_client_write_is_reflected(amp: MockAmplifier, client: CXAClient) -> None:
    _, writer = await _second_client(amp)
    try:
        writer.write(b"#3,04,04\r")
        await writer.drain()
        await wait_for(lambda: client.state.source == "04")
    finally:
        writer.close()


async def test_foreign_reply_during_our_setter_is_never_a_false_success(
    amp: MockAmplifier, client: CXAClient
) -> None:
    """Replies carry no request ID: another client's reply can arrive first.

    The setter's value check must then refuse to report success, and the real
    reply (which follows) still sets the state.
    """
    amp.behaviour.reply_delay = 0.15
    task = asyncio.create_task(client.async_set_mute(True))
    await asyncio.sleep(0.03)
    await amp.send_raw(b"#02,03,0\r")  # e.g. the answer to someone else's mute query
    with pytest.raises(CXANotConfirmedError):
        await task
    await wait_for(lambda: client.state.muted is True)  # the amplifier's own reply wins
    assert amp.state.muted is True


# --- Serial endpoint -----------------------------------------------------------------
# serialx's socket:// transport lets the serial code path run against the TCP
# mock; a pty covers a real POSIX serial device. ESPHome serial proxy ports use
# the same serialx API, so they are covered by the integration, not here.


async def test_serial_endpoint_over_serialx_socket(amp: MockAmplifier) -> None:
    endpoint = SerialEndpoint(f"socket://{HOST}:{amp.port}")  # type: ignore[attr-defined]
    info = await fetch_device_info(endpoint)
    assert info.power is True
    client = CXAClient(endpoint, **FAST)  # type: ignore[arg-type]
    await client.start()
    try:
        await client.async_set_source("20")
        assert client.state.source == "20"
        await amp.front_panel(muted=True)
        await wait_for(lambda: client.state.muted is True)
    finally:
        await client.stop()


async def test_serial_endpoint_unopenable_port_is_connect_error() -> None:
    with pytest.raises(CXAConnectError):
        await fetch_device_info(SerialEndpoint("/dev/does-not-exist-cxa"), connect_timeout=0.5)


@pytest.mark.parametrize(
    ("url", "safe"),
    [
        ("/dev/serial/by-id/usb-FTDI_1", "/dev/serial/by-id/usb-FTDI_1"),
        ("COM3", "COM3"),
        ("esphome://10.0.0.5:6053/?port_name=Port+1&key=c2Vj%3D", "esphome://10.0.0.5:6053/"),
        ("esphome-hass://esphome/01ABC?port_name=Port+1", "esphome-hass://esphome/01ABC"),
        ("socket://user:hunter2@10.0.0.5:8899", "socket://10.0.0.5:8899"),
        ("esphome://10.0.0.5/#c2Vj", "esphome://10.0.0.5/"),
        ("esphome://[broken?key=c2Vj", "serial port (invalid URL)"),
    ],
)
def test_serial_endpoint_text_has_no_secrets(url: str, safe: str) -> None:
    endpoint = SerialEndpoint(url)
    assert str(endpoint) == safe
    assert endpoint.scrub(f"cannot open {url!r}") == f"cannot open {safe!r}"
    assert url not in repr(endpoint)


def test_serial_endpoint_scrubs_a_secret_quoted_on_its_own() -> None:
    endpoint = SerialEndpoint("esphome://u:p%40ss@10.0.0.5/?key=c2Vj%2Bcm%3D&password=hunter2")
    for secret in ("c2Vj%2Bcm%3D", "c2Vj+cm=", "hunter2", "p%40ss", "p@ss"):
        assert endpoint.scrub(f"bad value {secret}!") == "bad value **REDACTED**!"


async def test_connect_error_drops_a_cause_that_quotes_the_secret() -> None:
    # Without a port, serialx rejects the URL and quotes it in full.
    endpoint = SerialEndpoint(f"socket://{HOST}/?key=c2VjcmV0")
    with pytest.raises(CXAConnectError) as caught:
        await fetch_device_info(endpoint)
    assert "Invalid socket URI" in str(caught.value)
    assert "c2VjcmV0" not in "".join(traceback.format_exception(caught.value))


async def test_url_key_never_reaches_the_logs(
    amp: MockAmplifier, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    key = "c2VjcmV0LW5vaXNlLWtleQ"
    url = f"socket://{HOST}:{amp.port}/?key={key}"  # type: ignore[attr-defined]
    client = CXAClient(SerialEndpoint(url), **FAST)  # type: ignore[arg-type]
    await client.start()
    try:
        await amp.stop()
        await wait_for(lambda: "Reconnect failed" in caplog.text)
        assert client.last_error is not None
        assert key not in client.last_error
        await amp.start(HOST, amp.port)  # type: ignore[attr-defined]
        await wait_for(lambda: "Reconnected to" in caplog.text)
    finally:
        await client.stop()
    assert "Lost connection to" in caplog.text
    assert key not in caplog.text


async def test_reconnect_survives_serial_exceptions(
    amp: MockAmplifier, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ESPHome serial proxies raise SerialException, not OSError, while offline."""
    client = CXAClient(
        SerialEndpoint(f"socket://{HOST}:{amp.port}"),  # type: ignore[attr-defined]
        **FAST,  # type: ignore[arg-type]
    )
    await client.start()
    failures = 0
    real_open = serialx.open_serial_connection

    async def flaky_open(*args: object, **kwargs: object) -> object:
        nonlocal failures
        if failures < 2:
            failures += 1
            raise serialx.SerialException("device offline")
        return await real_open(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(serialx, "open_serial_connection", flaky_open)
    try:
        await amp.drop_clients()
        await wait_for(lambda: client.reconnect_count == 1)
        assert failures == 2
        assert client.state.available
    finally:
        await client.stop()


@pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX pty")
async def test_serial_endpoint_on_a_pty_runs_at_9600_8n1() -> None:
    import pty
    import termios
    import tty

    controller, device = pty.openpty()
    tty.setraw(controller)
    received = bytearray()

    def on_data() -> None:
        received.extend(os.read(controller, 1024))
        if received.endswith(b"\r"):
            for line in bytes(received).split(b"\r")[:-1]:
                replies = {b"#1,01": b"#02,01,0\r", b"#13,01": b"#14,01,1.1\r"}
                os.write(controller, replies.get(line, b"#00,02\r"))
            received.clear()

    loop = asyncio.get_running_loop()
    loop.add_reader(controller, on_data)
    try:
        info = await fetch_device_info(SerialEndpoint(os.ttyname(device)), request_timeout=1.0)
        attrs = termios.tcgetattr(device)
        assert attrs[4] == attrs[5] == termios.B9600  # ispeed, ospeed
        assert attrs[2] & termios.CSIZE == termios.CS8
        assert not attrs[2] & (termios.PARENB | termios.CSTOPB)
    finally:
        loop.remove_reader(controller)
        os.close(controller)
        os.close(device)
    assert info.power is False
    assert info.protocol_version == "1.1"
    assert info.firmware_version is None  # answered 00,02 by this stub
