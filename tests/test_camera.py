"""Tests of the camera platform of the Tapo / Kasa integration."""

import asyncio
from collections.abc import Iterator
from contextlib import AbstractContextManager, nullcontext
from datetime import timedelta
import logging
from typing import Any, Final
from unittest.mock import Mock, patch

from custom_components.tapo_kasa.client import JsonObject
from custom_components.tapo_kasa.client.const import CODE_COMMON_FAILED
from custom_components.tapo_kasa.const import (
    BATTERY_UPDATE_INTERVAL,
    CONF_RTSP_TRANSPORT,
)
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, snapshot_platform
from syrupy.assertion import SnapshotAssertion

from homeassistant.components.camera import (
    DOMAIN as CAMERA_DOMAIN,
    CameraEntityFeature,
    CameraState,
    async_get_image,
    async_get_stream_source,
    async_request_stream,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_SUPPORTED_FEATURES,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_UNAVAILABLE,
    Platform,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .conftest import (
    ENTRY_ID,
    HUB_CAMERA_ID,
    HUB_FIXTURE,
    NO_SUCH_METHOD,
    STREAM_JPEG,
    advance,
    fixtures_to_set_up,
    setup_integration,
)
from .fake_device import HUB_FIXTURES, LENSED_FIXTURES, FakeCall, FakeDevice
from .wire_media import JPEG, MediaAction, MediaConnection, MediaWire
from .wire_passthrough import HOST

pytestmark = pytest.mark.usefixtures("entity_registry_enabled_by_default")

# Main camera of the mains camera, its standard definition stream, the
# cameras of the second lens of the dual-lens camera and the camera paired
# with the hub.
CAMERA: Final = "camera.living_room_camera"
SD_STREAM: Final = "camera.living_room_camera_sd_stream"
DUAL_CAMERA: Final = "camera.driveway_camera"
SECOND_LENS: Final = "camera.driveway_camera_second_lens"
SECOND_LENS_SD: Final = "camera.driveway_camera_second_lens_sd_stream"
CHILD_CAMERA: Final = "camera.garden_camera"

# Shortest time before a device that failed to take a still is asked again.
STILL_RETRY: Final = timedelta(minutes=1)

# Time during which a streaming camera takes its stills from its stream once
# its device failed to deliver three in a row.
STREAM_STILLS: Final = timedelta(hours=1)

# Start of the debug message of a camera that turns to its stream for stills.
STREAM_TURN: Final = "did not deliver"

# Error code of a still the media service refuses to take.
NO_IMAGE: Final = -71108

# Camera whose entry is set up without the camera account, so that its
# snapshot holds a camera that serves stills only.
WITHOUT_ACCOUNT: Final = "camera_c100"

# Fixtures of the devices without a lens, which get no camera.
WITHOUT_ENTITIES: Final = frozenset(fixtures_to_set_up()).difference(LENSED_FIXTURES)

# Fixtures of the hubs with a camera paired with them.
HUBS_WITH_CAMERAS: Final = sorted(
    set(fixtures_to_set_up(LENSED_FIXTURES)).intersection(HUB_FIXTURES)
)


@pytest.fixture(name="platforms")
def platforms_fixture() -> list[Platform]:
    """Limit the integration to the camera platform."""
    return [Platform.CAMERA]


@pytest.fixture(name="stream_account")
def stream_account_fixture() -> bool:
    """Return whether the config entry holds a camera account."""
    return True


@pytest.fixture
async def init_integration(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> MockConfigEntry:
    """Set up the simulated device, with access tokens that do not change."""
    with patch("random.SystemRandom.getrandbits", return_value=123123123123):
        await setup_integration(hass, mock_config_entry)
    return mock_config_entry


def _silent_script(
    connection: MediaConnection, request: JsonObject
) -> Iterator[MediaAction]:
    """Accept a request of the media service and send nothing for an hour."""
    yield connection.response(request)
    yield 3600.0


def _still_requests(media_wire: MediaWire) -> int:
    """Return the number of stills the media service was asked for."""
    return sum(
        "download" in request["params"]
        for connection in media_wire.connections
        for request in connection.requests
    )


async def _call(hass: HomeAssistant, service: str, entity_id: str) -> None:
    """Call an action of the camera domain on a camera and wait for the outcome."""
    await hass.services.async_call(
        CAMERA_DOMAIN, service, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )


@pytest.mark.parametrize(
    ("fixture_name", "stream_account"),
    [(name, name != WITHOUT_ACCOUNT) for name in fixtures_to_set_up(LENSED_FIXTURES)],
)
async def test_entities(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test the cameras of every kind of device.

    The descriptions that share a key never both apply to one device.
    """
    await snapshot_platform(hass, entity_registry, snapshot, init_integration.entry_id)
    assert not [
        record
        for record in caplog.get_records("setup")
        if record.levelno >= logging.ERROR
    ]


@pytest.mark.parametrize("fixture_name", sorted(WITHOUT_ENTITIES))
@pytest.mark.usefixtures("init_integration")
async def test_no_entities(
    hass: HomeAssistant, entity_registry: er.EntityRegistry
) -> None:
    """Test that a chime, or a hub without a camera paired, has no camera."""
    assert not hass.states.async_entity_ids(CAMERA_DOMAIN)
    assert not er.async_entries_for_config_entry(entity_registry, ENTRY_ID)


@pytest.mark.parametrize("entity_registry_enabled_by_default", [False])
@pytest.mark.parametrize("fixture_name", ["camera_c246d"])
async def test_disabled_by_default(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Test that the standard definition streams wait for the user to enable them."""
    assert {
        entry.entity_id
        for entry in er.async_entries_for_config_entry(entity_registry, ENTRY_ID)
        if entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    } == {"camera.driveway_camera_sd_stream", SECOND_LENS_SD}


@pytest.mark.parametrize("options", [{CONF_RTSP_TRANSPORT: "udp"}])
@pytest.mark.parametrize(
    ("fixture_name", "entity_id", "path"),
    [
        ("camera_c225", CAMERA, "stream1"),
        ("camera_c225", SD_STREAM, "stream2"),
        ("camera_c246d", SECOND_LENS, "stream6"),
        ("camera_c246d", SECOND_LENS_SD, "stream7"),
    ],
)
@pytest.mark.usefixtures("entity_registry_enabled_by_default", "init_integration")
async def test_stream(
    hass: HomeAssistant, stream: Mock, entity_id: str, path: str
) -> None:
    """Test that a camera plays its RTSP stream with the options of the entry."""
    url = f"rtsp://camera-viewer:synthetic%40camera-password@{HOST}:554/{path}"
    assert await async_get_stream_source(hass, entity_id) == url

    with patch(
        "homeassistant.components.camera.entity.create_stream", return_value=stream
    ) as create_stream:
        await async_request_stream(hass, entity_id, "hls")

    assert create_stream.call_args.args[1] == url
    assert create_stream.call_args.kwargs["options"] == {
        "rtsp_transport": "udp",
        "use_wallclock_as_timestamps": True,
    }
    state = hass.states.get(entity_id)
    assert state is not None
    assert state.attributes[ATTR_SUPPORTED_FEATURES] == (
        CameraEntityFeature.STREAM | CameraEntityFeature.ON_OFF
    )


@pytest.mark.usefixtures("entity_registry_enabled_by_default", "init_integration")
async def test_stream_unavailable(hass: HomeAssistant, stream: Mock) -> None:
    """Test that a camera whose stream fails is unavailable until it recovers."""
    await async_request_stream(hass, CAMERA, "hls")
    write_state = stream.set_update_callback.call_args.args[0]

    stream.available = False
    write_state()
    assert (state := hass.states.get(CAMERA)) is not None
    assert state.state == STATE_UNAVAILABLE

    stream.available = True
    write_state()
    assert (state := hass.states.get(CAMERA)) is not None
    assert state.state == CameraState.IDLE


@pytest.mark.parametrize(
    ("fixture_name", "stream_account", "entity_id"),
    [
        ("camera_c225", True, CAMERA),
        ("camera_c225", False, CAMERA),
        (HUB_FIXTURE, False, CHILD_CAMERA),
    ],
)
@pytest.mark.usefixtures("entity_registry_enabled_by_default", "init_integration")
async def test_still_from_device(
    hass: HomeAssistant, media_wire: MediaWire, stream: Mock, entity_id: str
) -> None:
    """Test that the still of a camera comes from the media service of its device."""
    image = await async_get_image(hass, entity_id)

    assert image.content == JPEG
    assert image.content_type == "image/jpeg"
    assert _still_requests(media_wire) == 1
    stream.async_get_image.assert_not_awaited()


@pytest.mark.parametrize("fixture_name", HUBS_WITH_CAMERAS)
@pytest.mark.usefixtures("init_integration")
async def test_still_of_paired_camera(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    device_registry: dr.DeviceRegistry,
    media_wire: MediaWire,
) -> None:
    """Test that each camera paired with a hub takes its still through the hub.

    The media service of the hub is asked for the camera by its device id.
    """
    cameras = er.async_entries_for_config_entry(entity_registry, ENTRY_ID)
    assert cameras
    for camera in cameras:
        assert (device := device_registry.async_get(camera.device_id or "")) is not None
        ((_, identifier),) = device.identifiers
        assert (await async_get_image(hass, camera.entity_id)).content == JPEG
        assert media_wire.last.lines[0].startswith(
            f"POST /stream?deviceId={identifier.removeprefix(f'{ENTRY_ID}_')}&"
        )


@pytest.mark.usefixtures("entity_registry_enabled_by_default", "init_integration")
async def test_still_from_stream(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    media_wire: MediaWire,
    stream: Mock,
) -> None:
    """Test that a streaming camera takes its still from its stream as a fallback.

    A device that failed to take a still is not asked again before the
    retry delay, the stream standing in meanwhile.
    """
    media_wire.refuse = OSError("Connection refused")

    assert (await async_get_image(hass, CAMERA)).content == STREAM_JPEG
    stream.async_get_image.assert_awaited_once_with(
        width=None, height=None, wait_for_next_keyframe=False
    )

    media_wire.refuse = None
    freezer.tick(STILL_RETRY - timedelta(seconds=1))
    assert (await async_get_image(hass, CAMERA)).content == STREAM_JPEG
    assert len(media_wire.dials) == 1

    freezer.tick(timedelta(seconds=1))
    assert (await async_get_image(hass, CAMERA)).content == JPEG
    assert len(media_wire.dials) == 2


@pytest.mark.parametrize(
    ("stream_account", "cached", "shown"),
    [(True, False, STREAM_JPEG), (False, True, JPEG)],
)
@pytest.mark.usefixtures("entity_registry_enabled_by_default", "init_integration")
async def test_still_of_busy_device(
    hass: HomeAssistant, media_wire: MediaWire, cached: bool, shown: bytes
) -> None:
    """Test a camera whose media service keeps a still waiting.

    After a short wait, a streaming camera shows the still of its stream
    and a camera without stream its latest still, while the still of the
    device goes on being taken for the next request rather than asked again.
    """
    if cached:
        assert (await async_get_image(hass, CAMERA)).content == JPEG
    media_wire.scripts["download"] = _silent_script

    with patch("custom_components.tapo_kasa.camera._STILL_WAIT", 0.01):
        for _ in range(2):
            assert (await async_get_image(hass, CAMERA)).content == shown

    assert _still_requests(media_wire) == (2 if cached else 1)


async def _assert_still(
    hass: HomeAssistant, media_wire: MediaWire, shown: bytes, dials: int
) -> None:
    """Assert the still the camera shows and the dials of its device so far."""
    assert (await async_get_image(hass, CAMERA)).content == shown
    assert len(media_wire.dials) == dials


@pytest.mark.usefixtures("entity_registry_enabled_by_default", "init_integration")
async def test_stills_from_stream_after_failures(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    media_wire: MediaWire,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test a streaming camera whose device fails three stills in a row.

    A request made before the device is due again does not count. After the
    third failure the stills come from the stream for an hour, without the
    device being asked; then the device is asked again, a single failure
    more starting the hour again, and a still delivered clearing the count.
    """
    media_wire.refuse = OSError("Connection refused")
    with caplog.at_level(logging.DEBUG, logger="custom_components.tapo_kasa.camera"):
        await _assert_still(hass, media_wire, STREAM_JPEG, 1)
        await _assert_still(hass, media_wire, STREAM_JPEG, 1)
        for dials in (2, 3):
            freezer.tick(STILL_RETRY)
            assert STREAM_TURN not in caplog.text
            await _assert_still(hass, media_wire, STREAM_JPEG, dials)
        assert caplog.text.count(STREAM_TURN) == 1

        media_wire.refuse = None
        freezer.tick(STREAM_STILLS - timedelta(seconds=1))
        await _assert_still(hass, media_wire, STREAM_JPEG, 3)

        media_wire.refuse = OSError("Connection refused")
        freezer.tick(timedelta(seconds=1))
        await _assert_still(hass, media_wire, STREAM_JPEG, 4)
        assert caplog.text.count(STREAM_TURN) == 2

    media_wire.refuse = None
    freezer.tick(STREAM_STILLS - timedelta(seconds=1))
    await _assert_still(hass, media_wire, STREAM_JPEG, 4)
    freezer.tick(timedelta(seconds=1))
    await _assert_still(hass, media_wire, JPEG, 5)

    script = media_wire.scripts["download"]
    media_wire.scripts["download"] = lambda connection, request: [
        connection.response(request, code=NO_IMAGE)
    ]
    await _assert_still(hass, media_wire, STREAM_JPEG, 5)
    media_wire.scripts["download"] = script
    freezer.tick(STILL_RETRY)
    await _assert_still(hass, media_wire, JPEG, 6)
    assert _still_requests(media_wire) == 3


@pytest.mark.usefixtures("entity_registry_enabled_by_default", "init_integration")
async def test_stills_from_stream_after_late_stills(
    hass: HomeAssistant, media_wire: MediaWire
) -> None:
    """Test a streaming camera whose device delivers its stills too late.

    A still delivered after the wait counts as a failure of the request
    that asked for it, and a request that joins a still already being taken
    does not count: the stills come from the stream after three stills
    asked in a row.
    """

    def late(connection: MediaConnection, request: JsonObject) -> Iterator[MediaAction]:
        """Send a still after the time a camera waits for it."""
        yield connection.response(request)
        yield 0.2
        yield connection.part(JPEG, kind="image/jpeg", sequence=1)
        yield connection.finished()

    media_wire.scripts["download"] = late
    with patch("custom_components.tapo_kasa.camera._STILL_WAIT", 0.01):
        for joined in (True, False, False, False):
            assert (await async_get_image(hass, CAMERA)).content == STREAM_JPEG
            if joined:
                assert (await async_get_image(hass, CAMERA)).content == STREAM_JPEG
            await hass.async_block_till_done(wait_background_tasks=True)

    assert _still_requests(media_wire) == 3


@pytest.mark.parametrize("fixture_name", ["camera_c246d"])
@pytest.mark.usefixtures("entity_registry_enabled_by_default", "init_integration")
async def test_still_of_second_lens(
    hass: HomeAssistant, media_wire: MediaWire, stream: Mock
) -> None:
    """Test that the cameras of the second lens take their stills from their stream."""
    assert (await async_get_image(hass, SECOND_LENS)).content == STREAM_JPEG
    assert (await async_get_image(hass, DUAL_CAMERA)).content == JPEG
    assert _still_requests(media_wire) == 1


@pytest.mark.parametrize("stream_account", [False])
@pytest.mark.usefixtures("entity_registry_enabled_by_default", "init_integration")
async def test_still_unavailable(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, media_wire: MediaWire
) -> None:
    """Test a camera without stream whose device takes no still.

    The device is not asked again before the retry delay, even once it
    would answer.
    """
    media_wire.refuse = OSError("Connection refused")

    with pytest.raises(HomeAssistantError):
        await async_get_image(hass, CAMERA)

    media_wire.refuse = None
    freezer.tick(STILL_RETRY - timedelta(seconds=1))
    with pytest.raises(HomeAssistantError):
        await async_get_image(hass, CAMERA)
    assert len(media_wire.dials) == 1

    freezer.tick(timedelta(seconds=1))
    assert (await async_get_image(hass, CAMERA)).content == JPEG


@pytest.mark.parametrize("stream_account", [False])
async def test_still_after_unload(
    hass: HomeAssistant, init_integration: MockConfigEntry, media_wire: MediaWire
) -> None:
    """Test that a camera removed while it takes a still stops taking it.

    A request that stops waiting leaves the still being taken, and the next
    request waits for that one rather than asking the device again.
    """
    media_wire.hang = True

    for _ in range(2):
        with pytest.raises(HomeAssistantError):
            await async_get_image(hass, CAMERA, timeout=0.05)
    assert len(media_wire.dials) == 1
    assert media_wire.hanging == 1

    assert await hass.config_entries.async_unload(init_integration.entry_id)
    await hass.async_block_till_done()
    assert len(media_wire.dials) == 1
    assert media_wire.hanging == 0


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.usefixtures("entity_registry_enabled_by_default", "init_integration")
async def test_still_of_battery_device(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, media_wire: MediaWire
) -> None:
    """Test that a battery powered device is asked for a still at its reading pace.

    Requests made at the same time share one still, and the still is kept
    until the device is due for another.
    """
    images = await asyncio.gather(
        async_get_image(hass, CHILD_CAMERA), async_get_image(hass, CHILD_CAMERA)
    )
    assert [image.content for image in images] == [JPEG, JPEG]
    assert _still_requests(media_wire) == 1

    freezer.tick(BATTERY_UPDATE_INTERVAL / 2)
    assert (await async_get_image(hass, CHILD_CAMERA)).content == JPEG
    assert _still_requests(media_wire) == 1

    freezer.tick(BATTERY_UPDATE_INTERVAL / 2)
    assert (await async_get_image(hass, CHILD_CAMERA)).content == JPEG
    assert _still_requests(media_wire) == 2


@pytest.mark.parametrize(
    ("fixture_name", "entity_id", "child_id"),
    [("camera_c225", CAMERA, None), (HUB_FIXTURE, CHILD_CAMERA, HUB_CAMERA_ID)],
)
async def test_privacy_mode(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    fake_device: FakeDevice,
    entity_id: str,
    child_id: str | None,
) -> None:
    """Test that the camera is off while privacy mode masks its lens."""
    device = fake_device if child_id is None else fake_device.children[child_id]
    masked = {"lens_mask": {"lens_mask_info": {"enabled": "on"}}}
    device.set("setLensMaskConfig", 0)
    await setup_integration(hass, mock_config_entry)

    await _call(hass, SERVICE_TURN_OFF, entity_id)
    assert device.requests("setLensMaskConfig") == [
        FakeCall("setLensMaskConfig", masked)
    ]

    device.set("getLensMaskConfig", masked)
    await advance(hass, freezer, BATTERY_UPDATE_INTERVAL)
    with pytest.raises(HomeAssistantError, match="Camera is off"):
        await async_get_image(hass, entity_id)

    await _call(hass, SERVICE_TURN_ON, entity_id)
    assert device.requests("setLensMaskConfig")[1] == FakeCall(
        "setLensMaskConfig", {"lens_mask": {"lens_mask_info": {"enabled": "off"}}}
    )


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.parametrize(
    ("masked", "outcome"),
    [
        pytest.param("on", nullcontext(), id="applied"),
        pytest.param("off", pytest.raises(HomeAssistantError), id="not_applied"),
    ],
)
@pytest.mark.usefixtures("init_integration")
async def test_privacy_mode_of_paired_camera_despite_failure(
    hass: HomeAssistant,
    fake_device: FakeDevice,
    masked: str,
    outcome: AbstractContextManager[Any],
) -> None:
    """Test a privacy mode write that a camera paired with a hub reports as failed.

    The camera is read again at once, and the write is not sent again: the
    lens mask read on, as written, proves that the camera applied the write
    and nothing is raised, while a mask still read off raises the failure.
    """
    camera = fake_device.children[HUB_CAMERA_ID]
    reads = len(camera.requests("getLensMaskConfig"))

    def failed(_params: Any) -> int:
        """Answer the write with a failure, the lens mask read as the test sets it."""
        camera.set(
            "getLensMaskConfig", {"lens_mask": {"lens_mask_info": {"enabled": masked}}}
        )
        return CODE_COMMON_FAILED

    camera.set("setLensMaskConfig", failed)

    with outcome:
        await _call(hass, SERVICE_TURN_OFF, CHILD_CAMERA)

    assert camera.writes() == [
        FakeCall(
            "setLensMaskConfig", {"lens_mask": {"lens_mask_info": {"enabled": "on"}}}
        )
    ]
    assert len(camera.requests("getLensMaskConfig")) == reads + 1
    if masked == "on":
        with pytest.raises(HomeAssistantError, match="Camera is off"):
            await async_get_image(hass, CHILD_CAMERA)


@pytest.mark.parametrize(
    ("fixture_name", "entity_id", "child_id", "service", "write"),
    [
        pytest.param(
            "camera_c225",
            CAMERA,
            None,
            "disable_motion_detection",
            {"motion_detection": {"motion_det": {"enabled": "off"}}},
            id="camera",
        ),
        pytest.param(
            "camera_c246d",
            DUAL_CAMERA,
            None,
            "disable_motion_detection",
            {
                "motion_detection": {
                    "chn_id": [1],
                    "motion_det_chn": {"1": {"enabled": "off"}},
                }
            },
            id="dual_lens",
        ),
        pytest.param(
            HUB_FIXTURE,
            CHILD_CAMERA,
            HUB_CAMERA_ID,
            "enable_motion_detection",
            {
                "motion_detection": {
                    "motion_det": {
                        "enabled": "on",
                        "digital_sensitivity": "50",
                        "sensitivity": "medium",
                    }
                }
            },
            id="hub_child",
        ),
    ],
)
@pytest.mark.usefixtures("entity_registry_enabled_by_default", "init_integration")
async def test_motion_detection(
    hass: HomeAssistant,
    fake_device: FakeDevice,
    entity_id: str,
    child_id: str | None,
    service: str,
    write: dict[str, object],
) -> None:
    """Test that motion detection is written the way its switch writes it."""
    device = fake_device if child_id is None else fake_device.children[child_id]
    assert (state := hass.states.get(entity_id)) is not None
    assert state.attributes["motion_detection"] is True

    await _call(hass, service, entity_id)

    assert device.requests("setDetectionConfig") == [
        FakeCall("setDetectionConfig", write)
    ]


@pytest.mark.parametrize("fixture_name", ["camera_c225"])
@pytest.mark.usefixtures("init_integration")
async def test_motion_detection_followed(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, fake_device: FakeDevice
) -> None:
    """Test that the camera shows the motion detection the device reports.

    The camera is the only entity of the entry, so that no other entity
    listens to the read of the setting: the camera still follows a change
    made elsewhere, at the next refresh, and the setting it writes itself,
    which the device then reports. Home Assistant shows the setting only
    while it is on.
    """
    reported = fake_device.responses["getDetectionConfig"]
    assert isinstance(reported, dict)

    def reporting(enabled: str) -> JsonObject:
        """Return the motion detection the device reports, switched on or off."""
        return {
            "motion_detection": {
                "motion_det": reported["motion_detection"]["motion_det"]
                | {"enabled": enabled}
            }
        }

    def written(params: JsonObject) -> int:
        """Apply the motion detection written, as the device does."""
        fake_device.set(
            "getDetectionConfig",
            reporting(params["motion_detection"]["motion_det"]["enabled"]),
        )
        return 0

    fake_device.set("getDetectionConfig", reporting("off"))
    await advance(hass, freezer)
    assert (state := hass.states.get(CAMERA)) is not None
    assert "motion_detection" not in state.attributes

    fake_device.set("setDetectionConfig", written)
    await _call(hass, "enable_motion_detection", CAMERA)

    assert (state := hass.states.get(CAMERA)) is not None
    assert state.attributes["motion_detection"] is True


@pytest.mark.parametrize("stream_account", [False])
async def test_settings_unsupported(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_device: FakeDevice
) -> None:
    """Test a camera that reports neither privacy mode nor motion detection."""
    fake_device.set("getLensMaskConfig", NO_SUCH_METHOD)
    fake_device.set("getDetectionConfig", NO_SUCH_METHOD)
    await setup_integration(hass, mock_config_entry)

    assert (state := hass.states.get(CAMERA)) is not None
    assert state.attributes[ATTR_SUPPORTED_FEATURES] == 0
    assert "motion_detection" not in state.attributes
    assert await async_get_stream_source(hass, CAMERA) is None

    with pytest.raises(ServiceValidationError) as raised:
        await _call(hass, "enable_motion_detection", CAMERA)
    assert raised.value.translation_key == "camera_setting_unsupported"
    assert not fake_device.writes()

    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)


@pytest.mark.parametrize("fixture_name", [HUB_FIXTURE])
@pytest.mark.usefixtures("entity_registry_enabled_by_default", "init_integration")
async def test_still_failure_of_battery_device(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, media_wire: MediaWire
) -> None:
    """Test that a battery powered device that failed a still is left to sleep.

    It is asked again at its reading pace, not after the shorter retry
    delay of a mains powered device.
    """
    media_wire.refuse = OSError("Connection refused")
    with pytest.raises(HomeAssistantError):
        await async_get_image(hass, CHILD_CAMERA)

    media_wire.refuse = None
    freezer.tick(STILL_RETRY)
    with pytest.raises(HomeAssistantError):
        await async_get_image(hass, CHILD_CAMERA)
    assert len(media_wire.dials) == 1

    freezer.tick(BATTERY_UPDATE_INTERVAL - STILL_RETRY)
    assert (await async_get_image(hass, CHILD_CAMERA)).content == JPEG
