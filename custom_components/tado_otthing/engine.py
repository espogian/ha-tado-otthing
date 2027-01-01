"""Pure-Python heating control engine (zero Home Assistant dependencies)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from .const import (
    DOMAIN,
    EVENT_FAULT,
    EVENT_SENSOR_FALLBACK,
    EVENT_WAITING_ALERT,
    NOTIF_FALLBACK_PREFIX,
    NOTIF_FAULT_PREFIX,
    NOTIF_WAITING_PREFIX,
)
from .models import (
    ChStatus,
    DeviceWriteAction,
    DismissNotification,
    EmitEvent,
    EngineAction,
    EngineSnapshot,
    GatewayConfig,
    GatewayObservation,
    OverrideState,
    RoomConfig,
    RoomObservation,
    RoomSnapshot,
    RuntimeParams,
    ScheduleMode,
    SetBypass,
    SetCentralThermostatState,
    SetChMode,
    SetTrvState,
    ShowNotification,
    TuningConfig,
)
from .schedule import evaluate_schedule


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _round_half(value: float) -> float:
    return round(value * 2.0) / 2.0


def _ensure_aware(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        raise ValueError("datetime values must be timezone-aware")
    return dt


class HeatingEngine:
    """Stateful, deterministic heating controller without Home Assistant dependencies."""

    def __init__(
        self,
        gateway: GatewayConfig,
        rooms: list[RoomConfig],
        params: RuntimeParams,
        tuning: TuningConfig | None = None,
    ) -> None:
        self.gateway = gateway
        self.rooms: dict[str, RoomConfig] = {room.room_id: room for room in rooms}
        self.params = params
        self.tuning = tuning or TuningConfig()

        # Safety gates default to safe dry-run mode on fresh installs.
        self.ha_control: bool = False
        self.simulation_mode: bool = True
        self.heating_enabled: bool = True

        # Overrides
        self.general_override: OverrideState | None = None
        self.room_overrides: dict[str, OverrideState] = {}

        # Per-room control state
        self.room_demand: dict[str, bool] = {room_id: False for room_id in self.rooms}
        self.last_sent_trv: dict[str, float | None] = {room_id: None for room_id in self.rooms}
        self.last_sent_trv_mode: dict[str, str | None] = {room_id: None for room_id in self.rooms}
        self.trv_turned_off_by_ha: dict[str, bool] = {room_id: False for room_id in self.rooms}
        self._pending_trv_heat_until: dict[str, datetime | None] = {
            room_id: None for room_id in self.rooms
        }
        self._pending_trv_write_until: dict[str, datetime | None] = {
            room_id: None for room_id in self.rooms
        }
        self._last_room_target: dict[str, tuple[ScheduleMode, float | None] | None] = {
            room_id: None for room_id in self.rooms
        }

        # Optional central thermostat state
        self.last_sent_central_temp: float | None = None
        self.last_sent_central_mode: str | None = None

        # Central heating hysteresis & timers
        self.ch_enabled: bool = False
        self.on_pending_since: datetime | None = None
        self.off_pending_since: datetime | None = None

        # Waiting-room alert state
        self.waiting_since: datetime | None = None
        self.waiting_alert_active: bool = False
        self._last_waiting_notification_key: str | None = None

        # Diagnostic notification state
        self.sensor_fallback_notified: dict[str, bool] = {room_id: False for room_id in self.rooms}
        self.fault_notified: bool = False
        self.started_at: datetime | None = None
        self._has_pending_startup_alert: bool = False
        self.last_compensation_at: datetime | None = None
        self._last_slot_started_at: datetime | None = None

    def mark_started(self, now: datetime) -> None:
        """Record the controller startup instant used for the notification grace period."""
        _ensure_aware(now)
        self.started_at = now
        self._has_pending_startup_alert = False

    def export_state(self) -> dict[str, Any]:
        """Export persistent engine state to a JSON-compatible dictionary."""
        return {
            "ha_control": self.ha_control,
            "simulation_mode": self.simulation_mode,
            "heating_enabled": self.heating_enabled,
            "general_override": self.general_override.to_dict() if self.general_override else None,
            "room_overrides": {
                room_id: override.to_dict() for room_id, override in self.room_overrides.items()
            },
            "last_sent_trv": dict(self.last_sent_trv),
            "last_sent_trv_mode": dict(self.last_sent_trv_mode),
            "trv_turned_off_by_ha": dict(self.trv_turned_off_by_ha),
            "last_sent_central_temp": self.last_sent_central_temp,
            "last_sent_central_mode": self.last_sent_central_mode,
        }

    def restore_state(self, data: dict[str, Any], now: datetime) -> None:
        """Restore persisted state, discarding any overrides that already expired."""
        _ensure_aware(now)
        if "ha_control" in data:
            self.ha_control = bool(data["ha_control"])
        if "simulation_mode" in data:
            self.simulation_mode = bool(data["simulation_mode"])
        if "heating_enabled" in data:
            self.heating_enabled = bool(data["heating_enabled"])

        raw_general = data.get("general_override")
        if isinstance(raw_general, dict):
            override = OverrideState.from_dict(raw_general)
            self.general_override = override if override.expires_at > now else None
        else:
            self.general_override = None

        self.room_overrides = {}
        raw_rooms = data.get("room_overrides")
        if isinstance(raw_rooms, dict):
            for room_id, raw_override in raw_rooms.items():
                if room_id in self.rooms and isinstance(raw_override, dict):
                    override = OverrideState.from_dict(raw_override)
                    if override.expires_at > now:
                        self.room_overrides[room_id] = override

        raw_last_trv = data.get("last_sent_trv")
        if isinstance(raw_last_trv, dict):
            for room_id in self.rooms:
                val = raw_last_trv.get(room_id)
                self.last_sent_trv[room_id] = float(val) if val is not None else None

        raw_last_mode = data.get("last_sent_trv_mode")
        if isinstance(raw_last_mode, dict):
            for room_id in self.rooms:
                val = raw_last_mode.get(room_id)
                self.last_sent_trv_mode[room_id] = str(val) if val is not None else None

        raw_ha_off = data.get("trv_turned_off_by_ha")
        if isinstance(raw_ha_off, dict):
            for room_id in self.rooms:
                self.trv_turned_off_by_ha[room_id] = bool(raw_ha_off.get(room_id, False))

        raw_ct = data.get("last_sent_central_temp")
        self.last_sent_central_temp = float(raw_ct) if raw_ct is not None else None
        raw_cm = data.get("last_sent_central_mode")
        self.last_sent_central_mode = str(raw_cm) if raw_cm is not None else None

    def set_simulation_mode(self, enabled: bool) -> None:
        """Toggle simulation/dry-run mode.

        When leaving simulation mode, cached last-sent values are cleared so real
        devices synchronize cleanly on the next evaluation.
        """
        was_sim = self.simulation_mode
        self.simulation_mode = enabled
        if was_sim and not enabled:
            self._reset_last_sent()

    def set_ha_control(
        self,
        enabled: bool,
        now: datetime,
        gateway_obs: GatewayObservation,
        room_obs: dict[str, RoomObservation],
    ) -> EngineSnapshot:
        """Enable or disable HA control with safe optional OTthing bypass transitions."""
        _ensure_aware(now)
        if enabled == self.ha_control:
            return self.evaluate(now, gateway_obs, room_obs)

        transition_actions: list[DeviceWriteAction] = []
        should_manage_bypass = (
            self.gateway.auto_manage_bypass
            and self.gateway.bypass_switch_entity_id is not None
            and gateway_obs.bypass_available
        )

        if not enabled:
            # ON -> OFF: revoke CH, hand the OpenTherm bus back via bypass relay, and stop writing.
            self.ha_control = False
            self._clear_ch_and_waiting_timers()
            if gateway_obs.ch_available:
                transition_actions.append(
                    SetChMode(entity_id=self.gateway.ch_climate_entity_id, hvac_mode="off")
                )
            if should_manage_bypass and self.gateway.bypass_switch_entity_id is not None:
                transition_actions.append(
                    SetBypass(entity_id=self.gateway.bypass_switch_entity_id, enabled=True)
                )

            snapshot = self.evaluate(now, gateway_obs, room_obs)
            if self.simulation_mode:
                return self._merge_transition_actions(snapshot, [], transition_actions)
            return self._merge_transition_actions(snapshot, transition_actions, [])

        # OFF -> ON: discard pre-fault overrides, ensure CH is off, disable bypass, and realign.
        self.ha_control = True
        self.general_override = None
        self.room_overrides.clear()
        self._reset_last_sent()
        self._clear_ch_and_waiting_timers()

        if gateway_obs.ch_available:
            transition_actions.append(
                SetChMode(entity_id=self.gateway.ch_climate_entity_id, hvac_mode="off")
            )
        if should_manage_bypass and self.gateway.bypass_switch_entity_id is not None:
            transition_actions.append(
                SetBypass(entity_id=self.gateway.bypass_switch_entity_id, enabled=False)
            )

        snapshot = self.evaluate(
            now,
            gateway_obs,
            room_obs,
            force_compensation=True,
            reenable_off_trv_rooms=set(self.rooms.keys()),
        )
        if self.simulation_mode:
            return self._merge_transition_actions(snapshot, [], transition_actions)
        return self._merge_transition_actions(snapshot, transition_actions, [])

    def set_heating_enabled(
        self,
        enabled: bool,
        now: datetime,
        gateway_obs: GatewayObservation,
        room_obs: dict[str, RoomObservation],
    ) -> EngineSnapshot:
        """Turn the central logical climate entity on or off without touching OTthing bypass."""
        _ensure_aware(now)
        self.heating_enabled = enabled
        if not enabled:
            self._clear_ch_and_waiting_timers()
        return self.evaluate(
            now,
            gateway_obs,
            room_obs,
            force_compensation=True,
            reenable_off_trv_rooms=set(self.rooms.keys()) if enabled else None,
        )

    def set_general_override(
        self,
        mode: ScheduleMode,
        target_temp: float | None,
        now: datetime,
    ) -> None:
        """Apply a general override until the next schedule transition.

        Existing per-room overrides are preserved.
        """
        _ensure_aware(now)
        sched = evaluate_schedule(self.params.schedule, now)
        clamped = (
            _clamp(target_temp, self.tuning.target_min, self.tuning.target_max)
            if mode == ScheduleMode.HEAT and target_temp is not None
            else None
        )
        if mode == ScheduleMode.HEAT:
            self.heating_enabled = True
        self.general_override = OverrideState(
            mode=mode,
            target_temp=clamped,
            expires_at=sched.next_transition,
        )

    def set_room_override(
        self,
        room_id: str,
        mode: ScheduleMode,
        target_temp: float | None,
        now: datetime,
    ) -> None:
        """Apply a temporary per-room override until the next schedule transition."""
        _ensure_aware(now)
        if room_id not in self.rooms:
            raise KeyError(f"Unknown room_id: {room_id}")
        sched = evaluate_schedule(self.params.schedule, now)
        clamped = (
            _clamp(target_temp, self.tuning.target_min, self.tuning.target_max)
            if mode == ScheduleMode.HEAT and target_temp is not None
            else None
        )
        self.room_overrides[room_id] = OverrideState(
            mode=mode,
            target_temp=clamped,
            expires_at=sched.next_transition,
        )

    def resume_schedule(self, now: datetime) -> set[str]:
        """Clear all general and per-room overrides and re-enable TRVs for the active schedule."""
        _ensure_aware(now)
        self.general_override = None
        self.room_overrides.clear()
        self.heating_enabled = True
        return set(self.rooms.keys())

    def resume_room(self, room_id: str, now: datetime) -> set[str]:
        """Clear a single room's override and re-enable its TRV if global mode is heat."""
        _ensure_aware(now)
        if room_id not in self.rooms:
            raise KeyError(f"Unknown room_id: {room_id}")
        self.room_overrides.pop(room_id, None)
        return {room_id}

    def handle_central_thermostat_change(
        self,
        obs: GatewayObservation,
        now: datetime,
    ) -> bool:
        """Handle a debounced user change on the optional central thermostat.

        Returns True when an override was created or updated.
        """
        _ensure_aware(now)
        if (
            not self.ha_control
            or self.simulation_mode
            or not self.gateway.central_thermostat_entity_id
        ):
            return False
        if not obs.central_available:
            return False

        # Physical OFF on the central thermostat creates a temporary OFF override until next slot.
        if obs.central_hvac_mode == "off":
            if self.last_sent_central_mode == "off":
                return False
            self.set_general_override(ScheduleMode.OFF, None, now)
            self.last_sent_central_mode = "off"
            return True

        if obs.central_hvac_mode == "heat" and obs.central_target_temp is not None:
            mode_changed = self.last_sent_central_mode == "off"
            temp_changed = (
                self.last_sent_central_temp is None
                or abs(obs.central_target_temp - self.last_sent_central_temp)
                >= self.tuning.knob_delta_threshold
            )
            if not mode_changed and not temp_changed:
                return False
            self.set_general_override(ScheduleMode.HEAT, obs.central_target_temp, now)
            self.last_sent_central_mode = "heat"
            self.last_sent_central_temp = obs.central_target_temp
            return True

        return False

    def handle_trv_knob_change(
        self,
        room_id: str,
        obs: RoomObservation,
        now: datetime,
    ) -> bool:
        """Handle a debounced manual rotation on a room TRV knob using relative delta.

        Updates the logical room target and stores ``last_sent_trv = observed`` without
        writing back to the TRV so the physical display stays where the user turned it.
        """
        _ensure_aware(now)
        if not self.ha_control or self.simulation_mode or room_id not in self.rooms:
            return False
        if not obs.trv_available or obs.trv_hvac_mode != "heat" or obs.trv_target_temp is None:
            return False

        prev_sent = self.last_sent_trv.get(room_id)
        if prev_sent is None:
            self.last_sent_trv[room_id] = obs.trv_target_temp
            return False

        diff = obs.trv_target_temp - prev_sent
        if abs(diff) < self.tuning.knob_delta_threshold:
            return False

        sched = evaluate_schedule(self.params.schedule, now)
        global_mode, global_target = self._resolve_global_target(sched.active_entry)
        current_mode, current_target = self._resolve_room_target(
            room_id, global_mode, global_target
        )

        if current_mode == ScheduleMode.HEAT and current_target is not None:
            base_target = current_target
        else:
            base_target = obs.trv_target_temp - diff

        new_target = round(
            _clamp(base_target + diff, self.tuning.target_min, self.tuning.target_max), 1
        )
        self.set_room_override(room_id, ScheduleMode.HEAT, new_target, now)
        self.last_sent_trv[room_id] = obs.trv_target_temp
        self.trv_turned_off_by_ha[room_id] = False
        return True

    def next_deadline(self, now: datetime) -> datetime | None:
        """Return the earliest future timer deadline the coordinator should schedule."""
        _ensure_aware(now)
        candidates: list[datetime] = []
        sched = evaluate_schedule(self.params.schedule, now)
        candidates.append(sched.next_transition)

        if self.on_pending_since is not None:
            candidates.append(self.on_pending_since + timedelta(seconds=self.tuning.ch_on_delay_s))
        if self.off_pending_since is not None:
            candidates.append(
                self.off_pending_since + timedelta(seconds=self.tuning.ch_off_delay_s)
            )
        if self.waiting_since is not None and not self.waiting_alert_active:
            candidates.append(
                self.waiting_since + timedelta(minutes=self.params.waiting_alert_minutes)
            )
        if self._has_pending_startup_alert and self.started_at is not None:
            candidates.append(self.started_at + timedelta(seconds=self.tuning.startup_grace_s))

        future = [ts for ts in candidates if ts > now]
        return min(future) if future else None

    def evaluate(
        self,
        now: datetime,
        gateway_obs: GatewayObservation,
        room_obs: dict[str, RoomObservation],
        *,
        force_compensation: bool = False,
        reenable_off_trv_rooms: set[str] | None = None,
        skip_reconcile_rooms: set[str] | None = None,
    ) -> EngineSnapshot:
        """Run one full control cycle and return the resulting snapshot and actions."""
        _ensure_aware(now)
        if self.started_at is None:
            self.started_at = now
        in_startup_grace = (now - self.started_at).total_seconds() < self.tuning.startup_grace_s
        self._has_pending_startup_alert = False
        reenable_set = reenable_off_trv_rooms or set()
        skip_reconcile = skip_reconcile_rooms or set()
        sched = evaluate_schedule(self.params.schedule, now)

        # Expire overrides when their scheduled transition passes (or slot changes).
        slot_changed = (
            self._last_slot_started_at is not None
            and sched.started_at != self._last_slot_started_at
        )
        self._last_slot_started_at = sched.started_at
        self._expire_overrides(now, force_expire=slot_changed)

        global_mode, global_target = self._resolve_global_target(sched.active_entry)
        comp_due = (
            force_compensation
            or self.last_compensation_at is None
            or (now - self.last_compensation_at).total_seconds()
            >= self.tuning.compensation_interval_s
        )
        if comp_due:
            self.last_compensation_at = now

        raw_write_actions: list[DeviceWriteAction] = []
        non_write_actions: list[EngineAction] = []
        room_snapshots: dict[str, RoomSnapshot] = {}
        valid_room_temps: list[float] = []
        any_trv_available = False
        requested_watts = 0.0
        waiting_room_names: list[str] = []

        for room_id, room_cfg in self.rooms.items():
            obs = room_obs.get(room_id, RoomObservation(trv_available=False))
            if obs.trv_available:
                any_trv_available = True

            eff_mode, eff_target = self._resolve_room_target(room_id, global_mode, global_target)
            override = self.room_overrides.get(room_id)
            target_key = (eff_mode, eff_target)
            target_changed = self._last_room_target.get(room_id) != target_key
            self._last_room_target[room_id] = target_key

            if obs.trv_hvac_mode == "heat":
                self._pending_trv_heat_until[room_id] = None
            pending_until = self._pending_trv_heat_until.get(room_id)
            in_heat_echo_grace = pending_until is not None and now < pending_until

            prev_sent = self.last_sent_trv.get(room_id)
            if (
                obs.trv_target_temp is not None
                and prev_sent is not None
                and abs(obs.trv_target_temp - prev_sent) < self.tuning.write_deadband
            ):
                self._pending_trv_write_until[room_id] = None
            pending_write_until = self._pending_trv_write_until.get(room_id)
            in_write_echo_grace = pending_write_until is not None and now < pending_write_until

            trv_off_by_user = (
                not self.simulation_mode
                and obs.trv_available
                and obs.trv_hvac_mode == "off"
                and not self.trv_turned_off_by_ha.get(room_id, False)
                and not in_heat_echo_grace
                and room_id not in reenable_set
            )
            effective_trv_mode = (
                self.last_sent_trv_mode.get(room_id) or obs.trv_hvac_mode
                if self.simulation_mode
                else obs.trv_hvac_mode
            )

            # Determine reference temperature and sensor fallback state.
            room_temp, sensor_fallback = self._resolve_room_temperature(room_cfg, obs, now)
            if room_temp is not None:
                valid_room_temps.append(room_temp)

            self._evaluate_sensor_fallback_notification(
                room_cfg,
                sensor_fallback,
                non_write_actions,
                in_startup_grace=in_startup_grace,
            )

            # Compute local TRV compensation.
            bias = 0.0
            comp_setpoint: float | None = None
            if eff_mode == ScheduleMode.HEAT and eff_target is not None:
                if (
                    not sensor_fallback
                    and room_cfg.sensor_entity_id is not None
                    and obs.trv_current_temp is not None
                    and room_temp is not None
                ):
                    bias = round(
                        _clamp(
                            obs.trv_current_temp - room_temp,
                            self.tuning.bias_min,
                            self.tuning.bias_max,
                        ),
                        2,
                    )
                comp_setpoint = _clamp(
                    _round_half(eff_target + bias),
                    self.tuning.trv_min,
                    self.tuning.trv_max,
                )

            # Emit TRV sync writes only when due.
            if (
                self.ha_control
                and obs.trv_available
                and (comp_due or target_changed or room_id in reenable_set)
            ):
                if eff_mode == ScheduleMode.OFF:
                    if effective_trv_mode != "off":
                        raw_write_actions.append(
                            SetTrvState(
                                room_id=room_id,
                                entity_id=room_cfg.trv_entity_id,
                                hvac_mode="off",
                                temperature=None,
                            )
                        )
                        self.last_sent_trv_mode[room_id] = "off"
                        self.trv_turned_off_by_ha[room_id] = True
                        self._pending_trv_heat_until[room_id] = None
                        self._pending_trv_write_until[room_id] = None
                elif not trv_off_by_user and comp_setpoint is not None:
                    needs_mode_on = effective_trv_mode == "off"
                    needs_temp_from_sent = (
                        prev_sent is None
                        or abs(comp_setpoint - prev_sent) >= self.tuning.write_deadband
                    )
                    needs_temp_from_actual = (
                        not self.simulation_mode
                        and comp_due
                        and not in_write_echo_grace
                        and room_id not in skip_reconcile
                        and obs.trv_target_temp is not None
                        and abs(comp_setpoint - obs.trv_target_temp) >= self.tuning.write_deadband
                    )
                    if needs_mode_on or needs_temp_from_sent or needs_temp_from_actual:
                        raw_write_actions.append(
                            SetTrvState(
                                room_id=room_id,
                                entity_id=room_cfg.trv_entity_id,
                                hvac_mode="heat",
                                temperature=comp_setpoint,
                            )
                        )
                        self.last_sent_trv[room_id] = comp_setpoint
                        self.last_sent_trv_mode[room_id] = "heat"
                        self.trv_turned_off_by_ha[room_id] = False
                        self._pending_trv_heat_until[room_id] = now + timedelta(
                            seconds=self.tuning.write_echo_grace_s
                        )
                        self._pending_trv_write_until[room_id] = now + timedelta(
                            seconds=self.tuning.write_echo_grace_s
                        )

            # Evaluate room heat demand hysteresis.
            demand = self._update_room_demand(
                room_id=room_id,
                obs=obs,
                eff_mode=eff_mode,
                eff_target=eff_target,
                room_temp=room_temp,
                trv_off_by_user=trv_off_by_user,
            )
            if demand:
                requested_watts += room_cfg.nominal_watts
                waiting_room_names.append(room_cfg.name)

            room_snapshots[room_id] = RoomSnapshot(
                room_id=room_id,
                name=room_cfg.name,
                effective_mode=eff_mode,
                target_temp=eff_target,
                room_temp=room_temp,
                trv_temp=obs.trv_current_temp,
                compensation_bias=bias,
                compensated_setpoint=comp_setpoint,
                last_sent_setpoint=self.last_sent_trv.get(room_id),
                heat_demand=demand,
                sensor_fallback=sensor_fallback,
                override_active=override is not None,
                override_expires_at=override.expires_at if override else None,
                trv_available=obs.trv_available,
                trv_off_by_user=trv_off_by_user,
                nominal_watts=room_cfg.nominal_watts,
            )

        # Synchronize optional central thermostat when HA control is active.
        if (
            self.ha_control
            and self.gateway.central_thermostat_entity_id is not None
            and gateway_obs.central_available
        ):
            self._sync_central_thermostat(
                gateway_obs, global_mode, global_target, raw_write_actions
            )

        # Evaluate central heating consent gate.
        fault_active = gateway_obs.fault_active or (not any_trv_available)
        self._evaluate_fault_notification(
            gateway_obs.fault_active,
            any_trv_available,
            non_write_actions,
            in_startup_grace=in_startup_grace,
        )

        ch_status, ch_reason = self._evaluate_ch_consent(
            now=now,
            gateway_obs=gateway_obs,
            requested_watts=requested_watts,
            fault_active=fault_active,
            global_mode=global_mode,
            write_actions=raw_write_actions,
        )

        # Evaluate waiting-room alert (never forces CH on).
        waiting_minutes = self._evaluate_waiting_alert(
            now=now,
            requested_watts=requested_watts,
            waiting_room_names=waiting_room_names,
            room_snapshots=room_snapshots,
            fault_active=fault_active,
            actions=non_write_actions,
        )

        average_temp = (
            round(sum(valid_room_temps) / len(valid_room_temps), 2) if valid_room_temps else None
        )

        # Apply Safety Gate to all device write actions.
        actions: list[EngineAction] = []
        simulated_actions: list[EngineAction] = []
        if not self.ha_control:
            # No device writes when HA control is OFF.
            actions = non_write_actions
        elif self.simulation_mode:
            # Record intended writes without executing them in simulation/dry-run mode.
            simulated_actions = list(raw_write_actions)
            actions = non_write_actions
        else:
            actions = [*raw_write_actions, *non_write_actions]

        return EngineSnapshot(
            evaluated_at=now,
            ha_control=self.ha_control,
            simulation_mode=self.simulation_mode,
            heating_enabled=self.heating_enabled,
            active_slot_label=sched.active_entry.label or sched.active_entry.entry_id,
            active_slot_mode=sched.active_entry.mode,
            next_transition=sched.next_transition,
            general_mode=global_mode,
            general_target=global_target,
            general_override_active=self.general_override is not None,
            general_override_expires_at=(
                self.general_override.expires_at if self.general_override else None
            ),
            average_temperature=average_temp,
            requested_watts=requested_watts,
            ch_enabled=self.ch_enabled,
            ch_status=ch_status,
            ch_reason=ch_reason,
            waiting_duration_minutes=waiting_minutes,
            waiting_rooms=waiting_room_names if not self.ch_enabled and requested_watts > 0 else [],
            waiting_alert_active=self.waiting_alert_active,
            fault_active=fault_active,
            rooms=room_snapshots,
            actions=actions,
            simulated_actions=simulated_actions,
        )

    def _reset_last_sent(self) -> None:
        for room_id in self.rooms:
            self.last_sent_trv[room_id] = None
            self.last_sent_trv_mode[room_id] = None
            self._last_room_target[room_id] = None
            self._pending_trv_heat_until[room_id] = None
            self._pending_trv_write_until[room_id] = None
        self.last_sent_central_temp = None
        self.last_sent_central_mode = None
        self.last_compensation_at = None

    def _clear_ch_and_waiting_timers(self) -> None:
        self.ch_enabled = False
        self.on_pending_since = None
        self.off_pending_since = None
        self.waiting_since = None
        self.waiting_alert_active = False
        self._last_waiting_notification_key = None

    def _expire_overrides(self, now: datetime, *, force_expire: bool) -> None:
        if self.general_override is not None and (
            force_expire or self.general_override.expires_at <= now
        ):
            self.general_override = None
        expired_rooms = [
            room_id
            for room_id, override in self.room_overrides.items()
            if force_expire or override.expires_at <= now
        ]
        for room_id in expired_rooms:
            self.room_overrides.pop(room_id, None)

    def _resolve_global_target(self, active_entry: Any) -> tuple[ScheduleMode, float | None]:
        if not self.heating_enabled:
            return ScheduleMode.OFF, None
        if self.general_override is not None:
            return self.general_override.mode, self.general_override.target_temp
        return active_entry.mode, active_entry.target_temp

    def _resolve_room_target(
        self,
        room_id: str,
        global_mode: ScheduleMode,
        global_target: float | None,
    ) -> tuple[ScheduleMode, float | None]:
        override = self.room_overrides.get(room_id)
        if override is not None:
            return override.mode, override.target_temp
        if global_mode == ScheduleMode.OFF or global_target is None:
            return ScheduleMode.OFF, None
        offset = self.params.room_offsets.get(room_id, 0.0)
        return (
            ScheduleMode.HEAT,
            round(
                _clamp(global_target + offset, self.tuning.target_min, self.tuning.target_max), 1
            ),
        )

    def _resolve_room_temperature(
        self,
        room_cfg: RoomConfig,
        obs: RoomObservation,
        now: datetime,
    ) -> tuple[float | None, bool]:
        if room_cfg.sensor_entity_id is None:
            # No external sensor configured for this room: use TRV reading without fallback alarm.
            return obs.trv_current_temp, False

        sensor_stale = (
            obs.sensor_last_reported is not None
            and (now - obs.sensor_last_reported).total_seconds()
            > self.tuning.sensor_stale_timeout_s
        )
        if obs.sensor_available and obs.sensor_temp is not None and not sensor_stale:
            return obs.sensor_temp, False

        # Fallback to TRV temperature with zero compensation bias.
        return obs.trv_current_temp, True

    def _update_room_demand(
        self,
        *,
        room_id: str,
        obs: RoomObservation,
        eff_mode: ScheduleMode,
        eff_target: float | None,
        room_temp: float | None,
        trv_off_by_user: bool,
    ) -> bool:
        if (
            eff_mode == ScheduleMode.OFF
            or eff_target is None
            or not obs.trv_available
            or trv_off_by_user
            or room_temp is None
        ):
            self.room_demand[room_id] = False
            return False

        delta = eff_target - room_temp
        current = self.room_demand.get(room_id, False)
        if delta >= self.tuning.demand_on_delta:
            current = True
        elif delta <= self.tuning.demand_off_delta:
            current = False
        self.room_demand[room_id] = current
        return current

    def _sync_central_thermostat(
        self,
        gateway_obs: GatewayObservation,
        global_mode: ScheduleMode,
        global_target: float | None,
        write_actions: list[DeviceWriteAction],
    ) -> None:
        entity_id = self.gateway.central_thermostat_entity_id
        if entity_id is None:
            return

        if global_mode == ScheduleMode.OFF:
            if self.last_sent_central_mode != "off" or gateway_obs.central_hvac_mode != "off":
                write_actions.append(
                    SetCentralThermostatState(
                        entity_id=entity_id,
                        hvac_mode="off",
                        temperature=None,
                    )
                )
                self.last_sent_central_mode = "off"
            return

        if global_target is None:
            return

        target_changed = (
            self.last_sent_central_temp is None
            or abs(global_target - self.last_sent_central_temp) >= self.tuning.write_deadband
        )
        mode_changed = (
            self.last_sent_central_mode != "heat" or gateway_obs.central_hvac_mode != "heat"
        )
        if mode_changed or target_changed:
            write_actions.append(
                SetCentralThermostatState(
                    entity_id=entity_id,
                    hvac_mode="heat",
                    temperature=global_target,
                )
            )
            self.last_sent_central_mode = "heat"
            self.last_sent_central_temp = global_target

    def _evaluate_ch_consent(
        self,
        *,
        now: datetime,
        gateway_obs: GatewayObservation,
        requested_watts: float,
        fault_active: bool,
        global_mode: ScheduleMode,
        write_actions: list[DeviceWriteAction],
    ) -> tuple[ChStatus, str]:
        enable_mode = self.tuning.ch_enable_hvac_mode

        if not self.ha_control:
            return ChStatus.DISABLED, "HA control is disabled (fallback mode active)"

        if not self.heating_enabled:
            self._force_ch_off(gateway_obs, write_actions)
            return ChStatus.OFF, "Central heating is turned off"

        if fault_active:
            self._force_ch_off(gateway_obs, write_actions)
            reason = (
                "OTthing fault reported" if gateway_obs.fault_active else "All TRVs are unavailable"
            )
            return ChStatus.FAULT, reason

        if requested_watts <= 0:
            self._force_ch_off(gateway_obs, write_actions)
            if global_mode == ScheduleMode.OFF:
                return ChStatus.OFF, "Active schedule/override is OFF"
            return ChStatus.IDLE, "No rooms are requesting heat"

        if self.ch_enabled:
            self.on_pending_since = None
            if requested_watts <= self.params.w_off:
                if self.off_pending_since is None:
                    self.off_pending_since = now
                elapsed = (now - self.off_pending_since).total_seconds()
                if elapsed >= self.tuning.ch_off_delay_s:
                    self.ch_enabled = False
                    self.off_pending_since = None
                    if gateway_obs.ch_available and gateway_obs.ch_hvac_mode != "off":
                        write_actions.append(
                            SetChMode(
                                entity_id=self.gateway.ch_climate_entity_id,
                                hvac_mode="off",
                            )
                        )
                    return (
                        ChStatus.WAITING,
                        f"Stopped: {requested_watts:.0f} W <= "
                        f"{self.params.w_off:.0f} W stop threshold",
                    )
                remaining = max(0, int(self.tuning.ch_off_delay_s - elapsed))
                return (
                    ChStatus.HEATING,
                    f"Heating (stopping in {remaining}s: {requested_watts:.0f} W <= "
                    f"{self.params.w_off:.0f} W)",
                )

            self.off_pending_since = None
            if gateway_obs.ch_available and gateway_obs.ch_hvac_mode != enable_mode:
                write_actions.append(
                    SetChMode(
                        entity_id=self.gateway.ch_climate_entity_id,
                        hvac_mode=enable_mode,
                    )
                )
            return ChStatus.HEATING, f"Heating ({requested_watts:.0f} W active)"

        # Currently OFF with positive requested watts.
        self.off_pending_since = None
        if requested_watts > self.params.w_on:
            if self.on_pending_since is None:
                self.on_pending_since = now
            elapsed = (now - self.on_pending_since).total_seconds()
            if elapsed >= self.tuning.ch_on_delay_s:
                self.ch_enabled = True
                self.on_pending_since = None
                if gateway_obs.ch_available and gateway_obs.ch_hvac_mode != enable_mode:
                    write_actions.append(
                        SetChMode(
                            entity_id=self.gateway.ch_climate_entity_id,
                            hvac_mode=enable_mode,
                        )
                    )
                return (
                    ChStatus.HEATING,
                    f"Heating ({requested_watts:.0f} W > {self.params.w_on:.0f} W)",
                )
            remaining = max(0, int(self.tuning.ch_on_delay_s - elapsed))
            return (
                ChStatus.STARTING,
                f"Starting in {remaining}s ({requested_watts:.0f} W > {self.params.w_on:.0f} W)",
            )

        self.on_pending_since = None
        return (
            ChStatus.WAITING,
            f"Waiting for more demand ({requested_watts:.0f} W / {self.params.w_on:.0f} W)",
        )

    def _force_ch_off(
        self,
        gateway_obs: GatewayObservation,
        write_actions: list[DeviceWriteAction],
    ) -> None:
        self.ch_enabled = False
        self.on_pending_since = None
        self.off_pending_since = None
        if gateway_obs.ch_available and gateway_obs.ch_hvac_mode != "off":
            write_actions.append(
                SetChMode(entity_id=self.gateway.ch_climate_entity_id, hvac_mode="off")
            )

    def _evaluate_waiting_alert(
        self,
        *,
        now: datetime,
        requested_watts: float,
        waiting_room_names: list[str],
        room_snapshots: dict[str, RoomSnapshot],
        fault_active: bool,
        actions: list[EngineAction],
    ) -> float:
        waiting_condition = (
            self.ha_control
            and self.heating_enabled
            and not fault_active
            and not self.ch_enabled
            and 0 < requested_watts <= self.params.w_on
        )

        if not waiting_condition:
            self.waiting_since = None
            if self.waiting_alert_active:
                self.waiting_alert_active = False
                self._last_waiting_notification_key = None
                actions.append(DismissNotification(notification_id=NOTIF_WAITING_PREFIX))
            return 0.0

        if self.waiting_since is None:
            self.waiting_since = now

        minutes = (now - self.waiting_since).total_seconds() / 60.0
        if minutes >= self.params.waiting_alert_minutes:
            details = [
                f"{snap.name} ({snap.room_temp:.1f}°C -> {snap.target_temp:.1f}°C)"
                if snap.room_temp is not None and snap.target_temp is not None
                else snap.name
                for snap in room_snapshots.values()
                if snap.heat_demand
            ]
            message = (
                f"Rooms waiting for {int(minutes)} min "
                f"({requested_watts:.0f} W / {self.params.w_on:.0f} W): " + ", ".join(details)
            )
            key = f"{','.join(sorted(waiting_room_names))}:{int(minutes // 5)}"
            if not self.waiting_alert_active or key != self._last_waiting_notification_key:
                self.waiting_alert_active = True
                self._last_waiting_notification_key = key
                actions.append(
                    ShowNotification(
                        notification_id=NOTIF_WAITING_PREFIX,
                        title="Heating Demand Waiting",
                        message=message,
                    )
                )
                actions.append(
                    EmitEvent(
                        event_type=EVENT_WAITING_ALERT,
                        data={
                            "domain": DOMAIN,
                            "rooms": waiting_room_names,
                            "waiting_minutes": round(minutes, 1),
                            "requested_watts": requested_watts,
                            "start_threshold_watts": self.params.w_on,
                            "message": message,
                        },
                    )
                )
        return round(minutes, 1)

    def _evaluate_sensor_fallback_notification(
        self,
        room_cfg: RoomConfig,
        sensor_fallback: bool,
        actions: list[EngineAction],
        *,
        in_startup_grace: bool = False,
    ) -> None:
        notif_id = f"{NOTIF_FALLBACK_PREFIX}_{room_cfg.room_id}"
        was_notified = self.sensor_fallback_notified.get(room_cfg.room_id, False)
        if not self.ha_control:
            if was_notified:
                self.sensor_fallback_notified[room_cfg.room_id] = False
                actions.append(DismissNotification(notification_id=notif_id))
                actions.append(
                    EmitEvent(
                        event_type=EVENT_SENSOR_FALLBACK,
                        data={
                            "room_id": room_cfg.room_id,
                            "room_name": room_cfg.name,
                            "sensor_entity_id": room_cfg.sensor_entity_id,
                            "active": False,
                        },
                    )
                )
            return

        if sensor_fallback:
            if in_startup_grace:
                self._has_pending_startup_alert = True
                return
            if not was_notified:
                self.sensor_fallback_notified[room_cfg.room_id] = True
                message = (
                    f"External sensor for '{room_cfg.name}' is unavailable or stale. "
                    "Using TRV temperature with zero compensation bias."
                )
                actions.append(
                    ShowNotification(
                        notification_id=notif_id,
                        title="Room Sensor Fallback",
                        message=message,
                    )
                )
                actions.append(
                    EmitEvent(
                        event_type=EVENT_SENSOR_FALLBACK,
                        data={
                            "room_id": room_cfg.room_id,
                            "room_name": room_cfg.name,
                            "sensor_entity_id": room_cfg.sensor_entity_id,
                            "active": True,
                        },
                    )
                )
        elif was_notified:
            self.sensor_fallback_notified[room_cfg.room_id] = False
            actions.append(DismissNotification(notification_id=notif_id))
            actions.append(
                EmitEvent(
                    event_type=EVENT_SENSOR_FALLBACK,
                    data={
                        "room_id": room_cfg.room_id,
                        "room_name": room_cfg.name,
                        "sensor_entity_id": room_cfg.sensor_entity_id,
                        "active": False,
                    },
                )
            )

    def _evaluate_fault_notification(
        self,
        gateway_fault: bool,
        any_trv_available: bool,
        actions: list[EngineAction],
        *,
        in_startup_grace: bool = False,
    ) -> None:
        fault_now = gateway_fault or not any_trv_available
        if not self.ha_control:
            if self.fault_notified:
                self.fault_notified = False
                actions.append(DismissNotification(notification_id=NOTIF_FAULT_PREFIX))
                actions.append(
                    EmitEvent(
                        event_type=EVENT_FAULT,
                        data={"reason": "cleared", "active": False},
                    )
                )
            return

        if fault_now:
            if in_startup_grace:
                self._has_pending_startup_alert = True
                return
            if not self.fault_notified:
                self.fault_notified = True
                reason = (
                    "OTthing gateway reported a fault."
                    if gateway_fault
                    else "All configured TRV entities are unavailable."
                )
                actions.append(
                    ShowNotification(
                        notification_id=NOTIF_FAULT_PREFIX,
                        title="Heating Controller Fault",
                        message=f"{reason} Central heating consent has been revoked.",
                    )
                )
                actions.append(
                    EmitEvent(
                        event_type=EVENT_FAULT,
                        data={"reason": reason, "active": True},
                    )
                )
        elif self.fault_notified:
            self.fault_notified = False
            actions.append(DismissNotification(notification_id=NOTIF_FAULT_PREFIX))
            actions.append(
                EmitEvent(
                    event_type=EVENT_FAULT,
                    data={"reason": "cleared", "active": False},
                )
            )

    @staticmethod
    def _merge_transition_actions(
        snapshot: EngineSnapshot,
        real_prefix: list[DeviceWriteAction],
        sim_prefix: list[DeviceWriteAction],
    ) -> EngineSnapshot:
        return EngineSnapshot(
            evaluated_at=snapshot.evaluated_at,
            ha_control=snapshot.ha_control,
            simulation_mode=snapshot.simulation_mode,
            heating_enabled=snapshot.heating_enabled,
            active_slot_label=snapshot.active_slot_label,
            active_slot_mode=snapshot.active_slot_mode,
            next_transition=snapshot.next_transition,
            general_mode=snapshot.general_mode,
            general_target=snapshot.general_target,
            general_override_active=snapshot.general_override_active,
            general_override_expires_at=snapshot.general_override_expires_at,
            average_temperature=snapshot.average_temperature,
            requested_watts=snapshot.requested_watts,
            ch_enabled=snapshot.ch_enabled,
            ch_status=snapshot.ch_status,
            ch_reason=snapshot.ch_reason,
            waiting_duration_minutes=snapshot.waiting_duration_minutes,
            waiting_rooms=snapshot.waiting_rooms,
            waiting_alert_active=snapshot.waiting_alert_active,
            fault_active=snapshot.fault_active,
            rooms=snapshot.rooms,
            actions=[*real_prefix, *snapshot.actions],
            simulated_actions=[*sim_prefix, *snapshot.simulated_actions],
        )
