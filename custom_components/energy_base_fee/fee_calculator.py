"""Core logic: calculate and backfill monthly base fees as hourly statistics."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
from functools import lru_cache, partial
import hashlib
import logging
from typing import Any

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import StatisticData, StatisticMetaData
from homeassistant.components.recorder.statistics import (
    async_import_statistics,
    get_metadata,
    statistics_during_period,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    BILLING_CYCLE_DAILY,
    BILLING_CYCLE_MONTHLY,
    BILLING_CYCLE_YEARLY,
    BOOKING_MODE_LUMP_SUM,
    BOOKING_MODE_PRO_RATA,
    CONF_PERIOD_CYCLE,
    CONF_PERIOD_END,
    CONF_PERIOD_FEE,
    CONF_PERIOD_START,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

EPOCH = datetime(2000, 1, 1, tzinfo=dt_util.UTC)
ROUND_DIGITS = 6
RECOVERY_STORAGE_KEY = "energy_base_fee.recovery"
RECOVERY_STORAGE_VERSION = 1


class BaseFeeError(HomeAssistantError):
    """Raised when the base fee calculation or backfill cannot be performed."""


@dataclass(frozen=True, slots=True)
class FeePeriod:
    """A base fee that was valid between two dates (both inclusive)."""

    start: date
    end: date | None
    monthly_fee: float
    billing_cycle: str = BILLING_CYCLE_MONTHLY

    def covers(self, day: date) -> bool:
        """Return True if the period covers the given local day."""
        return self.start <= day and (self.end is None or day <= self.end)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> FeePeriod:
        """Create from stored config entry data."""
        end = data.get(CONF_PERIOD_END)
        return cls(
            start=date.fromisoformat(data[CONF_PERIOD_START]),
            end=date.fromisoformat(end) if end else None,
            monthly_fee=float(data[CONF_PERIOD_FEE]),
            billing_cycle=str(data.get(CONF_PERIOD_CYCLE, BILLING_CYCLE_MONTHLY)),
        )

    def overlaps(self, other: FeePeriod) -> bool:
        """Return True if both periods share at least one day."""
        self_end = self.end or date.max
        other_end = other.end or date.max
        return self.start <= other_end and other.start <= self_end


@dataclass(slots=True)
class BaseFeeResult:
    """Result of a (simulated) base fee backfill run."""

    dry_run: bool
    cost_statistic: str
    start: datetime
    cutoff: datetime
    executed_at: datetime
    unit: str | None = None
    hours: int = 0
    hours_without_fee: int = 0
    cost: float = 0.0
    previous_sum_before_cutoff: float = 0.0
    adjustment: float = 0.0
    rows_after_cutoff: bool = False
    prior_short_term_offset: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON serialisable representation."""
        return {
            "dry_run": self.dry_run,
            "cost_statistic": self.cost_statistic,
            "start": self.start.isoformat(),
            "cutoff": self.cutoff.isoformat(),
            "executed_at": self.executed_at.isoformat(),
            "unit": self.unit,
            "hours": self.hours,
            "hours_without_fee": self.hours_without_fee,
            "cost": round(self.cost, 2),
            "previous_sum_before_cutoff": round(self.previous_sum_before_cutoff, 2),
            "adjustment": round(self.adjustment, 2),
            "rows_after_cutoff": self.rows_after_cutoff,
        }


def floor_to_hour(dt: datetime) -> datetime:
    """Normalise a datetime to UTC on the full hour."""
    return dt_util.as_utc(dt).replace(minute=0, second=0, microsecond=0)


@lru_cache(maxsize=256)
def hours_in_local_day(day: date, tz_key: str, tz: tzinfo) -> int:
    """Return the exact number of hours in the given local calendar day (DST-aware)."""
    day_start = datetime(day.year, day.month, day.day, tzinfo=tz)
    next_day = day + timedelta(days=1)
    day_end = datetime(next_day.year, next_day.month, next_day.day, tzinfo=tz)
    diff = day_end.astimezone(dt_util.UTC) - day_start.astimezone(dt_util.UTC)
    return max(1, round(diff.total_seconds() / 3600))


@lru_cache(maxsize=256)
def hours_in_local_month(year: int, month: int, tz_key: str, tz: tzinfo) -> int:
    """Return the exact number of hours in the given local calendar month (DST-aware)."""
    month_start = datetime(year, month, 1, tzinfo=tz)
    next_year = year + (month // 12)
    next_month = (month % 12) + 1
    month_end = datetime(next_year, next_month, 1, tzinfo=tz)
    diff = month_end.astimezone(dt_util.UTC) - month_start.astimezone(dt_util.UTC)
    return max(1, round(diff.total_seconds() / 3600))


@lru_cache(maxsize=64)
def hours_in_local_year(year: int, tz_key: str, tz: tzinfo) -> int:
    """Return the exact number of hours in the given local calendar year (leap/DST-aware)."""
    year_start = datetime(year, 1, 1, tzinfo=tz)
    year_end = datetime(year + 1, 1, 1, tzinfo=tz)
    diff = year_end.astimezone(dt_util.UTC) - year_start.astimezone(dt_util.UTC)
    return max(1, round(diff.total_seconds() / 3600))


def period_for_day(day: date, periods: Iterable[FeePeriod]) -> FeePeriod | None:
    """Return the FeePeriod valid on the given local date, or None."""
    for period in periods:
        if period.covers(day):
            return period
    return None


def fee_for_day(day: date, periods: Iterable[FeePeriod]) -> float | None:
    """Return the configured fee valid on the given local date, or None."""
    period = period_for_day(day, periods)
    return period.monthly_fee if period is not None else None


def hourly_fee_for(
    hour_utc: datetime,
    periods: Iterable[FeePeriod],
    tz: tzinfo,
    booking_mode: str = BOOKING_MODE_PRO_RATA,
) -> float | None:
    """Return the fee to book for the given UTC hour, or None if uncovered."""
    local_dt = hour_utc.astimezone(tz)
    period = period_for_day(local_dt.date(), periods)
    if period is None:
        return None

    if booking_mode == BOOKING_MODE_LUMP_SUM:
        if period.billing_cycle == BILLING_CYCLE_DAILY:
            return period.monthly_fee if local_dt.hour == 0 else 0.0
        if period.billing_cycle == BILLING_CYCLE_YEARLY:
            return (
                period.monthly_fee
                if (local_dt.month == 1 and local_dt.day == 1 and local_dt.hour == 0)
                else 0.0
            )
        # Monthly lump sum: 1st of month at 00:00 local time
        return (
            period.monthly_fee
            if (local_dt.day == 1 and local_dt.hour == 0)
            else 0.0
        )

    if period.billing_cycle == BILLING_CYCLE_DAILY:
        hours = hours_in_local_day(local_dt.date(), str(tz), tz)
    elif period.billing_cycle == BILLING_CYCLE_YEARLY:
        hours = hours_in_local_year(local_dt.year, str(tz), tz)
    else:
        hours = hours_in_local_month(local_dt.year, local_dt.month, str(tz), tz)
    return period.monthly_fee / hours


def _build_cost_metadata(hass: HomeAssistant, statistic_id: str, unit: str) -> StatisticMetaData:
    """Build StatisticMetaData for a recorder cost sensor."""
    kwargs: dict[str, Any] = {
        "has_sum": True,
        "name": None,
        "source": "recorder",
        "statistic_id": statistic_id,
        "unit_of_measurement": unit,
    }
    meta_keys = getattr(StatisticMetaData, "__required_keys__", frozenset()) | getattr(
        StatisticMetaData, "__optional_keys__", frozenset()
    )
    if not meta_keys or "unit_class" in meta_keys:
        kwargs["unit_class"] = None
    try:
        from homeassistant.components.recorder.models import StatisticMeanType

        kwargs["mean_type"] = StatisticMeanType.NONE
    except ImportError:
        kwargs["has_mean"] = False
    return StatisticMetaData(**kwargs)


async def _async_get_or_build_metadata(
    hass: HomeAssistant, statistic_id: str, fallback_unit: str
) -> StatisticMetaData:
    """Return existing recorder metadata or build fresh metadata for the statistic."""
    instance = get_instance(hass)
    meta_map = await instance.async_add_executor_job(
        partial(get_metadata, hass, statistic_ids={statistic_id})
    )
    if statistic_id in meta_map:
        return meta_map[statistic_id][1]
    return _build_cost_metadata(hass, statistic_id, fallback_unit)


async def _async_sums(
    hass: HomeAssistant,
    statistic_id: str,
    start: datetime,
    end: datetime,
    period: str = "hour",
) -> list[tuple[datetime, float]]:
    """Return sorted ``(period_start_utc, sum)`` tuples from recorder statistics."""
    instance = get_instance(hass)
    stats = await instance.async_add_executor_job(
        statistics_during_period,
        hass,
        start,
        end,
        {statistic_id},
        period,
        None,
        {"sum"},
    )
    rows = stats.get(statistic_id, [])
    result: list[tuple[datetime, float]] = []
    for row in rows:
        raw_start = row["start"]
        if isinstance(raw_start, (int, float)):
            row_dt = dt_util.utc_from_timestamp(raw_start)
        else:
            row_dt = dt_util.as_utc(raw_start)
        value = row.get("sum")
        if value is not None:
            result.append((row_dt, float(value)))
    result.sort(key=lambda item: item[0])
    return result


async def _async_flush_recorder(hass: HomeAssistant, instance: Any) -> None:
    """Commit pending recorder writes and wait until the queue is drained."""
    try:
        from homeassistant.components.recorder.tasks import CommitTask

        if hasattr(instance, "queue_task"):
            instance.queue_task(CommitTask())
    except ImportError:
        pass

    if hasattr(instance, "async_block_till_done"):
        await instance.async_block_till_done()
    else:  # pragma: no cover
        await hass.async_add_executor_job(instance.block_till_done)


def _recovery_store_key(cost_statistic: str) -> str:
    """Return an isolated storage key for one cost statistic."""
    digest = hashlib.sha256(cost_statistic.encode("utf-8")).hexdigest()[:16]
    return f"{RECOVERY_STORAGE_KEY}.{digest}"


def _recovery_lock(hass: HomeAssistant, cost_statistic: str) -> Any:
    """Return an asyncio.Lock scoped to ``cost_statistic``."""
    import asyncio

    locks = hass.data.setdefault(f"{DOMAIN}_recovery_locks", {})
    if cost_statistic not in locks:
        locks[cost_statistic] = asyncio.Lock()
    return locks[cost_statistic]


async def _async_load_recovery(
    hass: HomeAssistant, cost_statistic: str
) -> dict[str, Any] | None:
    """Load any pending recovery state for ``cost_statistic``."""
    store: Store[dict[str, Any]] = Store(
        hass, RECOVERY_STORAGE_VERSION, _recovery_store_key(cost_statistic)
    )
    data = await store.async_load()
    return data if isinstance(data, dict) else None


async def _async_save_recovery(
    hass: HomeAssistant, cost_statistic: str, payload: dict[str, Any] | None
) -> None:
    """Persist or clear pending recovery state for ``cost_statistic``."""
    store: Store[dict[str, Any]] = Store(
        hass, RECOVERY_STORAGE_VERSION, _recovery_store_key(cost_statistic)
    )
    if payload is None:
        await store.async_remove()
    else:
        await store.async_save(payload)


def _verify_window_rows(
    expected: list[tuple[datetime, float]],
    actual: list[tuple[datetime, float]],
    cost_statistic: str,
) -> None:
    """Verify every imported (timestamp, sum) row in the backfill window."""
    if len(actual) != len(expected):
        raise BaseFeeError(
            f"Recorder import verification failed for {cost_statistic}: "
            f"expected {len(expected)} rows, got {len(actual)}."
        )
    for (exp_dt, exp_sum), (act_dt, act_sum) in zip(expected, actual, strict=True):
        if act_dt != exp_dt or abs(act_sum - exp_sum) > 1e-3:
            raise BaseFeeError(
                f"Recorder import verification failed for {cost_statistic} at "
                f"{exp_dt.isoformat()}: expected {exp_sum:.6f}, got {act_sum:.6f} "
                f"(at {act_dt.isoformat()})."
            )


def _verify_after_rows(
    expected_rows: list[tuple[datetime, float]],
    actual_rows: list[tuple[datetime, float]],
    cost_statistic: str,
    period: str,
) -> None:
    """Verify every subsequent (timestamp, sum) row after cutoff."""
    actual_by_dt = dict(actual_rows)
    for exp_dt, exp_sum in expected_rows:
        act_sum = actual_by_dt.get(exp_dt)
        if act_sum is None or abs(act_sum - exp_sum) > 1e-3:
            raise BaseFeeError(
                f"Recorder offset verification failed ({period}) for {cost_statistic} "
                f"at {exp_dt.isoformat()}: expected {exp_sum:.6f}, got {act_sum}."
            )


async def _async_last_short_term_offset(
    hass: HomeAssistant,
    statistic_id: str,
    cutoff: datetime,
) -> float:
    """Return (sum - state) of the latest 5-minute row before ``cutoff``, or 0.0."""
    instance = get_instance(hass)
    stats = await instance.async_add_executor_job(
        statistics_during_period,
        hass,
        EPOCH,
        cutoff,
        {statistic_id},
        "5minute",
        None,
        {"sum", "state"},
    )
    rows = stats.get(statistic_id, [])
    if not rows:
        return 0.0
    rows.sort(
        key=lambda row: (
            dt_util.utc_from_timestamp(row["start"])
            if isinstance(row["start"], (int, float))
            else dt_util.as_utc(row["start"])
        )
    )
    last = rows[-1]
    last_sum = last.get("sum")
    last_state = last.get("state")
    if last_sum is None or last_state is None:
        return 0.0
    return round(float(last_sum) - float(last_state), ROUND_DIGITS)


async def _async_complete_pending_recovery(
    hass: HomeAssistant,
    instance: Any,
    cost_statistic: str,
    resolved_unit: str,
    pending_recovery: dict[str, Any],
    future_end: datetime,
) -> None:
    """Finish and verify an interrupted recovery at its original cutoff."""
    old_cutoff = datetime.fromisoformat(str(pending_recovery["cutoff"]))
    baseline_previous = float(pending_recovery.get("baseline_previous_sum", 0.0))

    existing_up_to_old = await _async_sums(
        hass, cost_statistic, EPOCH, old_cutoff, period="hour"
    )
    old_end_sum = existing_up_to_old[-1][1] if existing_up_to_old else baseline_previous
    total_needed = round(old_end_sum - baseline_previous, ROUND_DIGITS)

    baseline_hour = [
        (datetime.fromisoformat(ts), float(val))
        for ts, val in pending_recovery.get("baseline_hour", [])
    ]
    baseline_short = [
        (datetime.fromisoformat(ts), float(val))
        for ts, val in pending_recovery.get("baseline_5minute", [])
    ]
    expected_hour = [
        (dt_val, round(old_val + total_needed, ROUND_DIGITS))
        for dt_val, old_val in baseline_hour
    ]
    expected_short = [
        (dt_val, round(old_val + total_needed, ROUND_DIGITS))
        for dt_val, old_val in baseline_short
    ]

    actual_hour = await _async_sums(
        hass, cost_statistic, old_cutoff, future_end, period="hour"
    )
    actual_short = await _async_sums(
        hass, cost_statistic, old_cutoff, future_end, period="5minute"
    )
    actual_short_map = dict(actual_short)
    if expected_short and any(
        dt_val not in actual_short_map for dt_val, _ in expected_short
    ):
        raise BaseFeeError(
            f"Pending recovery for {cost_statistic} aborted: short-term statistics "
            f"after {old_cutoff.isoformat()} were purged before recovery completed."
        )
    ref_pairs = expected_hour or expected_short
    actual_ref_list = actual_hour or actual_short
    missing_delta = 0.0
    if ref_pairs and actual_ref_list:
        actual_map = dict(actual_ref_list)
        ref_dt, ref_expected = ref_pairs[0]
        if ref_dt in actual_map:
            missing_delta = round(ref_expected - actual_map[ref_dt], ROUND_DIGITS)

    if abs(missing_delta) > 1e-6:
        instance.async_adjust_statistics(
            cost_statistic, old_cutoff, missing_delta, resolved_unit
        )
        await _async_flush_recorder(hass, instance)

    if expected_hour:
        verified_hour = await _async_sums(
            hass, cost_statistic, old_cutoff, future_end, period="hour"
        )
        _verify_after_rows(expected_hour, verified_hour, cost_statistic, "hour")
    if expected_short:
        verified_short = await _async_sums(
            hass, cost_statistic, old_cutoff, future_end, period="5minute"
        )
        _verify_after_rows(expected_short, verified_short, cost_statistic, "5minute")

    await _async_save_recovery(hass, cost_statistic, None)


async def async_backfill_base_fee(
    hass: HomeAssistant,
    *,
    cost_statistic: str,
    start: datetime,
    cutoff: datetime,
    periods: list[FeePeriod],
    dry_run: bool,
    booking_mode: str = BOOKING_MODE_PRO_RATA,
) -> BaseFeeResult:
    """Calculate and (unless dry_run) write historic base fee statistics."""
    start_bound = floor_to_hour(start)
    cutoff_bound = floor_to_hour(cutoff)
    if cutoff_bound > dt_util.utcnow():
        raise BaseFeeError("End time must not be in the future")
    if start_bound >= cutoff_bound:
        raise BaseFeeError("Start date must be before the cutoff")

    tz = dt_util.get_default_time_zone()
    unit = hass.config.currency
    cost_meta = await _async_get_or_build_metadata(hass, cost_statistic, unit)
    resolved_unit = cost_meta.get("unit_of_measurement") or unit

    result = BaseFeeResult(
        dry_run=dry_run,
        cost_statistic=cost_statistic,
        start=start_bound,
        cutoff=cutoff_bound,
        executed_at=dt_util.utcnow(),
        unit=resolved_unit,
    )

    lock = _recovery_lock(hass, cost_statistic)
    async with lock:
        future_end = dt_util.utcnow() + timedelta(hours=1)
        pending_recovery = await _async_load_recovery(hass, cost_statistic)
        if (
            not dry_run
            and pending_recovery is not None
            and pending_recovery.get("cutoff") != cutoff_bound.isoformat()
        ):
            await _async_complete_pending_recovery(
                hass,
                get_instance(hass),
                cost_statistic,
                resolved_unit,
                pending_recovery,
                future_end,
            )
            pending_recovery = None

        # Baseline sum before start_bound (if recalculating an intermediate window)
        initial_sum = 0.0
        pre_cost = await _async_sums(hass, cost_statistic, EPOCH, start_bound)
        if pre_cost:
            initial_sum = pre_cost[-1][1]

        cumulative = initial_sum
        new_sums: dict[datetime, float] = {}
        cursor = start_bound
        while cursor < cutoff_bound:
            fee = hourly_fee_for(cursor, periods, tz, booking_mode)
            if fee is None:
                result.hours_without_fee += 1
            else:
                cumulative += fee
            result.hours += 1
            new_sums[cursor] = round(cumulative, ROUND_DIGITS)
            cursor += timedelta(hours=1)

        result.cost = cumulative - initial_sum

        existing_in_window = await _async_sums(
            hass, cost_statistic, start_bound, cutoff_bound
        )
        result.previous_sum_before_cutoff = (
            existing_in_window[-1][1] if existing_in_window else initial_sum
        )

        after_hour = await _async_sums(
            hass, cost_statistic, cutoff_bound, future_end, period="hour"
        )
        after_short_term = await _async_sums(
            hass, cost_statistic, cutoff_bound, future_end, period="5minute"
        )
        result.rows_after_cutoff = bool(after_hour or after_short_term)
        result.prior_short_term_offset = await _async_last_short_term_offset(
            hass, cost_statistic, cutoff_bound
        )
        result.adjustment = round(
            cumulative - result.previous_sum_before_cutoff, ROUND_DIGITS
        )

        expected_after_hour: list[tuple[datetime, float]] = []
        expected_after_short: list[tuple[datetime, float]] = []
        effective_adjustment = result.adjustment

        if (
            pending_recovery is not None
            and pending_recovery.get("cutoff") == cutoff_bound.isoformat()
        ):
            baseline_previous = float(
                pending_recovery.get(
                    "baseline_previous_sum", result.previous_sum_before_cutoff
                )
            )
            total_needed_adjustment = round(
                cumulative - baseline_previous, ROUND_DIGITS
            )
            baseline_hour = [
                (datetime.fromisoformat(ts), float(val))
                for ts, val in pending_recovery.get("baseline_hour", [])
            ]
            baseline_short = [
                (datetime.fromisoformat(ts), float(val))
                for ts, val in pending_recovery.get("baseline_5minute", [])
            ]
            expected_after_hour = [
                (dt_val, round(old_val + total_needed_adjustment, ROUND_DIGITS))
                for dt_val, old_val in baseline_hour
            ]
            expected_after_short = [
                (dt_val, round(old_val + total_needed_adjustment, ROUND_DIGITS))
                for dt_val, old_val in baseline_short
            ]
            ref_pairs = expected_after_hour or expected_after_short
            actual_ref_list = after_hour or after_short_term
            if ref_pairs and actual_ref_list:
                actual_map = dict(actual_ref_list)
                ref_dt, ref_expected = ref_pairs[0]
                if ref_dt in actual_map:
                    effective_adjustment = round(
                        ref_expected - actual_map[ref_dt], ROUND_DIGITS
                    )
                    result.adjustment = total_needed_adjustment
        else:
            expected_after_hour = [
                (dt_val, round(old_sum + result.adjustment, ROUND_DIGITS))
                for dt_val, old_sum in after_hour
            ]
            expected_after_short = [
                (dt_val, round(old_sum + result.adjustment, ROUND_DIGITS))
                for dt_val, old_sum in after_short_term
            ]

        if dry_run:
            return result

        if pending_recovery is not None and expected_after_short:
            actual_short_map = dict(after_short_term)
            if any(dt_val not in actual_short_map for dt_val, _ in expected_after_short):
                raise BaseFeeError(
                    f"Pending recovery for {cost_statistic} aborted: short-term statistics "
                    f"after {cutoff_bound.isoformat()} were purged before recovery completed."
                )

        if result.hours_without_fee > 0:
            raise BaseFeeError(
                f"{result.hours_without_fee} hours before {cutoff_bound.isoformat()} have no "
                "base fee period configured. Add fee periods covering the full range before writing."
            )

        instance = get_instance(hass)

        has_expected_after = bool(expected_after_hour or expected_after_short)
        if pending_recovery is None and result.rows_after_cutoff and abs(effective_adjustment) > 1e-6:
            await _async_save_recovery(
                hass,
                cost_statistic,
                {
                    "cutoff": cutoff_bound.isoformat(),
                    "baseline_previous_sum": result.previous_sum_before_cutoff,
                    "baseline_hour": [
                        [dt_val.isoformat(), old_val]
                        for dt_val, old_val in after_hour
                    ],
                    "baseline_5minute": [
                        [dt_val.isoformat(), old_val]
                        for dt_val, old_val in after_short_term
                    ],
                },
            )

        expected_window = sorted(new_sums.items())
        statistics: list[StatisticData] = [
            {"start": row_start, "sum": value, "state": value}
            for row_start, value in expected_window
        ]
        async_import_statistics(hass, cost_meta, statistics)
        await _async_flush_recorder(hass, instance)

        verified_in_window = await _async_sums(
            hass, cost_statistic, start_bound, cutoff_bound, period="hour"
        )
        _verify_window_rows(expected_window, verified_in_window, cost_statistic)

        if result.rows_after_cutoff and abs(effective_adjustment) > 1e-6:
            instance.async_adjust_statistics(
                cost_statistic, cutoff_bound, effective_adjustment, resolved_unit
            )
            await _async_flush_recorder(hass, instance)

        if has_expected_after:
            if expected_after_hour:
                verified_after_hour = await _async_sums(
                    hass, cost_statistic, cutoff_bound, future_end, period="hour"
                )
                _verify_after_rows(
                    expected_after_hour, verified_after_hour, cost_statistic, "hour"
                )
            if expected_after_short:
                verified_after_short = await _async_sums(
                    hass, cost_statistic, cutoff_bound, future_end, period="5minute"
                )
                _verify_after_rows(
                    expected_after_short, verified_after_short, cost_statistic, "5minute"
                )

        await _async_save_recovery(hass, cost_statistic, None)

    _LOGGER.info(
        "Backfilled %s hours (%.2f %s) into %s, adjusted later rows by %.2f",
        len(statistics),
        result.cost,
        resolved_unit,
        cost_statistic,
        result.adjustment,
    )
    return result
