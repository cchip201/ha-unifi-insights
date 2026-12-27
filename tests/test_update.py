# Copyright 2026 UniFi Insights contributors
"""Tests for UniFi Insights update platform."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock

import pytest
from homeassistant.components.update import (
    DOMAIN as UPDATE_DOMAIN,
)
from homeassistant.components.update import (
    UpdateEntity,
    UpdateEntityStateAttribute,
    UpdateService,
)
from homeassistant.components.update import (
    async_setup as async_setup_update,
)
from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.const import (
    ATTR_ENTITY_ID,
    STATE_OFF,
    STATE_ON,
    STATE_UNKNOWN,
)
from pytest_homeassistant.common import MockConfigEntry, MockEntityPlatform

from custom_components.unifi_insights.const import (
    CONF_CONNECTION_TYPE,
    CONNECTION_TYPE_LOCAL,
    CONNECTION_TYPE_REMOTE,
    DOMAIN,
)
from custom_components.unifi_insights.firmware_updates import UPDATE_AVAILABLE
from custom_components.unifi_insights.update import (
    PARALLEL_UPDATES,
    UnifiApplicationFirmwareUpdate,
    UnifiConsoleFirmwareUpdate,
    UnifiNetworkDeviceUpdate,
    UnifiProtectDeviceFirmwareUpdate,
    async_setup_entry,
)
from tests.fixtures.assertions import patch_attribute, require_mock, require_not_none
from tests.fixtures.entities import EntityCollector
from tests.fixtures.facade_data import (
    facade_data,
    set_availability,
    with_device_fields,
    with_network_device,
    with_protect_collection,
    with_sections,
)
from tests.fixtures.firmware_updates import (
    CAMERA,
    CHIME,
    HOST,
    OTHER_HOST,
    console_device,
    controller,
    device_record,
    host_record,
    site_manager_snapshot,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from homeassistant.core import HomeAssistant


class TestParallelUpdates:
    """Test PARALLEL_UPDATES constant."""

    def test_parallel_updates_value(self) -> None:
        """Test that PARALLEL_UPDATES is set correctly."""
        assert PARALLEL_UPDATES == 0


class TestAsyncSetupEntry:
    """Tests for async_setup_entry function."""

    @pytest.fixture
    def mock_coordinator(self) -> MagicMock:
        """Create mock coordinator."""
        coordinator = MagicMock()
        coordinator.protect_client = MagicMock()
        coordinator.network_client = MagicMock()
        coordinator.network_client.base_url = "https://192.168.1.1"
        coordinator.data = {
            "sites": {"site1": {"id": "site1", "meta": {"name": "Test Site"}}},
            "devices": {"site1": {}},
            "clients": {"site1": {}},
            "protect": {
                "cameras": {},
                "lights": {},
                "sensors": {},
                "nvrs": {},
                "viewers": {},
                "chimes": {},
            },
        }
        return coordinator

    @pytest.mark.asyncio
    async def test_setup_entry_no_devices(
        self, hass: HomeAssistant, mock_coordinator: MagicMock
    ) -> None:
        """Test setup when no devices present."""
        mock_entry = MagicMock()
        mock_entry.runtime_data = MagicMock()
        mock_entry.runtime_data.coordinator = mock_coordinator

        async_add_entities = MagicMock()

        await async_setup_entry(hass, mock_entry, async_add_entities)

        async_add_entities.assert_called_once()
        entities = async_add_entities.call_args[0][0]
        assert len(entities) == 0

    @pytest.mark.asyncio
    async def test_setup_entry_with_network_devices(
        self, hass: HomeAssistant, mock_coordinator: MagicMock
    ) -> None:
        """Test setup with network devices present."""
        mock_coordinator.data = with_network_device(
            mock_coordinator.data,
            "site1",
            "device1",
            {
                "id": "device1",
                "name": "Test Switch",
                "model": "USW-24-POE",
                "state": "ONLINE",
                "firmwareVersion": "6.5.55",
                "upgradeAvailable": True,
                "upgradableFirmwareVersion": "6.6.65",
            },
        )

        mock_entry = MagicMock()
        mock_entry.runtime_data = MagicMock()
        mock_entry.runtime_data.coordinator = mock_coordinator

        async_add_entities = MagicMock()

        await async_setup_entry(hass, mock_entry, async_add_entities)

        async_add_entities.assert_called_once()
        entities = async_add_entities.call_args[0][0]
        assert len(entities) == 1
        assert isinstance(entities[0], UnifiNetworkDeviceUpdate)

    @pytest.mark.asyncio
    async def test_setup_entry_with_protect_devices(
        self, hass: HomeAssistant, mock_coordinator: MagicMock
    ) -> None:
        """Test setup with Protect devices — no Protect update entities created."""
        mock_coordinator.data = with_protect_collection(
            mock_coordinator.data,
            "cameras",
            {
                "camera1": {
                    "id": "camera1",
                    "name": "Test Camera",
                    "state": "CONNECTED",
                }
            },
        )

        mock_entry = MagicMock()
        mock_entry.runtime_data = MagicMock()
        mock_entry.runtime_data.coordinator = mock_coordinator

        async_add_entities = MagicMock()

        await async_setup_entry(hass, mock_entry, async_add_entities)

        async_add_entities.assert_called_once()
        entities = async_add_entities.call_args[0][0]
        # No entities — no network devices and Protect devices don't get update entities
        assert len(entities) == 0

    @pytest.mark.asyncio
    async def test_setup_entry_no_protect_client(
        self, hass: HomeAssistant, mock_coordinator: MagicMock
    ) -> None:
        """Test setup without Protect API."""
        mock_coordinator.protect_client = None
        mock_coordinator.data = with_network_device(
            mock_coordinator.data,
            "site1",
            "device1",
            {
                "id": "device1",
                "name": "Test Switch",
                "model": "USW-24-POE",
                "state": "ONLINE",
            },
        )

        mock_entry = MagicMock()
        mock_entry.runtime_data = MagicMock()
        mock_entry.runtime_data.coordinator = mock_coordinator

        async_add_entities = MagicMock()

        await async_setup_entry(hass, mock_entry, async_add_entities)

        async_add_entities.assert_called_once()
        entities = async_add_entities.call_args[0][0]
        # Should only have network device, no Protect devices
        assert len(entities) == 1
        assert isinstance(entities[0], UnifiNetworkDeviceUpdate)


class TestUnifiNetworkDeviceUpdate:
    """Tests for UnifiNetworkDeviceUpdate entity."""

    @pytest.fixture
    def mock_coordinator(self) -> MagicMock:
        """Create mock coordinator."""
        coordinator = MagicMock()
        coordinator.protect_client = None
        coordinator.network_client = MagicMock()
        coordinator.network_client.base_url = "https://192.168.1.1"
        coordinator.last_update_success = True
        coordinator.data = {
            "sites": {"site1": {"id": "site1", "meta": {"name": "Test Site"}}},
            "devices": {
                "site1": {
                    "device1": {
                        "id": "device1",
                        "name": "Test Switch",
                        "model": "USW-24-POE",
                        "state": "ONLINE",
                        "firmwareVersion": "6.5.55",
                        "firmwareUpdatable": True,
                        "macAddress": "AA:BB:CC:DD:EE:FF",
                    }
                }
            },
            "clients": {"site1": {}},
            "protect": {
                "cameras": {},
                "lights": {},
                "sensors": {},
                "nvrs": {},
                "viewers": {},
                "chimes": {},
            },
        }
        return coordinator

    def test_initialization(self, mock_coordinator: MagicMock) -> None:
        """Test entity initialization."""
        entity = UnifiNetworkDeviceUpdate(
            coordinator=mock_coordinator,
            site_id="site1",
            device_id="device1",
        )

        assert entity._site_id == "site1"
        assert entity._device_id == "device1"

    def test_unique_id(self, mock_coordinator: MagicMock) -> None:
        """Test unique ID is set correctly."""
        entity = UnifiNetworkDeviceUpdate(
            coordinator=mock_coordinator,
            site_id="site1",
            device_id="device1",
        )

        assert "device1" in require_not_none(entity._attr_unique_id)
        assert "update" in require_not_none(entity._attr_unique_id)

    def test_installed_version(self, mock_coordinator: MagicMock) -> None:
        """Test installed version property."""
        entity = UnifiNetworkDeviceUpdate(
            coordinator=mock_coordinator,
            site_id="site1",
            device_id="device1",
        )

        assert entity.installed_version == "6.5.55"

    def test_latest_version_available(self, mock_coordinator: MagicMock) -> None:
        """Test latest version when update available."""
        entity = UnifiNetworkDeviceUpdate(
            coordinator=mock_coordinator,
            site_id="site1",
            device_id="device1",
        )

        # When firmwareUpdatable=True but no upgrade version field, the latest
        # version is the placeholder, never a version built from the installed one
        assert entity.latest_version == UPDATE_AVAILABLE
        assert entity.state == STATE_ON

    def test_latest_version_with_upgrade_firmware(
        self, mock_coordinator: MagicMock
    ) -> None:
        """Test latest version returns actual firmware version when available."""
        mock_coordinator.data = with_device_fields(
            mock_coordinator.data, "site1", "device1", upgradeToFirmware="7.0.0"
        )

        entity = UnifiNetworkDeviceUpdate(
            coordinator=mock_coordinator,
            site_id="site1",
            device_id="device1",
        )

        assert entity.latest_version == "7.0.0"
        assert entity.state == STATE_ON

    def test_latest_version_no_update(self, mock_coordinator: MagicMock) -> None:
        """Test latest version when no update available."""
        mock_coordinator.data = with_device_fields(
            mock_coordinator.data, "site1", "device1", firmwareUpdatable=False
        )

        entity = UnifiNetworkDeviceUpdate(
            coordinator=mock_coordinator,
            site_id="site1",
            device_id="device1",
        )

        assert entity.latest_version == entity.installed_version
        assert entity.state == STATE_OFF

    def test_available_when_coordinator_success(
        self, mock_coordinator: MagicMock
    ) -> None:
        """Test availability when coordinator update succeeds."""
        mock_coordinator.last_update_success = True

        entity = UnifiNetworkDeviceUpdate(
            coordinator=mock_coordinator,
            site_id="site1",
            device_id="device1",
        )

        assert entity.available is True

    def test_unavailable_when_coordinator_fails(
        self, mock_coordinator: MagicMock
    ) -> None:
        """Test availability when coordinator update fails."""
        set_availability(mock_coordinator, device=False)

        entity = UnifiNetworkDeviceUpdate(
            coordinator=mock_coordinator,
            site_id="site1",
            device_id="device1",
        )

        assert entity.available is False

    def test_device_info(self, mock_coordinator: MagicMock) -> None:
        """Test device info is set correctly."""
        entity = UnifiNetworkDeviceUpdate(
            coordinator=mock_coordinator,
            site_id="site1",
            device_id="device1",
        )

        device_info = entity.device_info
        assert device_info is not None


class TestNetworkDeviceUpdateEdgeCases:
    """Test edge cases for UnifiNetworkDeviceUpdate."""

    @pytest.fixture
    def mock_coordinator(self) -> MagicMock:
        """Create mock coordinator."""
        coordinator = MagicMock()
        coordinator.protect_client = None
        coordinator.network_client = MagicMock()
        coordinator.network_client.base_url = "https://192.168.1.1"
        coordinator.last_update_success = True
        coordinator.data = {
            "sites": {"site1": {"id": "site1", "meta": {"name": "Test Site"}}},
            "devices": {
                "site1": {
                    "device1": {
                        "id": "device1",
                        "name": "Test Switch",
                        "model": "USW-24-POE",
                        "state": "ONLINE",
                        "firmwareVersion": "6.5.55",
                    }
                }
            },
            "clients": {"site1": {}},
            "protect": {
                "cameras": {},
                "lights": {},
                "sensors": {},
                "nvrs": {},
                "viewers": {},
                "chimes": {},
            },
        }
        return coordinator

    def test_device_without_mac(self, mock_coordinator: MagicMock) -> None:
        """Test device initialization without MAC address."""
        # Device has no MAC
        mock_coordinator.data = with_device_fields(
            mock_coordinator.data, "site1", "device1", macAddress=None
        )

        entity = UnifiNetworkDeviceUpdate(
            coordinator=mock_coordinator,
            site_id="site1",
            device_id="device1",
        )

        # Should still initialize without connections
        assert entity._attr_device_info is not None

    def test_installed_version_no_device_data(
        self, mock_coordinator: MagicMock
    ) -> None:
        """Test installed version when device data is missing."""
        entity = UnifiNetworkDeviceUpdate(
            coordinator=mock_coordinator,
            site_id="site1",
            device_id="device1",
        )
        # Remove device data after entity creation
        mock_coordinator.data = with_sections(
            mock_coordinator.data, devices={"site1": {}}
        )

        assert entity.installed_version is None

    def test_latest_version_no_device_data(self, mock_coordinator: MagicMock) -> None:
        """Test latest version when device data is missing."""
        entity = UnifiNetworkDeviceUpdate(
            coordinator=mock_coordinator,
            site_id="site1",
            device_id="device1",
        )
        # Remove device data after entity creation
        mock_coordinator.data = with_sections(
            mock_coordinator.data, devices={"site1": {}}
        )

        assert entity.latest_version is None

    def test_in_progress_when_upgrading(self, mock_coordinator: MagicMock) -> None:
        """Test in_progress property when device is upgrading."""
        mock_coordinator.data = with_device_fields(
            mock_coordinator.data, "site1", "device1", state="UPGRADING"
        )

        entity = UnifiNetworkDeviceUpdate(
            coordinator=mock_coordinator,
            site_id="site1",
            device_id="device1",
        )

        assert entity.in_progress is True

    def test_in_progress_when_not_upgrading(self, mock_coordinator: MagicMock) -> None:
        """Test in_progress property when device is not upgrading."""
        entity = UnifiNetworkDeviceUpdate(
            coordinator=mock_coordinator,
            site_id="site1",
            device_id="device1",
        )

        assert entity.in_progress is False

    def test_in_progress_no_device_data(self, mock_coordinator: MagicMock) -> None:
        """Test in_progress property when device data is missing."""
        entity = UnifiNetworkDeviceUpdate(
            coordinator=mock_coordinator,
            site_id="site1",
            device_id="device1",
        )
        # Remove device data after entity creation
        mock_coordinator.data = with_sections(
            mock_coordinator.data, devices={"site1": {}}
        )

        assert entity.in_progress is False

    @pytest.mark.asyncio
    async def test_async_added_to_hass(self, mock_coordinator: MagicMock) -> None:
        """Test async_added_to_hass method."""
        entity = UnifiNetworkDeviceUpdate(
            coordinator=mock_coordinator,
            site_id="site1",
            device_id="device1",
        )

        # Mock the HA methods
        entity.async_on_remove = MagicMock()
        mock_coordinator.async_add_listener = MagicMock(return_value="remove_callback")

        await entity.async_added_to_hass()

        mock_coordinator.async_add_listener.assert_called_once()
        entity.async_on_remove.assert_called_once_with("remove_callback")

    def test_handle_coordinator_update(
        self, mock_coordinator: MagicMock, monkeypatch
    ) -> None:
        """Test _handle_coordinator_update method."""
        entity = UnifiNetworkDeviceUpdate(
            coordinator=mock_coordinator,
            site_id="site1",
            device_id="device1",
        )

        # Mock async_write_ha_state
        patch_attribute(monkeypatch, entity, "async_write_ha_state", MagicMock())

        entity._handle_coordinator_update()

        require_mock(entity.async_write_ha_state).assert_called_once()

    def test_latest_version_update_available_no_version_and_no_installed(
        self, mock_coordinator: MagicMock
    ) -> None:
        """Test latest version fallback when updatable but versions are missing."""
        mock_coordinator.data = with_network_device(
            mock_coordinator.data,
            "site1",
            "device1",
            {
                "id": "device1",
                "name": "Test Switch",
                "firmwareUpdatable": True,
            },
        )
        entity = UnifiNetworkDeviceUpdate(
            coordinator=mock_coordinator,
            site_id="site1",
            device_id="device1",
        )
        # Without an installed version the state cannot be told: unknown
        assert entity.latest_version is None
        assert entity.state is None


def _coordinator(data: Any) -> MagicMock:
    """Return a coordinator mock publishing ``data``."""
    coordinator = MagicMock()
    coordinator.last_update_success = True
    coordinator.data = data
    return coordinator


def _network_entity(
    record: dict[str, Any], site_manager: dict[str, Any] | None = None
) -> UnifiNetworkDeviceUpdate:
    """Return a Network device update entity over one record."""
    data = with_network_device(
        facade_data(site_manager=site_manager) if site_manager else facade_data(),
        "site1",
        "device1",
        {"id": "device1", "name": "Switch", **record},
    )
    return UnifiNetworkDeviceUpdate(_coordinator(data), "site1", "device1")


class TestUpdateStateReadsOn:
    """A waiting update reads as on, through Home Assistant's own state logic.

    These tests use the real ``UpdateEntity.state`` and ``AwesomeVersion``: the
    bug they pin was invisible to tests that set the state directly.
    """

    def test_a_version_built_from_the_installed_one_reads_off(self) -> None:
        """The old ``7.5.15+update`` reads as not newer: the trap stays pinned."""
        trap = UpdateEntity()
        trap._attr_installed_version = "7.5.15"
        trap._attr_latest_version = "7.5.15+update"
        assert trap.state == STATE_OFF

    def test_legacy_upgradable_names_the_target(self) -> None:
        """The legacy flag and upgrade_to_firmware turn the entity on."""
        entity = _network_entity(
            {
                "firmwareVersion": "7.5.15",
                "firmwareUpdatable": False,
                "upgradable": True,
                "upgradeToFirmware": "7.6.11",
            }
        )
        assert entity.state == STATE_ON
        assert entity.installed_version == "7.5.15"
        assert entity.latest_version == "7.6.11"

    def test_v1_flag_without_a_target_reads_on(self) -> None:
        """firmwareUpdatable with no version still reads as on."""
        entity = _network_entity(
            {"firmwareVersion": "7.5.15", "firmwareUpdatable": True}
        )
        assert entity.state == STATE_ON
        assert entity.latest_version == UPDATE_AVAILABLE
        assert entity.latest_version != "7.5.15+update"

    def test_up_to_date_reads_off(self) -> None:
        """No flag: latest is installed and the entity is off."""
        entity = _network_entity(
            {"firmwareVersion": "7.6.11", "firmwareUpdatable": False}
        )
        assert entity.state == STATE_OFF
        assert entity.latest_version == "7.6.11"

    def test_cloud_device_flagged_by_site_manager_reads_on(self) -> None:
        """A cloud entry's device the v1 flag misses is caught by Site Manager."""
        snapshot = site_manager_snapshot(
            devices=[
                device_record(
                    "aabbccddeeff",
                    "Switch",
                    product_line="network",
                    firmware_status="updateAvailable",
                )
            ],
            selected_host_id=HOST,
        )
        entity = _network_entity(
            {
                "firmwareVersion": "7.5.15",
                "firmwareUpdatable": False,
                "macAddress": "AA:BB:CC:DD:EE:FF",
            },
            snapshot,
        )
        assert entity.state == STATE_ON
        assert entity.latest_version == UPDATE_AVAILABLE

    def test_site_manager_without_a_selected_host_is_not_read(self) -> None:
        """A local entry has no console to ask Site Manager about."""
        snapshot = site_manager_snapshot()
        entity = _network_entity(
            {"firmwareVersion": "7.5.15", "macAddress": "AA:BB:CC:DD:EE:FF"},
            snapshot,
        )
        assert entity.state == STATE_OFF

    def test_extra_state_attributes(self) -> None:
        """The source and whether the target is known are exposed."""
        entity = _network_entity({"firmwareVersion": "1.0.0", "upgradable": True})
        assert entity.extra_state_attributes == {
            "firmware_source": "network",
            "update_target_known": False,
        }

    def test_no_device_record_has_no_attributes(self) -> None:
        """A device gone from the snapshot has nothing to show."""
        entity = _network_entity({"firmwareVersion": "1.0.0"})
        entity.coordinator.data = with_sections(
            entity.coordinator.data, devices={"site1": {}}
        )
        assert entity.extra_state_attributes is None
        assert entity.state is None


def _site_manager_entity[T](
    cls: type[T], snapshot: dict[str, Any] | None = None, *args: str
) -> T:
    """Return a Site Manager update entity over a snapshot."""
    data = facade_data(site_manager=snapshot or site_manager_snapshot())
    return cls(_coordinator(data), HOST, *args)  # type: ignore[call-arg]


class TestSiteManagerUpdateEntities:
    """Console operating system, application and Protect device entities."""

    def test_console_waiting_update_reads_on(self) -> None:
        """A console with a waiting operating system reads on, with schedule."""
        entity = _site_manager_entity(
            UnifiConsoleFirmwareUpdate,
            site_manager_snapshot(host=host_record(latest="6.0.20")),
        )
        assert entity.state == STATE_ON
        assert entity.installed_version == "6.0.19"
        assert entity.latest_version == "6.0.20"
        attributes = require_not_none(entity.extra_state_attributes)
        assert attributes["schedule_frequency"] == "weekly"
        assert attributes["schedule_day"] == 3
        assert attributes["schedule_hour"] == 1
        assert attributes["release_channel"] == "release"
        assert attributes["early_access"] is False

    def test_console_up_to_date_reads_off(self) -> None:
        """Nothing waiting: off, latest is the installed version."""
        entity = _site_manager_entity(UnifiConsoleFirmwareUpdate)
        assert entity.state == STATE_OFF
        assert entity.latest_version == "6.0.19"
        assert entity.unique_id == f"site_manager_{HOST}_console_firmware_update"
        assert entity.translation_key == "console_firmware"

    def test_console_device_info(self) -> None:
        """The console is named like every Network device: name and address."""
        entity = _site_manager_entity(UnifiConsoleFirmwareUpdate)
        info = require_not_none(entity.device_info)
        assert info["name"] == "Console (10.0.2.20)"
        assert info["model"] == "UNVR"
        assert info["identifiers"] == {(DOMAIN, f"site_manager_{HOST}")}

    def test_console_without_address_or_model(self) -> None:
        """A console with no device record is named by its host name only."""
        entity = _site_manager_entity(
            UnifiConsoleFirmwareUpdate, site_manager_snapshot(devices=[])
        )
        info = require_not_none(entity.device_info)
        assert info["name"] == "Console"
        assert "model" not in info

    def test_unlisted_console_falls_back_to_the_host_id(self) -> None:
        """A host Site Manager no longer lists is still a valid entity."""
        data = facade_data(site_manager=site_manager_snapshot())
        entity = UnifiConsoleFirmwareUpdate(_coordinator(data), "gone")
        info = require_not_none(entity.device_info)
        assert info["name"] == "gone"
        assert entity.available is False
        assert entity.state is None
        assert entity.extra_state_attributes is None

    def test_application_waiting_update_reads_on(self) -> None:
        """An application with a waiting version reads on, with its schedule."""
        host = host_record(
            controllers=[
                controller(
                    "protect",
                    "7.3.74",
                    update_available="7.3.80",
                    schedule={"frequency": "daily", "hour": 3},
                )
            ]
        )
        entity = _site_manager_entity(
            UnifiApplicationFirmwareUpdate,
            site_manager_snapshot(host=host),
            "protect",
        )
        assert entity.state == STATE_ON
        assert entity.latest_version == "7.3.80"
        assert entity.unique_id == f"site_manager_{HOST}_protect_application_update"
        assert entity.translation_key == "application_firmware"
        assert entity.translation_placeholders == {"application": "Protect"}
        attributes = require_not_none(entity.extra_state_attributes)
        assert attributes["schedule_frequency"] == "daily"
        assert attributes["schedule_hour"] == 3
        info = require_not_none(entity.device_info)
        assert info["identifiers"] == {(DOMAIN, f"site_manager_{HOST}")}

    def test_application_up_to_date_reads_off(self) -> None:
        """An application with nothing waiting reads off."""
        entity = _site_manager_entity(UnifiApplicationFirmwareUpdate, None, "network")
        assert entity.state == STATE_OFF
        assert entity.installed_version == "11.0.104"

    def test_application_no_longer_installed(self) -> None:
        """An application that is gone is unavailable, not a stale value."""
        data = facade_data(site_manager=site_manager_snapshot())
        entity = UnifiApplicationFirmwareUpdate(_coordinator(data), HOST, "network")
        entity.coordinator.data = facade_data(
            site_manager=site_manager_snapshot(
                host=host_record(
                    controllers=[controller("network", "", installed=False)]
                )
            )
        )
        assert entity.available is False
        assert entity.state is None

    def test_protect_device_flagged_reads_on(self) -> None:
        """A Protect device whose firmwareStatus says so reads on."""
        snapshot = site_manager_snapshot(
            devices=[
                device_record(CAMERA, "Front Door", firmware_status="updateAvailable")
            ]
        )
        entity = _site_manager_entity(
            UnifiProtectDeviceFirmwareUpdate, snapshot, CAMERA
        )
        assert entity.state == STATE_ON
        assert entity.installed_version == "5.5.51"
        assert entity.latest_version == UPDATE_AVAILABLE
        assert entity.unique_id == f"site_manager_{HOST}_{CAMERA}_firmware_update"
        assert entity.translation_key == "firmware"
        info = require_not_none(entity.device_info)
        assert info["name"] == "Front Door (10.0.2.20)"
        assert info["identifiers"] == {(DOMAIN, f"site_manager_{HOST}_{CAMERA}")}
        assert "connections" not in info

    def test_protect_device_up_to_date_reads_off(self) -> None:
        """A Protect device with nothing waiting reads off."""
        entity = _site_manager_entity(UnifiProtectDeviceFirmwareUpdate, None, CHIME)
        assert entity.state == STATE_OFF
        assert entity.installed_version == "1.2.3"

    def test_console_does_not_wait_for_the_devices_poll(self) -> None:
        """A failed devices poll leaves the operating system and apps available."""
        snapshot = site_manager_snapshot(devices_available=False)
        assert _site_manager_entity(UnifiConsoleFirmwareUpdate, snapshot).available
        assert _site_manager_entity(
            UnifiApplicationFirmwareUpdate, snapshot, "network"
        ).available
        assert not _site_manager_entity(
            UnifiProtectDeviceFirmwareUpdate, snapshot, CAMERA
        ).available

    def test_failed_hosts_poll_makes_consoles_unavailable(self) -> None:
        """A failed hosts poll marks the operating system and apps unavailable."""
        snapshot = site_manager_snapshot(hosts_available=False)
        assert not _site_manager_entity(UnifiConsoleFirmwareUpdate, snapshot).available
        assert not _site_manager_entity(
            UnifiApplicationFirmwareUpdate, snapshot, "network"
        ).available
        assert _site_manager_entity(
            UnifiProtectDeviceFirmwareUpdate, snapshot, CAMERA
        ).available

    def test_no_site_manager_snapshot(self) -> None:
        """An entry that lost its Site Manager data reports nothing."""
        entity = _site_manager_entity(UnifiConsoleFirmwareUpdate)
        entity.coordinator.data = facade_data()
        assert entity.available is False
        assert entity.installed_version is None
        application = _site_manager_entity(
            UnifiApplicationFirmwareUpdate, None, "network"
        )
        application.coordinator.data = facade_data()
        assert application.latest_version is None
        device = _site_manager_entity(UnifiProtectDeviceFirmwareUpdate, None, CAMERA)
        device.coordinator.data = facade_data()
        assert device.latest_version is None

    def test_console_update_reaches_every_state_through_the_real_state(self) -> None:
        """A console flagged by status alone reads on, latest the placeholder."""
        snapshot = site_manager_snapshot(
            devices=[console_device(firmware_status="updateAvailable")]
        )
        entity = _site_manager_entity(UnifiConsoleFirmwareUpdate, snapshot)
        assert entity.state == STATE_ON
        assert entity.latest_version == UPDATE_AVAILABLE


def _remote_entry(
    hass: HomeAssistant,
    entry_id: str,
    data: Any,
    *,
    connection_type: str = CONNECTION_TYPE_REMOTE,
    disabled: bool = False,
) -> tuple[MockConfigEntry, MagicMock]:
    """Add an entry whose coordinator publishes ``data``."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id=entry_id,
        data={CONF_CONNECTION_TYPE: connection_type},
        disabled_by=ConfigEntryDisabler.USER if disabled else None,
    )
    entry.add_to_hass(hass)
    coordinator = _coordinator(data)
    entry.runtime_data = MagicMock(coordinator=coordinator)
    return entry, coordinator


class TestSiteManagerDiscovery:
    """Exactly one entry registers the account-wide update entities."""

    @staticmethod
    async def _add(hass: HomeAssistant, entry: MockConfigEntry) -> list[Any]:
        added: list[Any] = []
        await async_setup_entry(hass, entry, EntityCollector(added))
        return added

    @pytest.mark.asyncio
    async def test_owner_registers_every_console_application_and_device(
        self, hass: HomeAssistant
    ) -> None:
        """One console OS, its installed applications and its Protect devices."""
        entry, _ = _remote_entry(
            hass, "01A", facade_data(site_manager=site_manager_snapshot())
        )
        added = await self._add(hass, entry)
        assert sorted(entity.unique_id for entity in added) == sorted(
            [
                f"site_manager_{HOST}_console_firmware_update",
                f"site_manager_{HOST}_network_application_update",
                f"site_manager_{HOST}_protect_application_update",
                f"site_manager_{HOST}_{CAMERA}_firmware_update",
                f"site_manager_{HOST}_{CHIME}_firmware_update",
            ]
        )

    @pytest.mark.asyncio
    async def test_two_remote_entries_register_the_entities_once(
        self, hass: HomeAssistant
    ) -> None:
        """Both cloud entries see the whole account; only the oldest registers it."""
        data = facade_data(site_manager=site_manager_snapshot())
        older, _ = _remote_entry(hass, "01A", data)
        newer, _ = _remote_entry(hass, "01B", data)
        # The newer entry loads first: load order does not decide the owner.
        from_newer = await self._add(hass, newer)
        from_older = await self._add(hass, older)
        assert from_newer == []
        unique_ids = [entity.unique_id for entity in from_older]
        assert len(unique_ids) == 5
        assert len(set(unique_ids)) == 5

    @pytest.mark.asyncio
    async def test_owner_is_the_same_whichever_loads_first(
        self, hass: HomeAssistant
    ) -> None:
        """Loading the older entry first gives the same single owner."""
        data = facade_data(site_manager=site_manager_snapshot())
        older, _ = _remote_entry(hass, "01A", data)
        newer, _ = _remote_entry(hass, "01B", data)
        from_older = await self._add(hass, older)
        from_newer = await self._add(hass, newer)
        assert len(from_older) == 5
        assert from_newer == []

    @pytest.mark.asyncio
    async def test_disabled_entry_does_not_hold_the_ownership(
        self, hass: HomeAssistant
    ) -> None:
        """A disabled older entry hands the entities to the next one."""
        data = facade_data(site_manager=site_manager_snapshot())
        _remote_entry(hass, "01A", data, disabled=True)
        newer, _ = _remote_entry(hass, "01B", data)
        assert len(await self._add(hass, newer)) == 5

    @pytest.mark.asyncio
    async def test_local_entry_never_registers_them(self, hass: HomeAssistant) -> None:
        """A local entry has no Site Manager and registers none."""
        data = facade_data(site_manager=site_manager_snapshot())
        local, _ = _remote_entry(
            hass, "01A", data, connection_type=CONNECTION_TYPE_LOCAL
        )
        _remote_entry(hass, "01B", data)
        assert await self._add(hass, local) == []

    @pytest.mark.asyncio
    async def test_owner_without_site_manager_data_registers_none(
        self, hass: HomeAssistant
    ) -> None:
        """An owner whose Site Manager data is missing adds nothing yet."""
        entry, _ = _remote_entry(hass, "01A", facade_data())
        assert await self._add(hass, entry) == []

    @pytest.mark.asyncio
    async def test_later_polls_add_only_what_is_new(self, hass: HomeAssistant) -> None:
        """A repeated poll adds nothing twice; a new device is added once."""
        entry, coordinator = _remote_entry(hass, "01A", facade_data())
        added: list[Any] = []
        await async_setup_entry(hass, entry, EntityCollector(added))
        discover = coordinator.async_add_listener.call_args[0][0]

        coordinator.data = facade_data(site_manager=site_manager_snapshot())
        discover()
        discover()
        assert len(added) == 5

        coordinator.data = facade_data(
            site_manager=site_manager_snapshot(
                devices=[
                    console_device(),
                    device_record(CAMERA, "Front Door"),
                    device_record(CHIME, "Front Chime", model="Chime"),
                    device_record("viewport-mac", "Viewport", model="Viewport"),
                ]
            )
        )
        discover()
        assert len(added) == 6
        assert (
            added[-1].unique_id == f"site_manager_{HOST}_viewport-mac_firmware_update"
        )

    @pytest.mark.asyncio
    async def test_every_console_of_the_account_is_covered(
        self, hass: HomeAssistant
    ) -> None:
        """A second console contributes its own operating system and devices."""
        snapshot = site_manager_snapshot()
        snapshot["hosts"][OTHER_HOST] = host_record(controllers=[])
        snapshot["devices"][OTHER_HOST] = {
            "hostId": OTHER_HOST,
            "devices": [console_device()],
        }
        entry, _ = _remote_entry(hass, "01A", facade_data(site_manager=snapshot))
        added = await self._add(hass, entry)
        assert f"site_manager_{OTHER_HOST}_console_firmware_update" in {
            entity.unique_id for entity in added
        }
        assert len(added) == 6

    @pytest.mark.asyncio
    async def test_failing_source_leaves_the_entities_registered_but_unavailable(
        self, hass: HomeAssistant
    ) -> None:
        """Entities of a source that failed are unavailable, not removed."""
        data = facade_data(
            site_manager=site_manager_snapshot(
                hosts_available=False, devices_available=False
            )
        )
        entry, _ = _remote_entry(hass, "01A", data)
        added = await self._add(hass, entry)
        assert len(added) == 5
        assert not any(entity.available for entity in added)


class TestHasUpdateAndRegisteredState:
    """
    Upstream #533: a flagged update reads on, in a registered Home Assistant entity.

    The fork reaches the same state through ``version_is_newer`` (cmcore, 2508),
    so the latest version is its ``update-available`` placeholder, never the
    ``<installed>+update`` marker upstream shows.
    """

    @staticmethod
    def _make_coordinator(device_data: dict[str, object]) -> MagicMock:
        """Build a facade coordinator mock with a single network device."""
        coordinator = MagicMock()
        coordinator.protect_client = None
        coordinator.network_client = MagicMock()
        coordinator.network_client.base_url = "https://192.168.1.1"
        coordinator.last_update_success = True
        coordinator.async_add_listener = MagicMock(return_value=MagicMock())
        coordinator.data = {
            "sites": {"site1": {"id": "site1", "meta": {"name": "Test Site"}}},
            "devices": {"site1": {"device1": device_data}},
            "clients": {"site1": {}},
            "protect": {
                "cameras": {},
                "lights": {},
                "sensors": {},
                "nvrs": {},
                "viewers": {},
                "chimes": {},
            },
        }
        return coordinator

    @staticmethod
    async def _register_entity(
        hass: HomeAssistant, coordinator: MagicMock
    ) -> tuple[UnifiNetworkDeviceUpdate, Callable[[], None]]:
        """Register the update entity on a real Home Assistant entity platform."""
        await async_setup_update(hass, {})
        entity = UnifiNetworkDeviceUpdate(
            coordinator=coordinator,
            site_id="site1",
            device_id="device1",
        )
        entry = MockConfigEntry(domain=DOMAIN)
        entry.add_to_hass(hass)
        platform = MockEntityPlatform(hass, domain=UPDATE_DOMAIN, platform_name=DOMAIN)
        platform.config_entry = entry
        await platform.async_add_entities([entity])
        await hass.async_block_till_done()
        listener: Callable[[], None] = coordinator.async_add_listener.call_args[0][0]
        return entity, listener

    def test_has_update_true_without_target_version(self) -> None:
        """Test has_update is True when firmwareUpdatable is True without target."""
        coordinator = self._make_coordinator(
            {
                "id": "device1",
                "name": "USW-24-G2",
                "model": "USW-24-G2",
                "state": "ONLINE",
                "firmwareVersion": "7.5.15",
                "firmwareUpdatable": True,
            }
        )
        entity = UnifiNetworkDeviceUpdate(
            coordinator=coordinator, site_id="site1", device_id="device1"
        )
        assert entity.latest_version == UPDATE_AVAILABLE
        assert entity.has_update is True

    def test_has_update_true_with_snake_case_flag(self) -> None:
        """Test has_update returns True for snake_case firmware_updatable."""
        coordinator = self._make_coordinator(
            {
                "id": "device1",
                "name": "USW-24-G2",
                "model": "USW-24-G2",
                "state": "ONLINE",
                "firmware_version": "7.5.15",
                "firmware_updatable": True,
            }
        )
        entity = UnifiNetworkDeviceUpdate(
            coordinator=coordinator, site_id="site1", device_id="device1"
        )
        assert entity.latest_version == UPDATE_AVAILABLE
        assert entity.has_update is True

    def test_has_update_true_with_explicit_target_version(self) -> None:
        """Test has_update returns True when flag is True with explicit target."""
        coordinator = self._make_coordinator(
            {
                "id": "device1",
                "name": "USW-24-G2",
                "model": "USW-24-G2",
                "state": "ONLINE",
                "firmwareVersion": "7.5.15",
                "firmwareUpdatable": True,
                "upgradeToFirmware": "7.6.11",
            }
        )
        entity = UnifiNetworkDeviceUpdate(
            coordinator=coordinator, site_id="site1", device_id="device1"
        )
        assert entity.latest_version == "7.6.11"
        assert entity.has_update is True

    @pytest.mark.parametrize(
        "extra_fields",
        [
            {"firmwareUpdatable": False},
            {},
        ],
    )
    def test_has_update_delegates_to_super_when_flag_false_or_absent(
        self, extra_fields: dict[str, object]
    ) -> None:
        """Test has_update delegates to super() when flag is false or absent."""
        coordinator = self._make_coordinator(
            {
                "id": "device1",
                "name": "USW-24-G2",
                "model": "USW-24-G2",
                "state": "ONLINE",
                "firmwareVersion": "7.5.15",
                **extra_fields,
            }
        )
        entity = UnifiNetworkDeviceUpdate(
            coordinator=coordinator, site_id="site1", device_id="device1"
        )
        assert entity.installed_version == "7.5.15"
        assert entity.latest_version == "7.5.15"
        assert entity.has_update is False

    def test_has_update_false_when_device_record_missing(self) -> None:
        """Test has_update returns False without raising when record is missing."""
        coordinator = self._make_coordinator(
            {
                "id": "device1",
                "name": "USW-24-G2",
                "firmwareVersion": "7.5.15",
                "firmwareUpdatable": True,
            }
        )
        entity = UnifiNetworkDeviceUpdate(
            coordinator=coordinator, site_id="site1", device_id="device1"
        )
        coordinator.data = with_sections(coordinator.data, devices={"site1": {}})
        assert entity.has_update is False

    def test_has_update_false_when_device_record_malformed(self) -> None:
        """Test has_update returns False without raising when record is not a dict."""
        coordinator = self._make_coordinator(
            {
                "id": "device1",
                "name": "USW-24-G2",
                "firmwareVersion": "7.5.15",
                "firmwareUpdatable": True,
            }
        )
        entity = UnifiNetworkDeviceUpdate(
            coordinator=coordinator, site_id="site1", device_id="device1"
        )
        coordinator.data = with_sections(
            coordinator.data, devices={"site1": {"device1": "malformed"}}
        )
        assert entity.has_update is False

    @pytest.mark.asyncio
    async def test_registered_state_on_without_target_version(
        self, hass: HomeAssistant
    ) -> None:
        """Test a registered entity reports ON with the update-available placeholder."""
        coordinator = self._make_coordinator(
            {
                "id": "device1",
                "name": "USW-24-G2",
                "model": "USW-24-G2",
                "state": "ONLINE",
                "firmwareVersion": "7.5.15",
                "firmwareUpdatable": True,
            }
        )
        entity, _ = await self._register_entity(hass, coordinator)

        state = require_not_none(hass.states.get(entity.entity_id))
        assert state.state == STATE_ON
        assert (
            state.attributes[UpdateEntityStateAttribute.INSTALLED_VERSION] == "7.5.15"
        )
        assert (
            state.attributes[UpdateEntityStateAttribute.LATEST_VERSION]
            == UPDATE_AVAILABLE
        )

    @pytest.mark.asyncio
    async def test_registered_state_off_when_not_updatable(
        self, hass: HomeAssistant
    ) -> None:
        """Test registered entity reports OFF when firmwareUpdatable is False."""
        coordinator = self._make_coordinator(
            {
                "id": "device1",
                "name": "USW-24-G2",
                "model": "USW-24-G2",
                "state": "ONLINE",
                "firmwareVersion": "7.5.15",
                "firmwareUpdatable": False,
            }
        )
        entity, _ = await self._register_entity(hass, coordinator)

        state = require_not_none(hass.states.get(entity.entity_id))
        assert state.state == STATE_OFF
        assert (
            state.attributes[UpdateEntityStateAttribute.INSTALLED_VERSION] == "7.5.15"
        )
        assert state.attributes[UpdateEntityStateAttribute.LATEST_VERSION] == "7.5.15"

    @pytest.mark.asyncio
    async def test_registered_state_on_with_real_target_version(
        self, hass: HomeAssistant
    ) -> None:
        """Test registered entity reports ON when an explicit target version exists."""
        coordinator = self._make_coordinator(
            {
                "id": "device1",
                "name": "USW-24-G2",
                "model": "USW-24-G2",
                "state": "ONLINE",
                "firmwareVersion": "7.5.15",
                "firmwareUpdatable": True,
                "upgradeToFirmware": "7.6.11",
            }
        )
        entity, _ = await self._register_entity(hass, coordinator)

        state = require_not_none(hass.states.get(entity.entity_id))
        assert state.state == STATE_ON
        assert (
            state.attributes[UpdateEntityStateAttribute.INSTALLED_VERSION] == "7.5.15"
        )
        assert state.attributes[UpdateEntityStateAttribute.LATEST_VERSION] == "7.6.11"

    @pytest.mark.asyncio
    async def test_registered_state_unknown_when_installed_version_missing(
        self, hass: HomeAssistant
    ) -> None:
        """Test registered entity reports unknown when installed version is missing."""
        coordinator = self._make_coordinator(
            {
                "id": "device1",
                "name": "USW-24-G2",
                "model": "USW-24-G2",
                "state": "ONLINE",
                "firmwareUpdatable": True,
            }
        )
        entity, _ = await self._register_entity(hass, coordinator)

        state = require_not_none(hass.states.get(entity.entity_id))
        assert state.state == STATE_UNKNOWN
        assert state.attributes[UpdateEntityStateAttribute.INSTALLED_VERSION] is None
        # cmcore (2508): no installed version, no latest version to name.
        assert state.attributes[UpdateEntityStateAttribute.LATEST_VERSION] is None

    @pytest.mark.asyncio
    async def test_registered_state_refresh_transition_on_to_off(
        self, hass: HomeAssistant
    ) -> None:
        """Test same entity ID transitions ON -> OFF after upgrade clears flag."""
        coordinator = self._make_coordinator(
            {
                "id": "device1",
                "name": "USW-24-G2",
                "model": "USW-24-G2",
                "state": "ONLINE",
                "firmwareVersion": "7.5.15",
                "firmwareUpdatable": True,
            }
        )
        entity, listener = await self._register_entity(hass, coordinator)
        assert require_not_none(hass.states.get(entity.entity_id)).state == STATE_ON

        coordinator.data = with_network_device(
            coordinator.data,
            "site1",
            "device1",
            {
                "id": "device1",
                "name": "USW-24-G2",
                "model": "USW-24-G2",
                "state": "ONLINE",
                "firmwareVersion": "7.6.11",
                "firmwareUpdatable": False,
            },
        )
        listener()
        await hass.async_block_till_done()

        state = require_not_none(hass.states.get(entity.entity_id))
        assert state.state == STATE_OFF
        assert (
            state.attributes[UpdateEntityStateAttribute.INSTALLED_VERSION] == "7.6.11"
        )
        assert state.attributes[UpdateEntityStateAttribute.LATEST_VERSION] == "7.6.11"

    @pytest.mark.asyncio
    async def test_registered_state_skip_holds_until_the_console_names_a_target(
        self, hass: HomeAssistant
    ) -> None:
        """
        update.skip holds on the placeholder; a named target brings the update back.

        cmcore (2508) differs from upstream here. Upstream's latest version is
        ``<installed>+update``, so a new installed version is a new latest version
        and re-enables ON. The fork's placeholder (``update-available``) does not
        change with the installed version, so a skip of an update with no named
        target also skips the next one until the console names a target version.
        """
        coordinator = self._make_coordinator(
            {
                "id": "device1",
                "name": "USW-24-G2",
                "model": "USW-24-G2",
                "state": "ONLINE",
                "firmwareVersion": "7.5.15",
                "firmwareUpdatable": True,
            }
        )
        entity, listener = await self._register_entity(hass, coordinator)
        assert require_not_none(hass.states.get(entity.entity_id)).state == STATE_ON

        await hass.services.async_call(
            UPDATE_DOMAIN,
            UpdateService.SKIP,
            {ATTR_ENTITY_ID: entity.entity_id},
            blocking=True,
        )
        await hass.async_block_till_done()
        assert require_not_none(hass.states.get(entity.entity_id)).state == STATE_OFF

        coordinator.data = with_network_device(
            coordinator.data,
            "site1",
            "device1",
            {
                "id": "device1",
                "name": "USW-24-G2",
                "model": "USW-24-G2",
                "state": "ONLINE",
                "firmwareVersion": "7.5.20",
                "firmwareUpdatable": True,
            },
        )
        listener()
        await hass.async_block_till_done()

        state = require_not_none(hass.states.get(entity.entity_id))
        assert state.state == STATE_OFF
        assert (
            state.attributes[UpdateEntityStateAttribute.INSTALLED_VERSION] == "7.5.20"
        )
        assert (
            state.attributes[UpdateEntityStateAttribute.LATEST_VERSION]
            == UPDATE_AVAILABLE
        )

        coordinator.data = with_network_device(
            coordinator.data,
            "site1",
            "device1",
            {
                "id": "device1",
                "name": "USW-24-G2",
                "model": "USW-24-G2",
                "state": "ONLINE",
                "firmwareVersion": "7.5.20",
                "firmwareUpdatable": True,
                "upgradeToFirmware": "7.6.11",
            },
        )
        listener()
        await hass.async_block_till_done()

        state = require_not_none(hass.states.get(entity.entity_id))
        assert state.state == STATE_ON
        assert state.attributes[UpdateEntityStateAttribute.LATEST_VERSION] == "7.6.11"
