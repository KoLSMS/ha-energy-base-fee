"""Core logic: calculate and backfill monthly base fees as hourly statistics."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
from functools import lru_cache, partial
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
from homeassistant.util import dt as dt_util

from .const import CONF_PERIOD_END, CONF_PERIOD_FEE, CONF_PERIOD_START

_LOGGER = logging.getLogger(__name__)

EPOCH = datetime(2000, 1, 1, tzinfo=dt_util.UTC)
ROUND_DIGITS = 6


class BaseFeeError(HomeAssistantError):
    """Raised when the base fee calculation or backfill cannot be performed."""


@dataclass(frozen=True, slots=True)
class FeePeriod:
    """A monthly base fee that was valid between two dates (both inclusive)."""

    start: date
    end: date | None
    monthly_fee: float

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
def hours_in_local_month(year: int, month: int, tz_key: str, tz: tzinfo) -> int:
    """Return the exact number of hours in the given local calendar month (DST-aware)."""
    month_start = datetime(year, month, 1, tzinfo=tz)
    next_year = year + (month // 12)
    next_month = (month % 12) + 1
    month_end = datetime(next_year, next_month, 1, tzinfo=tz)
    diff = month_end.astimezone(dt_util.UTC) - month_start.astimezone(dt_util.UTC)
    return max(1, round(diff.total_seconds() / 3600))


def fee_for_day(day: date, periods: Iterable[FeePeriod]) -> float | None:
    """Return the monthly fee valid on the given local date, or None."""
    for period in periods:
        if period.covers(day):
            return period.monthly_fee
    return None


def hourly_fee_for(
    hour_utc: datetime, periods: Iterable[FeePeriod], tz: tzinfo
) -> float | None:
    """Return the pro-rata hourly fee for the given UTC hour, or None if uncovered."""
    local_dt = hour_utc.astimezone(tz)
    monthly_fee = fee_for_day(local_dt.date(), periods)
    if monthly_fee is None:
        return None
    hours = hours_in_local_month(local_dt.year, local_dt.month, str(tz), tz)
    return monthly_fee / hours


def _build_cost_metadata(hass: HomeAssistant, statistic_id: str, unit: str) -> StatisticMetaData:
    """Build StatisticMetaData for a recorder cost sensor."""
    kwargs: dict[str, Any] = {
        "has_sum": True,
        "name": None,
        "source": "recorder",
        "statistic_id": statistic_id,
        "unit_of_measurement": unit,
    }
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
) -> list[tuple[datetime, float]]:
    """Return sorted ``(hour_start_utc, sum)`` tuples from recorder statistics."""
    instance = get_instance(hass)
    stats = await instance.async_add_executor_job(
        statistics_during_period,
        hass,
        start,
        end,
        {statistic_id},
        "hour",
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


async def async_detect_first_statistic(
    hass: HomeAssistant, statistic_id: str
) -> datetime | None:
    """Return the UTC timestamp of the first existing hourly statistic, if any."""
    rows = await _async_sums(
        hass, statistic_id, EPOCH, dt_util.utcnow() + timedelta(hours=1)
    )
    return rows[0][0] if rows else None


async def async_backfill_base_fee(
    hass: HomeAssistant,
    *,
    cost_statistic: str,
    start: datetime,
    cutoff: datetime,
    periods: list[FeePeriod],
    dry_run: bool,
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

    # Baseline sum before start_bound (if recalculating an intermediate window)
    initial_sum = 0.0
    pre_cost = await _async_sums(hass, cost_statistic, EPOCH, start_bound)
    if pre_cost:
        initial_sum = pre_cost[-1][1]

    cumulative = initial_sum
    new_sums: dict[datetime, float] = {}
    cursor = start_bound
    while cursor < cutoff_bound:
        fee = hourly_fee_for(cursor, periods, tz)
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

    after = await _async_sums(
        hass, cost_statistic, cutoff_bound, dt_util.utcnow() + timedelta(hours=1)
    )
    result.rows_after_cutoff = bool(after)
    result.adjustment = round(
        cumulative - result.previous_sum_before_cutoff, ROUND_DIGITS
    )

    if dry_run:
        return result

    if result.hours_without_fee > 0:
        raise BaseFeeError(
            f"{result.hours_without_fee} hours before {cutoff_bound.isoformat()} have no "
            "base fee period configured. Add fee periods covering the full range before writing."
        )

    instance = get_instance(hass)

    if result.rows_after_cutoff and result.adjustment != 0:
        instance.async_adjust_statistics(
            cost_statistic, cutoff_bound, result.adjustment, resolved_unit
        )

    statistics: list[StatisticData] = [
        {"start": row_start, "sum": value, "state": value}
        for row_start, value in sorted(new_sums.items())
    ]
    async_import_statistics(hass, cost_meta, statistics)

    if hasattr(instance, "async_block_till_done"):
        await instance.async_block_till_done()
    else:  # pragma: no cover
        await hass.async_add_executor_job(instance.block_till_done)

    _LOGGER.info(
        "Backfilled %s hours (%.2f %s) into %s, adjusted later rows by %.2f",
        len(statistics),
        result.cost,
        resolved_unit,
        cost_statistic,
        result.adjustment,
    )
    return result
