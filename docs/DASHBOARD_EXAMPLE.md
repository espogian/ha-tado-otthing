# Dashboard Example (Lovelace YAML)

Below is a minimal Lovelace view using synthetic entity IDs. Replace the entity IDs with the ones generated for your controller and rooms.

```yaml
title: Heating
path: heating
icon: mdi:radiator
cards:
  - type: thermostat
    entity: climate.home_heating_heating
    name: Home Heating

  - type: entities
    title: Controller Status
    entities:
      - entity: switch.home_heating_ha_control
      - entity: switch.home_heating_simulation_mode
      - entity: sensor.home_heating_active_schedule_block
      - entity: sensor.home_heating_active_target_temperature
      - entity: sensor.home_heating_requested_power
      - entity: sensor.home_heating_ch_status
      - entity: binary_sensor.home_heating_ch_consent
      - entity: sensor.home_heating_waiting_duration
      - entity: binary_sensor.home_heating_waiting_alert
      - entity: button.home_heating_resume_schedule

  - type: entities
    title: Thresholds & Alerts
    entities:
      - entity: number.home_heating_start_power_threshold
      - entity: number.home_heating_stop_power_threshold
      - entity: number.home_heating_waiting_alert_delay

  - type: markdown
    title: Active Global Schedule
    content: >-
      {{ state_attr('sensor.home_heating_active_schedule_block', 'schedule_summary') }}

  - type: grid
    columns: 2
    square: false
    cards:
      - type: thermostat
        entity: climate.room_a_thermostat
        name: Room A
      - type: thermostat
        entity: climate.room_b_thermostat
        name: Room B
```
