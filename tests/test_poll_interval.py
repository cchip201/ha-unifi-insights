# Copyright 2026 UniFi Insights contributors
"""cmcore (backlog 663): the device and Protect coordinators' per-entry poll interval.

A cloud entry is polled through UniFi's remote connector, which answered HTTP 408
(connector timeout) about 35 times an hour on the offsite console under the 30 s
poll. Since upstream #558 (v2026.12.4) cloud entries default to 60 s with an adaptive
back-off on HTTP 408 and 429, local entries keep 30 s, and the options flow can set
either; the back-off then runs from the interval the entry is set to.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.const import CONF_API_KEY, CONF_HOST, CONF_VERIFY_SSL
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant.common import MockConfigEntry

from custom_components.unifi_insights.const import (
    CONF_CONNECTION_TYPE,
    CONF_POLL_INTERVAL,
    CONNECTION_TYPE_LOCAL,
    CONNECTION_TYPE_REMOTE,
    DOMAIN,
    poll_interval_seconds,
)
from custom_components.unifi_insights.coordinators.base import entry_poll_interval
from custom_components.unifi_insights.coordinators.device import (
    UnifiInsightsDeviceCoordinator,
)
from custom_components.unifi_insights.coordinators.device_fetch import (
    async_fetch_device_details,
)
from custom_components.unifi_insights.coordinators.protect import (
    UnifiInsightsProtectCoordinator,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


def _entry(connection_type: str, options: dict | None = None) -> MockConfigEntry:
    data = {CONF_CONNECTION_TYPE: connection_type, CONF_API_KEY: "test_api_key"}
    if connection_type == CONNECTION_TYPE_LOCAL:
        data |= {CONF_HOST: "https://192.168.1.1", CONF_VERIFY_SSL: False}
    return MockConfigEntry(
        version=1,
        minor_version=0,
        domain=DOMAIN,
        title=f"UniFi Insights ({connection_type})",
        data=data,
        options=options or {},
        source="user",
        unique_id=f"poll_{connection_type}",
        entry_id=f"poll_{connection_type}_entry",
    )


async def _coordinators(
    hass: HomeAssistant, entry: MockConfigEntry
) -> tuple[UnifiInsightsDeviceCoordinator, UnifiInsightsProtectCoordinator]:
    entry.add_to_hass(hass)
    device = UnifiInsightsDeviceCoordinator(
        hass=hass,
        network_client=MagicMock(),
        protect_client=None,
        entry=entry,
        config_coordinator=MagicMock(),
    )
    protect = UnifiInsightsProtectCoordinator(
        hass=hass,
        network_client=MagicMock(),
        protect_client=MagicMock(),
        entry=entry,
    )
    return device, protect


def test_defaults_follow_the_connection_type() -> None:
    assert poll_interval_seconds(CONNECTION_TYPE_LOCAL, {}) == 30
    assert poll_interval_seconds(CONNECTION_TYPE_REMOTE, {}) == 60
    # An entry from before connection types existed is local.
    assert poll_interval_seconds(None, None) == 30


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (60, 60),
        (45.0, 45),
        ("300", 300),
        (5, 30),
        (5000, 900),
        ("soon", 60),
        (True, 60),
        (None, 60),
    ],
)
def test_an_option_is_whole_seconds_within_bounds(value, expected) -> None:
    assert (
        poll_interval_seconds(CONNECTION_TYPE_REMOTE, {CONF_POLL_INTERVAL: value})
        == expected
    )


async def test_a_cloud_entry_polls_devices_and_protect_every_minute(
    hass: HomeAssistant,
) -> None:
    device, protect = await _coordinators(hass, _entry(CONNECTION_TYPE_REMOTE))
    try:
        assert device.update_interval == timedelta(seconds=60)
        assert protect.update_interval == timedelta(seconds=60)
        # The independent sensor reconcile timer must not undo the slower poll.
        assert protect._sensor_reconcile_interval == timedelta(seconds=60)
    finally:
        await protect.async_shutdown()


async def test_a_local_entry_keeps_thirty_seconds(hass: HomeAssistant) -> None:
    entry = _entry(CONNECTION_TYPE_LOCAL)
    device, protect = await _coordinators(hass, entry)
    try:
        assert entry_poll_interval(entry) == timedelta(seconds=30)
        assert device.update_interval == timedelta(seconds=30)
        assert protect.update_interval == timedelta(seconds=30)
        assert protect._sensor_reconcile_interval == timedelta(seconds=30)
    finally:
        await protect.async_shutdown()


async def test_the_option_overrides_the_default(hass: HomeAssistant) -> None:
    device, protect = await _coordinators(
        hass, _entry(CONNECTION_TYPE_LOCAL, {CONF_POLL_INTERVAL: 300})
    )
    try:
        assert device.update_interval == timedelta(seconds=300)
        assert protect.update_interval == timedelta(seconds=300)
        assert protect._sensor_reconcile_interval == timedelta(seconds=300)
    finally:
        await protect.async_shutdown()


async def test_the_back_off_runs_from_the_cloud_default(hass: HomeAssistant) -> None:
    device, protect = await _coordinators(hass, _entry(CONNECTION_TYPE_REMOTE))
    try:
        assert device._poll_backoff is not None
        assert protect._poll_backoff is not None
        assert device._poll_backoff.base_interval == timedelta(seconds=60)
        assert protect._poll_backoff.base_interval == timedelta(seconds=60)
    finally:
        await protect.async_shutdown()


async def test_the_back_off_runs_from_the_option_when_one_is_set(
    hass: HomeAssistant,
) -> None:
    device, protect = await _coordinators(
        hass, _entry(CONNECTION_TYPE_REMOTE, {CONF_POLL_INTERVAL: 240})
    )
    try:
        assert device._poll_backoff is not None
        assert protect._poll_backoff is not None
        assert device._poll_backoff.base_interval == timedelta(seconds=240)
        assert protect._poll_backoff.base_interval == timedelta(seconds=240)
    finally:
        await protect.async_shutdown()


def _suggested(result, key: str):
    for marker in result["data_schema"].schema:
        if marker == key:
            return (marker.description or {}).get("suggested_value")
    pytest.fail(f"{key} is not in the options form")


async def test_the_options_form_suggests_the_interval_in_force(
    hass: HomeAssistant,
) -> None:
    entry = _entry(CONNECTION_TYPE_REMOTE)
    entry.add_to_hass(hass)

    result = await hass.config_entries.options.async_init(entry.entry_id)

    assert result["type"] == FlowResultType.FORM
    assert _suggested(result, CONF_POLL_INTERVAL) == 60


async def test_the_options_form_stores_whole_seconds(hass: HomeAssistant) -> None:
    entry = _entry(CONNECTION_TYPE_REMOTE)
    entry.add_to_hass(hass)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        user_input={
            "track_wifi_clients": False,
            "track_wired_clients": False,
            "client_control": True,
            CONF_POLL_INTERVAL: 180.0,
        },
    )

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_POLL_INTERVAL] == 180
    assert isinstance(result["data"][CONF_POLL_INTERVAL], int)


async def test_a_cleared_interval_returns_to_the_default(hass: HomeAssistant) -> None:
    entry = _entry(CONNECTION_TYPE_REMOTE, {CONF_POLL_INTERVAL: 300})
    entry.add_to_hass(hass)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert _suggested(result, CONF_POLL_INTERVAL) == 300
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        user_input={
            "track_wifi_clients": False,
            "track_wired_clients": False,
            "client_control": True,
        },
    )

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert CONF_POLL_INTERVAL not in result["data"]
    assert poll_interval_seconds(CONNECTION_TYPE_REMOTE, result["data"]) == 60


async def test_the_device_details_read_is_bounded_by_the_entry_interval(
    hass: HomeAssistant,
) -> None:
    entry = _entry(CONNECTION_TYPE_LOCAL, {CONF_POLL_INTERVAL: 300})
    device, protect = await _coordinators(hass, entry)
    try:
        with patch(
            "custom_components.unifi_insights.coordinators.device."
            "async_fetch_device_details",
            new=AsyncMock(return_value=("d1", None, None)),
        ) as fetch:
            await device._fetch_device_details("s1", {"id": "d1"}, "v1")
        assert fetch.await_args is not None
        assert fetch.await_args.kwargs["details_timeout"] == timedelta(seconds=300)
    finally:
        await protect.async_shutdown()


async def test_a_device_details_read_past_its_bound_is_marked_unavailable() -> None:
    async def _never_answers(site_id: str, device_id: str) -> None:
        await asyncio.sleep(5)

    client = MagicMock()
    client.devices.get = _never_answers

    _, _, ports = await async_fetch_device_details(
        network_client=client,
        site_id="s1",
        device={"id": "d1", "features": ["switching"]},
        source="v1",
        radio_details_by_site={},
        port_details_by_site={},
        aliases={},
        last_attempts={},
        details_semaphore=asyncio.Semaphore(1),
        normalize_mac=lambda value: None,
        model_to_dict=lambda model: {},
        is_unsupported_response=lambda err: False,
        monotonic=lambda: 100.0,
        details_timeout=timedelta(milliseconds=10),
    )

    assert ports == {"reported": False, "available": False}
