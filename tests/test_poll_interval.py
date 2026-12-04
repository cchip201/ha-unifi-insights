# Copyright 2026 UniFi Insights contributors
"""The device and Protect coordinators' per-entry poll interval.

An entry stores no interval until one is chosen in the options flow. Then the
device coordinator, the Protect coordinator and the Protect sensor reconcile
timer poll at that interval, within 30 to 900 seconds.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock

import pytest
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from pytest_homeassistant.common import MockConfigEntry

from custom_components.unifi_insights.const import (
    CONF_POLL_INTERVAL,
    DOMAIN,
    MAX_POLL_INTERVAL,
    MIN_POLL_INTERVAL,
    SCAN_INTERVAL_DEVICE,
    SCAN_INTERVAL_PROTECT,
    poll_interval,
)
from custom_components.unifi_insights.coordinators.base import entry_poll_interval
from custom_components.unifi_insights.coordinators.device import (
    UnifiInsightsDeviceCoordinator,
)
from custom_components.unifi_insights.coordinators.protect import (
    UnifiInsightsProtectCoordinator,
)
from tests.fixtures.assertions import require_not_none

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

DEFAULT = timedelta(seconds=30)


def _entry(options: dict[str, Any] | None = None) -> MockConfigEntry:
    """Build a config entry with the given options."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="UniFi Insights",
        data={"connection_type": "local", "api_key": "test_api_key"},
        options=options or {},
        unique_id="poll_interval_entry",
        entry_id="poll_interval_entry",
    )


async def _coordinators(
    hass: HomeAssistant, entry: MockConfigEntry
) -> tuple[UnifiInsightsDeviceCoordinator, UnifiInsightsProtectCoordinator]:
    """Build the device and Protect coordinators of an entry."""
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


def test_no_option_keeps_the_default() -> None:
    """Without an option the caller's default applies."""
    assert poll_interval({}, DEFAULT) == DEFAULT
    assert poll_interval(None, DEFAULT) == DEFAULT


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (60, 60),
        (45.0, 45),
        ("300", 300),
        (MIN_POLL_INTERVAL, MIN_POLL_INTERVAL),
        (MAX_POLL_INTERVAL, MAX_POLL_INTERVAL),
        (5, MIN_POLL_INTERVAL),
        (5000, MAX_POLL_INTERVAL),
    ],
)
def test_an_option_is_whole_seconds_within_bounds(value: Any, expected: int) -> None:
    """A stored value is read as whole seconds and clamped to the bounds."""
    assert poll_interval({CONF_POLL_INTERVAL: value}, DEFAULT) == timedelta(
        seconds=expected
    )


@pytest.mark.parametrize("value", ["soon", True, None, [60]])
def test_an_unusable_option_falls_back_to_the_default(value: Any) -> None:
    """A value that is not a number is ignored."""
    assert poll_interval({CONF_POLL_INTERVAL: value}, DEFAULT) == DEFAULT


async def test_no_option_keeps_both_coordinators_at_thirty_seconds(
    hass: HomeAssistant,
) -> None:
    """Without an option the device and Protect coordinators poll as before."""
    entry = _entry()
    device, protect = await _coordinators(hass, entry)
    try:
        assert entry_poll_interval(entry, SCAN_INTERVAL_DEVICE) == DEFAULT
        assert device.update_interval == SCAN_INTERVAL_DEVICE
        assert protect.update_interval == SCAN_INTERVAL_PROTECT
        assert protect._sensor_reconcile_interval == SCAN_INTERVAL_PROTECT
    finally:
        await protect.async_shutdown()


async def test_the_option_sets_both_coordinators_and_the_reconcile_timer(
    hass: HomeAssistant,
) -> None:
    """The option drives both polls and the Protect sensor reconcile timer."""
    device, protect = await _coordinators(hass, _entry({CONF_POLL_INTERVAL: 300}))
    try:
        assert device.update_interval == timedelta(seconds=300)
        assert protect.update_interval == timedelta(seconds=300)
        # The independent timer must not undo the slower poll with its own calls.
        assert protect._sensor_reconcile_interval == timedelta(seconds=300)
    finally:
        await protect.async_shutdown()


def _suggested(result: Any, key: str) -> Any:
    """Return the suggested value of a field in an options form."""
    schema = require_not_none(result["data_schema"])
    for marker in schema.schema:
        if marker == key:
            return (marker.description or {}).get("suggested_value")
    pytest.fail(f"{key} is not in the options form")


async def test_the_options_form_suggests_nothing_until_an_interval_is_stored(
    hass: HomeAssistant,
) -> None:
    """A new entry shows an empty field, so the default applies until it is set."""
    entry = _entry()
    entry.add_to_hass(hass)

    result = await hass.config_entries.options.async_init(entry.entry_id)

    assert result["type"] == FlowResultType.FORM
    assert _suggested(result, CONF_POLL_INTERVAL) is None


async def test_the_options_form_suggests_the_stored_interval(
    hass: HomeAssistant,
) -> None:
    """A stored interval is shown, so it can be changed or cleared."""
    entry = _entry({CONF_POLL_INTERVAL: 300})
    entry.add_to_hass(hass)

    result = await hass.config_entries.options.async_init(entry.entry_id)

    assert _suggested(result, CONF_POLL_INTERVAL) == 300


async def test_the_options_form_stores_whole_seconds(hass: HomeAssistant) -> None:
    """The number selector returns a float; the options keep an integer."""
    entry = _entry()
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
    """Submitting the form without the field removes the stored interval."""
    entry = _entry({CONF_POLL_INTERVAL: 300})
    entry.add_to_hass(hass)

    result = await hass.config_entries.options.async_init(entry.entry_id)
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
    assert poll_interval(result["data"], DEFAULT) == DEFAULT


@pytest.mark.parametrize("value", [MIN_POLL_INTERVAL - 1, MAX_POLL_INTERVAL + 1])
async def test_the_options_form_refuses_an_interval_out_of_bounds(
    hass: HomeAssistant, value: int
) -> None:
    """The selector holds the interval to its bounds."""
    entry = _entry()
    entry.add_to_hass(hass)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(
            result["flow_id"],
            user_input={
                "track_wifi_clients": False,
                "track_wired_clients": False,
                "client_control": True,
                CONF_POLL_INTERVAL: value,
            },
        )
