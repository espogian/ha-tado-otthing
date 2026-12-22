# AGENTS.md

Guidelines for developing `ha-tado-otthing`, a local-only, HACS-compatible Home Assistant custom integration (`custom_components/tado_otthing/`) for centralized heating control with `tado° X` (Matter) devices, external room sensors, and an OTthing OpenTherm gateway.

## Privacy & Public Repository Hygiene

This is a **public repository**. **Never commit:**

- Credentials, access tokens, API keys, `.env` files, or private certificates
- Local IP addresses, hostnames, MAC addresses, or network topology details
- Real device serial numbers, real Home Assistant `entity_id`s, or personal logs
- Private home layouts, radiator inventories, boiler service notes, or user-specific configs

Always use synthetic, generic names (e.g., `room_a`, `climate.living_room_trv`, `sensor.living_room_temp`) in code, tests, fixtures, and documentation.

## Documentation

Keep this file concise. Extended functional specs, architecture details, and setup guides belong in `docs/` and should be read on demand rather than duplicated here.

## Architecture & Safety Invariants

- **Pure-Python engine:** Keep scheduling, overrides, relative-delta handling, temperature compensation, heat demand, watt hysteresis, and waiting-room logic in a pure-Python core (`engine.py`) with **no Home Assistant imports** so it can be thoroughly unit-tested offline.
- **Thin HA wrapper:** Use stable, public Home Assistant APIs (`ConfigEntry`, `ConfigFlow`/`OptionsFlow`, `Store`, standard entity platforms) and target HACS compatibility. Keep integration code fully async-safe (no blocking I/O on the event loop).
- **Generic configuration:** Never hardcode rooms, wattages, thresholds, or entity IDs. Everything must be configurable via UI (Config Flow / Options Flow or runtime helper entities).
- **Local-only scope:** Do not add cloud dependencies. Control only the OTthing CH enable/disable state and bypass switch — never compute flow curves, burner modulation, or DHW commands.
- **Safety gate:** When HA control is `OFF` or simulation/dry-run mode is `ON`, **never** send real write commands to Matter devices or OTthing.

## Code Quality & Workflow

- Use Python type hints throughout and keep modules small and focused.
- Before considering a change done, run `ruff` (lint/format) and `pytest` (unit tests) and ensure both pass.
- Update `docs/` when changing functional behavior or configuration contracts.
- Never run `git commit` or `git push` unless explicitly requested.
