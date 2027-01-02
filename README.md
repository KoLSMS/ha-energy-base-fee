<p align="center">
  <img src="custom_components/energy_base_fee/brand/icon.png" alt="Energy Base Fee" width="128" />
</p>

<h1 align="center">Energy Base Fee for Home Assistant</h1>

<p align="center">
  <a href="https://www.home-assistant.io/"><img src="https://img.shields.io/badge/Home%20Assistant-Marketplace-41BDF5.svg" alt="Marketplace" /></a>
  <a href="https://github.com/KoLSMS/ha-energy-base-fee/actions/workflows/validate.yml"><img src="https://github.com/KoLSMS/ha-energy-base-fee/actions/workflows/validate.yml/badge.svg" alt="Validate" /></a>
  <a href="https://github.com/KoLSMS/ha-energy-base-fee/releases"><img src="https://img.shields.io/github/downloads/KoLSMS/ha-energy-base-fee/total.svg" alt="Downloads" /></a>
  <a href="https://ko-fi.com/kolsms"><img src="https://img.shields.io/badge/Buy%20me%20a%20coffee-Ko--fi-FF5E5B.svg?logo=ko-fi&logoColor=white" alt="Buy me a coffee" /></a>
</p>

<p align="center">
  Include fixed base fees (daily, monthly, or yearly) for <strong>electricity, gas, water, and heat</strong> directly in the Home Assistant <strong>energy dashboard</strong> — both <strong>ongoing</strong> and <strong>retroactively (backfill)</strong>.
</p>

> [!NOTE]
> **Inspiration & Special Thanks:**  
> Just like [Energy Cost Backfill & Fix](https://github.com/KoLSMS/ha-energy-cost-backfill), this integration was inspired by [simon42](https://www.youtube.com/@simon42). Watching his Home Assistant videos over the years sparked the motivation to build clean, UI-based solutions for the Energy Dashboard — first for historic kWh/m³ costs, and now for fixed base fees as well. Thank you for all the incredible Home Assistant content!

## Why?

Home Assistant's Energy Dashboard has historically calculated energy costs solely from consumption (`kWh` or `m³`) multiplied by a unit price. Even with Home Assistant's native **Fixed costs** feature (`2027.1+`, which books a lump sum once at the start of each period from the time you set it up), there is still no built-in way to **backfill historic months**, **recalculate past tariff changes**, or **distribute fees evenly (pro-rata)** across days and hours.

**Energy Base Fee** closes this gap without touching your existing kWh/m³ price configuration:

- **Your existing meter & kWh/m³ prices stay untouched.**
- **The base fee appears as its own line item** in the Energy Dashboard and is automatically included in your total energy costs.

> [!NOTE]
> **Home Assistant Native Fixed Costs (2027.1+) vs. Energy Base Fee**
>
> | Feature | HA Native Fixed Costs | Energy Base Fee |
> |---|---|---|
> | Ongoing lump-sum fee (daily / monthly / yearly) | ✅ | ✅ (`Lump sum` mode) |
> | **Pro-rata hourly distribution** (no spike on the 1st) | ❌ | ✅ (`Pro-rata` mode) |
> | **Retroactive backfill** for past months / years | ❌ | ✅ |
> | **Tariff history** (multiple date ranges & corrections) | ❌ | ✅ |
> | Electricity, Gas, Water & Heat (`2027.1+`) | ✅ | ✅ (`HA 2025.1.0+`) |
>
> **How booking timing differs:** Home Assistant's native Fixed Costs (like our `Lump sum` mode) book the entire period fee at once at `00:00` on day 1 of each cycle — which creates a visible cost spike on the 1st of the month in daily and weekly views. Our default **Pro-rata hourly** mode distributes the fee evenly across every hour of the day/month/year so daily and weekly charts stay smooth.  
> **Avoid double counting:** Do not configure the *same* base fee in both HA's native Fixed Costs and Energy Base Fee at the same time (Energy Base Fee will show a helpful notice if it detects native `fixed_costs` for the same resource).

## Features

- **Flexible billing cycles:** Configure **daily**, **monthly**, or **yearly** fixed fees per tariff period.
- **Two booking modes:** Choose between **pro-rata hourly** (evenly distributed across every hour of the day/month/year, DST- and leap-year-aware) or **lump sum** (booked at `00:00` on the 1st of the cycle).
- **Supports electricity, gas, water, and heat:** Choose `electricity` (`kWh`), `gas` (`m³` or `kWh`), `water` (`m³`), or `heat` (`kWh`, HA `2027.1+`) during setup — and rename or adjust via **Reconfigure** anytime.
- **Multiple fee periods:** Define as many date-range tariffs as you need (e.g. old contract in 2025, new contract in 2026) with smart start-date suggestions.
- **Retroactive backfill:** Calculate a safe dry-run preview first, then write historic hourly base fee statistics into the recorder database up to the current hour — with row-by-row verification, crash-safe recovery, and live cost sensor sync.
- **Live Energy Dashboard & duplicate-fee checks:** Automatically checks on startup and on live dashboard changes whether both sensors are paired in the Energy Dashboard, and shows a dismissable notice listing any native Home Assistant `fixed_costs` configured for the same resource.
- **English & German UI:** Automatically uses German when Home Assistant is set to German, and English for all other languages.

## Screenshots

<table>
  <tr>
    <td align="center"><strong>1. Configure menu</strong></td>
    <td align="center"><strong>2. Fee period</strong></td>
    <td align="center"><strong>3. Device diagnostics</strong></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/configure-menu.png" alt="Configure menu" width="260" /></td>
    <td><img src="docs/screenshots/add-period.png" alt="Add fee period" width="260" /></td>
    <td><img src="docs/screenshots/device-diagnostics.png" alt="Device diagnostics" width="260" /></td>
  </tr>
</table>

> [!IMPORTANT]
> **How it appears in the Energy Dashboard**
> Because the Energy Dashboard requires every cost statistic to be linked to an electricity/gas/water/heat source, this integration creates a virtual **0-consumption** source (`0.0 kWh` / `0.0 m³`) alongside the cumulative **Base fee costs** sensor. You add both as a separate entry in the Energy Dashboard so your consumption totals remain accurate while the fixed costs are added to your total bill.

## How it works

1. Creates a virtual electricity/gas/water/heat sensor that stays at `0.0` (`kWh` or `m³`) and a cumulative monetary cost sensor (`EUR`, `USD`, …).
2. Every hour at `:00:05`, the cost sensor updates automatically — either adding the exact pro-rata hourly share or booking the lump sum at the start of each cycle (`daily`, `monthly`, or `yearly`).
3. When backfilling historic periods, it computes the hourly running total from the earliest configured fee period up to the current full hour and imports the statistics into the recorder database.
4. The live cost sensor is automatically synced to that exact total so ongoing hourly updates continue seamlessly.

## Installation

### Home Assistant Marketplace (recommended)

[![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=KoLSMS&repository=ha-energy-base-fee&category=integration)

1. Go to *Settings → Marketplace*, search for **Energy Base Fee** (it is part of the official catalog), and install it — or click the button above.
2. Restart Home Assistant.

### Manual

Copy `custom_components/energy_base_fee` to `/config/custom_components/` and restart Home Assistant.

## Configuration

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=energy_base_fee)

*Settings → Devices & services → Add integration → Energy Base Fee*

1. **Energy type:** Choose `Electricity (kWh)`, `Gas (m³ / kWh)`, `Water (m³)`, or `Heat / District heating (kWh)`.
2. **Name, gas unit & booking mode:** Adjust the pre-filled name if needed, choose `m³` or `kWh` (for gas — tip: match your existing gas meter's unit in the Energy Dashboard), and choose between **Pro-rata hourly** and **Lump sum** (can also be changed later via **Configure** or **Reconfigure**).
3. **Fee periods:** Choose the **Billing cycle** (`Daily`, `Monthly`, or `Yearly`), enter the base fee with "valid from" and an optional "valid until" (leave empty for an ongoing tariff). You can add, edit, or remove periods anytime via **Configure**.
4. **Add to Energy Dashboard:**
   - Go to *Settings → Dashboards → Energy*.
   - Under *Electricity grid* / *Gas consumption* / *Water consumption* / *Heat* (`2027.1+`), click *Add consumption*.
   - Select the new **`… Energy (0-consumption)`** sensor.
   - Choose **"Use an entity tracking the total costs"** and select the **`… Base fee costs`** sensor.

## Usage

| Entity | Purpose |
|---|---|
| `sensor.…_energy_0_consumption` | Virtual `0.0` electricity/gas/water/heat source for the Energy Dashboard. |
| `sensor.…_base_fee_costs` | Cumulative base fee cost sensor (select under *total costs* in the Energy Dashboard). |
| `sensor.…_current_tariff_fee` | Diagnostic sensor showing the currently active base fee. |
| `button.…_calculate_preview` | Dry-run preview of historic base fee costs (writes nothing). |
| `button.…_write_costs` | Writes historic base fee statistics to the recorder database. |
| `sensor.…_calculated_historic_costs` | Result of the last preview/write run, with details as attributes. |
| `sensor.…_backfill_start` | Diagnostic sensor showing the effective backfill start date. |
| `sensor.…_fee_periods` | Diagnostic sensor listing all configured fee periods. |

There is also the admin-only action `energy_base_fee.run` (with `dry_run: true/false` and response data).

> [!CAUTION]
> Backfilling modifies long-term statistics in the recorder database. **Create a backup first** and check the preview before pressing **Write costs**.

## Limitations

- **Separate line item in the Energy Dashboard:** Appears as a `0 kWh` / `0 m³` entry alongside your actual meter so your existing unit-price setup does not need to be replaced.

## Support

If this integration helps you track your true energy costs in Home Assistant and you'd like to buy me a coffee:

[![ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/kolsms)

## License

[MIT](LICENSE)
