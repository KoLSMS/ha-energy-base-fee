# Changelog

All notable changes to **Energy Base Fee** are documented in this file.

## [1.2.1] - 2027-01-02

### Added
- **Configurable gas unit (`m³` or `kWh`):** Added a `Gas unit` selector (`m³ (Volume)` default or `kWh (Energy)`) during setup and under **Reconfigure** for gas base fees (fixes [#2](https://github.com/KoLSMS/ha-energy-base-fee/issues/2)). When `kWh` is selected, the virtual zero-consumption sensor uses `device_class: energy` and `kWh` so it pairs cleanly alongside existing `kWh` gas meters in the Home Assistant Energy Dashboard without unit warnings.

## [1.2.1b1] - 2027-01-02

### Fixed
- **Gas `kWh` device class:** Use `device_class: energy` (instead of `gas`) when `kWh` is selected for gas base fees so Home Assistant does not raise an "Unexpected unit of measurement" warning in the Energy Dashboard ([#2](https://github.com/KoLSMS/ha-energy-base-fee/issues/2)).

## [1.2.1b0] - 2027-01-02

### Added
- **Configurable gas unit (`m³` or `kWh`):** Added a `Gas unit` selector (`m³ (Volume)` default or `kWh (Energy)`) during setup and under **Reconfigure** for gas base fees (addresses [#2](https://github.com/KoLSMS/ha-energy-base-fee/issues/2)).

## [1.2.0] - 2027-01-01

### Added
- **Home Assistant 2027.1+ Energy Dashboard (`v2`) compatibility:** Dual-schema support for both legacy `v1` (`energy_sources`) and `v2` (`sources` + `fixed_costs`) preferences while preserving `HA 2025.1.0+` compatibility.
- **Heat / District heating (`heat`, `kWh`) support:** Added `heat` as a fourth energy type (`resource: "heat"`), including Energy Dashboard linking checks, setup instructions, and translations.
- **Live Energy Dashboard & duplicate `fixed_costs` checks:** Subscribes to live `EnergyManager` updates cleanly (with proper unload/reload cleanup) and shows a differentiated, dismissable notice listing native `fixed_costs` entries for the same resource.
- **README comparison & timing guide:** Side-by-side comparison between Home Assistant Native Fixed Costs (`2027.1+`) and **Energy Base Fee**, plus `Lump sum` vs. `Pro-rata` timing explanation.
- **Real SQLite Recorder regression suite:** Verified end-to-end against both Home Assistant `2026.12.4` and `2027.1.0b0` on Python `3.14`.

### Fixed
- **Recorder `unit_class` & immediate commit:** Set `unit_class: None` in `_build_cost_metadata` and queue `CommitTask` before `async_block_till_done`.
- **Short-term (`5minute`) statistics & rollover continuity:** Adjust `5minute` rows after cutoff even without hourly rows, preserve `prior_short_term_offset` across hour rollovers, and prevent `SensorStateClass.TOTAL` double-counting.
- **Crash-safe, idempotent recovery & row-by-row verification:** Per-statistic `Store` recovery under an `asyncio.Lock` (surviving restarts, tariff changes, and cutoff rollovers), full window/follow-up verification, and clean abort if referenced short-term rows were purged.

## [1.2.0b6] - 2027-01-01

### Fixed
- **Recorder `unit_class` & immediate commit:** Set `unit_class: None` in `_build_cost_metadata` so creating new currency statistics works on Home Assistant 2026.12+ and 2027.1+, and queue `CommitTask` before `async_block_till_done` so back-to-back reads/runs see committed rows immediately.
- **Short-term (`5minute`) statistics & rollover continuity:** Adjust `5minute` short-term rows after cutoff even when no hourly rows exist yet, preserve `prior_short_term_offset` across hour rollovers, and prevent `SensorStateClass.TOTAL` double-counting on subsequent 5-minute compilations.
- **Crash-safe, idempotent recovery & full verification:** Persist per-statistic baseline recovery state in `Store` under a per-statistic `asyncio.Lock` (surviving restarts, tariff changes, and cutoff rollovers), verify every imported and adjusted row, and abort cleanly before touching the database if referenced short-term rows were purged.

### Added
- **Real SQLite Recorder regression tests:** Added comprehensive tests in `tests/test_recorder_backfill.py` running against an isolated SQLite Home Assistant Recorder (covering `unit_class`, idempotency, 5-minute adjustments, real `StatisticsTask` compilations, partial-failure recovery across restarts/tariff/cutoff changes, purged short-term abort, and concurrency).

## [1.2.0b5] - 2026-12-31

### Improved
- **README consistency:** Updated `README.md` to consistently mention `heat` (`2027.1+`) across Energy Dashboard setup steps, entity descriptions, and explanations, and documented the live Energy Dashboard & duplicate `fixed_costs` checks.

## [1.2.0b4] - 2026-12-31

### Added
- **Heat / District heating (`heat`, `kWh`) support:** Added `heat` as a fourth energy type for Home Assistant 2027.1 (`resource: "heat"`), including Energy Dashboard linking checks, setup instructions, and translations.
- **README comparison & timing guide:** Added a side-by-side comparison table between Home Assistant's native Fixed Costs (2027.1+) and **Energy Base Fee**, and explained the booking timing difference (`Lump sum` vs. `Pro-rata`).

### Improved
- **Differentiated duplicate `fixed_costs` notice:** Now lists the exact native Home Assistant `fixed_costs` entries (name, amount, period) found for that resource, clarifies that distinct legitimate fees can be dismissed, and suppresses repeated notifications unless the `fixed_costs` list for that resource actually changes.

## [1.2.0b3] - 2026-12-30

### Improved
- Register only a single shared `EnergyManager.async_listen_updates` wrapper per Home Assistant instance and remove entry callbacks cleanly from `hass.data` on unload/reload so no stale listeners accumulate.

## [1.2.0b2] - 2026-12-30

### Fixed
- Fixed `EnergyManager.async_listen_updates` subscription: pass an `async def` coroutine function (instead of a sync `@callback`) and do not pass its `None` return value to `entry.async_on_unload(...)`; added an unload deactivation guard and unit test.

## [1.2.0b1] - 2026-12-30

### Improved
- Energy Dashboard linking check now verifies that the `0-consumption` energy sensor and the base fee cost sensor are paired within the **same** source/flow entry (both v1 and v2 schemas).
- Subscribed to live Energy Dashboard preference updates (`async_listen_updates`) so setup and duplicate `fixed_costs` notifications update automatically when the dashboard configuration changes without requiring a restart.

## [1.2.0b0] - 2026-12-30

### Added
- **Home Assistant 2027.1 (`STORAGE_VERSION = 2`) compatibility:** Dual-schema Energy Dashboard adapter supporting both legacy `energy_sources` (`<= 2026.12`) and new `sources` (`>= 2027.1`), intentionally ignoring `heat` and `electricity/home` sources.
- **Duplicate fixed-cost notice:** Warns (in DE & EN) if native Home Assistant `fixed_costs` are also configured for the same resource (`electricity`, `gas`, or `water`), and auto-dismisses once resolved.
- **Unit tests & CI:** Added v1/v2 Energy Dashboard schema tests, updated CI to Python `3.14`, added `HA Beta / pre-release` test job, and added `concurrency` guard in `release.yml`.

## [1.1.7] - 2026-12-20

### Changed
- Aligned the German setup notification and translation wording with the official German Home Assistant Energy Dashboard UI (*Einstellungen → Dashboards → Energie*, *Aus dem Netz bezogene Energie*, *Kostenerfassung → Eine Entität verwenden, die die Gesamtkosten erfasst*).

## [1.1.6] - 2026-12-18

### Security
- Restricted the `energy_base_fee.run` action to administrators via `async_register_admin_service`.

## [1.1.5] - 2026-12-18

### Changed
- Updated `README.md` terminology and installation badges from HACS to **Home Assistant Marketplace** (including `marketplace_repository` redirect and *Settings → Marketplace* instructions).
- Added the GitHub total downloads badge to `README.md`.

## [1.1.4] - 2026-12-16

### Changed
- Updated the `README.md` subtitle and GitHub repository description to reflect daily, monthly, and yearly fixed base fees.

## [1.1.3] - 2026-12-16

### Changed
- Updated `README.md` installation instructions for the official HACS default catalog (removed custom repository step) and documented **Billing cycle** (`Daily` / `Monthly` / `Yearly`) and **Booking mode** (`Pro-rata` / `Lump sum`) under **Configuration** and **How it works**.

## [1.1.2] - 2026-12-15

### Added
- Enabled `zip_release` (`energy_base_fee.zip`) in `hacs.json` and added a GitHub Actions workflow to automatically attach `energy_base_fee.zip` to every release so HACS/Marketplace can track download counts and install faster.

## [1.1.1] - 2026-12-15

### Changed
- Replaced German UI screenshots with English `v1.1.0` screenshots in `docs/screenshots/` and `README.md`.
- Updated `README.md` with a note comparing **Energy Base Fee** to Home Assistant's upcoming native **Fixed costs** feature.

## [1.1.0] - 2026-12-14

### Added
- **Billing cycles per period:** Choose between **Daily**, **Monthly**, and **Yearly** fixed fees per tariff period (DST- and leap-year-aware).
- **Booking modes:** Choose between **Pro-rata hourly** (even distribution) and **Lump sum** (full amount booked at `00:00` at the start of each cycle) during setup or via Configure.
- **Reconfigure flow:** Rename an existing entry or change its energy type and booking mode anytime via **Reconfigure**.
- **Smart period defaults:** Adding a new tariff period automatically suggests the day after the previous closed period.
- **Unit tests & CI:** Added `pytest` unit test suite covering DST transitions, leap years, billing cycles, and lump-sum vs. pro-rata booking.
- **README screenshots:** Added screenshots to `docs/screenshots/` and embedded them in `README.md`.

## [1.0.14] - 2026-12-08

### Added
- Automatically check on every Home Assistant startup whether the entry's energy and cost sensors are linked in the Energy Dashboard; keep showing the setup reminder notification until both are configured, and dismiss it automatically once done.

## [1.0.13] - 2026-12-08

### Changed
- Removed the separate **Backfill start** input field from both the setup flow and the configuration menu — historic calculations now always start directly from the earliest configured fee period.

## [1.0.12] - 2026-12-08

### Changed
- Options flow now returns to the configuration menu after adding, editing, or removing a period or changing the backfill start, with an explicit **Save & close** menu option (matching `ha-energy-cost-backfill`).

## [1.0.11] - 2026-12-08

### Changed
- Removed the **Cutoff** setting and `Backfill cutoff` diagnostic sensor to simplify configuration: historic recalculation and **Write costs** now always calculate from the configured start (or earliest fee period) right up to the current hour.

## [1.0.10] - 2026-12-08

### Fixed
- Localized the period dropdown labels in **Edit fee period** and **Remove fee period** (`fortlaufend` / `Monat` in German, `ongoing` / `month` in English).

## [1.0.9] - 2026-12-08

### Fixed
- Removed misplaced `data_description.end` from the `details` config flow step in translation files so Hassfest validation passes cleanly.

## [1.0.8] - 2026-12-08

### Changed
- Display open-ended fee periods as `<start> – fortlaufend` (German) / `<start> – ongoing` (English) for maximum clarity.

## [1.0.7] - 2026-12-08

### Added
- Added field helper text (`data_description`) below **Valid until (optional)** explaining that leaving it empty keeps the tariff active and ongoing without an end date.

## [1.0.6] - 2026-12-08

### Changed
- Display open-ended fee periods as `ab <date>` (German) / `from <date>` (English) instead of `offen` / `open` so it is immediately clear that the tariff is currently active and ongoing.

## [1.0.5] - 2026-12-08

### Added
- Diagnostic sensors **Backfill start** (`recalculation_start`) and **Backfill cutoff** (`recalculation_end`) on the device page so the effective historic calculation range is visible at a glance.

## [1.0.4] - 2026-12-08

### Fixed
- Do not pre-fill the optional backfill start date with the 1st of the current month during setup (which caused historic calculations to only cover the current month if unchanged).
- When the backfill start date is left empty, automatically start from the earliest configured fee period.

## [1.0.3] - 2026-12-08

### Added
- Clear Energy Dashboard setup reminder in the final config flow step (`period`).
- One-time persistent notification after setup showing the exact created entity IDs and a direct link to Energy Dashboard settings.

## [1.0.2] - 2026-12-08

### Fixed
- Wrapped `get_metadata(..., statistic_ids=...)` in `functools.partial` because `Recorder.async_add_executor_job` does not accept keyword arguments.

## [1.0.1] - 2026-12-08

### Changed
- Split the setup flow into two steps: energy type selection first, followed by a pre-filled name & backfill start date step.
- Auto-filled default name based on the selected energy type (Electricity, Gas, Water) and Home Assistant language.

### Added
- "Back to previous step" toggle switch in the setup flow steps.

## [1.0.0] - 2026-12-08

### Added
- Initial release of **Energy Base Fee** for Home Assistant.
- Virtual 0-consumption energy/gas/water sensor and cumulative monetary base fee cost sensor for the Energy Dashboard.
- Pro-rata hourly base fee booking (DST-aware) with automatic catch-up after restarts.
- Multiple date-range fee periods via UI config and options flow.
- Dry-run preview (`Calculate preview`) and retroactive backfill (`Write costs`) into Home Assistant recorder statistics, plus `energy_base_fee.run` service.
- English and German UI translations.
