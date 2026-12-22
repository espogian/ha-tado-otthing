# Setup & Commissioning Guide

This guide covers safe preparation before enabling live control on your heating system.

## 1. OTthing Gateway Preparation

- **Master + Slave mode (with local fallback thermostat):**
  - Wire `Master` to the boiler OpenTherm terminals and `Slave` to the central thermostat.
  - Configure the weather-compensated flow curve directly inside OTthing.
  - Ensure the gateway does **not** forward CH requests directly from the `Slave` thermostat when Home Assistant holds control.
  - Test the hardware bypass: unplug OTthing USB-C power and verify the central thermostat can start and stop the boiler directly.
  - Confirm no stale MQTT `retained` commands remain on the broker (especially for the bypass switch).
- **Master-only mode (no Slave thermostat):**
  - Leave `bypass_switch_entity_id` unset or disable `auto_manage_bypass` in the integration options.
- **DHW verification:** With CH set to `off`, open a hot water tap and verify normal DHW production.

## 2. `tado° X` (Matter) Preparation

- Ensure all TRVs and the optional central thermostat are commissioned into Home Assistant via Matter.
- In the `tado°` app:
  - Set manual control behavior to **until changed by user** so native schedules never overwrite Home Assistant writes.
  - If using a central thermostat to set the general target, place it in its own zone separate from any room TRV while keeping it assigned as the **Zone Controller** for fallback operation.
  - Disable any external cloud offset auto-calibration (such as dynamic cloud offset scripts) while Home Assistant performs local setpoint compensation.

## 3. Pre-Commissioning Dry-Run (24 Hours)

1. Configure `ha-tado-otthing` via the UI.
2. Verify **HA control = OFF** and **Simulation mode = ON**.
3. Turn **HA control = ON** (keeping **Simulation mode = ON**) and observe for 24 hours:
   - Schedule transitions and midnight wrap-around
   - Home Assistant restart persistence and expired override cleanup
   - Compensation bias (`B_i`) and computed setpoints (`C_i`)
   - Watt aggregation, `W_on`/`W_off` hysteresis, `t_on`/`t_off` delays, and waiting-room alerts
   - Zero real writes emitted to Matter or OTthing

## 4. Offline Emergency Fallback & Recovery

Keep a short note near the boiler for emergencies when Home Assistant or the network is down:

1. If Home Assistant is reachable, turn **HA control = OFF**. Otherwise, **unplug the USB-C power cable from OTthing** to engage the hardware bypass relay directly between the thermostat and the boiler.
2. Open the `tado°` app (or use local controls) and select **Resume schedule** to clear any compensated setpoints left behind.

### Returning to Home Assistant Control

1. Confirm MQTT, OTthing, and Matter are healthy and no stale `retained` bypass/CH commands exist.
2. Ensure **Simulation mode** is configured as desired.
3. Turn **HA control = ON**. With `auto_manage_bypass` enabled, the integration discards pre-fault overrides, sends `CH = off`, disables bypass, and realigns all rooms to the active schedule block.
