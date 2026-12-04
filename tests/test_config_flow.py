"""Tests for the multi-page, entity-based Charge Wise config and options flows."""

from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.charge_wise.const import CONF_OFFPEAK_WINDOWS, DOMAIN
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResult

_CHARGER_KEYS = {
    "grid_power_entity",
    "charger_power_entity",
    "charger_current_entity",
    "charger_switch_entity",
    "current_target_entity",
    "hardware_maximum_entity",
    "charger_status_entity",
    "charger_status_profile",
    "minimum_current_a",
    "maximum_current_a",
    "voltage_v",
}
_SOLAR_KEYS = {
    "solar_start_w",
    "low_solar_confirmation_s",
    "cooldown_s",
    "current_deadband_a",
    "settle_hold_s",
    "smoothing_window_s",
    "native_solar_entity",
    "native_solar_option",
    "native_solar_off_option",
    "native_solar_release_percent",
}
_BATTERY_KEYS = {
    "battery_power_entity",
    "battery_discharge_sign",
    "battery_discharge_w",
    "battery_recovery_w",
    "battery_confirmation_s",
    "battery_recovery_confirmation_s",
}
_PAGES = ("charger", "solar", "battery", "forecast", "offpeak")


def _pages(options: dict[str, Any], **extra: Any) -> list[dict[str, Any]]:
    """Split flat options into the input of each page."""
    options = {k: v for k, v in options.items() if k != CONF_OFFPEAK_WINDOWS}
    legacy = options.pop("ev_connected_entity", None)
    if legacy and not options.get("charger_status_entity"):
        options["charger_status_entity"] = legacy
        options["charger_status_profile"] = "auto" if legacy.startswith("binary_sensor.") else "ocpp"
    forecast = {k: v for k, v in options.items() if k not in _CHARGER_KEYS | _SOLAR_KEYS | _BATTERY_KEYS}
    return [
        {k: v for k, v in options.items() if k in _CHARGER_KEYS},
        {k: v for k, v in options.items() if k in _SOLAR_KEYS},
        {k: v for k, v in options.items() if k in _BATTERY_KEYS},
        forecast,
        dict(extra),
    ]


async def _walk_setup(hass: HomeAssistant, pages: list[dict[str, Any]]) -> FlowResult:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    for page_input in pages:
        assert result["type"] == "form"
        result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input=page_input)
    return result


async def _walk_options(hass: HomeAssistant, entry: MockConfigEntry, pages: list[dict[str, Any]]) -> FlowResult:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "charger"})
    for page_input in pages:
        assert result["type"] == "form"
        result = await hass.config_entries.options.async_configure(result["flow_id"], user_input=page_input)
    return result


async def test_config_flow_shows_one_page_per_topic(hass: HomeAssistant, config_entry: MockConfigEntry) -> None:
    """The setup flow walks the pages in order and only creates the entry after the last."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    step_ids = [result["step_id"]]
    for page_input in _pages(config_entry.options)[:-1]:
        result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input=page_input)
        step_ids.append(result["step_id"])

    assert step_ids == ["user", "solar", "battery", "forecast", "offpeak"]
    assert result["type"] == "form"


async def test_config_flow_stores_entity_mappings_in_options(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
) -> None:
    """A valid setup creates an entry without credentials or network access."""
    result = await _walk_setup(hass, _pages(config_entry.options))

    assert result["type"] == "create_entry"
    assert result["data"] == {}
    assert result["options"]["grid_power_entity"] == "sensor.grid_power"
    assert result["options"]["battery_discharge_w"] == config_entry.options["battery_discharge_w"]
    assert "username" not in result["options"]
    assert "password" not in result["options"]


async def test_config_flow_rejects_reused_charger_controls(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
) -> None:
    """Charger switches and current targets cannot be claimed by two entries."""
    config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        user_input=_pages(config_entry.options)[0],
    )

    assert result["type"] == "form"
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": "already_configured"}


@pytest.mark.parametrize("full_solar_option", [None, "Full solar"])
async def test_native_solar_options_are_validated(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    full_solar_option: str | None,
) -> None:
    """Off is required and the optional handoff value must differ from Off."""
    hass.states.async_set("select.charger_solar", "Off", {"options": ["Off", "Eco", "Full solar"]})
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input=_pages(config_entry.options)[0]
    )
    solar = {
        **_pages(config_entry.options)[1],
        "native_solar_entity": "select.charger_solar",
    }
    if full_solar_option is not None:
        solar["native_solar_option"] = full_solar_option
    result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input=solar)
    assert result["errors"] == {"base": "native_solar_incomplete"}
    solar["native_solar_off_option"] = "missing"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input=solar)
    assert result["errors"] == {"base": "native_solar_invalid_options"}
    solar["native_solar_off_option"] = "Off"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input=solar)
    assert result["step_id"] == "battery"
    for page_input in _pages(config_entry.options)[2:]:
        result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input=page_input)
    assert result["type"] == "create_entry"
    assert result["options"]["native_solar_off_option"] == "Off"
    assert result["options"].get("native_solar_option") == full_solar_option


async def test_config_flow_rejects_invalid_battery_thresholds_on_the_battery_page(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
) -> None:
    """A page error keeps the user on that page."""
    pages = _pages(config_entry.options)
    pages[2] |= {"battery_recovery_w": 900, "battery_discharge_w": 100}
    result = await _walk_setup(hass, pages[:3])

    assert result["step_id"] == "battery"
    assert result["errors"] == {"base": "invalid_battery_thresholds"}


async def test_options_flow_rejects_partial_ev_first_inputs(hass: HomeAssistant, config_entry: MockConfigEntry) -> None:
    """The forecast page needs all four inputs or none."""
    config_entry.add_to_hass(hass)
    hass.states.async_set("sensor.forecast", "10", {"unit_of_measurement": "kWh"})
    pages = _pages(config_entry.options)
    pages[3] = {
        "forecast_remaining_entity": "sensor.forecast",
        "battery_target_percent": 90,
    }
    result = await _walk_options(hass, config_entry, pages[:4])

    assert result["step_id"] == "forecast"
    assert result["errors"] == {"base": "ev_first_incomplete"}


async def test_options_flow_rejects_a_non_energy_forecast_sensor(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
) -> None:
    """The forecast sensor must report an energy unit."""
    config_entry.add_to_hass(hass)
    hass.states.async_set("sensor.level", "50", {"unit_of_measurement": "%"})
    pages = _pages(config_entry.options)
    pages[3] = {
        "forecast_remaining_entity": "sensor.grid_power",
        "battery_level_entity": "sensor.level",
        "solar_power_entity": "sensor.grid_power",
        "battery_capacity_kwh": 27,
        "battery_target_percent": 90,
    }
    result = await _walk_options(hass, config_entry, pages[:4])

    assert result["step_id"] == "forecast"
    assert result["errors"] == {"base": "invalid_energy_unit"}


async def test_options_flow_stores_ev_first_inputs(hass: HomeAssistant, config_entry: MockConfigEntry) -> None:
    """Complete forecast inputs are saved with the other pages."""
    config_entry.add_to_hass(hass)
    hass.states.async_set("sensor.forecast", "10", {"unit_of_measurement": "kWh"})
    hass.states.async_set("sensor.level", "50", {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.solar", "400", {"unit_of_measurement": "W"})
    pages = _pages(config_entry.options)
    pages[3] = {
        "forecast_remaining_entity": "sensor.forecast",
        "battery_level_entity": "sensor.level",
        "solar_power_entity": "sensor.solar",
        "battery_capacity_kwh": 27,
        "battery_target_percent": 85,
    }
    result = await _walk_options(hass, config_entry, pages)

    assert result["type"] == "create_entry"
    assert result["data"]["forecast_remaining_entity"] == "sensor.forecast"
    assert result["data"]["battery_target_percent"] == 85
    assert result["data"]["grid_power_entity"] == "sensor.grid_power"


async def test_options_flow_prefills_stored_values(hass: HomeAssistant, config_entry: MockConfigEntry) -> None:
    """The first options page is prefilled from the stored options."""
    config_entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "charger"})

    assert result["step_id"] == "charger"
    keys = {str(marker): marker for marker in result["data_schema"].schema}
    assert keys["grid_power_entity"].description["suggested_value"] == "sensor.grid_power"


async def test_offpeak_windows_are_stored_as_a_list(hass: HomeAssistant, config_entry: MockConfigEntry) -> None:
    """Flat window form fields are collapsed into the stored window list."""
    config_entry.add_to_hass(hass)
    pages = _pages(
        config_entry.options,
        offpeak_window_1_start="23:00:00",
        offpeak_window_1_end="06:00:00",
        offpeak_window_1_days="weekdays",
    )
    result = await _walk_options(hass, config_entry, pages)

    assert result["data"][CONF_OFFPEAK_WINDOWS] == [{"start": "23:00", "end": "06:00", "days": "weekdays"}]


async def test_incomplete_offpeak_window_is_rejected(hass: HomeAssistant, config_entry: MockConfigEntry) -> None:
    """A window with only a start time shows an error on the off-peak page."""
    config_entry.add_to_hass(hass)
    result = await _walk_options(hass, config_entry, _pages(config_entry.options, offpeak_window_1_start="23:00:00"))

    assert result["step_id"] == "offpeak"
    assert result["errors"] == {"base": "offpeak_window_incomplete"}


async def test_pages_offer_next_then_submit_and_go_back(hass: HomeAssistant, config_entry: MockConfigEntry) -> None:
    """Only the last page is a final step, and going back returns to the previous page with values kept."""
    pages = _pages(config_entry.options)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert "go_back" not in {str(key) for key in result["data_schema"].schema}
    assert result["last_step"] is False

    result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input=pages[0])
    assert result["step_id"] == "solar"
    assert "go_back" in {str(key) for key in result["data_schema"].schema}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        user_input={**pages[1], "solar_start_w": 1500, "go_back": True},
    )
    assert result["step_id"] == "user"
    assert result["errors"] == {}
    keys = {str(marker): marker for marker in result["data_schema"].schema}
    assert keys["grid_power_entity"].description["suggested_value"] == "sensor.grid_power"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input=pages[0])
    keys = {str(marker): marker for marker in result["data_schema"].schema}
    assert result["step_id"] == "solar"
    assert keys["solar_start_w"].default() == 1500

    for page_input in pages[1:4]:
        result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input=page_input)
    assert result["step_id"] == "offpeak"
    assert result["last_step"] is True


async def test_custom_charger_status_mapping_recovers_from_overlap(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
) -> None:
    """Custom state groups reject ambiguity and store corrected mappings."""
    hass.states.async_set("sensor.charger_status", "plugged")
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    charger = {
        **_pages(config_entry.options)[0],
        "charger_status_entity": "sensor.charger_status",
        "charger_status_profile": "custom",
        "charger_states_idle": ["plugged"],
        "charger_states_disconnected": [" PLUGGED "],
    }
    result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input=charger)
    assert result["errors"] == {"base": "invalid_status_mapping"}
    charger["charger_states_disconnected"] = ["unplugged"]
    result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input=charger)
    assert result["step_id"] == "solar"
    for page in _pages(config_entry.options)[1:]:
        result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input=page)
    assert result["type"] == "create_entry"
    assert result["options"]["charger_states_idle"] == ["plugged"]


async def test_automatic_charger_profile_requires_known_supplier(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
) -> None:
    """Unregistered or unsupported sensors need an explicit profile; users can recover."""
    hass.states.async_set("sensor.charger_status", "Available")
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    charger = {
        **_pages(config_entry.options)[0],
        "charger_status_entity": "sensor.charger_status",
        "charger_status_profile": "auto",
    }
    result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input=charger)
    assert result["errors"] == {"base": "status_profile_required"}
    charger["charger_status_profile"] = "ocpp"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input=charger)
    assert result["step_id"] == "solar"


async def test_binary_source_needs_no_status_profile(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
) -> None:
    """The unified source accepts a binary sensor even with no custom state groups."""
    pages = _pages(config_entry.options)
    pages[0]["charger_status_profile"] = "custom"
    result = await _walk_setup(hass, pages)
    assert result["type"] == "create_entry"
    assert result["options"]["charger_status_entity"] == "binary_sensor.ev_connected"
    assert "ev_connected_entity" not in result["options"]


async def test_options_prefill_and_save_unified_source(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
) -> None:
    """Old saved binary selections appear in the unified field and save without the obsolete key."""
    config_entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "charger"})
    schema_keys = {str(marker): marker for marker in result["data_schema"].schema}
    assert "ev_connected_entity" not in schema_keys
    marker = schema_keys["charger_status_entity"]
    assert marker.description["suggested_value"] == "binary_sensor.ev_connected"
    for page in _pages(config_entry.options):
        result = await hass.config_entries.options.async_configure(result["flow_id"], user_input=page)
    assert result["type"] == "create_entry"
    assert result["data"]["charger_status_entity"] == "binary_sensor.ev_connected"
    assert "ev_connected_entity" not in result["data"]


async def test_measured_current_requires_amperes(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
) -> None:
    """Reject a power measurement selected as measured current and recover with an ampere sensor."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    charger = {**_pages(config_entry.options)[0], "charger_current_entity": "sensor.charger_power"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input=charger)
    assert result["errors"] == {"base": "invalid_current_unit"}
    hass.states.async_set("sensor.measured_current", "0", {"unit_of_measurement": "A"})
    charger["charger_current_entity"] = "sensor.measured_current"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input=charger)
    assert result["step_id"] == "solar"


async def test_charger_settings_preserve_vehicle_cards(hass: HomeAssistant, config_entry: MockConfigEntry) -> None:
    """Saving the charger wizard cannot discard separately configured vehicles."""
    config_entry.add_to_hass(hass)
    vehicles = [{"id": "tesla", "name": "Tesla", "battery_entity": "sensor.tesla_battery"}]
    hass.config_entries.async_update_entry(config_entry, options={**config_entry.options, "vehicles": vehicles})
    result = await _walk_options(
        hass, config_entry, _pages({key: value for key, value in config_entry.options.items() if key != "vehicles"})
    )
    assert result["type"] == "create_entry"
    assert result["data"]["vehicles"] == vehicles


@pytest.mark.parametrize(
    ("attributes", "error"),
    [
        ({"unit_of_measurement": "mA", "min": 6, "max": 32, "step": 1}, "invalid_current_unit"),
        ({"min": 6, "max": 32, "step": 1}, "invalid_current_unit"),
        ({"unit_of_measurement": "A", "min": 8, "max": 32, "step": 1}, "invalid_current_range"),
        ({"unit_of_measurement": "A", "min": 6, "max": 16, "step": 1}, "invalid_current_range"),
        ({"unit_of_measurement": "A", "min": 6, "max": 32, "step": 2}, "invalid_current_range"),
        ({"unit_of_measurement": "A", "min": 6, "max": 32, "step": 0}, "invalid_current_range"),
        ({"unit_of_measurement": "A", "min": 6, "max": 32, "step": "nan"}, "invalid_current_range"),
        ({"unit_of_measurement": "A", "min": "nan", "max": 32, "step": 1}, "invalid_current_range"),
        ({"unit_of_measurement": "A", "min": 6, "max": 32}, "invalid_current_range"),
        ({"unit_of_measurement": "A", "min": 6, "max": 32, "step": 1e-320}, "invalid_current_range"),
    ],
)
async def test_current_target_validation_recovers(
    hass: HomeAssistant, config_entry: MockConfigEntry, attributes: dict[str, Any], error: str
) -> None:
    """Reject incompatible current targets before saving and allow correcting the selection."""
    hass.states.async_set("number.current_limit", "6", attributes)
    page = _pages(config_entry.options)[0]
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input=page)
    assert result["errors"] == {"base": error}
    hass.states.async_set("number.current_limit", "6", {"unit_of_measurement": "A", "min": 0, "max": 40, "step": 0.1})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input=page)
    assert result["step_id"] == "solar"
    assert result["errors"] == {}
