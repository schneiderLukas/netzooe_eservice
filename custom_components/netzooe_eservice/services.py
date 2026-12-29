# Copyright 2026 Michael Hacker
# SPDX-License-Identifier: Apache-2.0
"""Actions of the Netz OÖ eService integration."""

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import Any
from typing import Final

import probatio as vol
from homeassistant.const import ATTR_DEVICE_ID
from homeassistant.const import UnitOfEnergy
from homeassistant.core import SupportsResponse
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util
from netzooe_eservice_api.error import APIError
from netzooe_eservice_api.error import AuthenticationError

from .const import ATTR_DATE
from .const import DOMAIN
from .const import SERVICE_GET_CONSUMPTION_PROFILE

if TYPE_CHECKING:
    from datetime import date

    from homeassistant.core import HomeAssistant
    from homeassistant.core import ServiceCall
    from homeassistant.core import ServiceResponse
    from homeassistant.helpers.typing import VolSchemaType

    from .coordinator import DateRange
    from .coordinator import NetzOOEeServiceConfigEntry
    from .coordinator import NetzOOEeServiceDataUpdateCoordinator

SERVICE_GET_CONSUMPTION_PROFILE_SCHEMA: Final[VolSchemaType] = vol.Schema(
    {
        vol.Required(ATTR_DEVICE_ID): cv.string,
        vol.Optional(ATTR_DATE): cv.date,
    },
)


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions of the integration."""
    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_CONSUMPTION_PROFILE,
        _async_get_consumption_profile,
        schema=SERVICE_GET_CONSUMPTION_PROFILE_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )


async def _async_get_consumption_profile(call: ServiceCall) -> ServiceResponse:
    """Return the L1 consumption profile of a meter point for a single day, by default the last day with data."""
    entry, mpan = _config_entry_and_mpan(call.hass, call.data[ATTR_DEVICE_ID])
    coordinator: NetzOOEeServiceDataUpdateCoordinator = entry.runtime_data
    available: DateRange | None = coordinator.available_days(mpan)

    if available is None:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_profile_data")

    day: date = call.data.get(ATTR_DATE, available.date_to)

    if not available.date_from <= day <= available.date_to:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="date_not_available",
            translation_placeholders={
                "date": day.isoformat(),
                "date_from": available.date_from.isoformat(),
                "date_to": available.date_to.isoformat(),
            },
        )

    try:
        profile: list[dict[str, Any]] = await coordinator.async_get_consumption_profile(mpan, day)
    except AuthenticationError as error:
        entry.async_start_reauth(call.hass)
        raise HomeAssistantError(translation_domain=DOMAIN, translation_key="authentication_error") from error
    except APIError as error:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="update_failed",
            translation_placeholders={"error": str(error)},
        ) from error

    return {
        "date": day.isoformat(),
        "available_from": available.date_from.isoformat(),
        "available_to": available.date_to.isoformat(),
        "unit_of_measurement": UnitOfEnergy.KILO_WATT_HOUR,
        "sum": sum((item["sum"]["value"] for item in profile), start=0.0),
        "values": [
            {
                "start": dt_util.as_local(dt_util.parse_datetime(value["datetime"], raise_on_error=True)).isoformat(),
                "value": value["value"],
            }
            for item in profile
            for value in item["profileValues"]
        ],
    }


def _config_entry_and_mpan(hass: HomeAssistant, device_id: str, /) -> tuple[NetzOOEeServiceConfigEntry, str]:
    """Return the loaded config entry and the meter point administration number of a device."""
    device: dr.AnyDeviceEntry | None = dr.async_get(hass).async_get(device_id)
    mpan: str | None = next((i[1] for i in device.identifiers if i[0] == DOMAIN), None) if device else None

    if device is None or mpan is None:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="invalid_device")

    entry: NetzOOEeServiceConfigEntry | None = next(
        (
            entry
            for entry in hass.config_entries.async_loaded_entries(DOMAIN)
            if entry.entry_id in device.config_entries
        ),
        None,
    )

    if entry is None:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="entry_not_loaded")

    return entry, mpan
