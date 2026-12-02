# Copyright 2026 UniFi Insights contributors
"""
Firmware update readings for the update platform.

Every reading answers three questions for one piece of UniFi firmware: what is
installed, which version is waiting, and whether anything is waiting. The
answers come from three sources and no other:

* a Network device record (the v1 record the device coordinator publishes,
  with the legacy ``/stat/device`` ``upgradable`` and ``upgrade_to_firmware``
  merged in),
* a Site Manager console host (operating system and installed applications),
* a Site Manager Protect device (cameras, doorbells, chimes, viewports,
  sensors, lights).

Home Assistant reads an update entity as "on" only when its latest version
differs from the installed one and compares as newer. A flag with no target
version, such as ``firmwareUpdatable`` on a Network device or
``firmwareStatus: updateAvailable`` on a Protect device, therefore reads as the
``UPDATE_AVAILABLE`` placeholder, which the entity's ``version_is_newer`` always
treats as newer. A version built from the installed one (``7.5.15+update``)
never reads as newer, which hid every switch and AP update for months.

The functions are pure: they read the snapshot they are given.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from .data_transforms import get_field

# What an update entity reports as its latest version while an update waits
# and the source names no version for it.
UPDATE_AVAILABLE: Final = "update-available"

# Site Manager firmwareStatus value of a device with a waiting update.
FIRMWARE_STATUS_UPDATE_AVAILABLE: Final = "updateAvailable"

# Site Manager reports Early Access consoles and applications on this channel.
EARLY_ACCESS_CHANNELS: Final = frozenset({"beta", "early_access", "early-access"})

# A Protect device reports its firmware as "<model>.<platform>.v5.5.51.<build>".
_PROTECT_VERSION: Final = re.compile(r"v(\d+\.\d+\.\d+)")


@dataclass(frozen=True, slots=True)
class FirmwareReading:
    """One firmware's installed version, waiting version and update state."""

    installed: str | None
    target: str | None
    pending: bool
    attributes: Mapping[str, Any] = field(default_factory=dict)
    name: str | None = None
    model: str | None = None
    ip_address: str | None = None

    @property
    def latest(self) -> str | None:
        """Return the version Home Assistant shows as the latest one."""
        if not self.pending:
            return self.installed
        if self.target is not None:
            return self.target
        return UPDATE_AVAILABLE if self.installed is not None else None


def _text(value: Any) -> str | None:
    """Return a stripped, non-empty string, or None."""
    if isinstance(value, str) and (text := value.strip()):
        return text
    return None


def display_version(raw: Any) -> str | None:
    """Return a firmware version without its build suffix, or None when blank."""
    if (text := _text(raw)) is None:
        return None
    if match := _PROTECT_VERSION.search(text):
        return match.group(1)
    return text


def _mapping(value: Any) -> Mapping[str, Any]:
    """Return ``value`` when it is a mapping, else an empty mapping."""
    return value if isinstance(value, Mapping) else {}


def _records(value: Any) -> list[Mapping[str, Any]]:
    """Return the mapping items of a list, skipping anything else."""
    if not isinstance(value, Sequence) or isinstance(value, str):
        return []
    return [item for item in value if isinstance(item, Mapping)]


@dataclass(frozen=True, slots=True)
class _Identity:
    """The name, model and address an update entity's device is shown under."""

    name: str | None = None
    model: str | None = None
    ip_address: str | None = None


def _reading(
    installed: str | None,
    target: str | None,
    attributes: dict[str, Any],
    *,
    flagged: bool = False,
    identity: _Identity | None = None,
) -> FirmwareReading:
    """Build a reading; a target that equals the installed version is no update."""
    identity = identity or _Identity()
    pending = (flagged or target is not None) and target != installed
    return FirmwareReading(
        installed=installed,
        target=target,
        pending=pending,
        attributes={**attributes, "update_target_known": target is not None},
        name=identity.name,
        model=identity.model,
        ip_address=identity.ip_address,
    )


# --- Network devices -------------------------------------------------------


def _is_true(device: Mapping[str, Any], *keys: str) -> bool:
    """Return whether any of ``keys`` holds the boolean True."""
    return any(device.get(key) is True for key in keys)


def network_firmware_reading(
    device: Mapping[str, Any], site_manager_status: str | None = None
) -> FirmwareReading:
    """
    Read one Network device's firmware.

    The v1 ``firmwareUpdatable`` flag, the legacy ``upgradable`` flag and a
    Site Manager ``firmwareStatus`` of ``updateAvailable`` each mean an update
    waits. The target is the legacy ``upgrade_to_firmware`` when the console
    names one.
    """
    installed = display_version(
        get_field(device, "firmwareVersion", "firmware_version", "version")
    )
    target = display_version(
        get_field(
            device,
            "upgradeToFirmware",
            "upgrade_to_firmware",
            "availableFirmwareVersion",
            "available_firmware_version",
        )
    )
    flagged = (
        _is_true(device, "firmwareUpdatable", "firmware_updatable", "upgradable")
        or site_manager_status == FIRMWARE_STATUS_UPDATE_AVAILABLE
    )
    if not flagged:
        # A target the console still lists after the update is not an update.
        target = None
    return _reading(installed, target, {"firmware_source": "network"}, flagged=flagged)


# --- Site Manager ----------------------------------------------------------


def _schedule_attributes(schedule: Any) -> dict[str, Any]:
    """Return the schedule_* attributes of a Site Manager update schedule."""
    schedule = _mapping(schedule)
    attributes: dict[str, Any] = {}
    if (frequency := _text(schedule.get("frequency"))) is not None:
        attributes["schedule_frequency"] = frequency
    for source, attribute in (("day", "schedule_day"), ("hour", "schedule_hour")):
        value = schedule.get(source)
        if isinstance(value, int) and not isinstance(value, bool):
            attributes[attribute] = value
    return attributes


def _channel_attributes(channel: Any) -> dict[str, Any]:
    """Return the release channel and whether it is Early Access."""
    if (name := _text(channel)) is None:
        return {}
    return {
        "release_channel": name,
        "early_access": name.lower() in EARLY_ACCESS_CHANNELS,
    }


def site_manager_collection_available(
    site_manager: Mapping[str, Any] | None, collection: str
) -> bool:
    """Return whether Site Manager's last poll of ``collection`` succeeded."""
    state = _mapping(
        _mapping(_mapping(site_manager).get("collections")).get(collection)
    )
    return state.get("available") is True


def _host(site_manager: Mapping[str, Any], host_id: str) -> Mapping[str, Any]:
    """Return one console host's record."""
    return _mapping(_mapping(site_manager.get("hosts")).get(host_id))


def _host_devices(
    site_manager: Mapping[str, Any], host_id: str
) -> list[Mapping[str, Any]]:
    """Return the devices Site Manager lists under one console host."""
    group = _mapping(_mapping(site_manager.get("devices")).get(host_id))
    return _records(group.get("devices"))


def _console_device(site_manager: Mapping[str, Any], host_id: str) -> Mapping[str, Any]:
    """Return the console's own device record (``isConsole``), or an empty one."""
    for device in _host_devices(site_manager, host_id):
        if device.get("isConsole") is True:
            return device
    return {}


def _console_identity(state: Mapping[str, Any], device: Mapping[str, Any]) -> _Identity:
    """Return the name, model and address a console's entities are grouped under."""
    return _Identity(
        name=_text(device.get("name"))
        or _text(state.get("name"))
        or _text(state.get("hostname")),
        model=_text(device.get("model")),
        ip_address=_text(device.get("ip")) or _text(state.get("ip")),
    )


def console_firmware_reading(
    site_manager: Mapping[str, Any], host_id: str
) -> FirmwareReading | None:
    """
    Read a console's operating system.

    The installed version is the console device's ``version`` (the operating
    system, for example 6.0.19); the host's ``reportedState.version`` is the
    UniFi Core build (6.0.132) and is kept as ``unifi_core_version``. The
    waiting version is ``firmwareUpdate.latestAvailableVersion``; both read the
    same on the release and the Early Access channel.
    """
    host = _host(site_manager, host_id)
    if not host:
        return None
    state = _mapping(host.get("reportedState"))
    device = _console_device(site_manager, host_id)
    core_version = display_version(state.get("version"))
    installed = display_version(device.get("version")) or core_version
    target = display_version(
        _mapping(state.get("firmwareUpdate")).get("latestAvailableVersion")
    ) or display_version(device.get("updateAvailable"))
    flagged = device.get("firmwareStatus") == FIRMWARE_STATUS_UPDATE_AVAILABLE
    auto_update = _mapping(state.get("autoUpdate"))
    attributes: dict[str, Any] = {
        "firmware_source": "site_manager",
        **_channel_attributes(state.get("releaseChannel")),
        **_schedule_attributes(auto_update.get("schedule")),
    }
    if isinstance(include := auto_update.get("includeApplications"), bool):
        attributes["include_applications"] = include
    if core_version is not None and core_version != installed:
        attributes["unifi_core_version"] = core_version
    return _reading(
        installed,
        target,
        attributes,
        flagged=flagged,
        identity=_console_identity(state, device),
    )


def installed_applications(site_manager: Mapping[str, Any], host_id: str) -> list[str]:
    """Return the names of the applications installed on a console."""
    state = _mapping(_host(site_manager, host_id).get("reportedState"))
    return [
        name
        for controller in _records(state.get("controllers"))
        if controller.get("isInstalled") is True
        and (name := _text(controller.get("name"))) is not None
    ]


def application_firmware_reading(
    site_manager: Mapping[str, Any], host_id: str, application: str
) -> FirmwareReading | None:
    """Read one installed application (Network, Protect) of a console."""
    host = _host(site_manager, host_id)
    state = _mapping(host.get("reportedState"))
    for controller in _records(state.get("controllers")):
        if (
            controller.get("name") != application
            or controller.get("isInstalled") is not True
        ):
            continue
        return _reading(
            display_version(controller.get("version")),
            display_version(controller.get("updateAvailable")),
            {
                "firmware_source": "site_manager",
                "application": application,
                **_channel_attributes(controller.get("releaseChannel")),
                **_schedule_attributes(controller.get("updateSchedule")),
            },
            identity=_console_identity(state, _console_device(site_manager, host_id)),
        )
    return None


def _is_protect_child(device: Mapping[str, Any]) -> bool:
    """Return whether a Site Manager device is a Protect device, not a console."""
    return (
        device.get("productLine") == "protect" and device.get("isConsole") is not True
    )


def protect_device_ids(site_manager: Mapping[str, Any], host_id: str) -> list[str]:
    """Return the ids of the Protect devices listed under one console host."""
    return [
        device_id
        for device in _host_devices(site_manager, host_id)
        if _is_protect_child(device)
        and (device_id := _text(device.get("id")) or _text(device.get("mac")))
    ]


def protect_firmware_reading(
    site_manager: Mapping[str, Any], host_id: str, device_id: str
) -> FirmwareReading | None:
    """
    Read one Protect device (camera, doorbell, chime, viewport, sensor, light).

    Site Manager gives the installed version (with its build suffix, kept as
    ``raw_version``) and ``firmwareStatus``; it gives the waiting version in
    ``updateAvailable`` when it knows it.
    """
    for device in _host_devices(site_manager, host_id):
        if not _is_protect_child(device):
            continue
        if device_id not in (_text(device.get("id")), _text(device.get("mac"))):
            continue
        attributes: dict[str, Any] = {
            "firmware_source": "site_manager",
            "is_online": device.get("status") == "online",
        }
        if (raw := _text(device.get("version"))) is not None:
            attributes["raw_version"] = raw
        return _reading(
            display_version(device.get("version")),
            display_version(device.get("updateAvailable")),
            attributes,
            flagged=device.get("firmwareStatus") == FIRMWARE_STATUS_UPDATE_AVAILABLE,
            identity=_Identity(
                name=_text(device.get("name")),
                model=_text(device.get("model")),
                ip_address=_text(device.get("ip")),
            ),
        )
    return None


def site_manager_device_status(
    site_manager: Mapping[str, Any] | None, host_id: str | None, mac: str | None
) -> str | None:
    """Return Site Manager's firmwareStatus of the device with this MAC address."""
    if site_manager is None or host_id is None or not mac:
        return None
    wanted = re.sub(r"[^0-9a-f]", "", mac.lower())
    for device in _host_devices(site_manager, host_id):
        candidate = _text(device.get("mac")) or _text(device.get("id")) or ""
        if re.sub(r"[^0-9a-f]", "", candidate.lower()) == wanted:
            return _text(device.get("firmwareStatus"))
    return None
