# Copyright 2026 UniFi Insights contributors
"""Tests for the firmware readings behind the update platform."""

from __future__ import annotations

from typing import Any

import pytest

from custom_components.unifi_insights.firmware_updates import (
    UPDATE_AVAILABLE,
    FirmwareReading,
    application_firmware_reading,
    console_firmware_reading,
    display_version,
    installed_applications,
    network_firmware_reading,
    protect_device_ids,
    protect_firmware_reading,
    site_manager_collection_available,
    site_manager_device_status,
)
from tests.fixtures.assertions import require_not_none
from tests.fixtures.firmware_updates import (
    CAMERA,
    CAMERA_RAW_VERSION,
    CHIME,
    HOST,
    OTHER_HOST,
    UP_TO_DATE,
    console_device,
    controller,
    device_record,
    host_record,
    site_manager_snapshot,
)


class TestDisplayVersion:
    """display_version keeps the version and drops the build suffix."""

    @pytest.mark.parametrize("raw", [None, "", "   ", 7, ["6.0.19"]])
    def test_blank_or_not_text(self, raw: Any) -> None:
        """A blank or non-text value has no version."""
        assert display_version(raw) is None

    def test_plain_version_is_kept(self) -> None:
        """A version without a build suffix is returned stripped."""
        assert display_version(" 6.0.19 ") == "6.0.19"

    def test_protect_build_suffix_is_dropped(self) -> None:
        """A Protect firmware string reads as its three-part version."""
        assert display_version(CAMERA_RAW_VERSION) == "5.5.51"


class TestFirmwareReadingLatest:
    """The latest version a reading shows."""

    def test_not_pending_shows_the_installed_version(self) -> None:
        """Nothing waits, so latest is installed."""
        reading = FirmwareReading("1.0.0", None, pending=False)
        assert reading.latest == "1.0.0"

    def test_pending_with_target_shows_the_target(self) -> None:
        """A named version is shown as it is."""
        assert FirmwareReading("1.0.0", "1.1.0", pending=True).latest == "1.1.0"

    def test_pending_without_target_shows_the_placeholder(self) -> None:
        """An update with no version reads as the placeholder."""
        assert FirmwareReading("1.0.0", None, pending=True).latest == UPDATE_AVAILABLE

    def test_pending_without_installed_version_shows_nothing(self) -> None:
        """Without an installed version the state stays unknown."""
        assert FirmwareReading(None, None, pending=True).latest is None


class TestNetworkFirmwareReading:
    """network_firmware_reading reads the v1 record and the legacy fields."""

    def test_v1_flag_without_a_target(self) -> None:
        """firmwareUpdatable alone means an update waits, version unknown."""
        reading = network_firmware_reading(
            {"firmwareVersion": "7.5.15", "firmwareUpdatable": True}
        )
        assert reading.installed == "7.5.15"
        assert reading.pending is True
        assert reading.target is None
        assert reading.latest == UPDATE_AVAILABLE
        assert reading.attributes["update_target_known"] is False

    def test_legacy_flag_and_target(self) -> None:
        """The legacy upgradable flag and upgrade_to_firmware name the update."""
        reading = network_firmware_reading(
            {
                "firmwareVersion": "7.5.15",
                "firmwareUpdatable": False,
                "upgradable": True,
                "upgradeToFirmware": "7.6.11.17555",
            }
        )
        assert reading.pending is True
        assert reading.latest == "7.6.11.17555"
        assert reading.attributes["update_target_known"] is True

    def test_snake_case_keys(self) -> None:
        """The snake_case spellings of the legacy record are read too."""
        reading = network_firmware_reading(
            {
                "firmware_version": "1.0.0",
                "firmware_updatable": True,
                "upgrade_to_firmware": "1.1.0",
            }
        )
        assert (reading.installed, reading.latest) == ("1.0.0", "1.1.0")

    def test_site_manager_status_flags_an_update(self) -> None:
        """A cloud device the v1 flag misses is caught by Site Manager."""
        reading = network_firmware_reading(
            {"firmwareVersion": "1.0.0"}, "updateAvailable"
        )
        assert reading.pending is True
        assert reading.latest == UPDATE_AVAILABLE

    def test_up_to_date_ignores_a_stale_target(self) -> None:
        """A target the console still lists is not an update without a flag."""
        reading = network_firmware_reading(
            {
                "firmwareVersion": "1.0.0",
                "firmwareUpdatable": False,
                "upgradeToFirmware": "1.1.0",
            },
            UP_TO_DATE,
        )
        assert reading.pending is False
        assert reading.latest == "1.0.0"

    def test_target_equal_to_installed_is_no_update(self) -> None:
        """A flag whose target is the installed version is not an update."""
        reading = network_firmware_reading(
            {
                "firmwareVersion": "1.0.0",
                "upgradable": True,
                "upgradeToFirmware": "1.0.0",
            }
        )
        assert reading.pending is False

    def test_installed_version_falls_back_to_version(self) -> None:
        """A record with only ``version`` still has an installed version."""
        assert network_firmware_reading({"version": "2.0.0"}).installed == "2.0.0"


class TestSiteManagerCollectionAvailable:
    """site_manager_collection_available reads the poll's per-collection state."""

    @pytest.mark.parametrize(
        ("snapshot", "expected"),
        [
            (None, False),
            ({}, False),
            ({"collections": "bad"}, False),
            ({"collections": {"hosts": {"available": False}}}, False),
            ({"collections": {"hosts": {"available": "yes"}}}, False),
            ({"collections": {"hosts": {"available": True}}}, True),
        ],
    )
    def test_states(self, snapshot: Any, *, expected: bool) -> None:
        """Only a collection reporting available True counts."""
        assert site_manager_collection_available(snapshot, "hosts") is expected


class TestConsoleFirmwareReading:
    """console_firmware_reading reads a console's operating system."""

    def test_missing_host(self) -> None:
        """A host Site Manager does not list has no reading."""
        assert console_firmware_reading(site_manager_snapshot(), "other") is None

    def test_installed_version_is_the_operating_system(self) -> None:
        """The device version (6.0.19) wins over the core build (6.0.132)."""
        reading = require_not_none(
            console_firmware_reading(site_manager_snapshot(), HOST)
        )
        assert reading.installed == "6.0.19"
        assert reading.pending is False
        assert reading.attributes["unifi_core_version"] == "6.0.132"

    def test_schedule_channel_and_identity(self) -> None:
        """The auto-update schedule, channel and console name are exposed."""
        reading = require_not_none(
            console_firmware_reading(site_manager_snapshot(), HOST)
        )
        assert reading.attributes == {
            "firmware_source": "site_manager",
            "release_channel": "release",
            "early_access": False,
            "schedule_frequency": "weekly",
            "schedule_day": 3,
            "schedule_hour": 1,
            "include_applications": False,
            "unifi_core_version": "6.0.132",
            "update_target_known": False,
        }
        assert (reading.name, reading.model, reading.ip_address) == (
            "Console",
            "UNVR",
            "10.0.2.20",
        )

    def test_waiting_version_from_the_host(self) -> None:
        """firmwareUpdate.latestAvailableVersion names the waiting version."""
        snapshot = site_manager_snapshot(host=host_record(latest="6.0.20"))
        reading = require_not_none(console_firmware_reading(snapshot, HOST))
        assert reading.pending is True
        assert reading.latest == "6.0.20"

    def test_waiting_version_from_the_device(self) -> None:
        """The device's updateAvailable names it when the host does not."""
        snapshot = site_manager_snapshot(
            devices=[console_device(update_available="6.0.21")]
        )
        reading = require_not_none(console_firmware_reading(snapshot, HOST))
        assert reading.latest == "6.0.21"

    def test_status_alone_flags_an_update(self) -> None:
        """firmwareStatus updateAvailable with no version is still an update."""
        snapshot = site_manager_snapshot(
            devices=[console_device(firmware_status="updateAvailable")]
        )
        reading = require_not_none(console_firmware_reading(snapshot, HOST))
        assert reading.pending is True
        assert reading.latest == UPDATE_AVAILABLE

    def test_early_access_channel(self) -> None:
        """A beta console is marked Early Access and reads the same way."""
        snapshot = site_manager_snapshot(
            host=host_record(channel="beta", latest="6.1.8")
        )
        reading = require_not_none(console_firmware_reading(snapshot, HOST))
        assert reading.attributes["release_channel"] == "beta"
        assert reading.attributes["early_access"] is True
        assert reading.latest == "6.1.8"

    def test_no_schedule_reported(self) -> None:
        """A console with a null autoUpdate (4.0.x) has no schedule attributes."""
        snapshot = site_manager_snapshot(host=host_record())
        snapshot["hosts"][HOST]["reportedState"]["autoUpdate"] = None
        reading = require_not_none(console_firmware_reading(snapshot, HOST))
        assert not any(key.startswith("schedule_") for key in reading.attributes)
        assert "include_applications" not in reading.attributes

    def test_without_a_console_device(self) -> None:
        """Without a device record the core build is the installed version."""
        snapshot = site_manager_snapshot(devices=[])
        reading = require_not_none(console_firmware_reading(snapshot, HOST))
        assert reading.installed == "6.0.132"
        assert "unifi_core_version" not in reading.attributes
        assert reading.name == "Console"
        assert reading.model is None

    def test_identity_falls_back_to_the_host_name(self) -> None:
        """The reported hostname and address stand in for a missing device."""
        host = host_record()
        host["reportedState"]["name"] = ""
        host["reportedState"]["ip"] = "10.9.9.9"
        snapshot = site_manager_snapshot(host=host, devices=[])
        reading = require_not_none(console_firmware_reading(snapshot, HOST))
        assert reading.name == "console-host"
        assert reading.ip_address == "10.9.9.9"

    def test_malformed_sections_are_skipped(self) -> None:
        """Wrong types in the host record never raise."""
        snapshot = site_manager_snapshot(host=host_record())
        snapshot["hosts"][HOST]["reportedState"]["autoUpdate"] = "bad"
        snapshot["hosts"][HOST]["reportedState"]["firmwareUpdate"] = []
        snapshot["devices"][HOST]["devices"] = "bad"
        reading = require_not_none(console_firmware_reading(snapshot, HOST))
        assert reading.installed == "6.0.132"

    def test_schedule_values_of_the_wrong_type_are_dropped(self) -> None:
        """A boolean day or an empty frequency is not a schedule."""
        host = host_record(
            auto_update={"schedule": {"frequency": "", "day": True, "hour": "1"}}
        )
        snapshot = site_manager_snapshot(host=host)
        reading = require_not_none(console_firmware_reading(snapshot, HOST))
        assert not any(key.startswith("schedule_") for key in reading.attributes)


class TestApplicationFirmwareReading:
    """The applications installed on a console."""

    def test_installed_applications(self) -> None:
        """Only installed applications are listed."""
        assert installed_applications(site_manager_snapshot(), HOST) == [
            "network",
            "protect",
        ]

    def test_installed_applications_of_an_unknown_host(self) -> None:
        """An unlisted host has none."""
        assert installed_applications(site_manager_snapshot(), "other") == []

    def test_installed_application_skips_unnamed_controllers(self) -> None:
        """A controller without a name is not an application."""
        host = host_record(
            controllers=[controller("", "1.0.0"), controller("network", "11.0.1")]
        )
        assert installed_applications(site_manager_snapshot(host=host), HOST) == [
            "network"
        ]

    def test_reading(self) -> None:
        """An application reads its version, schedule and the console's name."""
        reading = require_not_none(
            application_firmware_reading(site_manager_snapshot(), HOST, "network")
        )
        assert reading.installed == "11.0.104"
        assert reading.pending is False
        assert reading.attributes == {
            "firmware_source": "site_manager",
            "application": "network",
            "release_channel": "release",
            "early_access": False,
            "schedule_frequency": "daily",
            "schedule_hour": 2,
            "update_target_known": False,
        }
        assert reading.name == "Console"

    def test_waiting_version(self) -> None:
        """updateAvailable names the waiting application version."""
        host = host_record(
            controllers=[controller("protect", "7.3.74", update_available="7.3.80")]
        )
        reading = require_not_none(
            application_firmware_reading(
                site_manager_snapshot(host=host), HOST, "protect"
            )
        )
        assert reading.pending is True
        assert reading.latest == "7.3.80"

    def test_early_access_application(self) -> None:
        """An Early Access application reads the same way."""
        host = host_record(
            controllers=[
                controller(
                    "network", "11.1.61", update_available="11.1.62", channel="beta"
                )
            ]
        )
        reading = require_not_none(
            application_firmware_reading(
                site_manager_snapshot(host=host), HOST, "network"
            )
        )
        assert reading.attributes["early_access"] is True
        assert reading.latest == "11.1.62"

    def test_not_installed_or_unknown(self) -> None:
        """An application that is not installed has no reading."""
        snapshot = site_manager_snapshot()
        assert application_firmware_reading(snapshot, HOST, "access") is None
        assert application_firmware_reading(snapshot, HOST, "talk") is None
        assert application_firmware_reading(snapshot, "other", "network") is None


class TestProtectFirmwareReading:
    """The Protect devices Site Manager lists."""

    def test_device_ids_are_protect_devices_only(self) -> None:
        """Consoles and Network devices are not Protect devices."""
        assert protect_device_ids(site_manager_snapshot(), HOST) == [CAMERA, CHIME]

    def test_device_ids_of_an_unknown_host(self) -> None:
        """An unlisted host has none."""
        assert protect_device_ids(site_manager_snapshot(), "other") == []

    def test_device_ids_fall_back_to_the_mac_and_skip_unidentified(self) -> None:
        """A device without an id is keyed on its MAC; one without both is skipped."""
        no_id = device_record("", "No id")
        no_id["mac"] = "mac-only"
        nothing = device_record("", "Nothing")
        nothing["mac"] = ""
        snapshot = site_manager_snapshot(devices=[no_id, nothing])
        assert protect_device_ids(snapshot, HOST) == ["mac-only"]

    def test_reading(self) -> None:
        """A device reads its clean version, raw version and identity."""
        reading = require_not_none(
            protect_firmware_reading(site_manager_snapshot(), HOST, CAMERA)
        )
        assert reading.installed == "5.5.51"
        assert reading.pending is False
        assert reading.attributes == {
            "firmware_source": "site_manager",
            "is_online": True,
            "raw_version": CAMERA_RAW_VERSION,
            "update_target_known": False,
        }
        assert (reading.name, reading.model, reading.ip_address) == (
            "Front Door",
            "G4 Doorbell",
            "10.0.2.20",
        )

    def test_status_alone_flags_an_update(self) -> None:
        """Protect devices report no version, only firmwareStatus."""
        snapshot = site_manager_snapshot(
            devices=[
                device_record(CAMERA, "Front Door", firmware_status="updateAvailable")
            ]
        )
        reading = require_not_none(protect_firmware_reading(snapshot, HOST, CAMERA))
        assert reading.pending is True
        assert reading.latest == UPDATE_AVAILABLE

    def test_waiting_version_when_site_manager_names_it(self) -> None:
        """updateAvailable, when set, is the waiting version without its build."""
        snapshot = site_manager_snapshot(
            devices=[
                device_record(
                    CAMERA,
                    "Front Door",
                    firmware_status="updateAvailable",
                    update_available="UVC.S5L.v5.5.52.70.abcdef0.261201.0900",
                )
            ]
        )
        reading = require_not_none(protect_firmware_reading(snapshot, HOST, CAMERA))
        assert reading.latest == "5.5.52"

    def test_offline_device_and_blank_version(self) -> None:
        """An offline device says so; a blank version has no raw_version."""
        snapshot = site_manager_snapshot(
            devices=[device_record(CAMERA, "Spare", status="offline", version="")]
        )
        reading = require_not_none(protect_firmware_reading(snapshot, HOST, CAMERA))
        assert reading.attributes["is_online"] is False
        assert "raw_version" not in reading.attributes
        assert reading.installed is None

    def test_other_ids_and_lines_are_not_matched(self) -> None:
        """A console, a Network device or an unknown id has no Protect reading."""
        snapshot = site_manager_snapshot()
        assert protect_firmware_reading(snapshot, HOST, "console-mac-1") is None
        assert protect_firmware_reading(snapshot, HOST, "switch-mac-1") is None
        assert protect_firmware_reading(snapshot, HOST, "missing") is None
        assert protect_firmware_reading(snapshot, OTHER_HOST, CAMERA) is None


class TestSiteManagerDeviceStatus:
    """site_manager_device_status finds a Network device by MAC address."""

    def test_match_ignores_case_and_separators(self) -> None:
        """AA:BB:CC matches aabbcc."""
        snapshot = site_manager_snapshot(
            devices=[
                device_record(
                    "aabbccddeeff",
                    "Switch",
                    product_line="network",
                    firmware_status="updateAvailable",
                )
            ]
        )
        assert (
            site_manager_device_status(snapshot, HOST, "AA:BB:CC:DD:EE:FF")
            == "updateAvailable"
        )

    def test_id_stands_in_for_a_missing_mac(self) -> None:
        """A device record without a mac is matched on its id."""
        device = device_record("aabbccddeeff", "Switch", product_line="network")
        del device["mac"]
        snapshot = site_manager_snapshot(devices=[device])
        assert (
            site_manager_device_status(snapshot, HOST, "aa-bb-cc-dd-ee-ff")
            == UP_TO_DATE
        )

    def test_no_match_and_missing_inputs(self) -> None:
        """No device, host, snapshot or MAC means no status."""
        snapshot = site_manager_snapshot()
        assert site_manager_device_status(snapshot, HOST, "00:00:00:00:00:00") is None
        assert site_manager_device_status(None, HOST, "aa:bb") is None
        assert site_manager_device_status(snapshot, None, "aa:bb") is None
        assert site_manager_device_status(snapshot, HOST, None) is None
        assert site_manager_device_status(snapshot, HOST, "") is None
