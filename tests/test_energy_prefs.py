"""Unit tests for Energy Dashboard v1/v2 schema detection and fixed_costs overlap."""

from __future__ import annotations

from custom_components.energy_base_fee import analyze_energy_dashboard_prefs

ENERGY_ENTITY = "sensor.electricity_base_fee_energy"
COST_ENTITY = "sensor.electricity_base_fee_cost"


def test_prefs_none_returns_false() -> None:
    assert analyze_energy_dashboard_prefs(None, ENERGY_ENTITY, COST_ENTITY, "electricity") == (
        False,
        False,
    )


def test_v1_energy_sources_detected() -> None:
    prefs_v1 = {
        "energy_sources": [
            {
                "type": "grid",
                "flow_from": [
                    {
                        "stat_energy_from": ENERGY_ENTITY,
                        "stat_cost": COST_ENTITY,
                    }
                ],
                "flow_to": [],
            }
        ],
        "device_consumption": [],
    }
    assert analyze_energy_dashboard_prefs(
        prefs_v1, ENERGY_ENTITY, COST_ENTITY, "electricity"
    ) == (True, False)


def test_v1_missing_cost_entity_returns_not_configured() -> None:
    prefs_v1 = {
        "energy_sources": [
            {
                "type": "grid",
                "flow_from": [
                    {
                        "stat_energy_from": ENERGY_ENTITY,
                        "stat_cost": None,
                    }
                ],
            }
        ]
    }
    assert analyze_energy_dashboard_prefs(
        prefs_v1, ENERGY_ENTITY, COST_ENTITY, "electricity"
    ) == (False, False)


def test_v2_sources_detected_for_electricity_gas_water() -> None:
    prefs_v2 = {
        "sources": [
            {
                "resource": "electricity",
                "type": "meter",
                "stat_energy_from": ENERGY_ENTITY,
                "stat_cost": COST_ENTITY,
                "rate_config": None,
            },
            {
                "resource": "gas",
                "type": "meter",
                "stat_energy_from": "sensor.gas_base_fee_energy",
                "stat_cost": "sensor.gas_base_fee_cost",
            },
            {
                "resource": "water",
                "type": "meter",
                "stat_energy_from": "sensor.water_base_fee_energy",
                "stat_cost": "sensor.water_base_fee_cost",
            },
        ],
        "devices": [],
        "fixed_costs": [],
    }
    assert analyze_energy_dashboard_prefs(
        prefs_v2, ENERGY_ENTITY, COST_ENTITY, "electricity"
    ) == (True, False)
    assert analyze_energy_dashboard_prefs(
        prefs_v2,
        "sensor.gas_base_fee_energy",
        "sensor.gas_base_fee_cost",
        "gas",
    ) == (True, False)
    assert analyze_energy_dashboard_prefs(
        prefs_v2,
        "sensor.water_base_fee_energy",
        "sensor.water_base_fee_cost",
        "water",
    ) == (True, False)


def test_v2_ignores_heat_and_home_sources() -> None:
    prefs_v2 = {
        "sources": [
            {
                "resource": "heat",
                "type": "meter",
                "stat_energy_from": ENERGY_ENTITY,
                "stat_cost": COST_ENTITY,
            },
            {
                "resource": "electricity",
                "type": "home",
                "stat_energy_from": ENERGY_ENTITY,
                "stat_cost": COST_ENTITY,
            },
        ],
        "fixed_costs": [],
    }
    assert analyze_energy_dashboard_prefs(
        prefs_v2, ENERGY_ENTITY, COST_ENTITY, "electricity"
    ) == (False, False)


def test_v2_fixed_costs_overlap_matched_by_resource() -> None:
    prefs_v2 = {
        "sources": [
            {
                "resource": "electricity",
                "type": "meter",
                "stat_energy_from": ENERGY_ENTITY,
                "stat_cost": COST_ENTITY,
            }
        ],
        "fixed_costs": [
            {
                "id": "fc_1",
                "resource": "gas",
                "name": "Gas Grundgebühr",
                "number_amount": 12.0,
                "entity_amount": None,
                "period": "month",
            }
        ],
    }
    # Gas fixed_cost must not warn on electricity entry
    assert analyze_energy_dashboard_prefs(
        prefs_v2, ENERGY_ENTITY, COST_ENTITY, "electricity"
    ) == (True, False)

    # Adding an electricity fixed_cost triggers the overlap flag
    prefs_v2["fixed_costs"].append(
        {
            "id": "fc_2",
            "resource": "electricity",
            "name": "Strom Grundgebühr",
            "number_amount": 15.0,
            "entity_amount": None,
            "period": "month",
        }
    )
    assert analyze_energy_dashboard_prefs(
        prefs_v2, ENERGY_ENTITY, COST_ENTITY, "electricity"
    ) == (True, True)


def test_entities_in_different_entries_do_not_count_as_paired() -> None:
    prefs_v1_split = {
        "energy_sources": [
            {
                "type": "grid",
                "flow_from": [
                    {"stat_energy_from": ENERGY_ENTITY, "stat_cost": None},
                    {"stat_energy_from": "sensor.other_energy", "stat_cost": COST_ENTITY},
                ],
            }
        ]
    }
    assert analyze_energy_dashboard_prefs(
        prefs_v1_split, ENERGY_ENTITY, COST_ENTITY, "electricity"
    ) == (False, False)

    prefs_v2_split = {
        "sources": [
            {
                "resource": "electricity",
                "type": "meter",
                "stat_energy_from": ENERGY_ENTITY,
                "stat_cost": None,
            },
            {
                "resource": "electricity",
                "type": "meter",
                "stat_energy_from": "sensor.other_energy",
                "stat_cost": COST_ENTITY,
            },
        ]
    }
    assert analyze_energy_dashboard_prefs(
        prefs_v2_split, ENERGY_ENTITY, COST_ENTITY, "electricity"
    ) == (False, False)
