# Copyright 2026 Michael Hacker
# SPDX-License-Identifier: Apache-2.0
"""Tests for the actions of the integration."""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any
from typing import Final

import pytest
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.const import ATTR_DEVICE_ID
from homeassistant.exceptions import HomeAssistantError
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr

from custom_components.netzooe_eservice.const import ATTR_DATE
from custom_components.netzooe_eservice.const import DOMAIN
from custom_components.netzooe_eservice.const import SERVICE_GET_CONSUMPTION_PROFILE
from tests import setup_integration
from tests.const import MPAN_1
from tests.const import NOW
from tests.const import PROFILE_URL

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.core import ServiceResponse
    from pytest_homeassistant.common import MockConfigEntry

    from tests.conftest import FakeNetzOOEeServiceAPI


pytestmark: Final = pytest.mark.freeze_time(NOW)


def _device_id(hass: HomeAssistant, device_registry: dr.DeviceRegistry) -> str:
    """Return the device ID of the first meter point."""
    [entry] = hass.config_entries.async_entries(DOMAIN)

    return next(
        device.id
        for device in dr.async_entries_for_config_entry(device_registry, entry.entry_id)
        if (DOMAIN, MPAN_1) in device.identifiers
    )


async def _get_consumption_profile(hass: HomeAssistant, data: dict[str, Any]) -> ServiceResponse:
    """Call the action and return its response."""
    return await hass.services.async_call(
        DOMAIN,
        SERVICE_GET_CONSUMPTION_PROFILE,
        data,
        blocking=True,
        return_response=True,
    )


@pytest.mark.parametrize("data", [{}, {ATTR_DATE: "2026-06-27"}], ids=["last_day", "date"])
@pytest.mark.usefixtures("init_integration")
async def test_get_consumption_profile(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    data: dict[str, Any],
) -> None:
    """Test that the values of a day are returned in local time."""
    await hass.config.async_set_time_zone("Europe/Vienna")

    assert await _get_consumption_profile(hass, {ATTR_DEVICE_ID: _device_id(hass, device_registry), **data}) == {
        "date": "2026-06-27",
        "available_from": "2023-10-18",
        "available_to": "2026-06-27",
        "unit_of_measurement": "kWh",
        "sum": 9.6,
        "values": [
            {"start": "2026-06-27T03:30:00+02:00", "value": 0.02},
            {"start": "2026-06-27T12:15:00+02:00", "value": 0.6},
        ],
    }


@pytest.mark.parametrize("day", ["2023-10-17", "2026-06-28"], ids=["before", "after"])
@pytest.mark.usefixtures("init_integration")
async def test_get_consumption_profile_date_not_available(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    day: str,
) -> None:
    """Test that a day without profile data is rejected."""
    with pytest.raises(ServiceValidationError, match=f"There is no profile data for {day}"):
        await _get_consumption_profile(hass, {ATTR_DEVICE_ID: _device_id(hass, device_registry), ATTR_DATE: day})


async def test_get_consumption_profile_no_profile_data(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    fake_api: FakeNetzOOEeServiceAPI,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that a meter point without profile data is rejected."""
    pod_detail: dict[str, Any] = fake_api.account.pod_details[MPAN_1] | {"availableTimeRange": None}
    fake_api.register_auth_request()
    fake_api.register_requests(pod_details={MPAN_1: pod_detail})
    await setup_integration(hass, mock_config_entry)

    with pytest.raises(ServiceValidationError, match="The portal has no profile data for the meter point"):
        await _get_consumption_profile(hass, {ATTR_DEVICE_ID: _device_id(hass, device_registry)})


@pytest.mark.usefixtures("init_integration")
async def test_get_consumption_profile_invalid_device(hass: HomeAssistant) -> None:
    """Test that an unknown device is rejected."""
    with pytest.raises(ServiceValidationError, match="The device is not a meter point of this integration"):
        await _get_consumption_profile(hass, {ATTR_DEVICE_ID: "unknown"})


async def test_get_consumption_profile_entry_not_loaded(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    init_integration: MockConfigEntry,
) -> None:
    """Test that a meter point of an unloaded account is rejected."""
    assert await hass.config_entries.async_unload(init_integration.entry_id)

    with pytest.raises(ServiceValidationError, match="The account of the meter point is not loaded"):
        await _get_consumption_profile(hass, {ATTR_DEVICE_ID: _device_id(hass, device_registry)})


@pytest.mark.parametrize(
    ("status", "message", "reauth_flows"),
    [
        (HTTPStatus.INTERNAL_SERVER_ERROR, "Failed to fetch the data from the eService portal", 0),
        (HTTPStatus.UNAUTHORIZED, "Authentication failed", 1),
    ],
    ids=["api_error", "authentication_error"],
)
@pytest.mark.usefixtures("init_integration")
async def test_get_consumption_profile_request_failed(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    fake_api: FakeNetzOOEeServiceAPI,
    status: HTTPStatus,
    message: str,
    reauth_flows: int,
) -> None:
    """Test that a failed request raises an error and rejected credentials start a reauthentication."""
    fake_api.aioclient_mock.clear_requests()
    fake_api.register_auth_request()
    fake_api.register_session_request()
    fake_api.aioclient_mock.post(PROFILE_URL, status=status)

    with pytest.raises(HomeAssistantError, match=message):
        await _get_consumption_profile(hass, {ATTR_DEVICE_ID: _device_id(hass, device_registry)})

    await hass.async_block_till_done()
    flows: list[Any] = [
        flow for flow in hass.config_entries.flow.async_progress() if flow["context"]["source"] == SOURCE_REAUTH
    ]
    assert len(flows) == reauth_flows
