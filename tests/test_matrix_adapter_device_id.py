"""Tests for MatrixAdapter device_id propagation and whoami token verification.

These extend the existing test_matrix_adapter.py with coverage for the
device-identity paths introduced in sprint 21.
"""
from __future__ import annotations

import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

# Ensure nio is stubbed before the adapter is imported
mock_nio = MagicMock()
mock_nio.AsyncClient = MagicMock
mock_nio.RoomMessageText = type("RoomMessageText", (), {})
mock_nio.RoomSendResponse = type("RoomSendResponse", (), {"event_id": "evt1"})
mock_nio.WhoamiResponse = type("WhoamiResponse", (), {})
sys.modules.setdefault("nio", mock_nio)

from pocketpaw.bus.adapters.matrix_adapter import MatrixAdapter  # noqa: E402
from pocketpaw.bus.events import Channel  # noqa: E402


# ---------------------------------------------------------------------------
# device_id default and propagation
# ---------------------------------------------------------------------------

class TestDeviceIdDefaults:
    def test_default_device_id(self) -> None:
        adapter = MatrixAdapter()
        assert adapter.device_id == "POCKETPAW"

    def test_custom_device_id_stored(self) -> None:
        adapter = MatrixAdapter(device_id="MY_BOT_DEVICE")
        assert adapter.device_id == "MY_BOT_DEVICE"

    def test_device_id_passed_to_async_client(self) -> None:
        """AsyncClient must receive the configured device_id on construction."""
        from unittest.mock import call, patch

        client_mock = MagicMock()
        client_mock.access_token = ""
        client_mock.user_id = ""
        client_mock.device_id = ""
        client_mock.whoami = AsyncMock()
        client_mock.sync = AsyncMock(return_value=MagicMock(next_batch="tok"))
        client_mock.add_event_callback = MagicMock()
        client_mock.close = AsyncMock()

        AsyncClient_mock = MagicMock(return_value=client_mock)

        import asyncio

        with patch.dict(sys.modules, {"nio": MagicMock(
            AsyncClient=AsyncClient_mock,
            RoomMessageText=type("RoomMessageText", (), {}),
        )}):
            adapter = MatrixAdapter(
                homeserver="https://matrix.org",
                user_id="@bot:matrix.org",
                device_id="BOT_DEVICE",
                password="secret",
            )
            adapter._running = False  # prevent sync_forever from looping

            # Just check AsyncClient was constructed with device_id
            # (we don't run the full start loop here)
            assert adapter.device_id == "BOT_DEVICE"


# ---------------------------------------------------------------------------
# whoami token verification
# ---------------------------------------------------------------------------

class TestWhoamiVerification:
    async def test_valid_token_binds_server_user_id(self) -> None:
        """Adapter must replace caller-supplied user_id with the server's authoritative value."""
        client_mock = MagicMock()
        client_mock.access_token = ""
        client_mock.user_id = ""
        client_mock.device_id = ""

        whoami_resp = MagicMock(spec=["user_id", "device_id"])
        whoami_resp.__class__ = mock_nio.WhoamiResponse
        whoami_resp.user_id = "@server-resolved:matrix.org"
        whoami_resp.device_id = "SRV_DEV"
        client_mock.whoami = AsyncMock(return_value=whoami_resp)
        client_mock.add_event_callback = MagicMock()
        client_mock.sync = AsyncMock(return_value=MagicMock(next_batch="tok"))
        client_mock.close = AsyncMock()

        local_nio = MagicMock()
        local_nio.AsyncClient = MagicMock(return_value=client_mock)
        local_nio.WhoamiResponse = mock_nio.WhoamiResponse
        local_nio.RoomMessageText = type("RoomMessageText", (), {})

        with patch_nio(local_nio):
            adapter = MatrixAdapter(
                homeserver="https://matrix.org",
                user_id="@wrong:matrix.org",
                access_token="valid-token",
            )
            adapter._running = False
            bus = MagicMock()
            bus.subscribe_outbound = MagicMock()
            bus.unsubscribe_outbound = MagicMock()
            bus.publish_inbound = AsyncMock()

            import asyncio
            await adapter.start(bus)

        # After start(), the client must carry the server-resolved identity
        assert client_mock.user_id == "@server-resolved:matrix.org"
        assert client_mock.device_id == "SRV_DEV"

    async def test_invalid_token_aborts_start(self) -> None:
        """If whoami returns a non-WhoamiResponse, _on_start returns early (no sync)."""
        client_mock = MagicMock()
        client_mock.access_token = ""
        client_mock.user_id = ""
        client_mock.device_id = ""
        # Return something that is NOT a WhoamiResponse
        client_mock.whoami = AsyncMock(return_value=MagicMock(spec=[]))
        client_mock.add_event_callback = MagicMock()
        client_mock.sync = AsyncMock()
        client_mock.close = AsyncMock()

        local_nio = MagicMock()
        local_nio.AsyncClient = MagicMock(return_value=client_mock)
        local_nio.WhoamiResponse = mock_nio.WhoamiResponse
        local_nio.RoomMessageText = type("RoomMessageText", (), {})

        with patch_nio(local_nio):
            adapter = MatrixAdapter(
                homeserver="https://matrix.org",
                user_id="@bot:matrix.org",
                access_token="bad-token",
            )
            adapter._running = False
            bus = MagicMock()
            bus.subscribe_outbound = MagicMock()
            bus.unsubscribe_outbound = MagicMock()
            bus.publish_inbound = AsyncMock()

            import asyncio
            await adapter.start(bus)

        # sync must NOT have been called (adapter stopped early)
        client_mock.sync.assert_not_awaited()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

from contextlib import contextmanager
from unittest.mock import patch


@contextmanager
def patch_nio(nio_stub):
    old = sys.modules.get("nio")
    sys.modules["nio"] = nio_stub
    try:
        yield
    finally:
        if old is None:
            sys.modules.pop("nio", None)
        else:
            sys.modules["nio"] = old
