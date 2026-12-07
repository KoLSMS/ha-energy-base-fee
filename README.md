# Energy Base Fee for Home Assistant

Include monthly fixed base fees (**Grundgebühr**) for **electricity, gas, and water** directly in the Home Assistant **Energy Dashboard** — both **ongoing (pro-rata hourly)** and **retroactively (backfill)**.

## How it works

1. Creates a virtual **0-consumption energy/gas/water sensor** (`0.0 kWh` / `0.0 m³`) and a **cumulative base fee cost sensor** (`EUR`, `USD`, …).
2. Every hour, the cost sensor automatically adds the exact pro-rata hourly share of your monthly base fee (`monthly_fee / hours_in_month`, DST-aware).
3. In the **Home Assistant Energy Dashboard**, add the virtual 0-consumption sensor as an additional source (Grid consumption, Gas, or Water) and choose **"Use an entity tracking the total costs"** → select the **Base fee costs** sensor.
4. Your existing kWh/m³ price configuration stays completely untouched, while the Energy Dashboard now shows the base fee as a separate line item and includes it in your total energy costs.

## Retroactive Backfill & Tariff Changes

- Configure multiple **fee periods** (valid from / valid until / monthly fee).
- Use **Calculate preview** (`button.…_calculate_preview`) to check the historic calculation without writing anything.
- Use **Write costs** (`button.…_write_costs`) to import hourly historic statistics into the recorder database and shift subsequent rows seamlessly.
