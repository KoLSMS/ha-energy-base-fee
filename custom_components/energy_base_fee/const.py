"""Constants for Energy Base Fee."""

from __future__ import annotations

DOMAIN = "energy_base_fee"

CONF_NAME = "name"
CONF_ENERGY_TYPE = "energy_type"
CONF_GAS_UNIT = "gas_unit"
CONF_BOOKING_MODE = "booking_mode"
CONF_PERIODS = "periods"

CONF_PERIOD_START = "start"
CONF_PERIOD_END = "end"
CONF_PERIOD_FEE = "monthly_fee"
CONF_PERIOD_CYCLE = "billing_cycle"
CONF_ADD_ANOTHER = "add_another"
CONF_BACK = "back"
CONF_EDIT = "edit"
CONF_REMOVE = "remove"

BOOKING_MODE_PRO_RATA = "pro_rata"
BOOKING_MODE_LUMP_SUM = "lump_sum"
BOOKING_MODES = [
    BOOKING_MODE_PRO_RATA,
    BOOKING_MODE_LUMP_SUM,
]

BILLING_CYCLE_MONTHLY = "monthly"
BILLING_CYCLE_DAILY = "daily"
BILLING_CYCLE_YEARLY = "yearly"
BILLING_CYCLES = [
    BILLING_CYCLE_MONTHLY,
    BILLING_CYCLE_DAILY,
    BILLING_CYCLE_YEARLY,
]

ENERGY_TYPE_ELECTRICITY = "electricity"
ENERGY_TYPE_GAS = "gas"
ENERGY_TYPE_WATER = "water"
ENERGY_TYPE_HEAT = "heat"

ENERGY_TYPES = [
    ENERGY_TYPE_ELECTRICITY,
    ENERGY_TYPE_GAS,
    ENERGY_TYPE_WATER,
    ENERGY_TYPE_HEAT,
]

GAS_UNIT_M3 = "m3"
GAS_UNIT_KWH = "kwh"
DEFAULT_GAS_UNIT = GAS_UNIT_M3
GAS_UNITS = [
    GAS_UNIT_M3,
    GAS_UNIT_KWH,
]

SERVICE_RUN = "run"
ATTR_CONFIG_ENTRY_ID = "config_entry_id"
ATTR_DRY_RUN = "dry_run"


def signal_result_updated(entry_id: str) -> str:
    """Return the dispatcher signal for a finished calculation."""
    return f"{DOMAIN}_result_updated_{entry_id}"


def signal_cost_updated(entry_id: str) -> str:
    """Return the dispatcher signal when the live cost sensor updates."""
    return f"{DOMAIN}_cost_updated_{entry_id}"
