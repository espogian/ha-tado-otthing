# ha-tado-otthing

Local-only, HACS-compatible Home Assistant custom integration for centralized heating control with `tado° X` (Matter) TRVs, optional external room temperature sensors, an optional central thermostat, and an OTthing OpenTherm gateway.

## Features

- **100% local control:** No cloud dependencies. Home Assistant orchestrates scheduling, overrides, local TRV temperature compensation, and OpenTherm central heating (CH) consent; OTthing handles weather-compensated flow curves; the boiler handles burner modulation, anti-cycling, and DHW.
- **Room-count & position agnostic:** Configure `1..N` rooms via UI with custom names, TRVs, optional external temperature sensors, and nominal radiator wattages. The optional central thermostat can be placed anywhere.
- **Flexible weekly global schedule:** Define any number of weekly transition blocks (`HEAT` with a target temperature, or `OFF`), supporting midnight wrap-around, weekday/weekend profiles, and DST transitions. A daily two-slot preset is included.
- **Presence & Away mode:** Optionally track a Home Assistant `zone`, `binary_sensor`, `input_boolean`, or `person` entity to turn heating `OFF` or hold an Eco temperature when nobody is home (with configurable delay, manual `away` preset, and remote pre-heating override that stays active until someone returns home).
- **Relative-delta TRV knobs:** Manual rotations on a TRV adjust the logical room target by the relative delta without rewriting the physical display (preventing bounce and feedback loops).
- **Local temperature compensation:** Compensates for radiator heat-up on TRV readings using external room sensors (`B = clamp(V - S, -2, +6)`), with automatic fallback to `B = 0` when a sensor is unavailable or stale.
- **Watt-based CH hysteresis & waiting alert:** Enables central heating only when active heat demand exceeds a configurable start threshold (`W_on`) for a delay (`t_on`), holds through the hysteresis band, revokes immediately on zero demand or faults, and notifies when rooms wait below `W_on` without forcing a start.
- **Safe defaults & hardware bypass handoff:** Starts with `HA control = OFF` and `Simulation mode = ON`. Optionally manages the OTthing bypass switch cleanly when toggling `HA control`.
- **Testable pure-Python core:** All control logic lives in `models.py`, `schedule.py`, and `engine.py` with zero Home Assistant imports.

## Installation

### HACS (recommended)

1. Open **HACS → Integrations → ⋮ → Custom repositories**.
2. Add `https://github.com/espogian/ha-tado-otthing` as an **Integration**.
3. Install **Tado OTthing Heating Controller** and restart Home Assistant.

### Manual

Copy `custom_components/tado_otthing` into your Home Assistant `config/custom_components/` directory and restart Home Assistant.

## Quickstart (Safe Dry-Run)

1. Go to **Settings → Devices & services → Add integration → Tado OTthing Heating Controller**.
2. Select your OTthing CH `climate` entity, optional bypass `switch`, optional fault/flame `binary_sensor`s, optional central thermostat, and initial schedule preset.
3. Add each room (name, TRV `climate` entity, optional external temperature `sensor`, nominal radiator wattage in `W`).
4. Confirm the defaults on the controller device:
   - **HA control:** `OFF`
   - **Simulation mode:** `ON`
5. Turn **HA control** `ON` while keeping **Simulation mode** `ON` to observe computed targets, watt totals, CH status, and `[DRY-RUN]` log entries without sending any commands to Matter or OTthing.

## Documentation

- [Functional Specification](docs/SPECIFICATION.md)
- [Architecture & Development Guide](docs/ARCHITECTURE.md)
- [Hardware & Home Assistant Setup Guide](docs/SETUP_GUIDE.md)
- [Dashboard Example (Lovelace YAML)](docs/DASHBOARD_EXAMPLE.md)

## License

MIT License — see [LICENSE](LICENSE).
