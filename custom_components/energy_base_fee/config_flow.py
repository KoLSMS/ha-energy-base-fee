"""Config, options, and reconfigure flow for Energy Base Fee."""

from __future__ import annotations

from datetime import date, timedelta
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
    BILLING_CYCLE_DAILY,
    BILLING_CYCLE_MONTHLY,
    BILLING_CYCLE_YEARLY,
    BILLING_CYCLES,
    BOOKING_MODE_PRO_RATA,
    BOOKING_MODES,
    CONF_ADD_ANOTHER,
    CONF_BACK,
    CONF_BOOKING_MODE,
    CONF_EDIT,
    CONF_ENERGY_TYPE,
    CONF_GAS_UNIT,
    CONF_NAME,
    CONF_PERIOD_CYCLE,
    CONF_PERIOD_END,
    CONF_PERIOD_FEE,
    CONF_PERIOD_START,
    CONF_PERIODS,
    CONF_REMOVE,
    DEFAULT_GAS_UNIT,
    DOMAIN,
    ENERGY_TYPE_ELECTRICITY,
    ENERGY_TYPE_GAS,
    ENERGY_TYPES,
    GAS_UNITS,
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
    billing_cycle = str(user_input.get(CONF_PERIOD_CYCLE, BILLING_CYCLE_MONTHLY))

    if monthly_fee < 0:
        errors[CONF_PERIOD_FEE] = "invalid_fee"
        return None, errors

    start_date = date.fromisoformat(start_str)
    end_date = date.fromisoformat(end_str) if end_str else None
    if end_date is not None and end_date < start_date:
        errors[CONF_PERIOD_END] = "end_before_start"
        return None, errors

    candidate = FeePeriod(
        start=start_date,
        end=end_date,
        monthly_fee=monthly_fee,
        billing_cycle=billing_cycle,
    )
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
        CONF_PERIOD_CYCLE: billing_cycle,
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
    cycle = period.get(CONF_PERIOD_CYCLE, BILLING_CYCLE_MONTHLY)
    if is_de:
        unit_suffix = {
            BILLING_CYCLE_DAILY: "Tag",
            BILLING_CYCLE_MONTHLY: "Monat",
            BILLING_CYCLE_YEARLY: "Jahr",
        }.get(cycle, "Monat")
    else:
        unit_suffix = {
            BILLING_CYCLE_DAILY: "day",
            BILLING_CYCLE_MONTHLY: "month",
            BILLING_CYCLE_YEARLY: "year",
        }.get(cycle, "month")
    return f"{start} – {end}: {fee:.2f} {currency}/{unit_suffix}"


def _next_period_start_default(periods: list[dict[str, Any]]) -> str:
    """Suggest the day after the last closed period, or today."""
    if periods:
        last = sorted(periods, key=lambda p: p[CONF_PERIOD_START])[-1]
        if last.get(CONF_PERIOD_END):
            return (date.fromisoformat(last[CONF_PERIOD_END]) + timedelta(days=1)).isoformat()
    return dt_util.now().date().isoformat()


_DEFAULT_NAMES: dict[str, tuple[str, str]] = {
    ENERGY_TYPE_ELECTRICITY: ("Electricity Base Fee", "Strom Grundgebühr"),
    "gas": ("Gas Base Fee", "Gas Grundgebühr"),
    "water": ("Water Base Fee", "Wasser Grundgebühr"),
    "heat": ("Heat Base Fee", "Wärme Grundgebühr"),
}


def _default_name(hass_lang: str | None, energy_type: str) -> str:
    is_de = (hass_lang or "").lower().startswith("de")
    en_name, de_name = _DEFAULT_NAMES.get(
        energy_type, ("Energy Base Fee", "Energie-Grundgebühr")
    )
    return de_name if is_de else en_name


class EnergyBaseFeeConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle config and reconfigure flows for Energy Base Fee."""

    VERSION = 1

    def __init__(self) -> None:
        self._name: str = ""
        self._energy_type: str = ENERGY_TYPE_ELECTRICITY
        self._gas_unit: str = DEFAULT_GAS_UNIT
        self._booking_mode: str = BOOKING_MODE_PRO_RATA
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
        default_name = _default_name(self.hass.config.language, self._energy_type)
        if user_input is not None:
            if user_input.get(CONF_BACK):
                return await self.async_step_user()
            raw_name = (user_input.get(CONF_NAME) or "").strip()
            self._name = raw_name or default_name
            self._gas_unit = str(user_input.get(CONF_GAS_UNIT, DEFAULT_GAS_UNIT))
            self._booking_mode = str(
                user_input.get(CONF_BOOKING_MODE, BOOKING_MODE_PRO_RATA)
            )
            return await self.async_step_period()

        fields: dict[Any, Any] = {
            vol.Required(CONF_NAME, default=default_name): selector.TextSelector(),
        }
        if self._energy_type == ENERGY_TYPE_GAS:
            fields[vol.Required(CONF_GAS_UNIT, default=self._gas_unit)] = (
                selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=GAS_UNITS,
                        translation_key="gas_unit",
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                )
            )
        fields[vol.Required(CONF_BOOKING_MODE, default=BOOKING_MODE_PRO_RATA)] = (
            selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=BOOKING_MODES,
                    translation_key="booking_mode",
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            )
        )
        fields[vol.Optional(CONF_BACK, default=False)] = selector.BooleanSelector()
        schema = vol.Schema(fields)
        return self.async_show_form(step_id="details", data_schema=schema)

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
                data_dict: dict[str, Any] = {
                    CONF_NAME: self._name,
                    CONF_ENERGY_TYPE: self._energy_type,
                    CONF_BOOKING_MODE: self._booking_mode,
                }
                if self._energy_type == ENERGY_TYPE_GAS:
                    data_dict[CONF_GAS_UNIT] = self._gas_unit
                return self.async_create_entry(
                    title=self._name,
                    data=data_dict,
                    options={
                        CONF_BOOKING_MODE: self._booking_mode,
                        CONF_PERIODS: sorted(
                            self._periods, key=lambda p: p[CONF_PERIOD_START]
                        ),
                    },
                )

        default_start = (
            _next_period_start_default(self._periods)
            if self._periods
            else dt_util.now().date().replace(day=1).isoformat()
        )
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_PERIOD_START, default=default_start
                ): selector.DateSelector(),
                vol.Optional(CONF_PERIOD_END): selector.DateSelector(),
                vol.Required(
                    CONF_PERIOD_CYCLE, default=BILLING_CYCLE_MONTHLY
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=BILLING_CYCLES,
                        translation_key="billing_cycle",
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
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

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Allow renaming or changing energy type / booking mode after setup."""
        entry = self._get_reconfigure_entry()
        if user_input is not None:
            new_name = (user_input.get(CONF_NAME) or "").strip() or entry.title
            new_type = user_input[CONF_ENERGY_TYPE]
            new_gas_unit = str(user_input.get(CONF_GAS_UNIT, DEFAULT_GAS_UNIT))
            new_mode = user_input[CONF_BOOKING_MODE]
            new_options = dict(entry.options)
            new_options[CONF_BOOKING_MODE] = new_mode
            data_updates: dict[str, Any] = {
                CONF_NAME: new_name,
                CONF_ENERGY_TYPE: new_type,
                CONF_BOOKING_MODE: new_mode,
            }
            if new_type == ENERGY_TYPE_GAS:
                data_updates[CONF_GAS_UNIT] = new_gas_unit
            return self.async_update_reload_and_abort(
                entry,
                title=new_name,
                data_updates=data_updates,
                options=new_options,
            )

        current_name = entry.data.get(CONF_NAME, entry.title)
        current_type = entry.data.get(CONF_ENERGY_TYPE, ENERGY_TYPE_ELECTRICITY)
        current_gas_unit = entry.data.get(CONF_GAS_UNIT, DEFAULT_GAS_UNIT)
        current_mode = entry.options.get(
            CONF_BOOKING_MODE,
            entry.data.get(CONF_BOOKING_MODE, BOOKING_MODE_PRO_RATA),
        )
        schema = vol.Schema(
            {
                vol.Required(CONF_NAME, default=current_name): selector.TextSelector(),
                vol.Required(
                    CONF_ENERGY_TYPE, default=current_type
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=ENERGY_TYPES,
                        translation_key="energy_type",
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(
                    CONF_GAS_UNIT, default=current_gas_unit
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=GAS_UNITS,
                        translation_key="gas_unit",
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(
                    CONF_BOOKING_MODE, default=current_mode
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=BOOKING_MODES,
                        translation_key="booking_mode",
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
            }
        )
        return self.async_show_form(step_id="reconfigure", data_schema=schema)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return EnergyBaseFeeOptionsFlow(config_entry)


class EnergyBaseFeeOptionsFlow(OptionsFlow):
    """Manage fee periods and booking mode for an existing entry."""

    def __init__(self, config_entry: ConfigEntry) -> None:
        self._entry = config_entry
        self._periods: list[dict[str, Any]] = list(
            config_entry.options.get(CONF_PERIODS, [])
        )
        self._booking_mode: str = config_entry.options.get(
            CONF_BOOKING_MODE,
            config_entry.data.get(CONF_BOOKING_MODE, BOOKING_MODE_PRO_RATA),
        )
        self._edit_index: int | None = None

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        options = ["add_period"]
        if self._periods:
            options.extend(["edit_period", "remove_period"])
        options.extend(["booking_mode", "save"])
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
                return await self.async_step_init()

        default_start = _next_period_start_default(self._periods)
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_PERIOD_START, default=default_start
                ): selector.DateSelector(),
                vol.Optional(CONF_PERIOD_END): selector.DateSelector(),
                vol.Required(
                    CONF_PERIOD_CYCLE, default=BILLING_CYCLE_MONTHLY
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=BILLING_CYCLES,
                        translation_key="billing_cycle",
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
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
                return await self.async_step_init()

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
            vol.Required(
                CONF_PERIOD_CYCLE,
                default=current.get(CONF_PERIOD_CYCLE, BILLING_CYCLE_MONTHLY),
            )
        ] = selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=BILLING_CYCLES,
                translation_key="billing_cycle",
                mode=selector.SelectSelectorMode.DROPDOWN,
            )
        )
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
            return await self.async_step_init()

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

    async def async_step_booking_mode(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            if user_input.get(CONF_BACK):
                return await self.async_step_init()
            self._booking_mode = str(user_input[CONF_BOOKING_MODE])
            return await self.async_step_init()

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_BOOKING_MODE, default=self._booking_mode
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=BOOKING_MODES,
                        translation_key="booking_mode",
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(CONF_BACK, default=False): selector.BooleanSelector(),
            }
        )
        return self.async_show_form(step_id="booking_mode", data_schema=schema)

    async def async_step_save(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        new_options = dict(self._entry.options)
        new_options[CONF_BOOKING_MODE] = self._booking_mode
        new_options[CONF_PERIODS] = self._periods
        return self.async_create_entry(title="", data=new_options)
