"""Config Flow & übersichtliches Options-Menü für Wohnsinnig vernetzt."""

from __future__ import annotations

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector

from .battery_check import (
    _resolve_excluded_display_name,
    get_all_battery_devices,
    normalize_battery_exclusions,
    resolve_exclusion_key,
)
from .const import (
    BATTERY_PUSH_MODE_LABELS,
    CONF_ALERTS_URL,
    CONF_BATTERY_EXCLUDED_DEVICES,
    CONF_BATTERY_PUSH_ENABLED,
    CONF_BATTERY_PUSH_MODE,
    CONF_BATTERY_NOTIFY_SERVICES,
    CONF_BATTERY_PUSH_TIME,
    CONF_BATTERY_THRESHOLD,
    CONF_BLUEPRINTS_URL,
    CONF_LIGHT_SIGNAL_BLINKS,
    CONF_LIGHT_SIGNAL_BRIGHTNESS_PCT,
    CONF_LIGHT_SIGNAL_COLOR,
    CONF_LIGHT_SIGNAL_ENTITIES,
    CONF_LIGHT_SIGNAL_PRESETS,
    CONF_LIGHT_SIGNAL_PULSE_MS,
    CONF_LOGO_URL,
    CONF_MONITORING_NOTIFY_SERVICES,
    CONF_MONITORING_PUSH_ENABLED,
    CONF_MONITORING_RULES,
    CONF_NOTIFY_SERVICE,
    CONF_NOTIFY_SERVICES,
    CONF_PRESENCE_AUTO_PAUSE_MOTION,
    CONF_PRESENCE_ENTITIES,
    CONF_PRESENCE_JITTER_MINUTES,
    CONF_PRESENCE_PAUSE_AUTOMATIONS,
    CONF_PRESENCE_SENSORS,
    CONF_RSS_URL,
    CONF_SCAN_INTERVAL,
    CONF_SILENT_HOURS,
    CONF_SPOTIFY_SHOW_URL,
    CONF_WAKEUP_ALARM_ENTITY,
    CONF_WAKEUP_AUTO_PAUSE,
    CONF_WAKEUP_DAYS,
    CONF_WAKEUP_AUTO_OFF_MINUTES,
    CONF_WAKEUP_DURATION,
    CONF_WAKEUP_ENTITIES,
    CONF_WAKEUP_MODE,
    CONF_WAKEUP_PAUSE_AUTOMATIONS,
    CONF_WAKEUP_SUNRISE_COLOR,
    CONF_PV_BATTERY_ENTITY,
    CONF_PV_INVERT_SURPLUS,
    CONF_PV_RULES,
    CONF_PV_SURPLUS_ENTITY,
    CONF_WAKEUP_POST_BRIGHTNESS_PCT,
    CONF_WAKEUP_POST_COLOR_HEX,
    CONF_WAKEUP_POST_KELVIN,
    CONF_WAKEUP_POST_MODE,
    CONF_WAKEUP_TIME,
    DEFAULT_ALERTS_URL,
    DEFAULT_BATTERY_PUSH_ENABLED,
    DEFAULT_BATTERY_PUSH_MODE,
    DEFAULT_BATTERY_PUSH_TIME,
    DEFAULT_BATTERY_THRESHOLD,
    DEFAULT_BLUEPRINTS_URL,
    DEFAULT_LIGHT_SIGNAL_BLINKS,
    DEFAULT_LIGHT_SIGNAL_BRIGHTNESS_PCT,
    DEFAULT_LIGHT_SIGNAL_COLOR,
    DEFAULT_LIGHT_SIGNAL_PULSE_MS,
    DEFAULT_LOGO_URL,
    DEFAULT_MONITORING_FOR_SECONDS,
    DEFAULT_MONITORING_PUSH_ENABLED,
    MONITORING_PRESET_LABELS,
    MONITORING_PRESET_OFFLINE,
    DEFAULT_NOTIFY_SERVICES,
    DEFAULT_PRESENCE_AUTO_PAUSE_MOTION,
    DEFAULT_PRESENCE_AWAY_DELAY,
    DEFAULT_PRESENCE_JITTER_MINUTES,
    DEFAULT_PRESENCE_MOTION_TIMEOUT,
    PRESENCE_COMBINE_ALL,
    PRESENCE_COMBINE_MODE_LABELS,
    DEFAULT_RSS_URL,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SILENT_HOURS,
    DEFAULT_SPOTIFY_SHOW_URL,
    DEFAULT_WAKEUP_ALARM_ENTITY,
    DEFAULT_WAKEUP_AUTO_PAUSE,
    DEFAULT_WAKEUP_DAYS,
    DEFAULT_WAKEUP_AUTO_OFF_MINUTES,
    DEFAULT_WAKEUP_DURATION,
    DEFAULT_WAKEUP_MODE,
    DEFAULT_WAKEUP_SUNRISE_COLOR,
    DEFAULT_WAKEUP_TIME,
    WAKEUP_ALARM_MANUAL,
    WAKEUP_DAYS_LABELS,
    DEFAULT_PV_BATTERY_ENTITY,
    DEFAULT_PV_INVERT_SURPLUS,
    DEFAULT_PV_SURPLUS_ENTITY,
    PV_ACTION_TURN_ON,
    PV_ACTION_TYPE_LABELS,
    PV_TRIGGER_EITHER,
    PV_TRIGGER_MODE_LABELS,
    DEFAULT_WAKEUP_POST_BRIGHTNESS_PCT,
    DEFAULT_WAKEUP_POST_COLOR_HEX,
    DEFAULT_WAKEUP_POST_KELVIN,
    DEFAULT_WAKEUP_POST_MODE,
    WAKEUP_MODE_LABELS,
    WAKEUP_POST_MODE_LABELS,
    DOMAIN,
    NOTIFY_NONE,
)
from .coordinator import normalize_notify_services, parse_hhmm_time
from .notify_helpers import get_mobile_app_services, get_notify_choices
from .presence_simulation import (
    normalize_automation_entities,
    normalize_presence_entities,
)
from .light_signal import (
    SIGNAL_DOMAINS,
    normalize_signal_color_hex,
    normalize_signal_entities,
    normalize_signal_preset,
    normalize_signal_presets,
)
from .device_monitoring import (
    MONITORABLE_DOMAINS,
    normalize_monitoring_rule,
    normalize_monitoring_rules,
)
from .presence_sensors import (
    EXTRA_DOMAINS,
    LOCATION_DOMAINS,
    MOTION_DOMAINS,
    WIFI_DOMAINS,
    normalize_presence_sensor_def,
    normalize_presence_sensor_defs,
    normalize_ssid_list,
)
from .wakeup_light import (
    get_alarm_sensor_candidates,
    normalize_post_wakeup_hex,
    normalize_post_wakeup_mode,
    normalize_wakeup_alarm_entity,
    normalize_wakeup_automations,
    normalize_wakeup_lights,
    parse_wakeup_time,
)
from .pv_surplus import (
    ALL_TARGET_DOMAINS,
    get_pv_sensor_candidates,
    normalize_pv_rule,
    normalize_pv_rules,
    normalize_sensor_entity,
)


def _build_podcast_schema(
    hass: HomeAssistant, defaults: dict, is_initial: bool = False
) -> vol.Schema:
    raw_notify = defaults.get(
        CONF_NOTIFY_SERVICES,
        defaults.get(CONF_NOTIFY_SERVICE),
    )
    if raw_notify is None:
        if is_initial:
            mobile_apps = get_mobile_app_services(hass)
            current_notify = (
                [mobile_apps[0]] if mobile_apps else list(DEFAULT_NOTIFY_SERVICES)
            )
        else:
            current_notify = list(DEFAULT_NOTIFY_SERVICES)
    else:
        current_notify = normalize_notify_services(raw_notify)

    choices = [
        selector.SelectOptionDict(value=svc_id, label=label)
        for svc_id, label in get_notify_choices(hass, current_notify)
        if svc_id != NOTIFY_NONE
    ]

    return vol.Schema(
        {
            vol.Required(
                CONF_RSS_URL, default=defaults.get(CONF_RSS_URL, DEFAULT_RSS_URL)
            ): str,
            vol.Optional(
                CONF_NOTIFY_SERVICES,
                default=current_notify,
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=choices,
                    multiple=True,
                    custom_value=True,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Optional(
                CONF_BLUEPRINTS_URL,
                default=defaults.get(CONF_BLUEPRINTS_URL) or DEFAULT_BLUEPRINTS_URL,
            ): str,
            vol.Optional(
                CONF_ALERTS_URL,
                default=defaults.get(CONF_ALERTS_URL) or DEFAULT_ALERTS_URL,
            ): str,
            vol.Required(
                CONF_SCAN_INTERVAL,
                default=int(defaults.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)),
            ): vol.All(vol.Coerce(int), vol.Range(min=5, max=1440)),
            vol.Optional(
                CONF_SPOTIFY_SHOW_URL,
                default=defaults.get(
                    CONF_SPOTIFY_SHOW_URL, DEFAULT_SPOTIFY_SHOW_URL
                ),
            ): str,
            vol.Optional(
                CONF_LOGO_URL,
                default=defaults.get(CONF_LOGO_URL) or DEFAULT_LOGO_URL,
            ): str,
        }
    )


def _build_monitoring_schema(hass: HomeAssistant, defaults: dict) -> vol.Schema:
    mode_choices = [
        selector.SelectOptionDict(value=mode_key, label=label)
        for mode_key, label in BATTERY_PUSH_MODE_LABELS.items()
    ]

    current_excluded = normalize_battery_exclusions(
        defaults.get(CONF_BATTERY_EXCLUDED_DEVICES)
    )
    battery_device_choices: list[selector.SelectOptionDict] = []
    seen_excl_values: set[str] = set()
    for dev in get_all_battery_devices(hass):
        key = dev["dedup_key"]
        if key in seen_excl_values:
            continue
        seen_excl_values.add(key)
        lvl = f" ({dev['level_formatted']})" if dev.get("level") is not None else ""
        battery_device_choices.append(
            selector.SelectOptionDict(value=key, label=f"{dev['name']}{lvl}")
        )
    for key in current_excluded:
        if key not in seen_excl_values:
            seen_excl_values.add(key)
            battery_device_choices.append(
                selector.SelectOptionDict(
                    value=key,
                    label=_resolve_excluded_display_name(hass, key),
                )
            )

    raw_bat_notify = defaults.get(CONF_BATTERY_NOTIFY_SERVICES)
    if raw_bat_notify is None:
        raw_bat_notify = defaults.get(
            CONF_NOTIFY_SERVICES,
            defaults.get(CONF_NOTIFY_SERVICE, DEFAULT_NOTIFY_SERVICES),
        )
    current_bat_notify = normalize_notify_services(raw_bat_notify)
    bat_notify_choices = [
        selector.SelectOptionDict(value=svc_id, label=label)
        for svc_id, label in get_notify_choices(hass, current_bat_notify)
        if svc_id != NOTIFY_NONE
    ]

    default_push_time = parse_hhmm_time(
        defaults.get(CONF_BATTERY_PUSH_TIME, DEFAULT_BATTERY_PUSH_TIME)
    ).strftime("%H:%M:%S")

    return vol.Schema(
        {
            vol.Required(
                CONF_BATTERY_THRESHOLD,
                default=int(
                    defaults.get(CONF_BATTERY_THRESHOLD, DEFAULT_BATTERY_THRESHOLD)
                ),
            ): vol.All(vol.Coerce(int), vol.Range(min=5, max=50)),
            vol.Optional(
                CONF_BATTERY_EXCLUDED_DEVICES,
                default=current_excluded,
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=battery_device_choices,
                    multiple=True,
                    custom_value=True,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(
                CONF_BATTERY_PUSH_ENABLED,
                default=bool(
                    defaults.get(
                        CONF_BATTERY_PUSH_ENABLED, DEFAULT_BATTERY_PUSH_ENABLED
                    )
                ),
            ): bool,
            vol.Optional(
                CONF_BATTERY_NOTIFY_SERVICES,
                default=current_bat_notify,
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=bat_notify_choices,
                    multiple=True,
                    custom_value=True,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(
                CONF_BATTERY_PUSH_MODE,
                default=str(
                    defaults.get(CONF_BATTERY_PUSH_MODE, DEFAULT_BATTERY_PUSH_MODE)
                ),
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=mode_choices,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(
                CONF_BATTERY_PUSH_TIME,
                default=default_push_time,
            ): selector.TimeSelector(),
            vol.Required(
                CONF_SILENT_HOURS,
                default=int(defaults.get(CONF_SILENT_HOURS, DEFAULT_SILENT_HOURS)),
            ): vol.All(vol.Coerce(int), vol.Range(min=1, max=168)),
        }
    )


def _build_presence_schema(defaults: dict) -> vol.Schema:
    current_entities = normalize_presence_entities(defaults.get(CONF_PRESENCE_ENTITIES))
    current_autos = normalize_automation_entities(
        defaults.get(CONF_PRESENCE_PAUSE_AUTOMATIONS)
    )
    return vol.Schema(
        {
            vol.Optional(
                CONF_PRESENCE_ENTITIES,
                default=current_entities,
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(
                    domain=["light", "switch"],
                    multiple=True,
                )
            ),
            vol.Required(
                CONF_PRESENCE_JITTER_MINUTES,
                default=int(
                    defaults.get(
                        CONF_PRESENCE_JITTER_MINUTES, DEFAULT_PRESENCE_JITTER_MINUTES
                    )
                ),
            ): vol.All(vol.Coerce(int), vol.Range(min=0, max=30)),
            vol.Required(
                CONF_PRESENCE_AUTO_PAUSE_MOTION,
                default=bool(
                    defaults.get(
                        CONF_PRESENCE_AUTO_PAUSE_MOTION,
                        DEFAULT_PRESENCE_AUTO_PAUSE_MOTION,
                    )
                ),
            ): bool,
            vol.Optional(
                CONF_PRESENCE_PAUSE_AUTOMATIONS,
                default=current_autos,
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(
                    domain=["automation"],
                    multiple=True,
                )
            ),
        }
    )


def _build_wakeup_schema(hass: HomeAssistant, defaults: dict) -> vol.Schema:
    current_lights = normalize_wakeup_lights(defaults.get(CONF_WAKEUP_ENTITIES))
    current_alarm = normalize_wakeup_alarm_entity(
        defaults.get(CONF_WAKEUP_ALARM_ENTITY, DEFAULT_WAKEUP_ALARM_ENTITY)
    )
    current_autos = normalize_wakeup_automations(
        defaults.get(CONF_WAKEUP_PAUSE_AUTOMATIONS)
    )
    alarm_choices = [
        selector.SelectOptionDict(
            value=WAKEUP_ALARM_MANUAL,
            label="🕒 Feste Uhrzeit (manuell)",
        )
    ]
    for cand in get_alarm_sensor_candidates(hass, current_alarm):
        alarm_choices.append(
            selector.SelectOptionDict(
                value=cand["entity_id"],
                label=cand["display_label"],
            )
        )
    mode_choices = [
        selector.SelectOptionDict(value=k, label=v)
        for k, v in WAKEUP_MODE_LABELS.items()
    ]
    days_choices = [
        selector.SelectOptionDict(value=k, label=v)
        for k, v in WAKEUP_DAYS_LABELS.items()
    ]
    default_t = parse_wakeup_time(
        defaults.get(CONF_WAKEUP_TIME, DEFAULT_WAKEUP_TIME)
    ).strftime("%H:%M:%S")

    return vol.Schema(
        {
            vol.Optional(
                CONF_WAKEUP_ENTITIES,
                default=current_lights,
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(
                    domain=["light"],
                    multiple=True,
                )
            ),
            vol.Optional(
                CONF_WAKEUP_ALARM_ENTITY,
                default=current_alarm,
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=alarm_choices,
                    custom_value=True,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(
                CONF_WAKEUP_MODE,
                default=str(defaults.get(CONF_WAKEUP_MODE, DEFAULT_WAKEUP_MODE)),
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=mode_choices,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(
                CONF_WAKEUP_TIME,
                default=default_t,
            ): selector.TimeSelector(),
            vol.Required(
                CONF_WAKEUP_DURATION,
                default=int(
                    defaults.get(CONF_WAKEUP_DURATION, DEFAULT_WAKEUP_DURATION)
                ),
            ): vol.All(vol.Coerce(int), vol.Range(min=1, max=120)),
            vol.Required(
                CONF_WAKEUP_AUTO_OFF_MINUTES,
                default=int(
                    defaults.get(
                        CONF_WAKEUP_AUTO_OFF_MINUTES,
                        DEFAULT_WAKEUP_AUTO_OFF_MINUTES,
                    )
                ),
            ): vol.All(vol.Coerce(int), vol.Range(min=0, max=180)),
            vol.Required(
                CONF_WAKEUP_DAYS,
                default=str(defaults.get(CONF_WAKEUP_DAYS, DEFAULT_WAKEUP_DAYS)),
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=days_choices,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(
                CONF_WAKEUP_AUTO_PAUSE,
                default=bool(
                    defaults.get(CONF_WAKEUP_AUTO_PAUSE, DEFAULT_WAKEUP_AUTO_PAUSE)
                ),
            ): bool,
            vol.Optional(
                CONF_WAKEUP_PAUSE_AUTOMATIONS,
                default=current_autos,
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(
                    domain=["automation"],
                    multiple=True,
                )
            ),
            vol.Required(
                CONF_WAKEUP_SUNRISE_COLOR,
                default=bool(
                    defaults.get(
                        CONF_WAKEUP_SUNRISE_COLOR, DEFAULT_WAKEUP_SUNRISE_COLOR
                    )
                ),
            ): bool,
            vol.Required(
                CONF_WAKEUP_POST_MODE,
                default=normalize_post_wakeup_mode(
                    defaults.get(CONF_WAKEUP_POST_MODE, DEFAULT_WAKEUP_POST_MODE)
                ),
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=[
                        selector.SelectOptionDict(value=k, label=v)
                        for k, v in WAKEUP_POST_MODE_LABELS.items()
                    ],
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(
                CONF_WAKEUP_POST_BRIGHTNESS_PCT,
                default=int(
                    defaults.get(
                        CONF_WAKEUP_POST_BRIGHTNESS_PCT,
                        DEFAULT_WAKEUP_POST_BRIGHTNESS_PCT,
                    )
                ),
            ): vol.All(vol.Coerce(int), vol.Range(min=1, max=100)),
            vol.Required(
                CONF_WAKEUP_POST_KELVIN,
                default=int(
                    defaults.get(
                        CONF_WAKEUP_POST_KELVIN, DEFAULT_WAKEUP_POST_KELVIN
                    )
                ),
            ): vol.All(vol.Coerce(int), vol.Range(min=1500, max=9000)),
            vol.Optional(
                CONF_WAKEUP_POST_COLOR_HEX,
                default=normalize_post_wakeup_hex(
                    defaults.get(
                        CONF_WAKEUP_POST_COLOR_HEX, DEFAULT_WAKEUP_POST_COLOR_HEX
                    )
                ),
            ): str,
        }
    )


def _build_pv_sensors_schema(hass: HomeAssistant, defaults: dict) -> vol.Schema:
    cur_surplus = normalize_sensor_entity(
        defaults.get(CONF_PV_SURPLUS_ENTITY, DEFAULT_PV_SURPLUS_ENTITY)
    )
    cur_battery = normalize_sensor_entity(
        defaults.get(CONF_PV_BATTERY_ENTITY, DEFAULT_PV_BATTERY_ENTITY)
    )
    power_cands, bat_cands = get_pv_sensor_candidates(hass, cur_surplus, cur_battery)

    surplus_opts = [
        selector.SelectOptionDict(value="", label="— Kein Überschuss-Sensor —"),
        *[
            selector.SelectOptionDict(value=c["entity_id"], label=c["label"])
            for c in power_cands
        ],
    ]
    bat_opts = [
        selector.SelectOptionDict(value="", label="— Kein PV-Akku-Sensor —"),
        *[
            selector.SelectOptionDict(value=c["entity_id"], label=c["label"])
            for c in bat_cands
        ],
    ]
    return vol.Schema(
        {
            vol.Optional(
                CONF_PV_SURPLUS_ENTITY, default=cur_surplus
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=surplus_opts,
                    custom_value=True,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(
                CONF_PV_INVERT_SURPLUS,
                default=bool(
                    defaults.get(CONF_PV_INVERT_SURPLUS, DEFAULT_PV_INVERT_SURPLUS)
                ),
            ): bool,
            vol.Optional(
                CONF_PV_BATTERY_ENTITY, default=cur_battery
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=bat_opts,
                    custom_value=True,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
        }
    )


def _build_pv_add_rule_schema() -> vol.Schema:
    trigger_opts = [
        selector.SelectOptionDict(value=k, label=v)
        for k, v in PV_TRIGGER_MODE_LABELS.items()
    ]
    action_opts = [
        selector.SelectOptionDict(value=k, label=v)
        for k, v in PV_ACTION_TYPE_LABELS.items()
    ]
    return vol.Schema(
        {
            vol.Required("name", default="Neue PV-Aktion"): str,
            vol.Required("trigger_mode", default=PV_TRIGGER_EITHER): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=trigger_opts,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required("min_surplus_w", default=500): vol.All(
                vol.Coerce(int), vol.Range(min=0, max=50000)
            ),
            vol.Required("min_battery_soc", default=80): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=100)
            ),
            vol.Required("delay_on_minutes", default=2): vol.All(
                vol.Coerce(int), vol.Range(min=0, max=60)
            ),
            vol.Required("action_type", default=PV_ACTION_TURN_ON): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=action_opts,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required("target_entity"): selector.EntitySelector(
                selector.EntitySelectorConfig(domain=list(ALL_TARGET_DOMAINS))
            ),
            vol.Required("once_per_day", default=False): bool,
            vol.Required("auto_off", default=False): bool,
            vol.Required("off_surplus_w", default=0): vol.All(
                vol.Coerce(int), vol.Range(min=-20000, max=50000)
            ),
            vol.Required("off_battery_soc", default=70): vol.All(
                vol.Coerce(int), vol.Range(min=0, max=100)
            ),
            vol.Required("delay_off_minutes", default=5): vol.All(
                vol.Coerce(int), vol.Range(min=0, max=60)
            ),
        }
    )


def _build_add_presence_sensor_schema() -> vol.Schema:
    mode_opts = [
        selector.SelectOptionDict(value=k, label=v)
        for k, v in PRESENCE_COMBINE_MODE_LABELS.items()
    ]
    return vol.Schema(
        {
            vol.Required("name", default="Patrick"): str,
            vol.Optional("location_entities", default=[]): selector.EntitySelector(
                selector.EntitySelectorConfig(
                    domain=list(LOCATION_DOMAINS),
                    multiple=True,
                )
            ),
            vol.Optional("wifi_entities", default=[]): selector.EntitySelector(
                selector.EntitySelectorConfig(
                    domain=list(WIFI_DOMAINS),
                    multiple=True,
                )
            ),
            vol.Optional("home_wifi_ssids", default=""): str,
            vol.Optional("motion_entities", default=[]): selector.EntitySelector(
                selector.EntitySelectorConfig(
                    domain=list(MOTION_DOMAINS),
                    multiple=True,
                )
            ),
            vol.Required(
                "motion_timeout_minutes", default=DEFAULT_PRESENCE_MOTION_TIMEOUT
            ): vol.All(vol.Coerce(int), vol.Range(min=0, max=240)),
            vol.Optional("extra_entities", default=[]): selector.EntitySelector(
                selector.EntitySelectorConfig(
                    domain=list(EXTRA_DOMAINS),
                    multiple=True,
                )
            ),
            vol.Required(
                "combine_mode", default=PRESENCE_COMBINE_ALL
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=mode_opts,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(
                "away_delay_minutes", default=DEFAULT_PRESENCE_AWAY_DELAY
            ): vol.All(vol.Coerce(int), vol.Range(min=0, max=120)),
            vol.Required("include_in_anyone_home", default=True): bool,
        }
    )


def _build_device_monitoring_push_schema(hass: HomeAssistant, defaults: dict) -> vol.Schema:
    raw_notify = defaults.get(CONF_MONITORING_NOTIFY_SERVICES)
    if raw_notify is None:
        raw_notify = defaults.get(
            CONF_NOTIFY_SERVICES,
            defaults.get(CONF_NOTIFY_SERVICE, DEFAULT_NOTIFY_SERVICES),
        )
    current_notify = normalize_notify_services(raw_notify)
    choices = [
        selector.SelectOptionDict(value=svc_id, label=label)
        for svc_id, label in get_notify_choices(hass, current_notify)
        if svc_id != NOTIFY_NONE
    ]
    return vol.Schema(
        {
            vol.Required(
                CONF_MONITORING_PUSH_ENABLED,
                default=bool(
                    defaults.get(
                        CONF_MONITORING_PUSH_ENABLED, DEFAULT_MONITORING_PUSH_ENABLED
                    )
                ),
            ): bool,
            vol.Optional(
                CONF_MONITORING_NOTIFY_SERVICES,
                default=current_notify,
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=choices,
                    multiple=True,
                    custom_value=True,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
        }
    )


def _build_device_monitoring_add_schema() -> vol.Schema:
    preset_opts = [
        selector.SelectOptionDict(value=k, label=v)
        for k, v in MONITORING_PRESET_LABELS.items()
    ]
    return vol.Schema(
        {
            vol.Required("name", default="Küche Licht Offline"): str,
            vol.Required("entity_ids"): selector.EntitySelector(
                selector.EntitySelectorConfig(
                    domain=list(MONITORABLE_DOMAINS),
                    multiple=True,
                )
            ),
            vol.Required("preset", default=MONITORING_PRESET_OFFLINE): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=preset_opts,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Optional("watch_states", default=""): str,
            vol.Required("for_seconds", default=DEFAULT_MONITORING_FOR_SECONDS): vol.All(
                vol.Coerce(int), vol.Range(min=0, max=3600)
            ),
            vol.Required("push_enabled", default=True): bool,
            vol.Required("notify_recovery", default=True): bool,
            vol.Required("log_all_changes", default=True): bool,
        }
    )


def _build_home_daily_defaults_schema(defaults: dict) -> vol.Schema:
    cur_entities = normalize_signal_entities(defaults.get(CONF_LIGHT_SIGNAL_ENTITIES))
    return vol.Schema(
        {
            vol.Optional(
                CONF_LIGHT_SIGNAL_ENTITIES, default=cur_entities
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(
                    domain=list(SIGNAL_DOMAINS),
                    multiple=True,
                )
            ),
            vol.Required(
                CONF_LIGHT_SIGNAL_COLOR,
                default=normalize_signal_color_hex(
                    defaults.get(CONF_LIGHT_SIGNAL_COLOR, DEFAULT_LIGHT_SIGNAL_COLOR)
                ),
            ): str,
            vol.Required(
                CONF_LIGHT_SIGNAL_BRIGHTNESS_PCT,
                default=int(
                    defaults.get(
                        CONF_LIGHT_SIGNAL_BRIGHTNESS_PCT,
                        DEFAULT_LIGHT_SIGNAL_BRIGHTNESS_PCT,
                    )
                ),
            ): vol.All(vol.Coerce(int), vol.Range(min=1, max=100)),
            vol.Required(
                CONF_LIGHT_SIGNAL_BLINKS,
                default=int(
                    defaults.get(CONF_LIGHT_SIGNAL_BLINKS, DEFAULT_LIGHT_SIGNAL_BLINKS)
                ),
            ): vol.All(vol.Coerce(int), vol.Range(min=1, max=10)),
            vol.Required(
                CONF_LIGHT_SIGNAL_PULSE_MS,
                default=int(
                    defaults.get(
                        CONF_LIGHT_SIGNAL_PULSE_MS, DEFAULT_LIGHT_SIGNAL_PULSE_MS
                    )
                ),
            ): vol.All(vol.Coerce(int), vol.Range(min=200, max=2000)),
        }
    )


def _build_home_daily_add_preset_schema() -> vol.Schema:
    return vol.Schema(
        {
            vol.Required("name", default="Klingel"): str,
            vol.Optional("icon", default="🔔"): str,
            vol.Optional("entity_ids", default=[]): selector.EntitySelector(
                selector.EntitySelectorConfig(
                    domain=list(SIGNAL_DOMAINS),
                    multiple=True,
                )
            ),
            vol.Required("color", default="#007AFF"): str,
            vol.Required(
                "brightness_pct", default=DEFAULT_LIGHT_SIGNAL_BRIGHTNESS_PCT
            ): vol.All(vol.Coerce(int), vol.Range(min=1, max=100)),
            vol.Required("blinks", default=DEFAULT_LIGHT_SIGNAL_BLINKS): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=10)
            ),
            vol.Required("pulse_ms", default=DEFAULT_LIGHT_SIGNAL_PULSE_MS): vol.All(
                vol.Coerce(int), vol.Range(min=200, max=2000)
            ),
        }
    )


class WohnsinnigVernetztConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Einrichtungsassistent für Wohnsinnig vernetzt."""

    VERSION = 1

    async def async_step_user(self, user_input=None):
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")

        if user_input is not None:
            return self.async_create_entry(
                title="Wohnsinnig vernetzt",
                data=dict(user_input),
            )

        return self.async_show_form(
            step_id="user",
            data_schema=_build_podcast_schema(self.hass, {}, is_initial=True),
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return WohnsinnigVernetztOptionsFlow()


class WohnsinnigVernetztOptionsFlow(config_entries.OptionsFlow):
    """Übersichtliches 3-Bereiche-Menü für alle Einstellungen."""

    def _current_merged(self) -> dict:
        current = {**self.config_entry.data, **self.config_entry.options}
        coordinator = self.hass.data.get(DOMAIN, {}).get(self.config_entry.entry_id)
        if coordinator is not None:
            current[CONF_NOTIFY_SERVICES] = list(coordinator.notify_services)
            current[CONF_BATTERY_THRESHOLD] = coordinator.battery_threshold
            current[CONF_BATTERY_EXCLUDED_DEVICES] = list(
                coordinator.battery_excluded_devices
            )
            current[CONF_SILENT_HOURS] = coordinator.silent_hours
            current[CONF_BATTERY_PUSH_ENABLED] = coordinator.battery_push_enabled
            current[CONF_BATTERY_PUSH_MODE] = coordinator.battery_push_mode
            current[CONF_BATTERY_PUSH_TIME] = coordinator.battery_push_time
            current[CONF_BATTERY_NOTIFY_SERVICES] = list(
                coordinator.get_effective_battery_notify_services()
            )
            current[CONF_PRESENCE_ENTITIES] = list(
                coordinator.presence_manager.entities
            )
            current[CONF_PRESENCE_PAUSE_AUTOMATIONS] = list(
                coordinator.presence_manager.manual_pause_automations
            )
            current[CONF_PRESENCE_AUTO_PAUSE_MOTION] = (
                coordinator.presence_manager.auto_pause_motion
            )
            current[CONF_PRESENCE_JITTER_MINUTES] = (
                coordinator.presence_manager.jitter_minutes
            )
            wm = coordinator.wakeup_manager
            current[CONF_WAKEUP_ENTITIES] = list(wm.entities)
            current[CONF_WAKEUP_ALARM_ENTITY] = wm.alarm_entity
            current[CONF_WAKEUP_MODE] = wm.mode
            current[CONF_WAKEUP_TIME] = wm.wakeup_time
            current[CONF_WAKEUP_DURATION] = wm.duration_minutes
            current[CONF_WAKEUP_AUTO_OFF_MINUTES] = wm.auto_off_minutes
            current[CONF_WAKEUP_DAYS] = wm.weekdays
            current[CONF_WAKEUP_AUTO_PAUSE] = wm.auto_pause
            current[CONF_WAKEUP_PAUSE_AUTOMATIONS] = list(wm.manual_pause_automations)
            current[CONF_WAKEUP_SUNRISE_COLOR] = wm.sunrise_color
            current[CONF_WAKEUP_POST_MODE] = wm.post_mode
            current[CONF_WAKEUP_POST_BRIGHTNESS_PCT] = wm.post_brightness_pct
            current[CONF_WAKEUP_POST_KELVIN] = wm.post_kelvin
            current[CONF_WAKEUP_POST_COLOR_HEX] = wm.post_color_hex
            pm_pv = coordinator.pv_manager
            current[CONF_PV_SURPLUS_ENTITY] = pm_pv.surplus_entity
            current[CONF_PV_BATTERY_ENTITY] = pm_pv.battery_entity
            current[CONF_PV_INVERT_SURPLUS] = pm_pv.invert_surplus
            current[CONF_PV_RULES] = list(pm_pv.rules)
            current[CONF_PRESENCE_SENSORS] = list(
                coordinator.presence_sensors_manager.sensor_defs
            )
            current[CONF_MONITORING_RULES] = list(coordinator.monitoring_manager.rules)
            current[CONF_MONITORING_PUSH_ENABLED] = (
                coordinator.monitoring_manager.push_enabled
            )
            current[CONF_MONITORING_NOTIFY_SERVICES] = list(
                coordinator.get_effective_monitoring_notify_services()
            )
            lsm = coordinator.light_signal_manager
            current[CONF_LIGHT_SIGNAL_ENTITIES] = list(lsm.default_entities)
            current[CONF_LIGHT_SIGNAL_COLOR] = lsm.default_color
            current[CONF_LIGHT_SIGNAL_BRIGHTNESS_PCT] = lsm.default_brightness_pct
            current[CONF_LIGHT_SIGNAL_BLINKS] = lsm.default_blinks
            current[CONF_LIGHT_SIGNAL_PULSE_MS] = lsm.default_pulse_ms
            current[CONF_LIGHT_SIGNAL_PRESETS] = list(lsm.presets)
        return current

    async def async_step_init(self, user_input=None):
        return self.async_show_menu(
            step_id="init",
            menu_options=["home_daily", "device_monitoring", "presence_sensors", "pv", "wakeup", "presence", "monitoring", "podcast"],
        )

    async def async_step_home_daily(self, user_input=None):
        current = self._current_merged()
        presets = normalize_signal_presets(current.get(CONF_LIGHT_SIGNAL_PRESETS))
        opts = ["home_daily_defaults", "home_daily_add_preset"]
        if presets:
            opts.append("home_daily_delete_preset")
        return self.async_show_menu(step_id="home_daily", menu_options=opts)

    async def async_step_home_daily_defaults(self, user_input=None):
        current = self._current_merged()
        if user_input is not None:
            merged = {**current, **user_input}
            merged[CONF_LIGHT_SIGNAL_ENTITIES] = normalize_signal_entities(
                merged.get(CONF_LIGHT_SIGNAL_ENTITIES)
            )
            merged[CONF_LIGHT_SIGNAL_COLOR] = normalize_signal_color_hex(
                merged.get(CONF_LIGHT_SIGNAL_COLOR)
            )
            return self.async_create_entry(title="", data=merged)

        return self.async_show_form(
            step_id="home_daily_defaults",
            data_schema=_build_home_daily_defaults_schema(current),
        )

    async def async_step_home_daily_add_preset(self, user_input=None):
        current = self._current_merged()
        if user_input is not None:
            presets = normalize_signal_presets(current.get(CONF_LIGHT_SIGNAL_PRESETS))
            new_p = normalize_signal_preset(user_input, index=len(presets) + 1)
            if new_p is not None:
                presets.append(new_p)
            merged = {**current, CONF_LIGHT_SIGNAL_PRESETS: presets}
            return self.async_create_entry(title="", data=merged)

        return self.async_show_form(
            step_id="home_daily_add_preset",
            data_schema=_build_home_daily_add_preset_schema(),
        )

    async def async_step_home_daily_delete_preset(self, user_input=None):
        current = self._current_merged()
        presets = normalize_signal_presets(current.get(CONF_LIGHT_SIGNAL_PRESETS))
        if user_input is not None:
            to_del = set(user_input.get("delete_ids") or [])
            remaining = [p for p in presets if p["id"] not in to_del]
            merged = {**current, CONF_LIGHT_SIGNAL_PRESETS: remaining}
            return self.async_create_entry(title="", data=merged)

        del_opts = [
            selector.SelectOptionDict(
                value=p["id"],
                label=f"{p.get('icon', '💡')} {p['name']} ({p['blinks']}×)",
            )
            for p in presets
        ]
        schema = vol.Schema(
            {
                vol.Optional("delete_ids", default=[]): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=del_opts,
                        multiple=True,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                )
            }
        )
        return self.async_show_form(
            step_id="home_daily_delete_preset", data_schema=schema
        )

    async def async_step_device_monitoring(self, user_input=None):
        current = self._current_merged()
        rules = normalize_monitoring_rules(current.get(CONF_MONITORING_RULES))
        opts = ["device_monitoring_add", "device_monitoring_push"]
        if rules:
            opts.append("device_monitoring_delete")
        return self.async_show_menu(step_id="device_monitoring", menu_options=opts)

    async def async_step_device_monitoring_push(self, user_input=None):
        current = self._current_merged()
        if user_input is not None:
            merged = {**current, **user_input}
            merged[CONF_MONITORING_NOTIFY_SERVICES] = normalize_notify_services(
                merged.get(CONF_MONITORING_NOTIFY_SERVICES)
            )
            return self.async_create_entry(title="", data=merged)

        return self.async_show_form(
            step_id="device_monitoring_push",
            data_schema=_build_device_monitoring_push_schema(self.hass, current),
        )

    async def async_step_device_monitoring_add(self, user_input=None):
        current = self._current_merged()
        if user_input is not None:
            rules = normalize_monitoring_rules(current.get(CONF_MONITORING_RULES))
            new_rule = normalize_monitoring_rule(user_input, index=len(rules) + 1)
            if new_rule is not None:
                rules.append(new_rule)
            merged = {**current, CONF_MONITORING_RULES: rules}
            return self.async_create_entry(title="", data=merged)

        return self.async_show_form(
            step_id="device_monitoring_add",
            data_schema=_build_device_monitoring_add_schema(),
        )

    async def async_step_device_monitoring_delete(self, user_input=None):
        current = self._current_merged()
        rules = normalize_monitoring_rules(current.get(CONF_MONITORING_RULES))
        if user_input is not None:
            to_delete = set(user_input.get("delete_ids") or [])
            remaining = [r for r in rules if r["id"] not in to_delete]
            merged = {**current, CONF_MONITORING_RULES: remaining}
            return self.async_create_entry(title="", data=merged)

        del_opts = [
            selector.SelectOptionDict(
                value=r["id"],
                label=f"{r['name']} ({len(r['entity_ids'])} Geräte)",
            )
            for r in rules
        ]
        schema = vol.Schema(
            {
                vol.Optional("delete_ids", default=[]): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=del_opts,
                        multiple=True,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                )
            }
        )
        return self.async_show_form(
            step_id="device_monitoring_delete", data_schema=schema
        )

    async def async_step_presence_sensors(self, user_input=None):
        current = self._current_merged()
        sensors = normalize_presence_sensor_defs(current.get(CONF_PRESENCE_SENSORS))
        opts = ["presence_sensors_add"]
        if sensors:
            opts.append("presence_sensors_delete")
        return self.async_show_menu(step_id="presence_sensors", menu_options=opts)

    async def async_step_presence_sensors_add(self, user_input=None):
        current = self._current_merged()
        errors: dict[str, str] = {}
        if user_input is not None:
            sensors = normalize_presence_sensor_defs(current.get(CONF_PRESENCE_SENSORS))
            payload = dict(user_input)
            payload["home_wifi_ssids"] = normalize_ssid_list(
                payload.get("home_wifi_ssids")
            )
            new_def = normalize_presence_sensor_def(payload, index=len(sensors) + 1)
            if new_def is None:
                errors["base"] = "no_presence_source"
            else:
                sensors.append(new_def)
                merged = {**current, CONF_PRESENCE_SENSORS: sensors}
                return self.async_create_entry(title="", data=merged)

        return self.async_show_form(
            step_id="presence_sensors_add",
            data_schema=_build_add_presence_sensor_schema(),
            errors=errors,
        )

    async def async_step_presence_sensors_delete(self, user_input=None):
        current = self._current_merged()
        sensors = normalize_presence_sensor_defs(current.get(CONF_PRESENCE_SENSORS))
        if user_input is not None:
            to_delete = set(user_input.get("delete_ids") or [])
            remaining = [s for s in sensors if s["id"] not in to_delete]
            merged = {**current, CONF_PRESENCE_SENSORS: remaining}
            return self.async_create_entry(title="", data=merged)

        del_opts = [
            selector.SelectOptionDict(value=s["id"], label=s["name"])
            for s in sensors
        ]
        schema = vol.Schema(
            {
                vol.Optional("delete_ids", default=[]): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=del_opts,
                        multiple=True,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                )
            }
        )
        return self.async_show_form(
            step_id="presence_sensors_delete", data_schema=schema
        )

    async def async_step_pv(self, user_input=None):
        current = self._current_merged()
        rules = normalize_pv_rules(current.get(CONF_PV_RULES))
        opts = ["pv_sensors", "pv_add_rule"]
        if rules:
            opts.append("pv_delete_rule")
        return self.async_show_menu(step_id="pv", menu_options=opts)

    async def async_step_pv_sensors(self, user_input=None):
        current = self._current_merged()
        if user_input is not None:
            merged = {**current, **user_input}
            merged[CONF_PV_SURPLUS_ENTITY] = normalize_sensor_entity(
                merged.get(CONF_PV_SURPLUS_ENTITY)
            )
            merged[CONF_PV_BATTERY_ENTITY] = normalize_sensor_entity(
                merged.get(CONF_PV_BATTERY_ENTITY)
            )
            return self.async_create_entry(title="", data=merged)

        return self.async_show_form(
            step_id="pv_sensors",
            data_schema=_build_pv_sensors_schema(self.hass, current),
        )

    async def async_step_pv_add_rule(self, user_input=None):
        current = self._current_merged()
        if user_input is not None:
            rules = normalize_pv_rules(current.get(CONF_PV_RULES))
            new_rule = normalize_pv_rule(user_input, index=len(rules) + 1)
            if new_rule is not None:
                rules.append(new_rule)
            merged = {**current, CONF_PV_RULES: rules}
            return self.async_create_entry(title="", data=merged)

        return self.async_show_form(
            step_id="pv_add_rule",
            data_schema=_build_pv_add_rule_schema(),
        )

    async def async_step_pv_delete_rule(self, user_input=None):
        current = self._current_merged()
        rules = normalize_pv_rules(current.get(CONF_PV_RULES))
        if user_input is not None:
            to_delete = set(user_input.get("delete_ids") or [])
            remaining = [r for r in rules if r["id"] not in to_delete]
            merged = {**current, CONF_PV_RULES: remaining}
            return self.async_create_entry(title="", data=merged)

        del_opts = [
            selector.SelectOptionDict(
                value=r["id"],
                label=f"{r['name']} ({r['target_entity']})",
            )
            for r in rules
        ]
        schema = vol.Schema(
            {
                vol.Optional("delete_ids", default=[]): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=del_opts,
                        multiple=True,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                )
            }
        )
        return self.async_show_form(step_id="pv_delete_rule", data_schema=schema)

    async def async_step_wakeup(self, user_input=None):
        current = self._current_merged()
        if user_input is not None:
            merged = {**current, **user_input}
            merged[CONF_WAKEUP_ENTITIES] = normalize_wakeup_lights(
                merged.get(CONF_WAKEUP_ENTITIES)
            )
            merged[CONF_WAKEUP_ALARM_ENTITY] = normalize_wakeup_alarm_entity(
                merged.get(CONF_WAKEUP_ALARM_ENTITY)
            )
            merged[CONF_WAKEUP_PAUSE_AUTOMATIONS] = normalize_wakeup_automations(
                merged.get(CONF_WAKEUP_PAUSE_AUTOMATIONS)
            )
            merged[CONF_WAKEUP_TIME] = parse_wakeup_time(
                merged.get(CONF_WAKEUP_TIME)
            ).strftime("%H:%M")
            merged[CONF_WAKEUP_POST_MODE] = normalize_post_wakeup_mode(
                merged.get(CONF_WAKEUP_POST_MODE)
            )
            merged[CONF_WAKEUP_POST_COLOR_HEX] = normalize_post_wakeup_hex(
                merged.get(CONF_WAKEUP_POST_COLOR_HEX)
            )
            return self.async_create_entry(title="", data=merged)

        return self.async_show_form(
            step_id="wakeup",
            data_schema=_build_wakeup_schema(self.hass, current),
        )

    async def async_step_presence(self, user_input=None):
        current = self._current_merged()
        if user_input is not None:
            merged = {**current, **user_input}
            merged[CONF_PRESENCE_ENTITIES] = normalize_presence_entities(
                merged.get(CONF_PRESENCE_ENTITIES)
            )
            merged[CONF_PRESENCE_PAUSE_AUTOMATIONS] = normalize_automation_entities(
                merged.get(CONF_PRESENCE_PAUSE_AUTOMATIONS)
            )
            return self.async_create_entry(title="", data=merged)

        return self.async_show_form(
            step_id="presence",
            data_schema=_build_presence_schema(current),
        )

    async def async_step_monitoring(self, user_input=None):
        current = self._current_merged()
        if user_input is not None:
            merged = {**current, **user_input}
            merged[CONF_BATTERY_PUSH_TIME] = parse_hhmm_time(
                merged.get(CONF_BATTERY_PUSH_TIME)
            ).strftime("%H:%M")
            merged[CONF_BATTERY_NOTIFY_SERVICES] = normalize_notify_services(
                merged.get(CONF_BATTERY_NOTIFY_SERVICES)
            )
            merged[CONF_BATTERY_EXCLUDED_DEVICES] = normalize_battery_exclusions(
                [
                    resolve_exclusion_key(self.hass, item)
                    for item in normalize_battery_exclusions(
                        merged.get(CONF_BATTERY_EXCLUDED_DEVICES)
                    )
                ]
            )
            return self.async_create_entry(title="", data=merged)

        return self.async_show_form(
            step_id="monitoring",
            data_schema=_build_monitoring_schema(self.hass, current),
        )

    async def async_step_podcast(self, user_input=None):
        current = self._current_merged()
        if user_input is not None:
            merged = {**current, **user_input}
            return self.async_create_entry(title="", data=merged)

        return self.async_show_form(
            step_id="podcast",
            data_schema=_build_podcast_schema(self.hass, current, is_initial=False),
        )
