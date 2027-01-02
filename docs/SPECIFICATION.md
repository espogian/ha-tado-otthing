# Functional Specification

This document describes the generic control contract implemented by `ha-tado-otthing`.

## 1. Component Roles

| Component | Responsibility |
| --- | --- |
| **Home Assistant (`tado_otthing`)** | Global weekly schedule, general and per-room overrides, TRV temperature compensation, room heat demand, watt hysteresis, CH consent, waiting alerts, and safety gates. |
| **OTthing Gateway (MQTT)** | Flow temperature curve (configured directly in OTthing), CH enable/disable actuation, telemetry, and optional hardware bypass relay. |
| **Boiler** | Burner modulation, anti-cycling timer, DHW, frost protection, and internal safety limits. |
| **Matter TRVs (`1..N`)** | Local valve actuation and manual relative-delta setpoint input. |
| **Central Thermostat (optional)** | Optional physical input for the general house target (`G`) and temporary `OFF` override. Position-agnostic and excluded from room wattage totals. |
| **External Room Sensors (optional)** | Reference ambient temperature `R_i` per room for accurate compensation and demand evaluation. |

## 2. Global Weekly Schedule

The global schedule consists of one or more `ScheduleEntry` transition blocks:

- `entry_id`: unique identifier
- `days`: weekdays (`0=Monday .. 6=Sunday`)
- `start_time`: local wall-clock time (`HH:MM`)
- `mode`: `heat` (requires `target_temp`) or `off` (`target_temp` is `None`)
- `label`: optional human-readable label (e.g., `Comfort`, `Maintenance`, `Night`)

Each block stays active from its `start_time` until the next transition, handling midnight wrap-around, multi-day gaps, and Daylight Saving Time (DST) transitions. Duplicate `(day, start_time)` entries are rejected.

Built-in presets:
- **Two-slot daily (`two_slot_daily`):** `06:00 HEAT 19.0°C` and `19:30 OFF` every day.
- **Weekday / Weekend (`weekday_weekend`):** Morning, away, evening, and night blocks for weekdays, plus comfort and night blocks for weekends.

## 3. Overrides and Priority

- **General override:** Set from the central `climate` entity or the optional central thermostat. Applies until the next schedule transition without altering stored schedule blocks. Does not overwrite active per-room overrides.
- **Central thermostat physical `off`:** Treated as a temporary general `OFF` override until the next schedule transition.
- **Per-room override:** Set from a room's virtual `climate` entity or by manually turning the TRV knob. Takes priority over subsequent general target changes.
- **Relative-delta TRV knobs:** When a user turns a TRV knob by `diff = observed - last_sent` where `|diff| >= 0.4°C`, the logical room target shifts by `diff` (clamped to `[5.0, 25.0]°C`) and `last_sent` is updated to `observed` **without writing back to the TRV**, preventing display bounce and loops.
- **User-off TRVs:** A TRV manually switched to `off` is respected (`0 W`, never forced back to `heat`) until turned back on or **Resume schedule** is pressed.
- **Expiration & restart:** All overrides store an absolute `expires_at` timestamp (the next schedule transition). On restart, overrides with `expires_at > now` are restored; expired ones are discarded. Every schedule transition expires all overrides, even when adjacent blocks share the same temperature.

## 3.1 Presence & Away Mode

- **Automatic activation:** When an optional presence entity (`zone`, `binary_sensor`, `input_boolean`, or `person`) reports nobody home continuously for `away_delay_minutes` (default `15 min`), Away mode activates and clears active room/general overrides.
- **Manual activation:** Selecting the `away` preset on the central `climate` entity activates Away mode immediately even without a presence sensor.
- **Behavior:** Configurable between `off` (suspends heating and turns TRVs `off`) and `eco` (maintains `away_temperature`, default `16.0°C`, across all rooms and across schedule transitions).
- **Remote pre-heating override:** Any manual heating action while Away is active or pending (setting `schedule` preset, pressing **Resume schedule**, turning central climate `heat`, or setting a `HEAT` temperature override) cancels Away mode and keeps auto-away suspended until someone returns home (or the user re-selects the `away` preset).
- **Visibility:** Exposed via the `away` preset on the central `climate` entity, the `Away mode` binary sensor, the `Away temperature` number entity, and the `tado_otthing_away_changed` Home Assistant bus event.

## 4. Temperature Compensation

For each room in `heat` mode with an external sensor:

```text
B_i = clamp(V_i - S_i, -2.0, +6.0)                                    # V_i = TRV reading, S_i = external sensor
C_i = clamp(ceil_0.5(T_i + B_i + trv_heating_boost), 5.0, 30.0)       # When demand ON (default boost = 0.0°C)
C_i = clamp(floor_0.5(T_i + B_i - trv_idle_setback), 5.0, 30.0)       # When demand OFF and trv_idle_setback > 0
C_i = clamp(round_0.5(T_i + B_i), 5.0, 30.0)                          # When demand OFF and trv_idle_setback == 0
```

- Room heat demand is evaluated before rounding `C_i` so that when a room is actively demanding heat (even with a tight `demand_on_delta` such as `0.1°C`), `C_i` adds the optional configurable `trv_heating_boost` (default `0.0°C`, configurable in **Advanced tuning**) and rounds up to the next `0.5°C` step (`ceil_0.5`) so proportional TRVs open cleanly instead of throttling near `V_i`. When a room is idle, an optional `trv_idle_setback` (default `0.0°C`, rounded down via `floor_0.5`) pulls `C_i` cleanly below `V_i` so proportional/PI TRVs close to `0%` instead of leaking heat while other rooms run the boiler.
- Writes are sent when `last_sent` is unset, mode changes, or `|C_i - last_sent| >= 0.5°C`. In live mode, periodic compensation ticks also reconcile against the observed TRV target temperature (`|C_i - trv_target| >= 0.5°C`) outside `write_echo_grace_s` and when no manual knob debounce is pending, automatically recovering from dropped Matter commands. Additionally, after waking a TRV from `off` to `heat`, a dedicated post-wake grace window (`wake_echo_grace_s`, default `45 s`) suppresses false manual knob overrides and schedules a single automatic reconciliation if the TRV snaps back to a stale setpoint.
- Compensation runs on target changes, `heat_demand` transitions (except the immediate follow-up cycle after a manual TRV knob rotation so the physical display never bounces), sensor fallback transitions, periodically every `compensation_interval_s` (default `900 s`), and reactively while a room is demanding heat whenever rapid radiator warm-up pushes `C_i` upward by at least `reactive_bias_delta` (default `1.0°C`) above `last_sent` after `reactive_bias_cooldown_s` (default `180 s`).
- If an external sensor is unavailable or stale beyond `sensor_stale_timeout_s` (default `14400 s` / 4 h; set to `0` to disable staleness checks and rely solely on Home Assistant availability), the engine falls back to `B_i = 0.0` using the TRV temperature and emits a notification (distinguishing `unavailable` vs `stale` with elapsed age) and `tado_otthing_sensor_fallback` event (including `reason`). During `startup_grace_s` (default `60 s`), fallback notifications, demand latching, and `B_i = 0.0` TRV writes are deferred so slow-starting Zigbee/MQTT sensors do not falsely trigger `Heating` at boot; once the sensor reports (or the grace period expires), normal evaluation and TRV sync resume immediately. In Home Assistant, staleness checks use the freshest `last_reported` timestamp across the sensor and any available sibling `sensor`/`binary_sensor` entities on the same physical device (including source entities of helper/group sensors) so battery-powered multi-sensors remain healthy when temperature is steady.

## 5. Heat Demand and CH Consent

- **Room demand hysteresis** (configurable via **Advanced tuning** options, `demand_on_delta > demand_off_delta`):
  - `ON` when TRV is available, active mode is `heat`, TRV is not turned off by the user, and `round(T_i - R_i, 4) >= demand_on_delta` (default `0.3°C`).
  - `OFF` when `round(T_i - R_i, 4) <= demand_off_delta` (default `0.0°C`), or effective mode is `off`, or TRV is unavailable / user-off.
  - Otherwise keeps previous state.
- **Requested power (`W_tot`):** Sum of `nominal_watts` of all rooms with demand `ON`.
- **CH consent transitions:**
  - **Immediate `off`:** When `W_tot == 0`, heating is turned `off`, a gateway fault is active, or all TRVs are unavailable.
  - **Delayed enable (`auto` / configured mode):** When `W_tot > W_on` continuously for `ch_on_delay_s` (default `120 s`).
  - **Delayed disable (`off`):** When `0 < W_tot <= W_off` continuously for `ch_off_delay_s` (default `120 s`).
  - **Hysteresis band (`W_off < W_tot <= W_on`):** Retains previous CH state.

## 6. Waiting-Room Alert

When `HA control` is `ON`, no fault is active, CH is `OFF`, and `0 < W_tot <= W_on` continuously for `waiting_alert_minutes` (default `45 min`), the integration:

- Creates/updates a single persistent notification with waiting rooms, duration, temperatures, and `W_tot / W_on`.
- Fires a `tado_otthing_waiting_alert` event on the Home Assistant event bus.
- Never forces CH on due to waiting time.
- Automatically dismisses the notification when CH starts or demand ends.

## 7. Safety Gate and Bypass Transitions

- **Fresh-install defaults:** `HA control = OFF`, `Simulation mode = ON`, `auto_manage_bypass = True`.
- When **`Simulation mode = ON`**, zero real write commands are sent to Matter devices or OTthing; intended commands are recorded as `[DRY-RUN]` entries and exposed as diagnostic attributes.
- Turning the central logical **`climate`** entity `off` suspends heating across all rooms (`0 W`, `CH = off`, and every TRV switched `off` — including rooms with active per-room overrides, which remain suspended until heating is turned back `on` or expire at the next schedule transition) **without** toggling the OTthing bypass switch.
- Toggling **`HA control`** (when `Simulation mode = OFF` and `auto_manage_bypass = True` with a configured bypass switch):
  - **`ON → OFF`:** Sends `CH = off`, then `bypass = ON` (hands the OpenTherm bus back to the local thermostat), then blocks all further writes.
  - **`OFF → ON`:** Clears pre-existing overrides, sends `CH = off`, then `bypass = OFF` (reclaims the bus for Home Assistant), then realigns devices to the active schedule.
