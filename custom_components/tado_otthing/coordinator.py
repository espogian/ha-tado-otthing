"""Coordinator bridging Home Assistant events and the pure-Python HeatingEngine."""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    EVENT_HOMEASSISTANT_STARTED,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import Event, HomeAssistant, State, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.util import dt as dt_util

from .const import (
    CONF_AUTO_MANAGE_BYPASS,
    CONF_AWAY_DELAY_MINUTES,
    CONF_AWAY_MODE,
    CONF_AWAY_TEMPERATURE,
    CONF_BYPASS_SWITCH,
    CONF_CENTRAL_THERMOSTAT,
    CONF_CH_CLIMATE,
    CONF_FAULT_SENSOR,
    CONF_FLAME_SENSOR,
    CONF_INITIAL_SCHEDULE,
    CONF_NAME,
    CONF_NOMINAL_WATTS,
    CONF_PRESENCE_ENTITY,
    CONF_ROOM_ID,
    CONF_ROOM_NAME,
    CONF_ROOMS,
    CONF_SCHEDULE_PRESET,
    CONF_SENSOR_ENTITY,
    CONF_TRV_ENTITY,
    CONF_TUNING,
    DEFAULT_AWAY_DELAY_MINUTES,
    DEFAULT_AWAY_MODE,
    DEFAULT_AWAY_TEMPERATURE,
    DEFAULT_BIAS_MAX,
    DEFAULT_BIAS_MIN,
    DEFAULT_CH_ENABLE_HVAC_MODE,
    DEFAULT_CH_OFF_DELAY_S,
    DEFAULT_CH_ON_DELAY_S,
    DEFAULT_COMPENSATION_INTERVAL_S,
    DEFAULT_DEMAND_OFF_DELTA,
    DEFAULT_DEMAND_ON_DELTA,
    DEFAULT_KNOB_DEBOUNCE_S,
    DEFAULT_KNOB_DELTA_THRESHOLD,
    DEFAULT_NAME,
    DEFAULT_REACTIVE_BIAS_COOLDOWN_S,
    DEFAULT_REACTIVE_BIAS_DELTA,
    DEFAULT_SENSOR_STALE_TIMEOUT_S,
    DEFAULT_STARTUP_GRACE_S,
    DEFAULT_TARGET_MAX,
    DEFAULT_TARGET_MIN,
    DEFAULT_TRV_HEATING_BOOST,
    DEFAULT_TRV_IDLE_SETBACK,
    DEFAULT_TRV_MAX,
    DEFAULT_TRV_MIN,
    DEFAULT_W_OFF,
    DEFAULT_W_ON,
    DEFAULT_WAITING_ALERT_MINUTES,
    DEFAULT_WAKE_ECHO_GRACE_S,
    DEFAULT_WRITE_DEADBAND,
    DEFAULT_WRITE_ECHO_GRACE_S,
    DOMAIN,
    PRESET_WEEKDAY_WEEKEND,
)
from .engine import HeatingEngine
from .models import (
    AwayMode,
    DismissNotification,
    EmitEvent,
    EngineAction,
    EngineSnapshot,
    GatewayConfig,
    GatewayObservation,
    RoomConfig,
    RoomObservation,
    RuntimeParams,
    ScheduleEntry,
    ScheduleMode,
    SetBypass,
    SetCentralThermostatState,
    SetChMode,
    SetTrvState,
    ShowNotification,
    TuningConfig,
)
from .schedule import default_two_slot_schedule, validate_schedule, weekday_weekend_preset
from .store import TadoOTthingStore

_LOGGER = logging.getLogger(__name__)
CLIMATE_WRITE_TIMEOUT_S = 15.0
CLIMATE_WAKE_SETTLE_DELAY_S = 1.0
WAKE_RECONCILE_DELAY_S = 2.0
_HEARTBEAT_DOMAINS = frozenset({"sensor", "binary_sensor"})


def _state_last_reported(state: State | None) -> datetime | None:
    if state is None:
        return None
    return getattr(state, "last_reported", None) or state.last_updated


def _parse_float(value: Any) -> float | None:
    if value is None or value in (STATE_UNAVAILABLE, STATE_UNKNOWN):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _is_available(state: State | None) -> bool:
    return state is not None and state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)


def _parse_presence_home(state: State | None) -> bool | None:
    if not _is_available(state) or state is None:
        return None
    if state.domain in ("person", "device_tracker"):
        return state.state == "home"
    if state.domain in ("binary_sensor", "input_boolean", "switch"):
        if state.state == STATE_ON:
            return True
        if state.state == STATE_OFF:
            return False
        return None
    numeric = _parse_float(state.state)
    if numeric is not None:
        return numeric > 0
    return None


def build_gateway_config(config: dict[str, Any]) -> GatewayConfig:
    """Build GatewayConfig from merged config entry data and options."""
    raw_away_mode = str(config.get(CONF_AWAY_MODE, DEFAULT_AWAY_MODE))
    try:
        away_mode = AwayMode(raw_away_mode)
    except ValueError:
        away_mode = AwayMode.OFF
    return GatewayConfig(
        ch_climate_entity_id=str(config[CONF_CH_CLIMATE]),
        bypass_switch_entity_id=config.get(CONF_BYPASS_SWITCH) or None,
        fault_binary_sensor_entity_id=config.get(CONF_FAULT_SENSOR) or None,
        flame_binary_sensor_entity_id=config.get(CONF_FLAME_SENSOR) or None,
        central_thermostat_entity_id=config.get(CONF_CENTRAL_THERMOSTAT) or None,
        auto_manage_bypass=bool(config.get(CONF_AUTO_MANAGE_BYPASS, True)),
        presence_entity_id=config.get(CONF_PRESENCE_ENTITY) or None,
        away_mode=away_mode,
        away_delay_minutes=max(
            0, int(config.get(CONF_AWAY_DELAY_MINUTES, DEFAULT_AWAY_DELAY_MINUTES))
        ),
    )


def build_room_configs(config: dict[str, Any]) -> list[RoomConfig]:
    """Build RoomConfig list from merged config entry data and options."""
    rooms: list[RoomConfig] = []
    for raw in config.get(CONF_ROOMS, []):
        rooms.append(
            RoomConfig(
                room_id=str(raw[CONF_ROOM_ID]),
                name=str(raw[CONF_ROOM_NAME]),
                trv_entity_id=str(raw[CONF_TRV_ENTITY]),
                sensor_entity_id=raw.get(CONF_SENSOR_ENTITY) or None,
                nominal_watts=float(raw[CONF_NOMINAL_WATTS]),
            )
        )
    return rooms


def build_tuning_config(config: dict[str, Any]) -> TuningConfig:
    """Build TuningConfig from merged config entry data and options."""
    raw = config.get(CONF_TUNING, {})
    return TuningConfig(
        compensation_interval_s=int(
            raw.get("compensation_interval_s", DEFAULT_COMPENSATION_INTERVAL_S)
        ),
        knob_debounce_s=int(raw.get("knob_debounce_s", DEFAULT_KNOB_DEBOUNCE_S)),
        write_echo_grace_s=int(raw.get("write_echo_grace_s", DEFAULT_WRITE_ECHO_GRACE_S)),
        wake_echo_grace_s=int(raw.get("wake_echo_grace_s", DEFAULT_WAKE_ECHO_GRACE_S)),
        knob_delta_threshold=float(raw.get("knob_delta_threshold", DEFAULT_KNOB_DELTA_THRESHOLD)),
        write_deadband=float(raw.get("write_deadband", DEFAULT_WRITE_DEADBAND)),
        reactive_bias_delta=max(
            0.0, float(raw.get("reactive_bias_delta", DEFAULT_REACTIVE_BIAS_DELTA))
        ),
        reactive_bias_cooldown_s=max(
            0, int(raw.get("reactive_bias_cooldown_s", DEFAULT_REACTIVE_BIAS_COOLDOWN_S))
        ),
        bias_min=float(raw.get("bias_min", DEFAULT_BIAS_MIN)),
        bias_max=float(raw.get("bias_max", DEFAULT_BIAS_MAX)),
        target_min=float(raw.get("target_min", DEFAULT_TARGET_MIN)),
        target_max=float(raw.get("target_max", DEFAULT_TARGET_MAX)),
        trv_min=float(raw.get("trv_min", DEFAULT_TRV_MIN)),
        trv_max=float(raw.get("trv_max", DEFAULT_TRV_MAX)),
        demand_on_delta=float(raw.get("demand_on_delta", DEFAULT_DEMAND_ON_DELTA)),
        demand_off_delta=float(raw.get("demand_off_delta", DEFAULT_DEMAND_OFF_DELTA)),
        trv_heating_boost=max(0.0, float(raw.get("trv_heating_boost", DEFAULT_TRV_HEATING_BOOST))),
        trv_idle_setback=max(0.0, float(raw.get("trv_idle_setback", DEFAULT_TRV_IDLE_SETBACK))),
        ch_on_delay_s=int(raw.get("ch_on_delay_s", DEFAULT_CH_ON_DELAY_S)),
        ch_off_delay_s=int(raw.get("ch_off_delay_s", DEFAULT_CH_OFF_DELAY_S)),
        sensor_stale_timeout_s=int(
            raw.get("sensor_stale_timeout_s", DEFAULT_SENSOR_STALE_TIMEOUT_S)
        ),
        startup_grace_s=int(raw.get("startup_grace_s", DEFAULT_STARTUP_GRACE_S)),
        ch_enable_hvac_mode=str(raw.get("ch_enable_hvac_mode", DEFAULT_CH_ENABLE_HVAC_MODE)),
    )


def build_initial_schedule(config: dict[str, Any]) -> list[ScheduleEntry]:
    """Build initial schedule from explicit entries or selected preset."""
    raw_schedule = config.get(CONF_INITIAL_SCHEDULE)
    if isinstance(raw_schedule, list) and raw_schedule:
        return [ScheduleEntry.from_dict(item) for item in raw_schedule]
    preset = config.get(CONF_SCHEDULE_PRESET)
    if preset == PRESET_WEEKDAY_WEEKEND:
        return weekday_weekend_preset()
    return default_two_slot_schedule()


class TadoOTthingCoordinator:
    """Orchestrates state listeners, timers, persistence, and safe action execution."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.entry_id = entry.entry_id

        merged: dict[str, Any] = {**entry.data, **entry.options}
        self.controller_name = str(merged.get(CONF_NAME, DEFAULT_NAME))
        gateway = build_gateway_config(merged)
        rooms = build_room_configs(merged)
        tuning = build_tuning_config(merged)
        params = RuntimeParams(
            schedule=build_initial_schedule(merged),
            w_on=DEFAULT_W_ON,
            w_off=DEFAULT_W_OFF,
            waiting_alert_minutes=DEFAULT_WAITING_ALERT_MINUTES,
            away_temperature=float(merged.get(CONF_AWAY_TEMPERATURE, DEFAULT_AWAY_TEMPERATURE)),
            room_offsets={room.room_id: 0.0 for room in rooms},
        )

        self.engine = HeatingEngine(gateway=gateway, rooms=rooms, params=params, tuning=tuning)
        self.store = TadoOTthingStore(hass, entry.entry_id)

        self.last_snapshot: EngineSnapshot | None = None
        self.last_simulated_actions: deque[str] = deque(maxlen=20)
        self.controller_device_id: str | None = None

        self._listeners: list[Callable[[], None]] = []
        self._unsub_state: Callable[[], None] | None = None
        self._unsub_interval: Callable[[], None] | None = None
        self._unsub_deadline: Callable[[], None] | None = None
        self._unsub_started: Callable[[], None] | None = None
        self._unsub_knob_timers: dict[str, Callable[[], None]] = {}
        self._unsub_wake_reconcile_timers: dict[str, Callable[[], None]] = {}
        self._last_ha_write_at: dict[str, datetime] = {}
        self._last_wake_at: dict[str, datetime] = {}
        self._active_climate_writes: set[str] = set()
        self._wake_reconciled_rooms: set[str] = set()

        self._eval_lock = asyncio.Lock()
        self._eval_pending: bool = False
        self._eval_pending_force: bool = False
        self._eval_pending_save: bool = False
        self._eval_pending_reconcile: set[str] = set()
        self._eval_drain_task: asyncio.Task[None] | None = None

    def async_add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Subscribe an entity callback to snapshot updates."""
        self._listeners.append(listener)

        def _remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return _remove

    def _notify_listeners(self) -> None:
        for listener in list(self._listeners):
            listener()

    async def async_start(self) -> None:
        """Load persisted state, attach listeners, and run initial evaluation."""
        now = dt_util.now()
        stored = await self.store.async_load()
        self._restore_from_store(stored, now)
        self.engine.mark_started(now)

        if not self.hass.is_running:

            @callback
            def _handle_ha_started(_event: Event) -> None:
                self._unsub_started = None
                self.engine.mark_started(dt_util.now())
                self._request_evaluate()

            self._unsub_started = self.hass.bus.async_listen_once(
                EVENT_HOMEASSISTANT_STARTED,
                _handle_ha_started,
            )

        tracked_entities = self._collect_tracked_entities()
        if tracked_entities:
            self._unsub_state = async_track_state_change_event(
                self.hass,
                tracked_entities,
                self._handle_state_change,
            )

        interval = timedelta(seconds=self.engine.tuning.compensation_interval_s)
        self._unsub_interval = async_track_time_interval(
            self.hass,
            self._handle_periodic_tick,
            interval,
        )

        await self.async_evaluate(force_compensation=False)

    async def async_stop(self) -> None:
        """Cancel all listeners and pending timers."""
        if self._unsub_state is not None:
            self._unsub_state()
            self._unsub_state = None
        if self._unsub_interval is not None:
            self._unsub_interval()
            self._unsub_interval = None
        if self._unsub_deadline is not None:
            self._unsub_deadline()
            self._unsub_deadline = None
        if self._unsub_started is not None:
            self._unsub_started()
            self._unsub_started = None
        for unsub in self._unsub_knob_timers.values():
            unsub()
        self._unsub_knob_timers.clear()
        for unsub in self._unsub_wake_reconcile_timers.values():
            unsub()
        self._unsub_wake_reconcile_timers.clear()
        if self._eval_drain_task is not None and not self._eval_drain_task.done():
            self._eval_drain_task.cancel()
        self._eval_drain_task = None
        self._eval_pending = False
        self._eval_pending_force = False
        self._eval_pending_save = False
        self._eval_pending_reconcile.clear()

    def _collect_tracked_entities(self) -> list[str]:
        entities: list[str] = [self.engine.gateway.ch_climate_entity_id]
        for optional_entity in (
            self.engine.gateway.bypass_switch_entity_id,
            self.engine.gateway.fault_binary_sensor_entity_id,
            self.engine.gateway.flame_binary_sensor_entity_id,
            self.engine.gateway.central_thermostat_entity_id,
            self.engine.gateway.presence_entity_id,
        ):
            if optional_entity:
                entities.append(optional_entity)
        for room in self.engine.rooms.values():
            entities.append(room.trv_entity_id)
            if room.sensor_entity_id:
                entities.append(room.sensor_entity_id)
        return sorted(set(entities))

    def _restore_from_store(self, stored: dict[str, Any], now: datetime) -> None:
        if not stored:
            return
        raw_params = stored.get("params")
        if isinstance(raw_params, dict):
            raw_sched = raw_params.get("schedule")
            if isinstance(raw_sched, list) and raw_sched:
                try:
                    entries = [ScheduleEntry.from_dict(item) for item in raw_sched]
                    validate_schedule(
                        entries,
                        target_min=self.engine.tuning.target_min,
                        target_max=self.engine.tuning.target_max,
                    )
                    self.engine.params.schedule = entries
                except (KeyError, ValueError) as err:
                    _LOGGER.warning("Ignoring invalid stored schedule: %s", err)

            if "w_on" in raw_params:
                self.engine.params.w_on = float(raw_params["w_on"])
            if "w_off" in raw_params:
                self.engine.params.w_off = float(raw_params["w_off"])
            if "waiting_alert_minutes" in raw_params:
                self.engine.params.waiting_alert_minutes = int(raw_params["waiting_alert_minutes"])
            if "away_temperature" in raw_params:
                self.engine.params.away_temperature = float(raw_params["away_temperature"])
            raw_offsets = raw_params.get("room_offsets")
            if isinstance(raw_offsets, dict):
                for room_id in self.engine.rooms:
                    if room_id in raw_offsets:
                        self.engine.params.room_offsets[room_id] = float(raw_offsets[room_id])

        raw_engine = stored.get("engine")
        if isinstance(raw_engine, dict):
            self.engine.restore_state(raw_engine, now)

    async def _async_save_store(self) -> None:
        payload = {
            "params": {
                "schedule": [entry.to_dict() for entry in self.engine.params.schedule],
                "w_on": self.engine.params.w_on,
                "w_off": self.engine.params.w_off,
                "waiting_alert_minutes": self.engine.params.waiting_alert_minutes,
                "away_temperature": self.engine.params.away_temperature,
                "room_offsets": dict(self.engine.params.room_offsets),
            },
            "engine": self.engine.export_state(),
        }
        await self.store.async_save(payload)

    def _read_observations(self) -> tuple[GatewayObservation, dict[str, RoomObservation]]:
        gw = self.engine.gateway
        ch_state = self.hass.states.get(gw.ch_climate_entity_id)
        bypass_state = (
            self.hass.states.get(gw.bypass_switch_entity_id) if gw.bypass_switch_entity_id else None
        )
        fault_state = (
            self.hass.states.get(gw.fault_binary_sensor_entity_id)
            if gw.fault_binary_sensor_entity_id
            else None
        )
        flame_state = (
            self.hass.states.get(gw.flame_binary_sensor_entity_id)
            if gw.flame_binary_sensor_entity_id
            else None
        )
        central_state = (
            self.hass.states.get(gw.central_thermostat_entity_id)
            if gw.central_thermostat_entity_id
            else None
        )
        presence_state = (
            self.hass.states.get(gw.presence_entity_id) if gw.presence_entity_id else None
        )

        gateway_obs = GatewayObservation(
            ch_available=_is_available(ch_state),
            ch_hvac_mode=ch_state.state if _is_available(ch_state) and ch_state else None,
            bypass_available=_is_available(bypass_state),
            bypass_on=(
                bypass_state.state == STATE_ON
                if _is_available(bypass_state) and bypass_state
                else None
            ),
            fault_active=(
                fault_state.state == STATE_ON
                if _is_available(fault_state) and fault_state
                else False
            ),
            flame_on=(
                flame_state.state == STATE_ON
                if _is_available(flame_state) and flame_state
                else None
            ),
            central_available=_is_available(central_state),
            central_hvac_mode=(
                central_state.state if _is_available(central_state) and central_state else None
            ),
            central_target_temp=(
                _parse_float(central_state.attributes.get("temperature"))
                if _is_available(central_state) and central_state
                else None
            ),
            presence_home=_parse_presence_home(presence_state),
        )

        room_obs: dict[str, RoomObservation] = {}
        for room_id, room_cfg in self.engine.rooms.items():
            trv_state = self.hass.states.get(room_cfg.trv_entity_id)
            sensor_state = (
                self.hass.states.get(room_cfg.sensor_entity_id)
                if room_cfg.sensor_entity_id
                else None
            )
            last_reported = (
                self._resolve_sensor_last_reported(room_cfg.sensor_entity_id, sensor_state)
                if room_cfg.sensor_entity_id
                else None
            )
            room_obs[room_id] = RoomObservation(
                trv_available=_is_available(trv_state),
                trv_hvac_mode=trv_state.state if _is_available(trv_state) and trv_state else None,
                trv_current_temp=(
                    _parse_float(trv_state.attributes.get("current_temperature"))
                    if _is_available(trv_state) and trv_state
                    else None
                ),
                trv_target_temp=(
                    _parse_float(trv_state.attributes.get("temperature"))
                    if _is_available(trv_state) and trv_state
                    else None
                ),
                sensor_available=_is_available(sensor_state),
                sensor_temp=(
                    _parse_float(sensor_state.state)
                    if _is_available(sensor_state) and sensor_state
                    else None
                ),
                sensor_last_reported=last_reported,
            )

        return gateway_obs, room_obs

    def _resolve_sensor_last_reported(
        self,
        entity_id: str,
        sensor_state: State | None,
    ) -> datetime | None:
        """Return the freshest report timestamp across the sensor and its physical device."""
        latest = _state_last_reported(sensor_state)
        if sensor_state is None or not _is_available(sensor_state):
            return latest

        seed_entities: list[str] = [entity_id]
        raw_members = sensor_state.attributes.get("entity_id")
        if isinstance(raw_members, str):
            seed_entities.append(raw_members)
        elif isinstance(raw_members, (list, tuple, set)):
            seed_entities.extend(m for m in raw_members if isinstance(m, str))

        for member_id in seed_entities[1:]:
            member_state = self.hass.states.get(member_id)
            if _is_available(member_state):
                member_ts = _state_last_reported(member_state)
                if member_ts is not None and (latest is None or member_ts > latest):
                    latest = member_ts

        entity_registry = er.async_get(self.hass)
        device_ids: set[str] = set()
        for seed_id in seed_entities:
            reg_entry = entity_registry.async_get(seed_id)
            if reg_entry is not None and reg_entry.device_id:
                device_ids.add(reg_entry.device_id)

        for device_id in device_ids:
            for sibling in er.async_entries_for_device(entity_registry, device_id):
                if (
                    sibling.disabled
                    or sibling.platform == DOMAIN
                    or sibling.domain not in _HEARTBEAT_DOMAINS
                    or sibling.entity_id == entity_id
                ):
                    continue
                sibling_state = self.hass.states.get(sibling.entity_id)
                if not _is_available(sibling_state):
                    continue
                sibling_ts = _state_last_reported(sibling_state)
                if sibling_ts is not None and (latest is None or sibling_ts > latest):
                    latest = sibling_ts

        return latest

    @callback
    def _handle_state_change(self, event: Event) -> None:
        entity_id = event.data.get("entity_id")
        if not entity_id:
            return
        now = dt_util.now()

        if entity_id == self.engine.gateway.presence_entity_id:
            self._request_evaluate(save=True)
            return

        # Check if this is a user-adjustable thermostat/TRV outside the echo grace window.
        if entity_id == self.engine.gateway.central_thermostat_entity_id:
            new_state: State | None = event.data.get("new_state")
            old_state: State | None = event.data.get("old_state")
            old_valid = old_state is not None and old_state.state not in (
                STATE_UNAVAILABLE,
                STATE_UNKNOWN,
            )
            new_valid = new_state is not None and new_state.state not in (
                STATE_UNAVAILABLE,
                STATE_UNKNOWN,
            )
            mode_changed = old_valid and new_valid and old_state.state != new_state.state
            target_changed = (
                old_valid
                and new_valid
                and old_state.attributes.get("temperature")
                != new_state.attributes.get("temperature")
            )
            if (mode_changed or target_changed) and not self._in_echo_grace(entity_id, now):
                self._schedule_knob_debounce(entity_id, self._on_central_debounce)
            return

        for room_id, room_cfg in self.engine.rooms.items():
            if entity_id == room_cfg.trv_entity_id:
                new_state: State | None = event.data.get("new_state")
                old_state: State | None = event.data.get("old_state")
                old_valid = old_state is not None and old_state.state not in (
                    STATE_UNAVAILABLE,
                    STATE_UNKNOWN,
                )
                new_valid = new_state is not None and new_state.state not in (
                    STATE_UNAVAILABLE,
                    STATE_UNKNOWN,
                )
                target_changed = (
                    old_valid
                    and new_valid
                    and old_state.attributes.get("temperature")
                    != new_state.attributes.get("temperature")
                )
                if target_changed:
                    if not self._in_echo_grace(entity_id, now):
                        self._schedule_knob_debounce(
                            entity_id,
                            self._make_trv_debounce_callback(room_id),
                        )
                    elif (
                        self._in_wake_grace(entity_id, now)
                        and entity_id not in self._active_climate_writes
                        and new_state is not None
                        and new_state.state == "heat"
                    ):
                        observed_temp = _parse_float(new_state.attributes.get("temperature"))
                        expected_temp = self.engine.last_sent_trv.get(room_id)
                        if observed_temp is not None and expected_temp is not None:
                            if (
                                abs(observed_temp - expected_temp)
                                < self.engine.tuning.write_deadband
                            ):
                                if room_id in self._unsub_wake_reconcile_timers:
                                    self._unsub_wake_reconcile_timers.pop(room_id)()
                            elif room_id not in self._wake_reconciled_rooms:
                                _LOGGER.info(
                                    "TRV %s (%s) reported %.1f°C during post-wake grace "
                                    "(expected %.1f°C); scheduling reconciliation",
                                    room_cfg.name,
                                    entity_id,
                                    observed_temp,
                                    expected_temp,
                                )
                                self._schedule_wake_reconcile(room_id)
                self._request_evaluate()
                return

        self._request_evaluate()

    def _in_wake_grace(self, entity_id: str, now: datetime) -> bool:
        last_wake = self._last_wake_at.get(entity_id)
        if last_wake is None:
            return False
        wake_grace = max(
            self.engine.tuning.write_echo_grace_s,
            self.engine.tuning.wake_echo_grace_s,
        )
        return (now - last_wake).total_seconds() < wake_grace

    def _in_echo_grace(self, entity_id: str, now: datetime) -> bool:
        if entity_id in self._active_climate_writes:
            return True
        if self._in_wake_grace(entity_id, now):
            return True
        last_write = self._last_ha_write_at.get(entity_id)
        if last_write is None:
            return False
        return (now - last_write).total_seconds() < self.engine.tuning.write_echo_grace_s

    def _schedule_knob_debounce(
        self,
        entity_id: str,
        callback_fn: Callable[[datetime], Any],
    ) -> None:
        if entity_id in self._unsub_knob_timers:
            self._unsub_knob_timers.pop(entity_id)()
        self._unsub_knob_timers[entity_id] = async_call_later(
            self.hass,
            self.engine.tuning.knob_debounce_s,
            callback_fn,
        )

    def _schedule_wake_reconcile(self, room_id: str) -> None:
        if room_id in self._unsub_wake_reconcile_timers:
            self._unsub_wake_reconcile_timers.pop(room_id)()

        @callback
        def _trigger(_now: datetime) -> None:
            self._unsub_wake_reconcile_timers.pop(room_id, None)
            self._wake_reconciled_rooms.add(room_id)
            self._request_evaluate(reconcile_rooms={room_id})

        self._unsub_wake_reconcile_timers[room_id] = async_call_later(
            self.hass,
            WAKE_RECONCILE_DELAY_S,
            _trigger,
        )

    @callback
    def _on_central_debounce(self, _now: datetime) -> None:
        entity_id = self.engine.gateway.central_thermostat_entity_id
        if entity_id:
            self._unsub_knob_timers.pop(entity_id, None)
        self.hass.async_create_task(self._async_handle_central_debounce())

    async def _async_handle_central_debounce(self) -> None:
        async with self._eval_lock:
            now = dt_util.now()
            gateway_obs, _ = self._read_observations()
            if self.engine.handle_central_thermostat_change(gateway_obs, now):
                _LOGGER.info(
                    "Detected manual central thermostat change (mode=%s, temp=%s)",
                    gateway_obs.central_hvac_mode,
                    gateway_obs.central_target_temp,
                )
                await self._async_evaluate_unlocked(save=True, force_compensation=True)

    def _make_trv_debounce_callback(self, room_id: str) -> Callable[[datetime], None]:
        @callback
        def _trigger(_now: datetime) -> None:
            self._on_trv_debounce(room_id)

        return _trigger

    @callback
    def _on_trv_debounce(self, room_id: str) -> None:
        room_cfg = self.engine.rooms.get(room_id)
        if room_cfg:
            self._unsub_knob_timers.pop(room_cfg.trv_entity_id, None)
        self.hass.async_create_task(self._async_handle_trv_debounce(room_id))

    async def _async_handle_trv_debounce(self, room_id: str) -> None:
        async with self._eval_lock:
            room_cfg = self.engine.rooms.get(room_id)
            if room_cfg is None:
                return
            now = dt_util.now()
            prev_sent = self.engine.last_sent_trv.get(room_id)
            _, room_obs = self._read_observations()
            obs = room_obs[room_id]
            if self.engine.handle_trv_knob_change(room_id, obs, now):
                override = self.engine.room_overrides.get(room_id)
                _LOGGER.info(
                    "Detected manual TRV knob change in %s (%s): %s°C -> %s°C (new target=%s°C)",
                    room_cfg.name,
                    room_cfg.trv_entity_id,
                    prev_sent,
                    obs.trv_target_temp,
                    override.target_temp if override else None,
                )
                await self._async_evaluate_unlocked(save=True)

    @callback
    def _handle_periodic_tick(self, _now: datetime) -> None:
        self._request_evaluate(force_compensation=True)

    @callback
    def _handle_deadline_tick(self, _now: datetime) -> None:
        self._unsub_deadline = None
        self._request_evaluate(save=True)

    def _schedule_next_deadline(self, now: datetime) -> None:
        if self._unsub_deadline is not None:
            self._unsub_deadline()
            self._unsub_deadline = None
        deadline = self.engine.next_deadline(now)
        if deadline is None:
            return
        delay = max(1.0, (deadline - now).total_seconds())
        self._unsub_deadline = async_call_later(self.hass, delay, self._handle_deadline_tick)

    @callback
    def _request_evaluate(
        self,
        *,
        force_compensation: bool = False,
        save: bool = False,
        reconcile_rooms: set[str] | None = None,
    ) -> None:
        """Coalesce background evaluation triggers and drain them serially."""
        self._eval_pending = True
        self._eval_pending_force |= force_compensation
        self._eval_pending_save |= save
        if reconcile_rooms:
            self._eval_pending_reconcile.update(reconcile_rooms)
        if self._eval_drain_task is None or self._eval_drain_task.done():
            self._eval_drain_task = self.hass.async_create_task(self._async_drain_evaluations())

    async def _async_drain_evaluations(self) -> None:
        """Drain coalesced background evaluation requests one at a time."""
        while self._eval_pending:
            async with self._eval_lock:
                if not self._eval_pending:
                    break
                force = self._eval_pending_force
                save = self._eval_pending_save
                reconcile = set(self._eval_pending_reconcile)
                self._eval_pending = False
                self._eval_pending_force = False
                self._eval_pending_save = False
                self._eval_pending_reconcile.clear()
                await self._async_evaluate_unlocked(
                    force_compensation=force,
                    save=save,
                    reconcile_rooms=reconcile or None,
                )

    async def async_evaluate(
        self,
        *,
        force_compensation: bool = False,
        reenable_off_trv_rooms: set[str] | None = None,
        reconcile_rooms: set[str] | None = None,
        save: bool = False,
    ) -> EngineSnapshot:
        """Run one serialized engine evaluation cycle, execute allowed actions, and update."""
        async with self._eval_lock:
            return await self._async_evaluate_unlocked(
                force_compensation=force_compensation,
                reenable_off_trv_rooms=reenable_off_trv_rooms,
                reconcile_rooms=reconcile_rooms,
                save=save,
            )

    async def _async_evaluate_unlocked(
        self,
        *,
        force_compensation: bool = False,
        reenable_off_trv_rooms: set[str] | None = None,
        reconcile_rooms: set[str] | None = None,
        save: bool = False,
    ) -> EngineSnapshot:
        now = dt_util.now()
        gateway_obs, room_obs = self._read_observations()
        skip_reconcile_rooms = {
            room_id
            for room_id, room_cfg in self.engine.rooms.items()
            if room_cfg.trv_entity_id in self._unsub_knob_timers
        }
        snapshot = self.engine.evaluate(
            now,
            gateway_obs,
            room_obs,
            force_compensation=force_compensation,
            reenable_off_trv_rooms=reenable_off_trv_rooms,
            skip_reconcile_rooms=skip_reconcile_rooms,
            reconcile_rooms=reconcile_rooms,
        )
        await self._apply_snapshot(snapshot, now, save=save)
        return snapshot

    async def _apply_snapshot(
        self,
        snapshot: EngineSnapshot,
        now: datetime,
        *,
        save: bool,
    ) -> None:
        self.last_snapshot = snapshot
        await self._async_execute_actions(snapshot.actions, snapshot.simulated_actions, now)
        self._schedule_next_deadline(dt_util.now())
        if save:
            await self._async_save_store()
        self._notify_listeners()

    async def _async_apply_climate_state(
        self,
        entity_id: str,
        hvac_mode: str,
        temperature: float | None,
        *,
        room_id: str | None = None,
    ) -> None:
        """Apply climate mode and temperature sequentially per device to avoid Matter races."""
        current_state = self.hass.states.get(entity_id)
        already_in_mode = current_state is not None and current_state.state == hvac_mode
        waking_to_heat = (not already_in_mode) and hvac_mode == "heat"

        if waking_to_heat and room_id is not None:
            self._wake_reconciled_rooms.discard(room_id)
            if room_id in self._unsub_wake_reconcile_timers:
                self._unsub_wake_reconcile_timers.pop(room_id)()

        started_at = dt_util.now()
        self._active_climate_writes.add(entity_id)
        self._last_ha_write_at[entity_id] = started_at
        if waking_to_heat:
            self._last_wake_at[entity_id] = started_at
        try:
            async with asyncio.timeout(CLIMATE_WRITE_TIMEOUT_S):
                if not already_in_mode:
                    await self.hass.services.async_call(
                        "climate",
                        "set_hvac_mode",
                        {"entity_id": entity_id, "hvac_mode": hvac_mode},
                        blocking=True,
                    )
                if waking_to_heat and temperature is not None:
                    await asyncio.sleep(CLIMATE_WAKE_SETTLE_DELAY_S)
                if hvac_mode != "off" and temperature is not None:
                    await self.hass.services.async_call(
                        "climate",
                        "set_temperature",
                        {"entity_id": entity_id, "temperature": temperature},
                        blocking=True,
                    )
        except Exception as err:
            _LOGGER.warning(
                "Failed to update climate %s (mode=%s, temperature=%s): %s",
                entity_id,
                hvac_mode,
                temperature,
                err,
            )
        finally:
            finished_at = dt_util.now()
            self._active_climate_writes.discard(entity_id)
            self._last_ha_write_at[entity_id] = finished_at
            if waking_to_heat:
                self._last_wake_at[entity_id] = finished_at
            if room_id is not None:
                self.engine.refresh_trv_write_grace(room_id, finished_at)

    async def _async_execute_actions(
        self,
        actions: list[EngineAction],
        simulated_actions: list[EngineAction],
        _now: datetime,
    ) -> None:
        for sim in simulated_actions:
            summary = f"[DRY-RUN] {sim!r}"
            self.last_simulated_actions.appendleft(summary)
            _LOGGER.info("%s", summary)

        climate_batch: list[SetTrvState | SetCentralThermostatState] = []

        async def _flush_climate_batch() -> None:
            if not climate_batch:
                return
            batch = list(climate_batch)
            climate_batch.clear()
            await asyncio.gather(
                *(
                    self._async_apply_climate_state(
                        item.entity_id,
                        item.hvac_mode,
                        item.temperature,
                        room_id=item.room_id if isinstance(item, SetTrvState) else None,
                    )
                    for item in batch
                )
            )

        for action in actions:
            if isinstance(action, (SetTrvState, SetCentralThermostatState)):
                climate_batch.append(action)
                continue

            await _flush_climate_batch()

            if isinstance(action, SetChMode):
                await self.hass.services.async_call(
                    "climate",
                    "set_hvac_mode",
                    {"entity_id": action.entity_id, "hvac_mode": action.hvac_mode},
                    blocking=False,
                )
            elif isinstance(action, SetBypass):
                service = "turn_on" if action.enabled else "turn_off"
                await self.hass.services.async_call(
                    "switch",
                    service,
                    {"entity_id": action.entity_id},
                    blocking=False,
                )
            elif isinstance(action, ShowNotification):
                await self.hass.services.async_call(
                    "persistent_notification",
                    "create",
                    {
                        "notification_id": action.notification_id,
                        "title": action.title,
                        "message": action.message,
                    },
                    blocking=False,
                )
            elif isinstance(action, DismissNotification):
                await self.hass.services.async_call(
                    "persistent_notification",
                    "dismiss",
                    {"notification_id": action.notification_id},
                    blocking=False,
                )
            elif isinstance(action, EmitEvent):
                self.hass.bus.async_fire(action.event_type, action.data)

        await _flush_climate_batch()

    # Public control methods invoked by entities and services.

    async def async_set_ha_control(self, enabled: bool) -> None:
        """Toggle HA control with safe bypass transitions."""
        async with self._eval_lock:
            now = dt_util.now()
            gateway_obs, room_obs = self._read_observations()
            snapshot = self.engine.set_ha_control(enabled, now, gateway_obs, room_obs)
            await self._apply_snapshot(snapshot, now, save=True)

    async def async_set_simulation_mode(self, enabled: bool) -> None:
        """Toggle simulation/dry-run mode."""
        async with self._eval_lock:
            self.engine.set_simulation_mode(enabled)
            await self._async_evaluate_unlocked(force_compensation=not enabled, save=True)

    async def async_set_heating_enabled(self, enabled: bool) -> None:
        """Turn the central logical heating entity on or off (without touching bypass)."""
        async with self._eval_lock:
            now = dt_util.now()
            gateway_obs, room_obs = self._read_observations()
            snapshot = self.engine.set_heating_enabled(enabled, now, gateway_obs, room_obs)
            await self._apply_snapshot(snapshot, now, save=True)

    async def async_set_general_override(
        self,
        mode: ScheduleMode,
        target_temp: float | None,
    ) -> None:
        """Set a general override until the next schedule transition."""
        async with self._eval_lock:
            now = dt_util.now()
            self.engine.set_general_override(mode, target_temp, now)
            await self._async_evaluate_unlocked(
                force_compensation=True,
                reenable_off_trv_rooms=set(self.engine.rooms.keys())
                if mode == ScheduleMode.HEAT
                else None,
                save=True,
            )

    async def async_set_room_override(
        self,
        room_id: str,
        mode: ScheduleMode,
        target_temp: float | None,
    ) -> None:
        """Set a temporary per-room override until the next schedule transition."""
        async with self._eval_lock:
            now = dt_util.now()
            self.engine.set_room_override(room_id, mode, target_temp, now)
            await self._async_evaluate_unlocked(
                force_compensation=True,
                reenable_off_trv_rooms={room_id} if mode == ScheduleMode.HEAT else None,
                save=True,
            )

    async def async_resume_schedule(self) -> None:
        """Clear all overrides and immediately realign with the active schedule."""
        async with self._eval_lock:
            now = dt_util.now()
            reenable = self.engine.resume_schedule(now)
            await self._async_evaluate_unlocked(
                force_compensation=True,
                reenable_off_trv_rooms=reenable,
                save=True,
            )

    async def async_resume_room(self, room_id: str) -> None:
        """Clear a single room's override and realign it with the global target."""
        async with self._eval_lock:
            now = dt_util.now()
            reenable = self.engine.resume_room(room_id, now)
            await self._async_evaluate_unlocked(
                force_compensation=True,
                reenable_off_trv_rooms=reenable,
                save=True,
            )

    async def async_set_w_on(self, watts: float) -> None:
        """Update the start watt threshold."""
        async with self._eval_lock:
            if watts <= self.engine.params.w_off:
                raise ValueError("Start threshold must be greater than stop threshold")
            self.engine.params.w_on = watts
            await self._async_evaluate_unlocked(save=True)

    async def async_set_w_off(self, watts: float) -> None:
        """Update the stop watt threshold."""
        async with self._eval_lock:
            if watts >= self.engine.params.w_on:
                raise ValueError("Stop threshold must be lower than start threshold")
            self.engine.params.w_off = watts
            await self._async_evaluate_unlocked(save=True)

    async def async_set_waiting_alert_minutes(self, minutes: int) -> None:
        """Update the waiting-room alert delay in minutes."""
        async with self._eval_lock:
            self.engine.params.waiting_alert_minutes = minutes
            await self._async_evaluate_unlocked(save=True)

    async def async_set_away_mode(self, active: bool) -> None:
        """Manually enable or disable Away mode."""
        async with self._eval_lock:
            now = dt_util.now()
            reenable = self.engine.set_away_mode(active, now)
            await self._async_evaluate_unlocked(
                force_compensation=True,
                reenable_off_trv_rooms=reenable or None,
                save=True,
            )

    async def async_set_away_temperature(self, temperature: float) -> None:
        """Update the eco temperature used while Away mode is active."""
        async with self._eval_lock:
            self.engine.params.away_temperature = max(
                self.engine.tuning.target_min,
                min(self.engine.tuning.target_max, float(temperature)),
            )
            await self._async_evaluate_unlocked(
                force_compensation=self.engine.away_active, save=True
            )

    async def async_set_room_offset(self, room_id: str, offset: float) -> None:
        """Update a room's static comfort offset."""
        async with self._eval_lock:
            self.engine.params.room_offsets[room_id] = offset
            await self._async_evaluate_unlocked(force_compensation=True, save=True)

    async def async_set_schedule(self, entries: list[ScheduleEntry]) -> None:
        """Replace and persist the active global weekly schedule."""
        async with self._eval_lock:
            validate_schedule(
                entries,
                target_min=self.engine.tuning.target_min,
                target_max=self.engine.tuning.target_max,
            )
            self.engine.params.schedule = list(entries)
            await self._async_evaluate_unlocked(force_compensation=True, save=True)
