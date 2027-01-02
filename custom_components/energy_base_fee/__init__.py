"""Energy Base Fee: include monthly base fees in the Home Assistant Energy Dashboard."""

from __future__ import annotations

import asyncio
from datetime import datetime, time, timedelta
import logging
from typing import Any

import voluptuous as vol

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED, Platform
from homeassistant.core import (
    Event,
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import dt as dt_util

from .const import (
    ATTR_CONFIG_ENTRY_ID,
    ATTR_DRY_RUN,
    BOOKING_MODE_PRO_RATA,
    CONF_BOOKING_MODE,
    CONF_ENERGY_TYPE,
    CONF_GAS_UNIT,
    CONF_NAME,
    CONF_PERIODS,
    DOMAIN,
    ENERGY_TYPE_ELECTRICITY,
    ENERGY_TYPE_HEAT,
    SERVICE_RUN,
    signal_cost_updated,
    signal_result_updated,
)
from .fee_calculator import (
    BaseFeeResult,
    FeePeriod,
    async_backfill_base_fee,
    floor_to_hour,
)

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.BUTTON, Platform.SENSOR]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

SERVICE_RUN_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Optional(ATTR_DRY_RUN, default=True): cv.boolean,
    }
)


class BaseFeeManager:
    """Holds the configuration of one entry and runs base fee calculations/backfills."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.last_result: BaseFeeResult | None = None
        self.cost_entity_id: str | None = None
        self._lock = asyncio.Lock()

    @property
    def name(self) -> str:
        return self.entry.data.get(CONF_NAME, self.entry.title)

    @property
    def energy_type(self) -> str:
        return self.entry.data.get(CONF_ENERGY_TYPE, ENERGY_TYPE_ELECTRICITY)

    @property
    def gas_unit(self) -> str:
        return str(self.entry.data.get(CONF_GAS_UNIT, "m3"))

    @property
    def booking_mode(self) -> str:
        return self.entry.options.get(
            CONF_BOOKING_MODE,
            self.entry.data.get(CONF_BOOKING_MODE, BOOKING_MODE_PRO_RATA),
        )

    @property
    def periods(self) -> list[FeePeriod]:
        return [FeePeriod.from_dict(p) for p in self.entry.options.get(CONF_PERIODS, [])]

    def resolve_cost_entity_id(self) -> str:
        """Return the entity_id of this entry's base fee cost sensor."""
        if self.cost_entity_id:
            return self.cost_entity_id
        registry = er.async_get(self.hass)
        entity_id = registry.async_get_entity_id(
            "sensor", DOMAIN, f"{self.entry.entry_id}_cost"
        )
        if not entity_id:
            raise ServiceValidationError("Base fee cost sensor is not registered yet")
        self.cost_entity_id = entity_id
        return entity_id

    async def async_run(self, dry_run: bool) -> BaseFeeResult:
        """Run the calculation and (optionally) write historic base fee statistics."""
        is_de = (self.hass.config.language or "").lower().startswith("de")
        if not self.periods:
            raise ServiceValidationError(
                "Keine Grundgebühr-Zeiträume hinterlegt – bitte unter "
                "„Konfigurieren → Tarifzeitraum hinzufügen“ mindestens einen Tarif eintragen."
                if is_de
                else "No fee periods configured – please add at least one period under "
                "Configure → Add fee period."
            )
        earliest_day = min(p.start for p in self.periods)
        start = datetime.combine(
            earliest_day, time.min, tzinfo=dt_util.get_default_time_zone()
        )
        if self._lock.locked():
            raise ServiceValidationError("A base fee calculation is already running")

        cost_entity_id = self.resolve_cost_entity_id()
        end_hour = floor_to_hour(dt_util.utcnow())

        async with self._lock:
            result = await async_backfill_base_fee(
                self.hass,
                cost_statistic=cost_entity_id,
                start=start,
                cutoff=end_hour,
                periods=self.periods,
                dry_run=dry_run,
                booking_mode=self.booking_mode,
            )

        self.last_result = result
        async_dispatcher_send(self.hass, signal_result_updated(self.entry.entry_id))
        if not dry_run:
            async_dispatcher_send(
                self.hass, signal_cost_updated(self.entry.entry_id), result
            )
        self._notify(result)
        return result

    def _notify(self, result: BaseFeeResult) -> None:
        unit = result.unit or ""
        is_de = (self.hass.config.language or "").lower().startswith("de")
        start_str = dt_util.as_local(result.start).strftime("%d.%m.%Y %H:%M")
        cutoff_str = dt_util.as_local(result.cutoff).strftime("%d.%m.%Y %H:%M")

        if result.dry_run:
            title = (
                f"Grundgebühr-Vorschau: {self.entry.title}"
                if is_de
                else f"Base Fee Preview: {self.entry.title}"
            )
            lines = (
                [
                    f"**Kosten-Entität:** `{result.cost_statistic}`",
                    f"**Zeitraum:** {start_str} bis {cutoff_str} ({result.hours} Stunden)",
                    f"**Berechnete Grundgebühr:** **{result.cost:.2f} {unit}**",
                    f"**Differenz zum bisherigen Stand:** {result.adjustment:+.2f} {unit}",
                ]
                if is_de
                else [
                    f"**Cost entity:** `{result.cost_statistic}`",
                    f"**Range:** {start_str} to {cutoff_str} ({result.hours} hours)",
                    f"**Calculated base fee:** **{result.cost:.2f} {unit}**",
                    f"**Difference to previous total:** {result.adjustment:+.2f} {unit}",
                ]
            )
            if result.hours_without_fee:
                lines.append(
                    f"⚠️ **{result.hours_without_fee} Stunden** ohne Tarifzeitraum! "
                    "Schreiben ist blockiert, bis alle Zeiträume abgedeckt sind."
                    if is_de
                    else f"⚠️ **{result.hours_without_fee} hours** without a fee period! "
                    "Writing is blocked until all hours are covered."
                )
            else:
                lines.append(
                    "_Noch nichts geschrieben. Zum Übernehmen „Kosten schreiben“ drücken._"
                    if is_de
                    else "_Nothing written yet. Press 'Write costs' to apply._"
                )
        else:
            title = (
                f"Grundgebühr geschrieben: {self.entry.title}"
                if is_de
                else f"Base Fee Written: {self.entry.title}"
            )
            lines = (
                [
                    f"**Kosten-Entität:** `{result.cost_statistic}`",
                    f"**Geschrieben:** {result.hours} Stunden ({start_str} bis {cutoff_str})",
                    f"**Gesamtkosten:** **{result.cost:.2f} {unit}**",
                    f"**Folgezeilen verschoben um:** {result.adjustment:+.2f} {unit}",
                ]
                if is_de
                else [
                    f"**Cost entity:** `{result.cost_statistic}`",
                    f"**Written:** {result.hours} hours ({start_str} to {cutoff_str})",
                    f"**Total base fee:** **{result.cost:.2f} {unit}**",
                    f"**Subsequent rows shifted by:** {result.adjustment:+.2f} {unit}",
                ]
            )

        persistent_notification.async_create(
            self.hass,
            "\n".join(lines),
            title=title,
            notification_id=f"{DOMAIN}_{self.entry.entry_id}",
        )


type BaseFeeConfigEntry = ConfigEntry[BaseFeeManager]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the domain service."""

    async def handle_run(call: ServiceCall) -> ServiceResponse:
        entry_id: str = call.data[ATTR_CONFIG_ENTRY_ID]
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain != DOMAIN:
            raise ServiceValidationError(f"Unknown config entry '{entry_id}'")
        if entry.state is not ConfigEntryState.LOADED:
            raise ServiceValidationError(f"Config entry '{entry_id}' is not loaded")

        result = await entry.runtime_data.async_run(dry_run=call.data[ATTR_DRY_RUN])
        return result.as_dict()

    if not hass.services.has_service(DOMAIN, SERVICE_RUN):
        async_register_admin_service(
            hass,
            DOMAIN,
            SERVICE_RUN,
            handle_run,
            schema=SERVICE_RUN_SCHEMA,
            supports_response=SupportsResponse.OPTIONAL,
        )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: BaseFeeConfigEntry) -> bool:
    """Set up Energy Base Fee from a config entry."""
    entry.runtime_data = BaseFeeManager(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    async def _check_energy_dashboard(_event: Event | None = None) -> None:
        await _async_remind_if_missing_in_energy_dashboard(hass, entry)

    async def _register_energy_listener(_event: Event | None = None) -> None:
        await _check_energy_dashboard()
        await _async_subscribe_energy_updates(hass, entry, _check_energy_dashboard)

    if hass.is_running:
        hass.async_create_task(_register_energy_listener())
    else:
        entry.async_on_unload(
            hass.bus.async_listen_once(
                EVENT_HOMEASSISTANT_STARTED, _register_energy_listener
            )
        )

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


def _pair_matches(item: object, energy_entity: str, cost_entity: str) -> bool:
    """Return True if a single source/flow dict links both energy and cost entities."""
    return (
        isinstance(item, dict)
        and item.get("stat_energy_from") == energy_entity
        and item.get("stat_cost") == cost_entity
    )


def matching_fixed_costs(
    prefs: dict[str, Any] | None,
    resource: str,
) -> list[dict[str, Any]]:
    """Return native HA ``fixed_costs`` entries matching the given resource."""
    if not isinstance(prefs, dict):
        return []
    return [
        fc
        for fc in (prefs.get("fixed_costs") or [])
        if isinstance(fc, dict) and fc.get("resource") == resource
    ]


def analyze_energy_dashboard_prefs(
    prefs: dict[str, Any] | None,
    energy_entity: str,
    cost_entity: str,
    resource: str,
) -> tuple[bool, bool]:
    """Check Energy Dashboard prefs (v1 `energy_sources` and v2 `sources` / `fixed_costs`).

    Ensures ``energy_entity`` and ``cost_entity`` are paired in the same source/flow
    entry. Returns ``(is_configured, has_native_fixed_cost)``.
    """
    if not isinstance(prefs, dict):
        return False, False

    is_configured = False
    if "sources" in prefs:
        for src in prefs.get("sources") or []:
            if not isinstance(src, dict):
                continue
            src_resource = src.get("resource")
            src_type = src.get("type")
            # Intentionally ignore v2 home consumption virtual sources.
            if src_resource == "electricity" and src_type == "home":
                continue
            if _pair_matches(src, energy_entity, cost_entity):
                is_configured = True
                break
    else:
        for src in prefs.get("energy_sources") or []:
            if not isinstance(src, dict):
                continue
            if _pair_matches(src, energy_entity, cost_entity):
                is_configured = True
                break
            if any(
                _pair_matches(flow, energy_entity, cost_entity)
                for flow in (src.get("flow_from") or [])
            ):
                is_configured = True
                break

    has_native_fixed_cost = bool(matching_fixed_costs(prefs, resource))
    return is_configured, has_native_fixed_cost


async def _async_subscribe_energy_updates(
    hass: HomeAssistant,
    entry: BaseFeeConfigEntry,
    check_coro_fn: Any,
) -> None:
    """Re-run the dashboard check whenever Energy Dashboard preferences change."""
    try:
        from homeassistant.components.energy.data import async_get_manager

        manager = await async_get_manager(hass)
        if not hasattr(manager, "async_listen_updates"):
            return

        domain_data = hass.data.setdefault(DOMAIN, {})
        callbacks: dict[str, Any] = domain_data.setdefault("energy_callbacks", {})
        callbacks[entry.entry_id] = check_coro_fn

        def _remove_callback() -> None:
            callbacks.pop(entry.entry_id, None)

        entry.async_on_unload(_remove_callback)

        if not domain_data.get("energy_listener_registered"):
            async def _on_energy_updated() -> None:
                for cb in list(callbacks.values()):
                    await cb()

            manager.async_listen_updates(_on_energy_updated)
            domain_data["energy_listener_registered"] = True
    except Exception:  # pragma: no cover - defensive against HA internal changes
        _LOGGER.debug("Could not subscribe to Energy Dashboard updates", exc_info=True)


async def _async_inspect_energy_dashboard(
    hass: HomeAssistant,
    energy_entity: str | None,
    cost_entity: str | None,
    resource: str,
) -> tuple[bool, list[dict[str, Any]]] | None:
    """Inspect Energy Dashboard preferences, returning None if unavailable."""
    if not energy_entity or not cost_entity:
        return None
    try:
        from homeassistant.components.energy.data import async_get_manager

        manager = await async_get_manager(hass)
        is_configured, _ = analyze_energy_dashboard_prefs(
            manager.data, energy_entity, cost_entity, resource
        )
        return is_configured, matching_fixed_costs(manager.data, resource)
    except Exception:  # pragma: no cover - defensive against HA internal changes
        _LOGGER.debug("Could not inspect Energy Dashboard preferences", exc_info=True)
        return None


def _fixed_costs_signature(items: list[dict[str, Any]]) -> tuple[tuple[Any, ...], ...]:
    """Build a stable comparable signature for native fixed_costs entries."""
    return tuple(
        (
            fc.get("id"),
            fc.get("name"),
            fc.get("period"),
            fc.get("number_amount"),
            fc.get("entity_amount"),
        )
        for fc in items
    )


async def _async_remind_if_missing_in_energy_dashboard(
    hass: HomeAssistant, entry: BaseFeeConfigEntry
) -> None:
    """Notify if entities are missing in Energy Dashboard or native fixed_costs overlap."""
    registry = er.async_get(hass)
    energy_entity = registry.async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_energy"
    )
    cost_entity = registry.async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_cost"
    )
    resource = entry.data.get(CONF_ENERGY_TYPE, ENERGY_TYPE_ELECTRICITY)
    setup_notif_id = f"{DOMAIN}_setup_{entry.entry_id}"
    dup_notif_id = f"{DOMAIN}_duplicate_fixed_cost_{entry.entry_id}"

    status = await _async_inspect_energy_dashboard(
        hass, energy_entity, cost_entity, resource
    )
    if status is None:
        return

    is_configured, native_fixed_costs = status
    warned_map: dict[str, Any] = hass.data.setdefault(DOMAIN, {}).setdefault(
        "warned_fixed_costs", {}
    )

    if is_configured:
        persistent_notification.async_dismiss(hass, setup_notif_id)
        if native_fixed_costs:
            sig = _fixed_costs_signature(native_fixed_costs)
            if warned_map.get(entry.entry_id) != sig:
                warned_map[entry.entry_id] = sig
                _notify_duplicate_fixed_cost(
                    hass, entry, resource, native_fixed_costs, dup_notif_id
                )
        else:
            warned_map.pop(entry.entry_id, None)
            persistent_notification.async_dismiss(hass, dup_notif_id)
        return

    warned_map.pop(entry.entry_id, None)
    persistent_notification.async_dismiss(hass, dup_notif_id)
    _notify_energy_dashboard_setup(
        hass, entry, energy_entity, cost_entity, setup_notif_id
    )


def _format_native_fixed_cost_line(
    fc: dict[str, Any], currency: str, is_de: bool
) -> str:
    """Format a single native fixed_cost dict for display in the warning."""
    name = str(fc.get("name") or ("Unbenannt" if is_de else "Unnamed"))
    period = str(fc.get("period") or "")
    if is_de:
        period_label = {"day": "Tag", "month": "Monat", "year": "Jahr"}.get(
            period, period
        )
    else:
        period_label = {"day": "day", "month": "month", "year": "year"}.get(
            period, period
        )
    if fc.get("number_amount") is not None:
        amount = f"{float(fc['number_amount']):.2f} {currency}"
    elif fc.get("entity_amount"):
        amount = f"`{fc['entity_amount']}`"
    else:
        amount = "-"
    suffix = f" / {period_label}" if period_label else ""
    return f"- **{name}** ({amount}{suffix})"


def _notify_duplicate_fixed_cost(
    hass: HomeAssistant,
    entry: BaseFeeConfigEntry,
    resource: str,
    native_fixed_costs: list[dict[str, Any]],
    notification_id: str,
) -> None:
    """Warn when native HA fixed_costs also exist for the same resource."""
    is_de = (hass.config.language or "").lower().startswith("de")
    currency = hass.config.currency
    items_md = "\n".join(
        _format_native_fixed_cost_line(fc, currency, is_de) for fc in native_fixed_costs
    )

    if is_de:
        resource_label = {
            ENERGY_TYPE_ELECTRICITY: "Strom",
            "gas": "Gas",
            "water": "Wasser",
            ENERGY_TYPE_HEAT: "Wärme",
        }.get(resource, resource)
        title = f"Hinweis: Native Fixkosten für {resource_label} erkannt ({entry.title})"
        message = "\n".join(
            [
                f"Im Energie-Dashboard sind für **{resource_label}** neben **Energy Base Fee** auch folgende native Home-Assistant-Fixkosten eingerichtet:",
                "",
                items_md,
                "",
                "Falls es sich um **denselben** Grundpreis handelt, wird er doppelt gezählt — prüfe dies ggf. unter [Einstellungen → Dashboards → Energie](/config/energy).",
                "_Handelt es sich bewusst um eine andere Gebühr (z. B. separate Zähler- oder Wallbox-Pauschale), kannst du diesen Hinweis einfach schließen._",
            ]
        )
    else:
        title = f"Notice: Native fixed costs found for {resource} ({entry.title})"
        message = "\n".join(
            [
                f"In addition to **Energy Base Fee**, the following native Home Assistant **Fixed costs** are configured for **{resource}** in the Energy Dashboard:",
                "",
                items_md,
                "",
                "If this is the **same** base fee, it will be counted twice — please check [Settings → Dashboards → Energy](/config/energy).",
                "_If it is intentionally a different fee (e.g. a separate meter or wallbox fee), you can simply dismiss this notice._",
            ]
        )

    persistent_notification.async_create(
        hass,
        message,
        title=title,
        notification_id=notification_id,
    )


def _notify_energy_dashboard_setup(
    hass: HomeAssistant,
    entry: BaseFeeConfigEntry,
    energy_entity: str | None,
    cost_entity: str | None,
    notification_id: str,
) -> None:
    """Show a notification explaining how to add the entities to the Energy Dashboard."""
    energy_type = entry.data.get(CONF_ENERGY_TYPE, ENERGY_TYPE_ELECTRICITY)
    is_de = (hass.config.language or "").lower().startswith("de")

    if is_de:
        section_map = {
            ENERGY_TYPE_ELECTRICITY: ("Strom → Stromnetz", "Aus dem Netz bezogene Energie"),
            "gas": ("Gas → Gasverbrauch", "Gasverbrauch"),
            "water": ("Wasser → Wasserverbrauch", "Wasserverbrauch"),
            ENERGY_TYPE_HEAT: ("Wärme → Wärmeverbrauch", "Wärmeverbrauch"),
        }
        section, source_field = section_map.get(
            energy_type, ("Strom → Stromnetz", "Aus dem Netz bezogene Energie")
        )
        title = f"Nächster Schritt: {entry.title} im Energie-Dashboard hinzufügen"
        message = "\n".join(
            [
                "Die Entitäten sind noch nicht im **Energie-Dashboard** verknüpft, daher wird die Grundgebühr dort aktuell noch nicht berücksichtigt:",
                "",
                f"1. Öffne [Einstellungen → Dashboards → Energie](/config/energy) → **{section}**.",
                f"2. Wähle unter **„{source_field}“**: `{energy_entity or 'sensor.…_energie_0_verbrauch'}`",
                "3. Wähle unter **„Kostenerfassung“** → **„Eine Entität verwenden, die die Gesamtkosten erfasst“**.",
                f"4. Wähle als Kosten-Entität: `{cost_entity or 'sensor.…_grundgebuehr_kosten'}`",
            ]
        )
    else:
        section_map = {
            ENERGY_TYPE_ELECTRICITY: "Electricity grid → Add consumption",
            "gas": "Gas consumption → Add gas source",
            "water": "Water consumption → Add water source",
            ENERGY_TYPE_HEAT: "Heat consumption → Add heat source",
        }
        section = section_map.get(energy_type, "Add consumption")
        title = f"Next step: Add {entry.title} to the Energy Dashboard"
        message = "\n".join(
            [
                "The entities are not yet linked in the **Energy Dashboard**, so the base fee is not included there yet:",
                "",
                f"1. Open [Settings → Dashboards → Energy](/config/energy) → **{section}**.",
                f"2. Select the consumption entity: `{energy_entity or 'sensor.…_energy_0_consumption'}`",
                "3. Under cost tracking, choose **\"Use an entity tracking the total costs\"**.",
                f"4. Select the cost entity: `{cost_entity or 'sensor.…_base_fee_costs'}`",
            ]
        )

    persistent_notification.async_create(
        hass,
        message,
        title=title,
        notification_id=notification_id,
    )


async def _async_update_listener(hass: HomeAssistant, entry: BaseFeeConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: BaseFeeConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
