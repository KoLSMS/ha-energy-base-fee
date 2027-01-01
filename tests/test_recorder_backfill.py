"""Regression tests against a real SQLite Home Assistant Recorder database."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from homeassistant import config_entries, loader
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.db_schema import StatisticsShortTerm
from homeassistant.helpers.recorder import async_initialize_recorder
from homeassistant.components.recorder.statistics import (
    get_metadata,
    statistics_during_period,
)
from homeassistant.components.recorder.tasks import StatisticsTask
from homeassistant.components.recorder.util import session_scope
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import UnitOfEnergy, UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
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
    BaseFeeError,
    FeePeriod,
    _async_flush_recorder,
    _verify_window_rows,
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


def test_recorder_first_backfill_and_idempotency(tmp_path: Path) -> None:
    """First backfill with no prior metadata must succeed (unit_class=None) and be idempotent."""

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
            meta_map = await instance.async_add_executor_job(
                partial(get_metadata, hass, statistic_ids={stat_id})
            )
            assert stat_id in meta_map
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


def test_recorder_adjusts_short_term_5min_statistics_when_no_hourly_after_cutoff(
    tmp_path: Path,
) -> None:
    """Short-term 5-minute rows after cutoff must be adjusted even without hourly rows."""

    async def run() -> None:
        hass = await _setup_recorder_hass(tmp_path)
        try:
            stat_id = "sensor.test_short_term_base_fee_costs"
            day_start = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
            cutoff = datetime(2026, 12, 2, 0, 0, tzinfo=UTC)

            # Seed initial 0.0 EUR hourly statistics before cutoff
            await async_backfill_base_fee(
                hass,
                cost_statistic=stat_id,
                start=day_start,
                cutoff=cutoff,
                periods=[
                    FeePeriod(
                        start=date(2026, 12, 1),
                        end=None,
                        monthly_fee=0.0,
                        billing_cycle=BILLING_CYCLE_DAILY,
                    )
                ],
                dry_run=False,
            )

            instance = get_instance(hass)
            meta_map = await instance.async_add_executor_job(
                partial(get_metadata, hass, statistic_ids={stat_id})
            )
            meta_id = meta_map[stat_id][0]

            # Insert two 5-minute short-term statistics after cutoff (0.10 and 0.20 EUR)
            st_rows = [
                (cutoff, 0.10),
                (cutoff + timedelta(minutes=5), 0.20),
            ]

            def _insert_short_term() -> None:
                with session_scope(hass=hass) as session:
                    for dt_val, total in st_rows:
                        session.add(
                            StatisticsShortTerm(
                                metadata_id=meta_id,
                                start_ts=dt_val.timestamp(),
                                state=total,
                                sum=total,
                            )
                        )

            await instance.async_add_executor_job(_insert_short_term)
            await _async_flush_recorder(hass, instance)

            # Backfill 1.00 EUR for 2026-12-01; short-term rows must shift to 1.10 and 1.20
            res = await async_backfill_base_fee(
                hass,
                cost_statistic=stat_id,
                start=day_start,
                cutoff=cutoff,
                periods=[
                    FeePeriod(
                        start=date(2026, 12, 1),
                        end=None,
                        monthly_fee=1.00,
                        billing_cycle=BILLING_CYCLE_DAILY,
                    )
                ],
                dry_run=False,
            )
            assert res.rows_after_cutoff is True
            assert res.adjustment == pytest.approx(1.00, abs=1e-4)

            st_after = await instance.async_add_executor_job(
                statistics_during_period,
                hass,
                cutoff,
                cutoff + timedelta(hours=1),
                {stat_id},
                "5minute",
                None,
                {"sum"},
            )
            rows = sorted(st_after[stat_id], key=lambda r: r["start"])
            assert len(rows) == 2
            assert rows[0]["sum"] == pytest.approx(1.10, abs=1e-4)
            assert rows[1]["sum"] == pytest.approx(1.20, abs=1e-4)
        finally:
            await hass.async_stop()

    asyncio.run(run())


def test_recorder_partial_failure_does_not_apply_offset(tmp_path: Path) -> None:
    """If statistics import fails verification, later rows must remain untouched."""

    async def run() -> None:
        hass = await _setup_recorder_hass(tmp_path)
        try:
            stat_id = "sensor.test_partial_fail_base_fee_costs"
            day1_start = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
            day2_start = datetime(2026, 12, 2, 0, 0, tzinfo=UTC)
            day2_end = datetime(2026, 12, 3, 0, 0, tzinfo=UTC)

            await async_backfill_base_fee(
                hass,
                cost_statistic=stat_id,
                start=day1_start,
                cutoff=day2_end,
                periods=[
                    FeePeriod(
                        start=date(2026, 12, 1),
                        end=None,
                        monthly_fee=1.00,
                        billing_cycle=BILLING_CYCLE_DAILY,
                    )
                ],
                dry_run=False,
            )

            instance = get_instance(hass)
            with (
                patch(
                    "custom_components.energy_base_fee.fee_calculator.async_import_statistics",
                    return_value=None,
                ),
                pytest.raises(BaseFeeError, match="verification failed"),
            ):
                await async_backfill_base_fee(
                    hass,
                    cost_statistic=stat_id,
                    start=day1_start,
                    cutoff=day2_start,
                    periods=[
                        FeePeriod(
                            start=date(2026, 12, 1),
                            end=None,
                            monthly_fee=2.00,
                            billing_cycle=BILLING_CYCLE_DAILY,
                        )
                    ],
                    dry_run=False,
                )

            stats_after = await instance.async_add_executor_job(
                statistics_during_period,
                hass,
                day2_start,
                day2_end + timedelta(hours=1),
                {stat_id},
                "hour",
                None,
                {"sum"},
            )
            rows = sorted(stats_after[stat_id], key=lambda r: r["start"])
            assert rows[-1]["sum"] == pytest.approx(2.00, abs=1e-4)
        finally:
            await hass.async_stop()

    asyncio.run(run())


def test_live_sensor_backfill_sync_and_subsequent_hourly_tick() -> None:
    """Live cost sensor must sync with backfill and advance cleanly on next hourly tick."""
    fixed_now = datetime(2026, 12, 2, 0, 0, 5, tzinfo=UTC)
    periods = [
        FeePeriod(
            start=date(2026, 12, 1),
            end=None,
            monthly_fee=2.40,
            billing_cycle=BILLING_CYCLE_DAILY,
        )
    ]
    entry = SimpleNamespace(
        entry_id="entry_live",
        title="Live Test",
        data={CONF_ENERGY_TYPE: ENERGY_TYPE_ELECTRICITY},
        options={},
        runtime_data=SimpleNamespace(
            energy_type=ENERGY_TYPE_ELECTRICITY,
            periods=periods,
            booking_mode=BOOKING_MODE_PRO_RATA,
        ),
    )
    hass = SimpleNamespace(config=SimpleNamespace(currency="EUR"))
    cost_sensor = BaseFeeCostSensor(hass, entry)
    cost_sensor.async_write_ha_state = lambda: None

    with patch.object(dt_util, "utcnow", return_value=fixed_now):
        # Simulate backfill up to 2026-12-02 00:00 (2.40 EUR) with no rows after cutoff
        backfill_res = SimpleNamespace(
            rows_after_cutoff=False,
            previous_sum_before_cutoff=0.0,
            adjustment=2.40,
            cutoff=datetime(2026, 12, 2, 0, 0, tzinfo=UTC),
        )
        cost_sensor._handle_backfill_written(backfill_res)
        # Should include 2.40 backfill + 0.10 for 2026-12-02 00:00 hour
        assert cost_sensor.native_value == pytest.approx(2.50, abs=1e-4)

    with patch.object(
        dt_util, "utcnow", return_value=fixed_now + timedelta(hours=1)
    ):
        cost_sensor._async_hourly_tick(fixed_now + timedelta(hours=1))
        assert cost_sensor.native_value == pytest.approx(2.60, abs=1e-4)


def test_recorder_offset_failure_recovery_across_restart(tmp_path: Path) -> None:
    """If offset adjustment fails after import, retry after restart must recover idempotently."""

    async def run() -> None:
        stat_id = "sensor.test_recovery_base_fee_costs"
        day1_start = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
        day2_start = datetime(2026, 12, 2, 0, 0, tzinfo=UTC)
        day2_end = datetime(2026, 12, 3, 0, 0, tzinfo=UTC)

        # 1) Initial state: day1=0.00, day2=0.00
        hass1 = await _setup_recorder_hass(tmp_path)
        try:
            await async_backfill_base_fee(
                hass1,
                cost_statistic=stat_id,
                start=day1_start,
                cutoff=day2_end,
                periods=[
                    FeePeriod(
                        start=date(2026, 12, 1),
                        end=None,
                        monthly_fee=0.0,
                        billing_cycle=BILLING_CYCLE_DAILY,
                    )
                ],
                dry_run=False,
            )

            # 2) Simulate partial failure: import day1=1.00 succeeds, offset fails
            instance1 = get_instance(hass1)
            with (
                patch.object(instance1, "async_adjust_statistics", return_value=None),
                pytest.raises(BaseFeeError, match="offset verification failed"),
            ):
                await async_backfill_base_fee(
                    hass1,
                    cost_statistic=stat_id,
                    start=day1_start,
                    cutoff=day2_start,
                    periods=[
                        FeePeriod(
                            start=date(2026, 12, 1),
                            end=None,
                            monthly_fee=1.00,
                            billing_cycle=BILLING_CYCLE_DAILY,
                        )
                    ],
                    dry_run=False,
                )

            day2_mid = await instance1.async_add_executor_job(
                statistics_during_period,
                hass1,
                day2_start,
                day2_end + timedelta(hours=1),
                {stat_id},
                "hour",
                None,
                {"sum"},
            )
            assert day2_mid[stat_id][-1]["sum"] == pytest.approx(0.00, abs=1e-4)
        finally:
            await hass1.async_stop()

        # 3) Simulate HA restart with fresh HomeAssistant on same SQLite + .storage
        hass2 = await _setup_recorder_hass(tmp_path)
        try:
            res_recover = await async_backfill_base_fee(
                hass2,
                cost_statistic=stat_id,
                start=day1_start,
                cutoff=day2_start,
                periods=[
                    FeePeriod(
                        start=date(2026, 12, 1),
                        end=None,
                        monthly_fee=1.00,
                        billing_cycle=BILLING_CYCLE_DAILY,
                    )
                ],
                dry_run=False,
            )
            assert res_recover.adjustment == pytest.approx(1.00, abs=1e-4)

            instance2 = get_instance(hass2)
            day2_recovered = await instance2.async_add_executor_job(
                statistics_during_period,
                hass2,
                day2_start,
                day2_end + timedelta(hours=1),
                {stat_id},
                "hour",
                None,
                {"sum"},
            )
            assert day2_recovered[stat_id][-1]["sum"] == pytest.approx(1.00, abs=1e-4)

            # 4) Repeating identical run must remain idempotent (adjustment == 0)
            res_repeat = await async_backfill_base_fee(
                hass2,
                cost_statistic=stat_id,
                start=day1_start,
                cutoff=day2_start,
                periods=[
                    FeePeriod(
                        start=date(2026, 12, 1),
                        end=None,
                        monthly_fee=1.00,
                        billing_cycle=BILLING_CYCLE_DAILY,
                    )
                ],
                dry_run=False,
            )
            assert res_repeat.adjustment == pytest.approx(0.0, abs=1e-6)
        finally:
            await hass2.async_stop()

    asyncio.run(run())


def test_recorder_live_sensor_next_5min_compilation_no_double_count(
    tmp_path: Path,
) -> None:
    """Next real HA 5-minute compilation after backfill must not double-count adjustment."""

    async def run() -> None:
        hass = await _setup_recorder_hass(tmp_path)
        try:
            assert await async_setup_component(hass, "sensor", {}) is True
            stat_id = "sensor.test_live_compile_base_fee_costs"
            now = dt_util.utcnow()
            slot_start = now.replace(
                minute=(now.minute // 5) * 5, second=0, microsecond=0
            )
            hour_now = now.replace(minute=0, second=0, microsecond=0)
            cutoff = hour_now if slot_start > hour_now else hour_now - timedelta(hours=1)
            day1_start = cutoff - timedelta(days=1)

            await async_backfill_base_fee(
                hass,
                cost_statistic=stat_id,
                start=day1_start,
                cutoff=cutoff,
                periods=[
                    FeePeriod(
                        start=day1_start.date(),
                        end=None,
                        monthly_fee=0.0,
                        billing_cycle=BILLING_CYCLE_DAILY,
                    )
                ],
                dry_run=False,
            )

            instance = get_instance(hass)
            meta_map = await instance.async_add_executor_job(
                partial(get_metadata, hass, statistic_ids={stat_id})
            )
            meta_id = meta_map[stat_id][0]

            # Existing short-term statistic at cutoff with state=0.20, sum=0.20
            def _insert_st() -> None:
                with session_scope(hass=hass) as session:
                    session.add(
                        StatisticsShortTerm(
                            metadata_id=meta_id,
                            start_ts=cutoff.timestamp(),
                            state=0.20,
                            sum=0.20,
                        )
                    )

            await instance.async_add_executor_job(_insert_st)
            await _async_flush_recorder(hass, instance)

            periods = [
                FeePeriod(
                    start=day1_start.date(),
                    end=None,
                    monthly_fee=1.00,
                    billing_cycle=BILLING_CYCLE_DAILY,
                )
            ]
            entry = SimpleNamespace(
                entry_id="entry_live_compile",
                title="Live Compile Test",
                data={CONF_ENERGY_TYPE: ENERGY_TYPE_ELECTRICITY},
                options={},
                runtime_data=SimpleNamespace(
                    energy_type=ENERGY_TYPE_ELECTRICITY,
                    periods=periods,
                    booking_mode=BOOKING_MODE_PRO_RATA,
                ),
            )
            cost_sensor = BaseFeeCostSensor(hass, entry)
            cost_sensor._attr_native_value = 0.20
            cost_sensor._last_booked_hour = hour_now
            cost_sensor.async_write_ha_state = lambda: hass.states.async_set(
                stat_id,
                str(cost_sensor.native_value),
                {
                    "state_class": "total",
                    "unit_of_measurement": "EUR",
                    "device_class": "monetary",
                },
            )

            res = await async_backfill_base_fee(
                hass,
                cost_statistic=stat_id,
                start=day1_start,
                cutoff=cutoff,
                periods=periods,
                dry_run=False,
            )
            assert res.rows_after_cutoff is True
            assert res.adjustment == pytest.approx(1.00, abs=1e-4)

            cost_sensor._handle_backfill_written(res)

            # State remains 0.20 so delta against recorded state=0.20 is 0.00
            assert cost_sensor.native_value == pytest.approx(0.20, abs=1e-4)

            # Trigger real Home Assistant 5-minute statistics compilation for current slot
            await _async_flush_recorder(hass, instance)
            instance.queue_task(StatisticsTask(slot_start, False))
            instance.queue_task(
                StatisticsTask(slot_start + timedelta(minutes=5), False)
            )
            await _async_flush_recorder(hass, instance)

            st_after = await instance.async_add_executor_job(
                statistics_during_period,
                hass,
                cutoff,
                slot_start + timedelta(minutes=10),
                {stat_id},
                "5minute",
                None,
                {"sum", "state"},
            )
            rows = sorted(st_after[stat_id], key=lambda r: r["start"])
            assert len(rows) >= 2
            # Must be 1.20 EUR, NOT 2.20 EUR
            assert rows[-1]["sum"] == pytest.approx(1.20, abs=1e-4)
        finally:
            await hass.async_stop()

    asyncio.run(run())


def test_recorder_redistribution_verifies_every_row(tmp_path: Path) -> None:
    """Redistributing 1+2 EUR to 2+1 EUR (same final sum 3.00) must update and verify every row."""

    async def run() -> None:
        hass = await _setup_recorder_hass(tmp_path)
        try:
            stat_id = "sensor.test_redistribute_base_fee_costs"
            day1_start = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
            day2_start = datetime(2026, 12, 2, 0, 0, tzinfo=UTC)
            day2_end = datetime(2026, 12, 3, 0, 0, tzinfo=UTC)

            await async_backfill_base_fee(
                hass,
                cost_statistic=stat_id,
                start=day1_start,
                cutoff=day2_end,
                periods=[
                    FeePeriod(
                        start=date(2026, 12, 1),
                        end=date(2026, 12, 1),
                        monthly_fee=1.00,
                        billing_cycle=BILLING_CYCLE_DAILY,
                    ),
                    FeePeriod(
                        start=date(2026, 12, 2),
                        end=date(2026, 12, 2),
                        monthly_fee=2.00,
                        billing_cycle=BILLING_CYCLE_DAILY,
                    ),
                ],
                dry_run=False,
            )

            await async_backfill_base_fee(
                hass,
                cost_statistic=stat_id,
                start=day1_start,
                cutoff=day2_end,
                periods=[
                    FeePeriod(
                        start=date(2026, 12, 1),
                        end=date(2026, 12, 1),
                        monthly_fee=2.00,
                        billing_cycle=BILLING_CYCLE_DAILY,
                    ),
                    FeePeriod(
                        start=date(2026, 12, 2),
                        end=date(2026, 12, 2),
                        monthly_fee=1.00,
                        billing_cycle=BILLING_CYCLE_DAILY,
                    ),
                ],
                dry_run=False,
            )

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
            rows = sorted(stats[stat_id], key=lambda r: r["start"])
            assert len(rows) == 48
            assert rows[23]["sum"] == pytest.approx(2.00, abs=1e-4)
            assert rows[47]["sum"] == pytest.approx(3.00, abs=1e-4)

            # Verify row-by-row check catches intermediate mismatch despite matching end sum
            expected = [(day1_start, 2.00), (day2_start, 3.00)]
            corrupted_actual = [(day1_start, 1.00), (day2_start, 3.00)]
            with pytest.raises(BaseFeeError, match="verification failed"):
                _verify_window_rows(expected, corrupted_actual, stat_id)
        finally:
            await hass.async_stop()

    asyncio.run(run())
