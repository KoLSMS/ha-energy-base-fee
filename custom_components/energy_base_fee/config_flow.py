"""Config and options flow for Energy Base Fee."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.util import dt as dt_util

from .const import (
    CONF_ADD_ANOTHER,
    CONF_BACK,
    CONF_CUTOFF,
    CONF_EDIT,
    CONF_ENERGY_TYPE,
    CONF_NAME,
    CONF_PERIOD_END,
    CONF_PERIOD_FEE,
    CONF_PERIOD_START,
    CONF_PERIODS,
    CONF_REMOVE,
    CONF_START,
    DOMAIN,
    ENERGY_TYPE_ELECTRICITY,
    ENERGY_TYPES,
)
from .fee_calculator import FeePeriod


def _validate_period(
    user_input: dict[str, Any],
    existing_periods: list[dict[str, Any]],
    skip_index: int | None = None,
) -> tuple[dict[str, Any] | None, dict[str, str]]:
    """Validate a single fee period and check for overlaps."""
    errors: dict[str, str] = {}
    start_str = user_input[CONF_PERIOD_START]
    end_str = user_input.get(CONF_PERIOD_END) or None
    monthly_fee = float(user_input[CONF_PERIOD_FEE])

    if monthly_fee < 0:
        errors[CONF_PERIOD_FEE] = "invalid_fee"
        return None, errors

    start_date = date.fromisoformat(start_str)
    end_date = date.fromisoformat(end_str) if end_str else None
    if end_date is not None and end_date < start_date:
        errors[CONF_PERIOD_END] = "end_before_start"
        return None, errors

    candidate = FeePeriod(start=start_date, end=end_date, monthly_fee=monthly_fee)
    for idx, raw in enumerate(existing_periods):
        if skip_index is not None and idx == skip_index:
            continue
        if candidate.overlaps(FeePeriod.from_dict(raw)):
            errors["base"] = "overlapping_periods"
            return None, errors

    return {
        CONF_PERIOD_START: start_date.isoformat(),
        CONF_PERIOD_END: end_date.isoformat() if end_date else None,
        CONF_PERIOD_FEE: monthly_fee,
    }, errors


def _format_period_label(
    period: dict[str, Any], currency: str, is_de: bool
) -> str:
    start = date.fromisoformat(period[CONF_PERIOD_START]).strftime("%d.%m.%Y")
    fee = float(period[CONF_PERIOD_FEE])
    end = (
        date.fromisoformat(period[CONF_PERIOD_END]).strftime("%d.%m.%Y")
        if period.get(CONF_PERIOD_END)
        else ("fortlaufend" if is_de else "ongoing")
    )
    unit_suffix = "Monat" if is_de else "month"
    return f"{start} – {end}: {fee:.2f} {currency}/{unit_suffix}"


_DEFAULT_NAMES: dict[str, tuple[str, str]] = {
    ENERGY_TYPE_ELECTRICITY: ("Electricity Base Fee", "Strom Grundgebühr"),
    "gas": ("Gas Base Fee", "Gas Grundgebühr"),
    "water": ("Water Base Fee", "Wasser Grundgebühr"),
}


def _default_name(hass_lang: str | None, energy_type: str) -> str:
    is_de = (hass_lang or "").lower().startswith("de")
    en_name, de_name = _DEFAULT_NAMES.get(
        energy_type, ("Energy Base Fee", "Energie-Grundgebühr")
    )
    return de_name if is_de else en_name


class EnergyBaseFeeConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Energy Base Fee."""

    VERSION = 1

    def __init__(self) -> None:
        self._name: str = ""
        self._energy_type: str = ENERGY_TYPE_ELECTRICITY
        self._start: str | None = None
        self._periods: list[dict[str, Any]] = []

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            self._energy_type = user_input[CONF_ENERGY_TYPE]
            return await self.async_step_details()

        schema = vol.Schema(
            {
                vol.Required(CONF_ENERGY_TYPE): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=ENERGY_TYPES,
                        translation_key="energy_type",
                        mode=selector.SelectSelectorMode.LIST,
                    )
                ),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema)

    async def async_step_details(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        default_name = _default_name(self.hass.config.language, self._energy_type)
        if user_input is not None:
            if user_input.get(CONF_BACK):
                return await self.async_step_user()
            raw_name = (user_input.get(CONF_NAME) or "").strip()
            self._name = raw_name or default_name
            raw_start = user_input.get(CONF_START)
            if raw_start:
                parsed = dt_util.parse_datetime(str(raw_start))
                if parsed is None:
                    errors[CONF_START] = "invalid_datetime"
                else:
                    self._start = dt_util.as_utc(parsed).isoformat()
            if not errors:
                return await self.async_step_period()

        schema = vol.Schema(
            {
                vol.Required(CONF_NAME, default=default_name): selector.TextSelector(),
                vol.Optional(CONF_START): selector.DateTimeSelector(),
                vol.Optional(CONF_BACK, default=False): selector.BooleanSelector(),
            }
        )
        return self.async_show_form(step_id="details", data_schema=schema, errors=errors)

    async def async_step_period(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get(CONF_BACK):
                return await self.async_step_details()
            period_dict, errors = _validate_period(user_input, self._periods)
            if period_dict is not None:
                self._periods.append(period_dict)
                if user_input.get(CONF_ADD_ANOTHER):
                    return await self.async_step_period()
                return self.async_create_entry(
                    title=self._name,
                    data={
                        CONF_NAME: self._name,
                        CONF_ENERGY_TYPE: self._energy_type,
                        CONF_START: self._start,
                    },
                    options={
                        CONF_START: self._start,
                        CONF_PERIODS: sorted(
                            self._periods, key=lambda p: p[CONF_PERIOD_START]
                        ),
                    },
                )

        default_start = (
            dt_util.parse_datetime(self._start).astimezone(dt_util.get_default_time_zone()).date().isoformat()
            if self._start
            else dt_util.now().date().replace(day=1).isoformat()
        )
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_PERIOD_START, default=default_start
                ): selector.DateSelector(),
                vol.Optional(CONF_PERIOD_END): selector.DateSelector(),
                vol.Required(CONF_PERIOD_FEE, default=10.0): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=0,
                        max=10000,
                        step=0.01,
                        unit_of_measurement=self.hass.config.currency,
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Optional(CONF_ADD_ANOTHER, default=False): selector.BooleanSelector(),
                vol.Optional(CONF_BACK, default=False): selector.BooleanSelector(),
            }
        )
        return self.async_show_form(
            step_id="period",
            data_schema=schema,
            errors=errors,
            description_placeholders={"count": str(len(self._periods))},
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return EnergyBaseFeeOptionsFlow(config_entry)


class EnergyBaseFeeOptionsFlow(OptionsFlow):
    """Manage fee periods and backfill range for an existing entry."""

    def __init__(self, config_entry: ConfigEntry) -> None:
        self._entry = config_entry
        self._periods: list[dict[str, Any]] = list(
            config_entry.options.get(CONF_PERIODS, [])
        )
        self._edit_index: int | None = None

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        options = ["add_period"]
        if self._periods:
            options.extend(["edit_period", "remove_period"])
        options.append("time_range")
        return self.async_show_menu(step_id="init", menu_options=options)

    async def async_step_add_period(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get(CONF_BACK):
                return await self.async_step_init()
            period_dict, errors = _validate_period(user_input, self._periods)
            if period_dict is not None:
                self._periods.append(period_dict)
                self._periods.sort(key=lambda p: p[CONF_PERIOD_START])
                return self._save_options()

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_PERIOD_START, default=dt_util.now().date().isoformat()
                ): selector.DateSelector(),
                vol.Optional(CONF_PERIOD_END): selector.DateSelector(),
                vol.Required(CONF_PERIOD_FEE, default=10.0): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=0,
                        max=10000,
                        step=0.01,
                        unit_of_measurement=self.hass.config.currency,
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Optional(CONF_BACK, default=False): selector.BooleanSelector(),
            }
        )
        return self.async_show_form(
            step_id="add_period", data_schema=schema, errors=errors
        )

    async def async_step_edit_period(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            if user_input.get(CONF_BACK):
                return await self.async_step_init()
            self._edit_index = int(user_input[CONF_EDIT])
            return await self.async_step_edit_period_detail()

        currency = self.hass.config.currency
        is_de = (self.hass.config.language or "").lower().startswith("de")
        choices = [
            selector.SelectOptionDict(
                value=str(idx), label=_format_period_label(p, currency, is_de)
            )
            for idx, p in enumerate(self._periods)
        ]
        schema = vol.Schema(
            {
                vol.Required(CONF_EDIT): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=choices, mode=selector.SelectSelectorMode.DROPDOWN
                    )
                ),
                vol.Optional(CONF_BACK, default=False): selector.BooleanSelector(),
            }
        )
        return self.async_show_form(step_id="edit_period", data_schema=schema)

    async def async_step_edit_period_detail(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        assert self._edit_index is not None
        current = self._periods[self._edit_index]
        errors: dict[str, str] = {}

        if user_input is not None:
            if user_input.get(CONF_BACK):
                return await self.async_step_init()
            period_dict, errors = _validate_period(
                user_input, self._periods, skip_index=self._edit_index
            )
            if period_dict is not None:
                self._periods[self._edit_index] = period_dict
                self._periods.sort(key=lambda p: p[CONF_PERIOD_START])
                return self._save_options()

        schema_dict: dict[Any, Any] = {
            vol.Required(
                CONF_PERIOD_START, default=current[CONF_PERIOD_START]
            ): selector.DateSelector(),
        }
        if current.get(CONF_PERIOD_END):
            schema_dict[
                vol.Optional(CONF_PERIOD_END, default=current[CONF_PERIOD_END])
            ] = selector.DateSelector()
        else:
            schema_dict[vol.Optional(CONF_PERIOD_END)] = selector.DateSelector()
        schema_dict[
            vol.Required(CONF_PERIOD_FEE, default=float(current[CONF_PERIOD_FEE]))
        ] = selector.NumberSelector(
            selector.NumberSelectorConfig(
                min=0,
                max=10000,
                step=0.01,
                unit_of_measurement=self.hass.config.currency,
                mode=selector.NumberSelectorMode.BOX,
            )
        )
        schema_dict[vol.Optional(CONF_BACK, default=False)] = (
            selector.BooleanSelector()
        )
        return self.async_show_form(
            step_id="edit_period_detail",
            data_schema=vol.Schema(schema_dict),
            errors=errors,
        )

    async def async_step_remove_period(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            if user_input.get(CONF_BACK):
                return await self.async_step_init()
            idx = int(user_input[CONF_REMOVE])
            self._periods.pop(idx)
            return self._save_options()

        currency = self.hass.config.currency
        is_de = (self.hass.config.language or "").lower().startswith("de")
        choices = [
            selector.SelectOptionDict(
                value=str(idx), label=_format_period_label(p, currency, is_de)
            )
            for idx, p in enumerate(self._periods)
        ]
        schema = vol.Schema(
            {
                vol.Required(CONF_REMOVE): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=choices, mode=selector.SelectSelectorMode.DROPDOWN
                    )
                ),
                vol.Optional(CONF_BACK, default=False): selector.BooleanSelector(),
            }
        )
        return self.async_show_form(step_id="remove_period", data_schema=schema)

    async def async_step_time_range(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get(CONF_BACK):
                return await self.async_step_init()
            new_options = dict(self._entry.options)
            raw_start = user_input.get(CONF_START)
            raw_cutoff = user_input.get(CONF_CUTOFF)
            start_dt = dt_util.parse_datetime(str(raw_start)) if raw_start else None
            cutoff_dt = dt_util.parse_datetime(str(raw_cutoff)) if raw_cutoff else None
            if start_dt and cutoff_dt and start_dt >= cutoff_dt:
                errors["base"] = "start_after_cutoff"
            else:
                new_options[CONF_START] = (
                    dt_util.as_utc(start_dt).isoformat() if start_dt else None
                )
                new_options[CONF_CUTOFF] = (
                    dt_util.as_utc(cutoff_dt).isoformat() if cutoff_dt else None
                )
                new_options[CONF_PERIODS] = self._periods
                return self.async_create_entry(title="", data=new_options)

        current_start = self._entry.options.get(
            CONF_START, self._entry.data.get(CONF_START)
        )
        current_cutoff = self._entry.options.get(CONF_CUTOFF)

        schema_dict: dict[Any, Any] = {}
        if current_start:
            schema_dict[vol.Optional(CONF_START, default=current_start)] = (
                selector.DateTimeSelector()
            )
        else:
            schema_dict[vol.Optional(CONF_START)] = selector.DateTimeSelector()

        if current_cutoff:
            schema_dict[vol.Optional(CONF_CUTOFF, default=current_cutoff)] = (
                selector.DateTimeSelector()
            )
        else:
            schema_dict[vol.Optional(CONF_CUTOFF)] = selector.DateTimeSelector()

        schema_dict[vol.Optional(CONF_BACK, default=False)] = (
            selector.BooleanSelector()
        )
        return self.async_show_form(
            step_id="time_range", data_schema=vol.Schema(schema_dict), errors=errors
        )

    def _save_options(self) -> ConfigFlowResult:
        new_options = dict(self._entry.options)
        new_options[CONF_PERIODS] = self._periods
        return self.async_create_entry(title="", data=new_options)
