"""Regression tests against a real SQLite Home Assistant Recorder database."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from functools import partial
import logging
from pathlib import Path
from types import SimpleNamespace

from homeassistant import config_entries, loader
from homeassistant.components.recorder import get_instance
from homeassistant.helpers.recorder import async_initialize_recorder
from homeassistant.components.recorder.statistics import (
    get_metadata,
    statistics_during_period,
)
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import UnitOfEnergy, UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
import pytest

from custom_components.energy_base_fee.const import (
    BILLING_CYCLE_DAILY,
    BOOKING_MODE_PRO_RATA,
    CONF_ENERGY_TYPE,
    ENERGY_TYPE_ELECTRICITY,
    ENERGY_TYPE_GAS,
    ENERGY_TYPE_HEAT,
    ENERGY_TYPE_WATER,
)
from custom_components.energy_base_fee.fee_calculator import (
    FeePeriod,
    async_backfill_base_fee,
)
from custom_components.energy_base_fee.sensor import (
    BaseFeeCostSensor,
    BaseFeeEnergySensor,
)


async def _setup_recorder_hass(tmp_path: Path) -> HomeAssistant:
    """Create a HomeAssistant instance with a real SQLite recorder."""
    hass = HomeAssistant(str(tmp_path))
    hass.config_entries = config_entries.ConfigEntries(hass, {})
    hass.config.currency = "EUR"
    await hass.config.async_set_time_zone("UTC")
    loader.async_setup(hass)
    async_initialize_recorder(hass)

    db_url = f"sqlite:///{tmp_path / 'home-assistant_v2.db'}"
    ok = await async_setup_component(
        hass,
        "recorder",
        {"recorder": {"db_url": db_url, "commit_interval": 0}},
    )
    assert ok is True
    await hass.async_start()
    await get_instance(hass).async_block_till_done()
    return hass


def test_recorder_first_backfill_and_idempotency(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """First backfill with no prior metadata must succeed (unit_class=None) and be idempotent."""
    caplog.set_level(logging.DEBUG)

    async def run() -> None:
        hass = await _setup_recorder_hass(tmp_path)
        try:
            stat_id = "sensor.test_electricity_base_fee_costs"
            start = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
            cutoff = datetime(2026, 12, 2, 0, 0, tzinfo=UTC)
            periods = [
                FeePeriod(
                    start=date(2026, 12, 1),
                    end=None,
                    monthly_fee=1.00,
                    billing_cycle=BILLING_CYCLE_DAILY,
                )
            ]

            result1 = await async_backfill_base_fee(
                hass,
                cost_statistic=stat_id,
                start=start,
                cutoff=cutoff,
                periods=periods,
                dry_run=False,
                booking_mode=BOOKING_MODE_PRO_RATA,
            )
            assert result1.hours == 24
            assert result1.cost == pytest.approx(1.00, abs=1e-4)

            instance = get_instance(hass)
            await hass.async_block_till_done()
            await instance.async_block_till_done()
            meta_map = await instance.async_add_executor_job(
                partial(get_metadata, hass, statistic_ids={stat_id})
            )
            if stat_id not in meta_map:
                import sqlite3
                with sqlite3.connect(tmp_path / "home-assistant_v2.db") as conn:
                    db_meta = conn.execute("SELECT id, statistic_id, unit_of_measurement FROM statistics_meta").fetchall()
                    db_cnt = conn.execute("SELECT COUNT(*) FROM statistics").fetchone()
                pytest.fail(
                    f"stat_id missing from get_metadata! db_meta={db_meta}, db_cnt={db_cnt}, "
                    f"recording={instance.recording}, ready={instance.async_recorder_ready.is_set()}"
                )
            meta = meta_map[stat_id][1]
            assert meta["unit_of_measurement"] == "EUR"
            if "unit_class" in meta:
                assert meta["unit_class"] is None

            stats = await instance.async_add_executor_job(
                statistics_during_period,
                hass,
                start,
                cutoff,
                {stat_id},
                "hour",
                None,
                {"sum"},
            )
            rows = stats[stat_id]
            assert len(rows) == 24
            assert rows[-1]["sum"] == pytest.approx(1.00, abs=1e-4)

            # Re-running the same backfill must not double-book
            result2 = await async_backfill_base_fee(
                hass,
                cost_statistic=stat_id,
                start=start,
                cutoff=cutoff,
                periods=periods,
                dry_run=False,
                booking_mode=BOOKING_MODE_PRO_RATA,
            )
            assert result2.adjustment == pytest.approx(0.0, abs=1e-6)

            stats_after = await instance.async_add_executor_job(
                statistics_during_period,
                hass,
                start,
                cutoff,
                {stat_id},
                "hour",
                None,
                {"sum"},
            )
            assert len(stats_after[stat_id]) == 24
            assert stats_after[stat_id][-1]["sum"] == pytest.approx(1.00, abs=1e-4)
        finally:
            await hass.async_stop()

    asyncio.run(run())


def test_recorder_update_existing_and_adjust_later_rows(tmp_path: Path) -> None:
    """Updating an earlier window must adjust subsequent rows in SQLite."""

    async def run() -> None:
        hass = await _setup_recorder_hass(tmp_path)
        try:
            stat_id = "sensor.test_heat_base_fee_costs"
            day1_start = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
            day2_start = datetime(2026, 12, 2, 0, 0, tzinfo=UTC)
            day2_end = datetime(2026, 12, 3, 0, 0, tzinfo=UTC)

            initial_periods = [
                FeePeriod(
                    start=date(2026, 12, 1),
                    end=None,
                    monthly_fee=1.00,
                    billing_cycle=BILLING_CYCLE_DAILY,
                )
            ]
            await async_backfill_base_fee(
                hass,
                cost_statistic=stat_id,
                start=day1_start,
                cutoff=day2_end,
                periods=initial_periods,
                dry_run=False,
            )

            # Update day 1 fee from 1.00 to 2.00; day 2 stays 1.00 -> total 3.00
            updated_periods = [
                FeePeriod(
                    start=date(2026, 12, 1),
                    end=date(2026, 12, 1),
                    monthly_fee=2.00,
                    billing_cycle=BILLING_CYCLE_DAILY,
                ),
                FeePeriod(
                    start=date(2026, 12, 2),
                    end=None,
                    monthly_fee=1.00,
                    billing_cycle=BILLING_CYCLE_DAILY,
                ),
            ]
            res = await async_backfill_base_fee(
                hass,
                cost_statistic=stat_id,
                start=day1_start,
                cutoff=day2_start,
                periods=updated_periods,
                dry_run=False,
            )
            assert res.rows_after_cutoff is True
            assert res.adjustment == pytest.approx(1.00, abs=1e-4)

            instance = get_instance(hass)
            stats = await instance.async_add_executor_job(
                statistics_during_period,
                hass,
                day1_start,
                day2_end + timedelta(hours=1),
                {stat_id},
                "hour",
                None,
                {"sum"},
            )
            rows = stats[stat_id]
            assert len(rows) == 48
            assert rows[23]["sum"] == pytest.approx(2.00, abs=1e-4)
            assert rows[-1]["sum"] == pytest.approx(3.00, abs=1e-4)
        finally:
            await hass.async_stop()

    asyncio.run(run())


@pytest.mark.parametrize(
    ("energy_type", "expected_device_class", "expected_unit"),
    [
        (ENERGY_TYPE_ELECTRICITY, SensorDeviceClass.ENERGY, UnitOfEnergy.KILO_WATT_HOUR),
        (ENERGY_TYPE_GAS, SensorDeviceClass.GAS, UnitOfVolume.CUBIC_METERS),
        (ENERGY_TYPE_WATER, SensorDeviceClass.WATER, UnitOfVolume.CUBIC_METERS),
        (ENERGY_TYPE_HEAT, SensorDeviceClass.ENERGY, UnitOfEnergy.KILO_WATT_HOUR),
    ],
)
def test_sensor_definitions_for_all_energy_types(
    energy_type: str,
    expected_device_class: SensorDeviceClass,
    expected_unit: str,
) -> None:
    """Verify energy and cost sensors for electricity, gas, water, and heat."""
    entry = SimpleNamespace(
        entry_id=f"entry_{energy_type}",
        title=f"Test {energy_type}",
        data={CONF_ENERGY_TYPE: energy_type},
        options={},
        runtime_data=SimpleNamespace(energy_type=energy_type),
    )
    hass = SimpleNamespace(config=SimpleNamespace(currency="EUR"))
    energy_sensor = BaseFeeEnergySensor(entry)
    cost_sensor = BaseFeeCostSensor(hass, entry)

    assert energy_sensor.device_class == expected_device_class
    assert energy_sensor.native_unit_of_measurement == expected_unit
    assert energy_sensor.state_class == SensorStateClass.TOTAL_INCREASING
    assert energy_sensor.native_value == 0.0

    assert cost_sensor.device_class == SensorDeviceClass.MONETARY
    assert cost_sensor.native_unit_of_measurement == "EUR"
    assert cost_sensor.state_class == SensorStateClass.TOTAL
    assert cost_sensor.native_value == 0.0
