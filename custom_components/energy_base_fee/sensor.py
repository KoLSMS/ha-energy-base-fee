"""Sensors for Energy Base Fee (Energy Dashboard source, cost tracker, and diagnostics)."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any

from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfEnergy, UnitOfVolume
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_time_change
from homeassistant.util import dt as dt_util

from . import BaseFeeConfigEntry, BaseFeeManager
from .button import device_info
from .const import (
    CONF_PERIOD_END,
    CONF_PERIOD_FEE,
    CONF_PERIOD_START,
    CONF_PERIODS,
    ENERGY_TYPE_ELECTRICITY,
    ENERGY_TYPE_GAS,
    ENERGY_TYPE_WATER,
    signal_cost_updated,
    signal_result_updated,
)
from .fee_calculator import (
    ROUND_DIGITS,
    BaseFeeResult,
    fee_for_day,
    floor_to_hour,
    hourly_fee_for,
)

MAX_STATE_LENGTH = 255


def _truncate_state(value: str) -> str:
    if len(value) <= MAX_STATE_LENGTH:
        return value
    return f"{value[: MAX_STATE_LENGTH - 1]}…"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BaseFeeConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Energy Base Fee sensors."""
    async_add_entities(
        [
            BaseFeeEnergySensor(entry),
            BaseFeeCostSensor(hass, entry),
            BaseFeeCurrentMonthlySensor(hass, entry),
            BaseFeeResultSensor(hass, entry),
            BaseFeeStartSensor(hass, entry),
            BaseFeeEndSensor(hass, entry),
            BaseFeePeriodsSensor(hass, entry),
        ]
    )


class BaseFeeEnergySensor(SensorEntity):
    """Virtual 0-consumption energy/gas/water sensor for the Energy Dashboard."""

    _attr_has_entity_name = True
    _attr_translation_key = "virtual_energy"
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_suggested_display_precision = 2
    _attr_icon = "mdi:lightning-bolt-outline"

    def __init__(self, entry: BaseFeeConfigEntry) -> None:
        self._manager: BaseFeeManager = entry.runtime_data
        self._attr_unique_id = f"{entry.entry_id}_energy"
        self._attr_device_info = device_info(entry)
        self._attr_native_value = 0.0

        energy_type = self._manager.energy_type
        if energy_type == ENERGY_TYPE_GAS:
            self._attr_device_class = SensorDeviceClass.GAS
            self._attr_native_unit_of_measurement = UnitOfVolume.CUBIC_METERS
            self._attr_icon = "mdi:fire"
        elif energy_type == ENERGY_TYPE_WATER:
            self._attr_device_class = SensorDeviceClass.WATER
            self._attr_native_unit_of_measurement = UnitOfVolume.CUBIC_METERS
            self._attr_icon = "mdi:water"
        else:
            self._attr_device_class = SensorDeviceClass.ENERGY
            self._attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
            self._attr_icon = "mdi:lightning-bolt-outline"


class BaseFeeCostSensor(RestoreSensor):
    """Cumulative base fee cost sensor for the Energy Dashboard ('total costs' entity)."""

    _attr_has_entity_name = True
    _attr_translation_key = "base_fee_cost"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2
    _attr_icon = "mdi:cash-multiple"

    def __init__(self, hass: HomeAssistant, entry: BaseFeeConfigEntry) -> None:
        self._entry = entry
        self._manager: BaseFeeManager = entry.runtime_data
        self._attr_unique_id = f"{entry.entry_id}_cost"
        self._attr_device_info = device_info(entry)
        self._attr_native_unit_of_measurement = hass.config.currency
        self._attr_native_value = 0.0
        self._last_booked_hour: datetime | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._manager.cost_entity_id = self.entity_id

        last_sensor_data = await self.async_get_last_sensor_data()
        last_state = await self.async_get_last_state()

        if last_sensor_data and last_sensor_data.native_value is not None:
            try:
                self._attr_native_value = float(last_sensor_data.native_value)
            except (TypeError, ValueError):
                self._attr_native_value = 0.0

        if last_state and last_state.attributes:
            raw_hour = last_state.attributes.get("last_booked_hour")
            if raw_hour:
                parsed = dt_util.parse_datetime(str(raw_hour))
                if parsed is not None:
                    self._last_booked_hour = floor_to_hour(parsed)

        self._catch_up_hours()

        self.async_on_remove(
            async_track_time_change(
                self.hass, self._async_hourly_tick, minute=0, second=5
            )
        )
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                signal_cost_updated(self._entry.entry_id),
                self._handle_backfill_written,
            )
        )

    @callback
    def _catch_up_hours(self) -> None:
        """Book hourly fees for all hours up to the current hour not yet booked."""
        current_hour = floor_to_hour(dt_util.utcnow())
        tz = dt_util.get_default_time_zone()
        periods = self._manager.periods

        if self._last_booked_hour is None:
            # First run: book only the current hour
            fee = hourly_fee_for(current_hour, periods, tz)
            if fee is not None:
                self._attr_native_value = round(
                    float(self._attr_native_value or 0.0) + fee, ROUND_DIGITS
                )
            self._last_booked_hour = current_hour
            return

        cursor = self._last_booked_hour + timedelta(hours=1)
        total = float(self._attr_native_value or 0.0)
        while cursor <= current_hour:
            fee = hourly_fee_for(cursor, periods, tz)
            if fee is not None:
                total += fee
            self._last_booked_hour = cursor
            cursor += timedelta(hours=1)
        self._attr_native_value = round(total, ROUND_DIGITS)

    @callback
    def _async_hourly_tick(self, _now: datetime) -> None:
        """Called every hour at :00:05 to add the current hour's pro-rata base fee."""
        self._catch_up_hours()
        self.async_write_ha_state()

    @callback
    def _handle_backfill_written(self, result: BaseFeeResult) -> None:
        """Keep live sensor state in sync after a historic backfill write."""
        if result.rows_after_cutoff:
            self._attr_native_value = round(
                float(self._attr_native_value or 0.0) + result.adjustment, ROUND_DIGITS
            )
        else:
            self._attr_native_value = round(
                result.previous_sum_before_cutoff + result.adjustment, ROUND_DIGITS
            )
            self._last_booked_hour = result.cutoff - timedelta(hours=1)
        self._catch_up_hours()
        self.async_write_ha_state()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "energy_type": self._manager.energy_type,
            "last_booked_hour": (
                self._last_booked_hour.isoformat() if self._last_booked_hour else None
            ),
            "current_monthly_fee": fee_for_day(
                dt_util.now().date(), self._manager.periods
            ),
        }


class BaseFeeCurrentMonthlySensor(SensorEntity):
    """Diagnostic sensor showing the currently active monthly base fee."""

    _attr_has_entity_name = True
    _attr_translation_key = "current_monthly_fee"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_suggested_display_precision = 2
    _attr_icon = "mdi:calendar-month"

    def __init__(self, hass: HomeAssistant, entry: BaseFeeConfigEntry) -> None:
        self._manager: BaseFeeManager = entry.runtime_data
        self._attr_unique_id = f"{entry.entry_id}_current_monthly_fee"
        self._attr_device_info = device_info(entry)
        self._attr_native_unit_of_measurement = hass.config.currency

    @property
    def native_value(self) -> float | None:
        return fee_for_day(dt_util.now().date(), self._manager.periods)


class BaseFeeResultSensor(SensorEntity):
    """Calculated historic base fee of the last preview/write run."""

    _attr_has_entity_name = True
    _attr_translation_key = "calculated_cost"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:cash-clock"
    _attr_suggested_display_precision = 2

    def __init__(self, hass: HomeAssistant, entry: BaseFeeConfigEntry) -> None:
        self._entry = entry
        self._manager: BaseFeeManager = entry.runtime_data
        self._attr_unique_id = f"{entry.entry_id}_calculated_cost"
        self._attr_device_info = device_info(entry)
        self._attr_native_unit_of_measurement = hass.config.currency

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                signal_result_updated(self._entry.entry_id),
                self._handle_update,
            )
        )

    @callback
    def _handle_update(self) -> None:
        if (result := self._manager.last_result) and result.unit:
            self._attr_native_unit_of_measurement = result.unit
        self.async_write_ha_state()

    @property
    def native_value(self) -> float | None:
        if (result := self._manager.last_result) is None:
            return None
        return round(result.cost, 2)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        attrs: dict[str, Any] = {
            "fee_periods": self._entry.options.get(CONF_PERIODS, []),
        }
        if (result := self._manager.last_result) is not None:
            attrs.update(result.as_dict())
        return attrs


class BaseFeeStartSensor(SensorEntity):
    """Diagnostic sensor showing the effective backfill start timestamp."""

    _attr_has_entity_name = True
    _attr_translation_key = "recalculation_start"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:calendar-start"

    def __init__(self, hass: HomeAssistant, entry: BaseFeeConfigEntry) -> None:
        self._hass = hass
        self._manager: BaseFeeManager = entry.runtime_data
        self._attr_unique_id = f"{entry.entry_id}_recalculation_start"
        self._attr_device_info = device_info(entry)

    @property
    def native_value(self) -> str:
        is_de = (self._hass.config.language or "").lower().startswith("de")
        start = self._manager.start
        if start is not None:
            return dt_util.as_local(start).strftime("%d.%m.%Y %H:%M")
        periods = self._manager.periods
        if periods:
            earliest_day = min(p.start for p in periods)
            suffix = "automatisch" if is_de else "auto"
            return f"{earliest_day.strftime('%d.%m.%Y')} 00:00 ({suffix})"
        return "Keine Tarife" if is_de else "None"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        start = self._manager.start
        effective = start
        if effective is None and self._manager.periods:
            earliest_day = min(p.start for p in self._manager.periods)
            effective = datetime.combine(
                earliest_day, time.min, tzinfo=dt_util.get_default_time_zone()
            )
        return {
            "configured_start": start.isoformat() if start else None,
            "effective_start": effective.isoformat() if effective else None,
            "automatic": start is None,
        }


class BaseFeeEndSensor(SensorEntity):
    """Diagnostic sensor showing the configured or last-used backfill cutoff."""

    _attr_has_entity_name = True
    _attr_translation_key = "recalculation_end"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:calendar-end"

    def __init__(self, hass: HomeAssistant, entry: BaseFeeConfigEntry) -> None:
        self._hass = hass
        self._entry = entry
        self._manager: BaseFeeManager = entry.runtime_data
        self._attr_unique_id = f"{entry.entry_id}_recalculation_end"
        self._attr_device_info = device_info(entry)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                signal_result_updated(self._entry.entry_id),
                self._handle_update,
            )
        )

    @callback
    def _handle_update(self) -> None:
        self.async_write_ha_state()

    @property
    def native_value(self) -> str:
        is_de = (self._hass.config.language or "").lower().startswith("de")
        cutoff = self._manager.cutoff
        if cutoff is not None:
            return dt_util.as_local(cutoff).strftime("%d.%m.%Y %H:%M")
        if (result := self._manager.last_result) is not None:
            suffix = "automatisch" if is_de else "auto"
            return f"{dt_util.as_local(result.cutoff).strftime('%d.%m.%Y %H:%M')} ({suffix})"
        return "Automatisch" if is_de else "Automatic"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        cutoff = self._manager.cutoff
        last_cutoff = (
            self._manager.last_result.cutoff
            if self._manager.last_result is not None
            else None
        )
        return {
            "configured_cutoff": cutoff.isoformat() if cutoff else None,
            "last_cutoff": last_cutoff.isoformat() if last_cutoff else None,
            "automatic": cutoff is None,
        }


class BaseFeePeriodsSensor(SensorEntity):
    """Diagnostic sensor listing all configured monthly base fee periods."""

    _attr_has_entity_name = True
    _attr_translation_key = "fee_periods"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:tag-multiple-outline"

    def __init__(self, hass: HomeAssistant, entry: BaseFeeConfigEntry) -> None:
        self._hass = hass
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_fee_periods"
        self._attr_device_info = device_info(entry)

    @property
    def native_value(self) -> str:
        periods = sorted(
            self._entry.options.get(CONF_PERIODS, []),
            key=lambda p: p[CONF_PERIOD_START],
        )
        is_de = (self._hass.config.language or "").lower().startswith("de")
        if not periods:
            return "Keine Tarife" if is_de else "None"
        currency = self._hass.config.currency
        parts: list[str] = []
        for p in periods:
            start = date.fromisoformat(p[CONF_PERIOD_START]).strftime("%d.%m.%Y")
            fee = float(p[CONF_PERIOD_FEE])
            if p.get(CONF_PERIOD_END):
                end = date.fromisoformat(p[CONF_PERIOD_END]).strftime("%d.%m.%Y")
                range_label = f"{start}–{end}"
            else:
                range_label = f"ab {start}" if is_de else f"from {start}"
            parts.append(f"{range_label}: {fee:.2f} {currency}")
        return _truncate_state(" | ".join(parts))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "periods": self._entry.options.get(CONF_PERIODS, []),
        }
