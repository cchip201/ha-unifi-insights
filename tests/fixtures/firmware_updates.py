# Copyright 2026 UniFi Insights contributors
"""Site Manager snapshots shaped like a live account, for the update tests."""

from __future__ import annotations

from typing import Any

# One console with the Network and Protect applications and two Protect
# devices (a camera and a chime), as Site Manager reports them.
HOST = "host-protect:1"
OTHER_HOST = "host-network:2"
CAMERA = "camera-mac-1"
CHIME = "chime-mac-1"
CAMERA_RAW_VERSION = "UVC.S5L.v5.5.51.67.68d06d8.261110.0615"
UP_TO_DATE = "upToDate"


def controller(
    name: str,
    version: str,
    *,
    installed: bool = True,
    update_available: str | None = None,
    channel: str = "release",
    schedule: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return one application of ``reportedState.controllers``."""
    return {
        "name": name,
        "type": "controller",
        "version": version if installed else "",
        "isInstalled": installed,
        "updateAvailable": update_available,
        "updatable": True,
        "releaseChannel": channel,
        "updateSchedule": schedule,
        "state": "active" if installed else "inactive",
    }


def host_record(
    *,
    core_version: str = "6.0.132",
    latest: str | None = None,
    channel: str = "release",
    auto_update: dict[str, Any] | None = None,
    controllers: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return one console host as ``/v1/hosts`` lists it."""
    return {
        "id": HOST,
        "type": "console",
        "ipAddress": "203.0.113.10",
        "reportedState": {
            "name": "Console",
            "hostname": "console-host",
            "version": core_version,
            "releaseChannel": channel,
            "firmwareUpdate": {"latestAvailableVersion": latest},
            "autoUpdate": auto_update
            if auto_update is not None
            else {
                "includeApplications": False,
                "preferencesPrompt": None,
                "schedule": {"day": 3, "frequency": "weekly", "hour": 1},
            },
            "controllers": controllers
            if controllers is not None
            else [
                controller(
                    "network",
                    "11.0.104",
                    schedule={"frequency": "daily", "hour": 2},
                ),
                controller(
                    "protect",
                    "7.3.74",
                    schedule={"frequency": "daily", "hour": 3},
                ),
                controller("access", "", installed=False),
            ],
        },
    }


def device_record(
    device_id: str,
    name: str,
    *,
    model: str = "G4 Dome",
    version: str = CAMERA_RAW_VERSION,
    product_line: str = "protect",
    is_console: bool = False,
    status: str = "online",
    firmware_status: str = UP_TO_DATE,
    update_available: str = "",
) -> dict[str, Any]:
    """Return one device as ``/v1/devices`` lists it under a host."""
    return {
        "id": device_id,
        "mac": device_id,
        "name": name,
        "model": model,
        "shortname": model,
        "ip": "10.0.2.20",
        "productLine": product_line,
        "isConsole": is_console,
        "isManaged": True,
        "status": status,
        "version": version,
        "firmwareStatus": firmware_status,
        "updateAvailable": update_available,
    }


def console_device(
    *,
    version: str = "6.0.19",
    firmware_status: str = UP_TO_DATE,
    update_available: str = "",
) -> dict[str, Any]:
    """Return the console's own device record."""
    return device_record(
        "console-mac-1",
        "Console",
        model="UNVR",
        version=version,
        is_console=True,
        firmware_status=firmware_status,
        update_available=update_available,
    )


def site_manager_snapshot(
    *,
    host: dict[str, Any] | None = None,
    devices: list[dict[str, Any]] | None = None,
    hosts_available: bool = True,
    devices_available: bool = True,
    selected_host_id: str | None = None,
) -> dict[str, Any]:
    """Return the ``site_manager`` section of a facade snapshot."""
    return {
        "hosts": {HOST: host if host is not None else host_record()},
        "devices": {
            HOST: {
                "hostId": HOST,
                "hostName": "Console",
                "devices": devices
                if devices is not None
                else [
                    console_device(),
                    device_record(CAMERA, "Front Door", model="G4 Doorbell"),
                    device_record(
                        CHIME,
                        "Front Chime",
                        model="Chime",
                        version="1.2.3",
                    ),
                    device_record(
                        "switch-mac-1",
                        "Switch",
                        model="USW Flex Mini",
                        version="",
                        product_line="network",
                    ),
                ],
            }
        },
        "collections": {
            "hosts": {"available": hosts_available},
            "devices": {"available": devices_available},
        },
        "selected_host_id": selected_host_id,
    }
