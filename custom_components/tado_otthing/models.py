"""Pure-Python data models for the heating control engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time
from enum import StrEnum
from typing import Any


class ScheduleMode(StrEnum):
    """Operating mode for a schedule block or override."""

    HEAT = "heat"
    OFF = "off"


class AwayMode(StrEnum):
    """Heating behavior applied while Away mode is active."""

    OFF = "off"
    ECO = "eco"


class ChStatus(StrEnum):
    """High-level status of the central heating demand gate."""

    HEATING = "heating"
    STARTING = "starting"
    STOPPING = "stopping"
    WAITING = "waiting"
    IDLE = "idle"
    FAULT = "fault"
    DISABLED = "disabled"
    OFF = "off"


@dataclass(slots=True, frozen=True)
class RoomConfig:
    """Static configuration for a controlled room."""

    room_id: str
    name: str
    trv_entity_id: str
    sensor_entity_id: str | None = None
    nominal_watts: float = 1000.0


@dataclass(slots=True, frozen=True)
class GatewayConfig:
    """Static configuration for the OpenTherm gateway and optional central thermostat."""

    ch_climate_entity_id: str
    bypass_switch_entity_id: str | None = None
    fault_binary_sensor_entity_id: str | None = None
    flame_binary_sensor_entity_id: str | None = None
    central_thermostat_entity_id: str | None = None
    auto_manage_bypass: bool = True
    presence_entity_id: str | None = None
    away_mode: AwayMode = AwayMode.OFF
    away_delay_minutes: int = 15


@dataclass(slots=True, frozen=True)
class ScheduleEntry:
    """A single weekly schedule transition block.

    Each entry takes effect at ``start_time`` on every weekday listed in ``days``
    (``0=Monday .. 6=Sunday``) and remains active until the next transition.
    """

    entry_id: str
    days: tuple[int, ...]
    start_time: time
    mode: ScheduleMode
    target_temp: float | None = None
    label: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a JSON-compatible dictionary."""
        return {
            "entry_id": self.entry_id,
            "days": list(self.days),
            "start_time": self.start_time.strftime("%H:%M"),
            "mode": self.mode.value,
            "target_temp": self.target_temp,
            "label": self.label,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ScheduleEntry:
        """Deserialize from a dictionary."""
        raw_time = str(data["start_time"])
        parts = raw_time.split(":")
        hour = int(parts[0])
        minute = int(parts[1]) if len(parts) > 1 else 0
        second = int(parts[2]) if len(parts) > 2 else 0
        mode = ScheduleMode(str(data["mode"]))
        raw_target = data.get("target_temp")
        target = float(raw_target) if raw_target is not None and mode == ScheduleMode.HEAT else None
        return cls(
            entry_id=str(data["entry_id"]),
            days=tuple(sorted({int(d) for d in data["days"]})),
            start_time=time(hour=hour, minute=minute, second=second),
            mode=mode,
            target_temp=target,
            label=str(data.get("label", "")),
        )


@dataclass(slots=True, frozen=True)
class ScheduleEvaluation:
    """Result of evaluating the weekly schedule at a specific instant."""

    active_entry: ScheduleEntry
    started_at: datetime
    next_transition: datetime
    next_entry: ScheduleEntry


@dataclass(slots=True, frozen=True)
class TuningConfig:
    """Advanced control and timing parameters."""

    compensation_interval_s: int = 900
    knob_debounce_s: int = 4
    write_echo_grace_s: int = 10
    wake_echo_grace_s: int = 45
    knob_delta_threshold: float = 0.4
    write_deadband: float = 0.5
    reactive_bias_delta: float = 1.0
    reactive_bias_cooldown_s: int = 180
    bias_min: float = -2.0
    bias_max: float = 6.0
    target_min: float = 5.0
    target_max: float = 25.0
    trv_min: float = 5.0
    trv_max: float = 30.0
    demand_on_delta: float = 0.3
    demand_off_delta: float = 0.0
    trv_heating_boost: float = 0.0
    trv_idle_setback: float = 0.0
    ch_on_delay_s: int = 120
    ch_off_delay_s: int = 120
    sensor_stale_timeout_s: int = 14400
    startup_grace_s: int = 60
    ch_enable_hvac_mode: str = "auto"


@dataclass(slots=True)
class RuntimeParams:
    """User-editable runtime parameters persisted in Home Assistant storage."""

    schedule: list[ScheduleEntry]
    w_on: float = 1800.0
    w_off: float = 1300.0
    waiting_alert_minutes: int = 45
    away_temperature: float = 16.0
    room_offsets: dict[str, float] = field(default_factory=dict)


@dataclass(slots=True, frozen=True)
class OverrideState:
    """Temporary override that expires at the next schedule transition."""

    mode: ScheduleMode
    target_temp: float | None
    expires_at: datetime

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a JSON-compatible dictionary."""
        return {
            "mode": self.mode.value,
            "target_temp": self.target_temp,
            "expires_at": self.expires_at.isoformat(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> OverrideState:
        """Deserialize from a dictionary."""
        mode = ScheduleMode(str(data["mode"]))
        raw_target = data.get("target_temp")
        target = float(raw_target) if raw_target is not None and mode == ScheduleMode.HEAT else None
        expires_at = datetime.fromisoformat(str(data["expires_at"]))
        return cls(mode=mode, target_temp=target, expires_at=expires_at)


@dataclass(slots=True, frozen=True)
class RoomObservation:
    """Current observed state of a room's TRV and optional external sensor."""

    trv_available: bool
    trv_hvac_mode: str | None = None
    trv_current_temp: float | None = None
    trv_target_temp: float | None = None
    sensor_available: bool = False
    sensor_temp: float | None = None
    sensor_last_reported: datetime | None = None


@dataclass(slots=True, frozen=True)
class GatewayObservation:
    """Current observed state of the OTthing gateway and optional central thermostat."""

    ch_available: bool = True
    ch_hvac_mode: str | None = None
    bypass_available: bool = False
    bypass_on: bool | None = None
    fault_active: bool = False
    flame_on: bool | None = None
    central_available: bool = False
    central_hvac_mode: str | None = None
    central_target_temp: float | None = None
    presence_home: bool | None = None


# Declarative output actions emitted by the pure-Python engine.


@dataclass(slots=True, frozen=True)
class SetTrvState:
    """Command to update a TRV HVAC mode and optional compensated setpoint."""

    room_id: str
    entity_id: str
    hvac_mode: str
    temperature: float | None = None


@dataclass(slots=True, frozen=True)
class SetCentralThermostatState:
    """Command to synchronize the optional central thermostat."""

    entity_id: str
    hvac_mode: str
    temperature: float | None = None


@dataclass(slots=True, frozen=True)
class SetChMode:
    """Command to enable or disable central heating on the OTthing gateway."""

    entity_id: str
    hvac_mode: str


@dataclass(slots=True, frozen=True)
class SetBypass:
    """Command to toggle the OTthing hardware bypass relay switch."""

    entity_id: str
    enabled: bool


@dataclass(slots=True, frozen=True)
class ShowNotification:
    """Command to create or update a persistent notification."""

    notification_id: str
    title: str
    message: str


@dataclass(slots=True, frozen=True)
class DismissNotification:
    """Command to dismiss a persistent notification."""

    notification_id: str


@dataclass(slots=True, frozen=True)
class EmitEvent:
    """Command to fire a custom event on the Home Assistant event bus."""

    event_type: str
    data: dict[str, Any]


EngineAction = (
    SetTrvState
    | SetCentralThermostatState
    | SetChMode
    | SetBypass
    | ShowNotification
    | DismissNotification
    | EmitEvent
)

DeviceWriteAction = SetTrvState | SetCentralThermostatState | SetChMode | SetBypass


@dataclass(slots=True, frozen=True)
class RoomSnapshot:
    """Computed state snapshot for a single room."""

    room_id: str
    name: str
    effective_mode: ScheduleMode
    target_temp: float | None
    room_temp: float | None
    trv_temp: float | None
    compensation_bias: float
    compensated_setpoint: float | None
    last_sent_setpoint: float | None
    heat_demand: bool
    sensor_fallback: bool
    override_active: bool
    override_expires_at: datetime | None
    trv_available: bool
    trv_off_by_user: bool
    nominal_watts: float


@dataclass(slots=True, frozen=True)
class EngineSnapshot:
    """Complete evaluation snapshot produced by HeatingEngine."""

    evaluated_at: datetime
    ha_control: bool
    simulation_mode: bool
    heating_enabled: bool
    active_slot_label: str
    active_slot_mode: ScheduleMode
    next_transition: datetime
    general_mode: ScheduleMode
    general_target: float | None
    general_override_active: bool
    general_override_expires_at: datetime | None
    away_active: bool
    away_manual: bool
    away_pending: bool
    away_overridden: bool
    away_mode: AwayMode
    away_temperature: float
    presence_home: bool | None
    average_temperature: float | None
    requested_watts: float
    ch_enabled: bool
    ch_status: ChStatus
    ch_reason: str
    waiting_duration_minutes: float
    waiting_rooms: list[str]
    waiting_alert_active: bool
    fault_active: bool
    rooms: dict[str, RoomSnapshot]
    actions: list[EngineAction]
    simulated_actions: list[EngineAction]
