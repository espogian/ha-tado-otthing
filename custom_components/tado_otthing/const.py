"""Constants for the Tado OTthing Heating Controller integration."""

from __future__ import annotations

DOMAIN = "tado_otthing"
STORAGE_VERSION = 1

# Config / option keys
CONF_NAME = "name"
CONF_CH_CLIMATE = "ch_climate_entity_id"
CONF_BYPASS_SWITCH = "bypass_switch_entity_id"
CONF_AUTO_MANAGE_BYPASS = "auto_manage_bypass"
CONF_FAULT_SENSOR = "fault_binary_sensor_entity_id"
CONF_FLAME_SENSOR = "flame_binary_sensor_entity_id"
CONF_CENTRAL_THERMOSTAT = "central_thermostat_entity_id"
CONF_PRESENCE_ENTITY = "presence_entity_id"
CONF_AWAY_MODE = "away_mode"
CONF_AWAY_TEMPERATURE = "away_temperature"
CONF_AWAY_DELAY_MINUTES = "away_delay_minutes"
CONF_SCHEDULE_PRESET = "schedule_preset"
CONF_ROOMS = "rooms"
CONF_ROOM_ID = "room_id"
CONF_ROOM_NAME = "name"
CONF_TRV_ENTITY = "trv_entity_id"
CONF_SENSOR_ENTITY = "sensor_entity_id"
CONF_NOMINAL_WATTS = "nominal_watts"
CONF_TUNING = "tuning"
CONF_INITIAL_SCHEDULE = "initial_schedule"

# Schedule presets
PRESET_TWO_SLOT_DAILY = "two_slot_daily"
PRESET_WEEKDAY_WEEKEND = "weekday_weekend"

# Defaults
DEFAULT_NAME = "Home Heating"
DEFAULT_W_ON = 1800.0
DEFAULT_W_OFF = 1300.0
DEFAULT_WAITING_ALERT_MINUTES = 45
DEFAULT_COMPENSATION_INTERVAL_S = 900
DEFAULT_KNOB_DEBOUNCE_S = 4
DEFAULT_WRITE_ECHO_GRACE_S = 10
DEFAULT_KNOB_DELTA_THRESHOLD = 0.4
DEFAULT_WRITE_DEADBAND = 0.5
DEFAULT_BIAS_MIN = -2.0
DEFAULT_BIAS_MAX = 6.0
DEFAULT_TARGET_MIN = 5.0
DEFAULT_TARGET_MAX = 25.0
DEFAULT_TRV_MIN = 5.0
DEFAULT_TRV_MAX = 30.0
DEFAULT_DEMAND_ON_DELTA = 0.3
DEFAULT_DEMAND_OFF_DELTA = 0.0
DEFAULT_TRV_HEATING_BOOST = 0.0
DEFAULT_TRV_IDLE_SETBACK = 0.0
DEFAULT_CH_ON_DELAY_S = 120
DEFAULT_CH_OFF_DELAY_S = 120
DEFAULT_SENSOR_STALE_TIMEOUT_S = 14400
DEFAULT_STARTUP_GRACE_S = 60
DEFAULT_CH_ENABLE_HVAC_MODE = "auto"
DEFAULT_AWAY_MODE = "off"
DEFAULT_AWAY_TEMPERATURE = 16.0
DEFAULT_AWAY_DELAY_MINUTES = 15

# Events
EVENT_WAITING_ALERT = f"{DOMAIN}_waiting_alert"
EVENT_SENSOR_FALLBACK = f"{DOMAIN}_sensor_fallback"
EVENT_FAULT = f"{DOMAIN}_fault"
EVENT_AWAY_CHANGED = f"{DOMAIN}_away_changed"

# Services
SERVICE_SET_SCHEDULE = "set_schedule"
SERVICE_RESUME_SCHEDULE = "resume_schedule"

# Notification ID prefixes
NOTIF_WAITING_PREFIX = f"{DOMAIN}_waiting"
NOTIF_FALLBACK_PREFIX = f"{DOMAIN}_sensor_fallback"
NOTIF_FAULT_PREFIX = f"{DOMAIN}_fault"

# Preset modes for climate entities
CLIMATE_PRESET_SCHEDULE = "schedule"
CLIMATE_PRESET_OVERRIDE = "override"
CLIMATE_PRESET_AWAY = "away"
