"""Unit tests for Energy Base Fee calculation logic."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.energy_base_fee.const import (
    BILLING_CYCLE_DAILY,
    BILLING_CYCLE_MONTHLY,
    BILLING_CYCLE_YEARLY,
    BOOKING_MODE_LUMP_SUM,
    BOOKING_MODE_PRO_RATA,
)
from custom_components.energy_base_fee.fee_calculator import (
    FeePeriod,
    hourly_fee_for,
    hours_in_local_day,
    hours_in_local_month,
    hours_in_local_year,
)

BERLIN = ZoneInfo("Europe/Berlin")


def test_hours_in_local_day_dst() -> None:
    assert hours_in_local_day(date(2026, 3, 28), "Europe/Berlin", BERLIN) == 24
    assert hours_in_local_day(date(2026, 3, 29), "Europe/Berlin", BERLIN) == 23
    assert hours_in_local_day(date(2026, 10, 25), "Europe/Berlin", BERLIN) == 25


def test_hours_in_local_month_dst_and_leap() -> None:
    assert hours_in_local_month(2025, 2, "Europe/Berlin", BERLIN) == 28 * 24
    assert hours_in_local_month(2024, 2, "Europe/Berlin", BERLIN) == 29 * 24
    assert hours_in_local_month(2026, 3, "Europe/Berlin", BERLIN) == 31 * 24 - 1
    assert hours_in_local_month(2026, 10, "Europe/Berlin", BERLIN) == 31 * 24 + 1


def test_hours_in_local_year_leap() -> None:
    assert hours_in_local_year(2025, "Europe/Berlin", BERLIN) == 365 * 24
    assert hours_in_local_year(2024, "Europe/Berlin", BERLIN) == 366 * 24


def test_pro_rata_monthly_sum_exact_across_dst() -> None:
    periods = [
        FeePeriod(
            start=date(2026, 3, 1),
            end=date(2026, 3, 31),
            monthly_fee=17.90,
            billing_cycle=BILLING_CYCLE_MONTHLY,
        )
    ]
    cursor = datetime(2026, 3, 1, 0, 0, tzinfo=BERLIN).astimezone(UTC)
    end = datetime(2026, 4, 1, 0, 0, tzinfo=BERLIN).astimezone(UTC)
    total = 0.0
    hours = 0
    while cursor < end:
        fee = hourly_fee_for(cursor, periods, BERLIN, BOOKING_MODE_PRO_RATA)
        assert fee is not None
        total += fee
        hours += 1
        cursor += timedelta(hours=1)
    assert hours == 743
    assert total == pytest.approx(17.90, abs=1e-9)


def test_pro_rata_daily_sum_exact_on_fallback_day() -> None:
    periods = [
        FeePeriod(
            start=date(2026, 10, 25),
            end=date(2026, 10, 25),
            monthly_fee=0.60,
            billing_cycle=BILLING_CYCLE_DAILY,
        )
    ]
    cursor = datetime(2026, 10, 25, 0, 0, tzinfo=BERLIN).astimezone(UTC)
    end = datetime(2026, 10, 26, 0, 0, tzinfo=BERLIN).astimezone(UTC)
    total = 0.0
    hours = 0
    while cursor < end:
        fee = hourly_fee_for(cursor, periods, BERLIN, BOOKING_MODE_PRO_RATA)
        assert fee is not None
        total += fee
        hours += 1
        cursor += timedelta(hours=1)
    assert hours == 25
    assert total == pytest.approx(0.60, abs=1e-9)


def test_pro_rata_yearly_sum_exact_in_leap_year() -> None:
    periods = [
        FeePeriod(
            start=date(2024, 1, 1),
            end=date(2024, 12, 31),
            monthly_fee=120.0,
            billing_cycle=BILLING_CYCLE_YEARLY,
        )
    ]
    cursor = datetime(2024, 1, 1, 0, 0, tzinfo=BERLIN).astimezone(UTC)
    end = datetime(2025, 1, 1, 0, 0, tzinfo=BERLIN).astimezone(UTC)
    total = 0.0
    while cursor < end:
        fee = hourly_fee_for(cursor, periods, BERLIN, BOOKING_MODE_PRO_RATA)
        assert fee is not None
        total += fee
        cursor += timedelta(hours=1)
    assert total == pytest.approx(120.0, abs=1e-9)


def test_lump_sum_modes() -> None:
    monthly = [FeePeriod(start=date(2026, 1, 1), end=None, monthly_fee=15.0, billing_cycle=BILLING_CYCLE_MONTHLY)]
    assert hourly_fee_for(datetime(2026, 2, 1, 0, 0, tzinfo=BERLIN).astimezone(UTC), monthly, BERLIN, BOOKING_MODE_LUMP_SUM) == 15.0
    assert hourly_fee_for(datetime(2026, 2, 1, 1, 0, tzinfo=BERLIN).astimezone(UTC), monthly, BERLIN, BOOKING_MODE_LUMP_SUM) == 0.0
    assert hourly_fee_for(datetime(2026, 2, 2, 0, 0, tzinfo=BERLIN).astimezone(UTC), monthly, BERLIN, BOOKING_MODE_LUMP_SUM) == 0.0

    daily = [FeePeriod(start=date(2026, 1, 1), end=None, monthly_fee=0.50, billing_cycle=BILLING_CYCLE_DAILY)]
    assert hourly_fee_for(datetime(2026, 2, 2, 0, 0, tzinfo=BERLIN).astimezone(UTC), daily, BERLIN, BOOKING_MODE_LUMP_SUM) == 0.50
    assert hourly_fee_for(datetime(2026, 2, 2, 1, 0, tzinfo=BERLIN).astimezone(UTC), daily, BERLIN, BOOKING_MODE_LUMP_SUM) == 0.0

    yearly = [FeePeriod(start=date(2026, 1, 1), end=None, monthly_fee=99.0, billing_cycle=BILLING_CYCLE_YEARLY)]
    assert hourly_fee_for(datetime(2026, 1, 1, 0, 0, tzinfo=BERLIN).astimezone(UTC), yearly, BERLIN, BOOKING_MODE_LUMP_SUM) == 99.0
    assert hourly_fee_for(datetime(2026, 2, 1, 0, 0, tzinfo=BERLIN).astimezone(UTC), yearly, BERLIN, BOOKING_MODE_LUMP_SUM) == 0.0


def test_uncovered_and_overlap() -> None:
    p1 = FeePeriod(start=date(2026, 1, 1), end=date(2026, 1, 31), monthly_fee=10.0)
    p2 = FeePeriod(start=date(2026, 1, 31), end=None, monthly_fee=12.0)
    p3 = FeePeriod(start=date(2026, 2, 1), end=None, monthly_fee=12.0)
    assert p1.overlaps(p2) is True
    assert p1.overlaps(p3) is False
    assert hourly_fee_for(datetime(2026, 2, 1, 12, 0, tzinfo=BERLIN).astimezone(UTC), [p1], BERLIN) is None
