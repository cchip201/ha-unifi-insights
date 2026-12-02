# Copyright 2026 UniFi Insights contributors
"""Support for UniFi Insights firmware updates."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from homeassistant.components.update import (
    UpdateDeviceClass,
    UpdateEntity,
    UpdateEntityFeature,
)
from homeassistant.core import callback
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    CONF_CONNECTION_TYPE,
    CONNECTION_TYPE_REMOTE,
    DOMAIN,
    MANUFACTURER,
)
from .coordinators import UnifiInsightsFacadeCoordinator
from .coordinators.facade import FacadeOwner
from .data_transforms import network_device, owner_available, section_by_site
from .entity import get_field
from .firmware_updates import (
    FirmwareReading,
    application_firmware_reading,
    console_firmware_reading,
    installed_applications,
    network_firmware_reading,
    protect_device_ids,
    protect_firmware_reading,
    site_manager_collection_available,
    site_manager_device_status,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

    from . import UnifiInsightsConfigEntry

_LOGGER = logging.getLogger(__name__)

# Coordinator handles updates centrally
PARALLEL_UPDATES = 0


def _is_site_manager_update_owner(
    hass: HomeAssistant, entry: UnifiInsightsConfigEntry
) -> bool:
    """
    Return whether this entry registers the Site Manager update entities.

    Every Remote entry with a Site Manager API key polls the whole account: each
    sees every console, application and Protect device, so each would register
    the same entities. Exactly one does: the oldest enabled Remote entry (entry
    ids are time-ordered), whichever entry loads first. If that entry is not
    loaded, the account-wide update entities are absent until it is.
    """
    if entry.data.get(CONF_CONNECTION_TYPE) != CONNECTION_TYPE_REMOTE:
        return False
    remote_ids = [
        candidate.entry_id
        for candidate in hass.config_entries.async_entries(
            DOMAIN, include_disabled=False
        )
        if candidate.data.get(CONF_CONNECTION_TYPE) == CONNECTION_TYPE_REMOTE
    ]
    return entry.entry_id == min(remote_ids, default=None)


def _site_manager_snapshot(
    coordinator: UnifiInsightsFacadeCoordinator,
) -> Mapping[str, Any] | None:
    """Return the Site Manager section of the snapshot, or None without one."""
    snapshot = coordinator.data.get("site_manager")
    return snapshot if isinstance(snapshot, Mapping) else None


def _discover_site_manager_updates(
    coordinator: UnifiInsightsFacadeCoordinator,
    known_keys: set[tuple[str, ...]],
) -> list[UnifiSiteManagerFirmwareUpdate]:
    """
    Return the Site Manager update entities not registered yet.

    One for each console's operating system, each installed application and
    each Protect device, keyed so that a repeated poll adds nothing twice.
    """
    site_manager = _site_manager_snapshot(coordinator)
    if site_manager is None:
        return []
    new_entities: list[UnifiSiteManagerFirmwareUpdate] = []
    hosts = site_manager.get("hosts")
    for host_id in hosts if isinstance(hosts, Mapping) else ():
        if ("os", host_id) not in known_keys:
            known_keys.add(("os", host_id))
            new_entities.append(UnifiConsoleFirmwareUpdate(coordinator, host_id))
        for application in installed_applications(site_manager, host_id):
            if ("app", host_id, application) not in known_keys:
                known_keys.add(("app", host_id, application))
                new_entities.append(
                    UnifiApplicationFirmwareUpdate(coordinator, host_id, application)
                )
        for device_id in protect_device_ids(site_manager, host_id):
            if ("protect", host_id, device_id) not in known_keys:
                known_keys.add(("protect", host_id, device_id))
                new_entities.append(
                    UnifiProtectDeviceFirmwareUpdate(coordinator, host_id, device_id)
                )
    return new_entities


async def async_setup_entry(
    hass: HomeAssistant,
    entry: UnifiInsightsConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up update entities for UniFi Insights integration."""
    coordinator = entry.runtime_data.coordinator
    known_device_keys: set[tuple[str, str]] = set()
    known_site_manager_keys: set[tuple[str, ...]] = set()
    first_setup = True

    @callback
    def async_discover_updates() -> None:
        """Discover and add new update entities."""
        nonlocal first_setup
        new_entities: list[UnifiFirmwareUpdate] = []

        devices_by_site = section_by_site(coordinator.data, "devices")
        for site_id, devices in (devices_by_site or {}).items():
            for device_id in devices:
                key = (site_id, device_id)
                if key in known_device_keys:
                    continue
                known_device_keys.add(key)
                new_entities.append(
                    UnifiNetworkDeviceUpdate(
                        coordinator=coordinator,
                        site_id=site_id,
                        device_id=device_id,
                    )
                )

        if _is_site_manager_update_owner(hass, entry):
            new_entities.extend(
                _discover_site_manager_updates(coordinator, known_site_manager_keys)
            )

        if new_entities or first_setup:
            _LOGGER.info("Adding %d UniFi update entities", len(new_entities))
            async_add_entities(new_entities)
        first_setup = False

    async_discover_updates()
    entry.async_on_unload(coordinator.async_add_listener(async_discover_updates))


class UnifiFirmwareUpdate(
    CoordinatorEntity[UnifiInsightsFacadeCoordinator], UpdateEntity
):
    """
    Base for every UniFi firmware update entity.

    A subclass names its source in ``_reading``. Home Assistant reads an update
    as "on" only when the latest version compares as newer than the installed
    one, and a source that knows an update waits but not its version has no
    such version, so ``version_is_newer`` answers for a pending update itself.
    """

    _attr_has_entity_name = True
    _attr_device_class = UpdateDeviceClass.FIRMWARE
    _attr_supported_features = UpdateEntityFeature(0)  # No install support for now

    def _reading(self) -> FirmwareReading | None:
        """Return the firmware reading from the current snapshot."""
        raise NotImplementedError

    @property
    def installed_version(self) -> str | None:
        """Return the current firmware version."""
        reading = self._reading()
        return reading.installed if reading else None

    @property
    def latest_version(self) -> str | None:
        """Return the waiting firmware version, or the installed one."""
        reading = self._reading()
        return reading.latest if reading else None

    def version_is_newer(self, latest_version: str, installed_version: str) -> bool:
        """Return True while an update waits, whatever version it names."""
        reading = self._reading()
        if reading is not None and reading.pending:
            return True
        return super().version_is_newer(latest_version, installed_version)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the source, the release channel and the update schedule."""
        reading = self._reading()
        return dict(reading.attributes) if reading else None


class UnifiNetworkDeviceUpdate(UnifiFirmwareUpdate):
    """Update entity for UniFi network devices."""

    _attr_translation_key = "firmware"

    def __init__(
        self,
        coordinator: UnifiInsightsFacadeCoordinator,
        site_id: str,
        device_id: str,
    ) -> None:
        """Initialize the update entity."""
        super().__init__(coordinator)
        self._site_id = site_id
        self._device_id = device_id

        # Get device data
        device_data = network_device(coordinator.data, site_id, device_id) or {}
        device_name = get_field(
            device_data, "name", default=f"UniFi Device {device_id}"
        )
        ip_address = get_field(device_data, "ipAddress", "ip_address", "ip", default="")

        # Set unique ID
        self._attr_unique_id = f"{site_id}_{device_id}_firmware_update"

        # Create device info
        device_info: dict[str, Any] = {
            "identifiers": {(DOMAIN, f"{site_id}_{device_id}")},
            "name": f"{device_name} ({ip_address})" if ip_address else device_name,
            "manufacturer": MANUFACTURER,
            "model": get_field(device_data, "model", default="Unknown Model"),
            "sw_version": get_field(
                device_data, "firmwareVersion", "firmware_version", "version"
            ),
        }

        # Add network connections (only if MAC is not None)
        mac = get_field(device_data, "macAddress", "mac_address", "mac")
        if mac:
            device_info["connections"] = {(CONNECTION_NETWORK_MAC, mac)}

        self._attr_device_info = DeviceInfo(**device_info)  # type: ignore[typeddict-item, unused-ignore]

    @property
    def available(self) -> bool:
        """Return True if entity is available."""
        return owner_available(self.coordinator.data, "device")

    @property
    def _device_data(self) -> dict[str, Any] | None:
        """Return device data."""
        result = network_device(self.coordinator.data, self._site_id, self._device_id)
        return result if isinstance(result, dict) else None

    def _reading(self) -> FirmwareReading | None:
        """Read the device's firmware from its Network record."""
        device_data = self._device_data
        if not device_data:
            return None
        site_manager = _site_manager_snapshot(self.coordinator)
        host_id = site_manager.get("selected_host_id") if site_manager else None
        return network_firmware_reading(
            device_data,
            site_manager_device_status(
                site_manager,
                host_id if isinstance(host_id, str) else None,
                get_field(device_data, "macAddress", "mac_address", "mac"),
            ),
        )

    @property
    def in_progress(self) -> bool:
        """Return if an update is in progress."""
        device_data = self._device_data
        if not device_data:
            return False

        state = get_field(device_data, "state", "status", default="")
        return isinstance(state, str) and state.upper() == "UPGRADING"


class UnifiSiteManagerFirmwareUpdate(UnifiFirmwareUpdate):
    """
    Base for firmware read from Site Manager, for the whole account.

    Site Manager lists every console, application and Protect device the API
    key can see, so these entities exist once for the Home Assistant instance
    (see ``_is_site_manager_update_owner``) and depend on the Site Manager poll
    alone.
    """

    # The Site Manager collection whose poll must have succeeded.
    _collection = "hosts"

    def __init__(
        self,
        coordinator: UnifiInsightsFacadeCoordinator,
        host_id: str,
        *,
        unique_id: str,
        device_key: str,
    ) -> None:
        """Attach the entity to the console or Protect device it describes."""
        super().__init__(coordinator, context=FacadeOwner.SITE_MANAGER)
        self._host_id = host_id
        self._attr_unique_id = unique_id
        reading = self._reading()
        name = (reading.name if reading else None) or host_id
        ip_address = reading.ip_address if reading else None
        device_info: dict[str, Any] = {
            "identifiers": {(DOMAIN, device_key)},
            "name": f"{name} ({ip_address})" if ip_address else name,
            "manufacturer": MANUFACTURER,
        }
        if reading and reading.model:
            device_info["model"] = reading.model
        self._attr_device_info = DeviceInfo(**device_info)  # type: ignore[typeddict-item, unused-ignore]

    @property
    def available(self) -> bool:
        """Return True while the Site Manager poll answers and lists the item."""
        return (
            site_manager_collection_available(
                _site_manager_snapshot(self.coordinator), self._collection
            )
            and self._reading() is not None
        )


class UnifiConsoleFirmwareUpdate(UnifiSiteManagerFirmwareUpdate):
    """The operating system of one UniFi console."""

    _attr_translation_key = "console_firmware"

    def __init__(
        self, coordinator: UnifiInsightsFacadeCoordinator, host_id: str
    ) -> None:
        """Initialize the console operating system update entity."""
        super().__init__(
            coordinator,
            host_id,
            unique_id=f"site_manager_{host_id}_console_firmware_update",
            device_key=f"site_manager_{host_id}",
        )

    def _reading(self) -> FirmwareReading | None:
        """Read the console's operating system from its Site Manager host."""
        site_manager = _site_manager_snapshot(self.coordinator)
        if site_manager is None:
            return None
        return console_firmware_reading(site_manager, self._host_id)


class UnifiApplicationFirmwareUpdate(UnifiSiteManagerFirmwareUpdate):
    """One application (Network, Protect) installed on a UniFi console."""

    _attr_translation_key = "application_firmware"

    def __init__(
        self,
        coordinator: UnifiInsightsFacadeCoordinator,
        host_id: str,
        application: str,
    ) -> None:
        """Initialize the application update entity."""
        self._application = application
        self._attr_translation_placeholders = {"application": application.title()}
        super().__init__(
            coordinator,
            host_id,
            unique_id=f"site_manager_{host_id}_{application}_application_update",
            device_key=f"site_manager_{host_id}",
        )

    def _reading(self) -> FirmwareReading | None:
        """Read the application from its console's Site Manager host."""
        site_manager = _site_manager_snapshot(self.coordinator)
        if site_manager is None:
            return None
        return application_firmware_reading(
            site_manager, self._host_id, self._application
        )


class UnifiProtectDeviceFirmwareUpdate(UnifiSiteManagerFirmwareUpdate):
    """A camera, doorbell, chime, viewport, sensor or light on a Protect console."""

    _attr_translation_key = "firmware"
    _collection = "devices"

    def __init__(
        self,
        coordinator: UnifiInsightsFacadeCoordinator,
        host_id: str,
        device_id: str,
    ) -> None:
        """Initialize the Protect device update entity."""
        self._device_id = device_id
        super().__init__(
            coordinator,
            host_id,
            unique_id=f"site_manager_{host_id}_{device_id}_firmware_update",
            device_key=f"site_manager_{host_id}_{device_id}",
        )

    def _reading(self) -> FirmwareReading | None:
        """Read the Protect device from its console's Site Manager devices."""
        site_manager = _site_manager_snapshot(self.coordinator)
        if site_manager is None:
            return None
        return protect_firmware_reading(site_manager, self._host_id, self._device_id)
