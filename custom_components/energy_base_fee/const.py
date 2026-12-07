"""Constants for Energy Base Fee."""

from __future__ import annotations

DOMAIN = "energy_base_fee"

CONF_NAME = "name"
CONF_ENERGY_TYPE = "energy_type"
CONF_START = "start"
CONF_CUTOFF = "cutoff"
CONF_PERIODS = "periods"

CONF_PERIOD_START = "start"
CONF_PERIOD_END = "end"
CONF_PERIOD_FEE = "monthly_fee"
CONF_ADD_ANOTHER = "add_another"
CONF_BACK = "back"
CONF_EDIT = "edit"
CONF_REMOVE = "remove"

ENERGY_TYPE_ELECTRICITY = "electricity"
ENERGY_TYPE_GAS = "gas"
ENERGY_TYPE_WATER = "water"

ENERGY_TYPES = [
    ENERGY_TYPE_ELECTRICITY,
    ENERGY_TYPE_GAS,
    ENERGY_TYPE_WATER,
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
