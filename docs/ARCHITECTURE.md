# Architecture & Development Guide

## Module Layout

```text
custom_components/tado_otthing/
├── __init__.py         # Entry setup/unload & domain services
├── binary_sensor.py    # CH consent, waiting alert, room demand & fallback
├── button.py           # Global and per-room Resume Schedule buttons
├── climate.py          # Central controller climate + per-room virtual climates
├── config_flow.py      # ConfigFlow & OptionsFlow (gateway, rooms, schedule, tuning)
├── const.py            # Shared domain constants and defaults (no HA imports)
├── coordinator.py      # State listeners, debounce timers, Store, safe action dispatcher
├── engine.py           # Pure-Python HeatingEngine (no HA imports)
├── entity.py           # DeviceInfo base classes (Controller + room sub-devices)
├── manifest.json       # Home Assistant integration manifest
├── models.py           # Pure-Python dataclasses & enums (no HA imports)
├── number.py           # Watt thresholds, alert delay, per-room comfort offsets
├── schedule.py         # Pure-Python DST-safe weekly schedule evaluator (no HA imports)
├── sensor.py           # Requested watts, CH status/reason, active slot, diagnostics
├── services.yaml       # Service schemas (resume_schedule, set_schedule)
├── store.py            # Versioned HA Store persistence wrapper
├── strings.json        # English UI strings
├── switch.py           # HA control & Simulation mode switches
└── translations/
    └── en.json         # English translation file (kept identical to strings.json)
```

## Pure-Python Core vs Thin HA Wrapper

- **`models.py`, `schedule.py`, `engine.py`, `const.py`** contain zero `homeassistant` imports. All timestamps are injected explicitly (`now: datetime`, timezone-aware) and all device commands are returned as declarative action dataclasses (`SetTrvState`, `SetCentralThermostatState`, `SetChMode`, `SetBypass`, `ShowNotification`, `DismissNotification`, `EmitEvent`).
- **`coordinator.py`** subscribes to state changes, serializes and coalesces evaluation cycles behind an `asyncio.Lock`, applies per-device debounce (`knob_debounce_s`) and echo/post-wake suppression (`write_echo_grace_s` / `wake_echo_grace_s`), schedules exact `async_call_later` deadlines for schedule transitions and `t_on`/`t_off`/waiting timers, detects stale sensors via device-level `state.last_reported` heartbeats across sibling telemetry entities on the same physical device, persists state via `Store`, and enforces the Safety Gate before calling any Home Assistant service (skipping redundant `set_hvac_mode` calls, executing distinct climate devices concurrently while applying mode → wake settle delay → temperature sequentially per device to avoid Matter/Thread races).

## Device Hierarchy

- **Controller Device:** Central `climate` (with `schedule`, `override`, and `away` presets), `HA control` and `Simulation mode` switches, watt threshold / alert delay / away temperature numbers, global `Resume schedule` button, power/status/schedule/target/waiting sensors, CH consent, waiting alert, and Away mode binary sensors.
- **Room Sub-Devices (`via_device_id`):** One sub-device per configured room linked to the controller's Device Registry ID so each can be assigned to its own Home Assistant Area. Exposes a virtual `climate` entity (showing real room temperature and logical target), comfort offset number, room `Resume schedule` button, heat demand binary sensor, and diagnostic compensation bias / sensor fallback entities.

## Local Development & Testing

```bash
uv venv .venv --python 3.12
uv sync
uv run ruff check .
uv run ruff format --check .
uv run pytest -v
```
