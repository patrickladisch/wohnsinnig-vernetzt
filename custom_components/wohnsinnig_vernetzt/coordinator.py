"""DataUpdateCoordinator für RSS-Feed, Blueprint-Updates, Infografiken, Eilmeldungen & Batterie-Check."""

from __future__ import annotations

from datetime import datetime, time, timedelta
import email.utils
import html
import logging
import re
import xml.etree.ElementTree as ET

import aiohttp

from homeassistant.core import CALLBACK_TYPE, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .alerts import parse_alerts_payload, sync_alert_repair_issues
from .blueprints import (
    HTTP_HEADERS,
    annotate_installed_status,
    build_safe_filename,
    compute_yaml_hash,
    extract_blueprints_from_js_blob,
    match_episode_infographic,
    normalize_blueprint_url,
    parse_blueprints_catalog_with_hints,
    parse_infographics_from_html,
    validate_blueprint_yaml,
    write_blueprint_file,
)
from .const import (
    ACTION_MARK_SEEN,
    ACTION_PLAY_LATEST,
    BATTERY_PUSH_MODE_IMMEDIATE,
    BATTERY_PUSH_MODE_SCHEDULED,
    BROWSER_TARGET,
    DEFAULT_ALERTS_URL,
    DEFAULT_BATTERY_PUSH_ENABLED,
    DEFAULT_BATTERY_PUSH_MODE,
    DEFAULT_BATTERY_PUSH_TIME,
    DEFAULT_BATTERY_RESET_MIN,
    DEFAULT_BATTERY_THRESHOLD,
    DEFAULT_BLUEPRINTS_URL,
    DEFAULT_PRESENCE_AUTO_PAUSE_MOTION,
    DEFAULT_PRESENCE_JITTER_MINUTES,
    DEFAULT_SILENT_HOURS,
    DEFAULT_WAKEUP_ALARM_ENTITY,
    DEFAULT_WAKEUP_AUTO_PAUSE,
    DEFAULT_WAKEUP_DAYS,
    DEFAULT_WAKEUP_AUTO_OFF_MINUTES,
    DEFAULT_WAKEUP_DURATION,
    DEFAULT_WAKEUP_MODE,
    DEFAULT_WAKEUP_SUNRISE_COLOR,
    DEFAULT_PV_BATTERY_ENTITY,
    DEFAULT_PV_INVERT_SURPLUS,
    DEFAULT_LIGHT_SIGNAL_BLINKS,
    DEFAULT_LIGHT_SIGNAL_BRIGHTNESS_PCT,
    DEFAULT_LIGHT_SIGNAL_COLOR,
    DEFAULT_LIGHT_SIGNAL_PULSE_MS,
    DEFAULT_MONITORING_PUSH_ENABLED,
    DEFAULT_PV_SURPLUS_ENTITY,
    DEFAULT_WAKEUP_POST_BRIGHTNESS_PCT,
    DEFAULT_WAKEUP_POST_COLOR_HEX,
    DEFAULT_WAKEUP_POST_KELVIN,
    DEFAULT_WAKEUP_POST_MODE,
    DEFAULT_WAKEUP_TIME,
    DOMAIN,
    EVENT_ALERT_RECEIVED,
    EVENT_BATTERY_CHECK_COMPLETED,
    EVENT_BATTERY_PUSH_SENT,
    EVENT_BLUEPRINT_IMPORTED,
    EVENT_NEW_EPISODE,
    EVENT_SILENT_SENSORS_COMPLETED,
    NOTIFY_ALL_MOBILE_APPS,
    NOTIFY_NONE,
    SIGNAL_NEW_EPISODE,
    STORAGE_KEY,
    STORAGE_VERSION,
)
from .notify_helpers import get_mobile_app_services
from .battery_check import (
    normalize_battery_exclusions,
    resolve_exclusion_key,
    run_battery_check,
)
from .silent_sensors import run_silent_sensors_check
from .presence_simulation import (
    PresenceSimulationManager,
    normalize_automation_entities,
    normalize_presence_entities,
)
from .wakeup_light import (
    WakeUpLightManager,
    normalize_post_wakeup_hex,
    normalize_post_wakeup_mode,
    normalize_wakeup_alarm_entity,
    normalize_wakeup_automations,
    normalize_wakeup_lights,
    parse_wakeup_time,
)
from .pv_surplus import (
    PvSurplusManager,
    normalize_pv_rules,
    normalize_sensor_entity,
)
from .presence_sensors import (
    PresenceSensorsManager,
    normalize_presence_sensor_defs,
)
from .device_monitoring import (
    DeviceMonitoringManager,
    normalize_monitoring_rules,
)
from .light_signal import (
    LightSignalManager,
    normalize_signal_color_hex,
    normalize_signal_entities,
    normalize_signal_presets,
)

_LOGGER = logging.getLogger(__name__)
ITUNES_NS = "http://www.itunes.com/dtds/podcast-1.0.dtd"


def normalize_notify_services(raw: str | list[str] | None) -> list[str]:
    """Wandelt Einzelstring oder Liste sauber in eine Liste von Diensten um."""
    if not raw:
        return []
    if isinstance(raw, str):
        return [item.strip() for item in raw.split(",") if item.strip()]
    return [str(item).strip() for item in raw if str(item).strip()]


def extract_spotify_show_id(raw: str | None) -> str:
    """Extrahiert eine Spotify-Show-ID aus URL, URI oder direkter ID."""
    if not raw:
        return ""
    val = raw.strip()
    if not val:
        return ""
    match = re.search(r"spotify\.com/show/([A-Za-z0-9]+)", val)
    if match:
        return match.group(1)
    match = re.search(r"spotify:show:([A-Za-z0-9]+)", val)
    if match:
        return match.group(1)
    if re.fullmatch(r"[A-Za-z0-9]{15,30}", val):
        return val
    return ""


def _parse_duration_seconds(raw: str | None) -> int | None:
    """Konvertiert itunes:duration in Sekunden für HA-Media-Player."""
    if not raw:
        return None
    raw = raw.strip()
    if raw.isdigit():
        return int(raw)
    parts = raw.split(":")
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return None
    if len(nums) == 3:
        return nums[0] * 3600 + nums[1] * 60 + nums[2]
    if len(nums) == 2:
        return nums[0] * 60 + nums[1]
    return None


def _format_duration(raw: str | None) -> str:
    """Formatiert Sekunden oder HH:MM:SS sauber lesbar."""
    if not raw:
        return ""
    raw = raw.strip()
    if raw.isdigit():
        total = int(raw)
        hours, remainder = divmod(total, 3600)
        minutes, seconds = divmod(remainder, 60)
        if hours > 0:
            return f"{hours}:{minutes:02d}:{seconds:02d}"
        return f"{minutes}:{seconds:02d}"
    return raw


def _clean_html(raw: str | None) -> str:
    """Entfernt HTML-Tags aus den Shownotes."""
    if not raw:
        return ""
    text = re.sub(r"<[^>]+>", " ", raw)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _format_date(raw: str | None) -> str:
    """Wandelt das RSS-Datum in DD.MM.YYYY um."""
    if not raw:
        return ""
    try:
        dt = email.utils.parsedate_to_datetime(raw)
        return dt.strftime("%d.%m.%Y")
    except (TypeError, ValueError):
        return raw


def _parse_rss(xml_text: str, override_logo_url: str = "") -> dict:
    """Parst den Podcast-RSS-Feed unter Beibehaltung der originalen Tracking-URLs."""
    root = ET.fromstring(xml_text)
    channel = root.find("channel")
    if channel is None:
        raise ValueError("Ungültiger RSS-Feed: Kein <channel>-Element gefunden.")

    podcast_title = (channel.findtext("title") or "Wohnsinnig vernetzt").strip()
    podcast_desc = _clean_html(channel.findtext("description"))
    podcast_link = (channel.findtext("link") or "").strip()

    rss_podcast_image = ""
    itunes_img = channel.find(f"{{{ITUNES_NS}}}image")
    if itunes_img is not None and itunes_img.attrib.get("href"):
        rss_podcast_image = itunes_img.attrib["href"]
    else:
        img_url = channel.findtext("image/url")
        if img_url:
            rss_podcast_image = img_url.strip()

    podcast_image = override_logo_url.strip() or rss_podcast_image

    episodes = []
    for idx, item in enumerate(channel.findall("item"), start=1):
        enclosure = item.find("enclosure")
        audio_url = enclosure.attrib.get("url", "") if enclosure is not None else ""
        if not audio_url:
            continue

        title = (item.findtext("title") or f"Folge {idx}").strip()
        guid = (item.findtext("guid") or audio_url or title).strip()
        pub_date = _format_date(item.findtext("pubDate"))
        raw_dur = item.findtext(f"{{{ITUNES_NS}}}duration")
        duration = _format_duration(raw_dur)
        duration_sec = _parse_duration_seconds(raw_dur)
        description = _clean_html(item.findtext("description"))
        episode_link = (item.findtext("link") or "").strip()

        ep_itunes_img = item.find(f"{{{ITUNES_NS}}}image")
        rss_ep_image = (
            ep_itunes_img.attrib["href"]
            if ep_itunes_img is not None and ep_itunes_img.attrib.get("href")
            else rss_podcast_image
        )
        ep_image = podcast_image if override_logo_url.strip() else rss_ep_image

        raw_ep_num = (item.findtext(f"{{{ITUNES_NS}}}episode") or "").strip()
        parsed_ep_num = int(raw_ep_num) if raw_ep_num.isdigit() and int(raw_ep_num) > 0 else None

        episodes.append(
            {
                "guid": guid,
                "episode_number": parsed_ep_num,
                "title": title,
                "pub_date": pub_date,
                "duration": duration,
                "duration_sec": duration_sec,
                "description": description[:400],
                "audio_url": audio_url,
                "link": episode_link,
                "image": ep_image,
                "rss_image": rss_ep_image,
            }
        )

    # Episodennummern zuweisen (bevorzugt explizite itunes:episode, sonst chronologisch)
    total_episodes = len(episodes)
    for pos, ep in enumerate(episodes):
        if not isinstance(ep.get("episode_number"), int) or ep["episode_number"] <= 0:
            ep["episode_number"] = total_episodes - pos

    return {
        "title": podcast_title,
        "description": podcast_desc,
        "link": podcast_link,
        "image": podcast_image,
        "rss_image": rss_podcast_image,
        "episodes": episodes,
    }



def parse_hhmm_time(raw: str | time | None, fallback: str = DEFAULT_BATTERY_PUSH_TIME) -> time:
    """Parst 'HH:MM' oder datetime.time sicher in ein time-Objekt."""
    if isinstance(raw, time):
        return time(hour=raw.hour, minute=raw.minute, second=0)
    text = str(raw or fallback).strip()
    parts = text.split(":")
    try:
        hour = int(parts[0])
        minute = int(parts[1]) if len(parts) > 1 else 0
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return time(hour=hour, minute=minute, second=0)
    except (ValueError, IndexError):
        pass
    fb_parts = fallback.split(":")
    return time(hour=int(fb_parts[0]), minute=int(fb_parts[1]), second=0)


class WohnsinnigVernetztCoordinator(DataUpdateCoordinator[dict]):
    """Zentraler Coordinator für Podcast, Blueprint-Updates, Infografiken, Eilmeldungen & Batterie-Check."""

    def __init__(
        self,
        hass: HomeAssistant,
        rss_url: str,
        notify_services: list[str],
        scan_interval_minutes: int,
        logo_url: str = "",
        spotify_show_url: str = "",
        blueprints_url: str = DEFAULT_BLUEPRINTS_URL,
        alerts_url: str = DEFAULT_ALERTS_URL,
        battery_threshold: int = DEFAULT_BATTERY_THRESHOLD,
        battery_excluded_devices: list[str] | None = None,
        silent_hours: int = DEFAULT_SILENT_HOURS,
        battery_push_enabled: bool = DEFAULT_BATTERY_PUSH_ENABLED,
        battery_push_mode: str = DEFAULT_BATTERY_PUSH_MODE,
        battery_push_time: str = DEFAULT_BATTERY_PUSH_TIME,
        battery_notify_services: list[str] | None = None,
        presence_entities: list[str] | None = None,
        presence_pause_automations: list[str] | None = None,
        presence_auto_pause_motion: bool = DEFAULT_PRESENCE_AUTO_PAUSE_MOTION,
        presence_jitter_minutes: int = DEFAULT_PRESENCE_JITTER_MINUTES,
        wakeup_entities: list[str] | None = None,
        wakeup_alarm_entity: str = DEFAULT_WAKEUP_ALARM_ENTITY,
        wakeup_mode: str = DEFAULT_WAKEUP_MODE,
        wakeup_time: str = DEFAULT_WAKEUP_TIME,
        wakeup_duration: int = DEFAULT_WAKEUP_DURATION,
        wakeup_auto_off_minutes: int = DEFAULT_WAKEUP_AUTO_OFF_MINUTES,
        wakeup_days: str = DEFAULT_WAKEUP_DAYS,
        wakeup_auto_pause: bool = DEFAULT_WAKEUP_AUTO_PAUSE,
        wakeup_pause_automations: list[str] | None = None,
        wakeup_sunrise_color: bool = DEFAULT_WAKEUP_SUNRISE_COLOR,
        wakeup_post_mode: str = DEFAULT_WAKEUP_POST_MODE,
        wakeup_post_brightness_pct: int = DEFAULT_WAKEUP_POST_BRIGHTNESS_PCT,
        wakeup_post_kelvin: int = DEFAULT_WAKEUP_POST_KELVIN,
        wakeup_post_color_hex: str = DEFAULT_WAKEUP_POST_COLOR_HEX,
        pv_surplus_entity: str = DEFAULT_PV_SURPLUS_ENTITY,
        pv_battery_entity: str = DEFAULT_PV_BATTERY_ENTITY,
        pv_invert_surplus: bool = DEFAULT_PV_INVERT_SURPLUS,
        pv_rules: list[dict] | None = None,
        presence_sensors: list[dict] | None = None,
        monitoring_rules: list[dict] | None = None,
        monitoring_push_enabled: bool = DEFAULT_MONITORING_PUSH_ENABLED,
        monitoring_notify_services: list[str] | None = None,
        light_signal_entities: list[str] | None = None,
        light_signal_color: str = DEFAULT_LIGHT_SIGNAL_COLOR,
        light_signal_brightness_pct: int = DEFAULT_LIGHT_SIGNAL_BRIGHTNESS_PCT,
        light_signal_blinks: int = DEFAULT_LIGHT_SIGNAL_BLINKS,
        light_signal_pulse_ms: int = DEFAULT_LIGHT_SIGNAL_PULSE_MS,
        light_signal_presets: list[dict] | None = None,
        default_target: str = BROWSER_TARGET,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(minutes=scan_interval_minutes),
        )
        self.rss_url = rss_url
        self.blueprints_url = (blueprints_url or DEFAULT_BLUEPRINTS_URL).strip()
        self.alerts_url = (alerts_url or DEFAULT_ALERTS_URL).strip()
        self.logo_url = logo_url.strip()
        self.spotify_show_url = spotify_show_url.strip()
        self.spotify_show_id = extract_spotify_show_id(self.spotify_show_url)

        self._config_battery_threshold = max(5, min(50, int(battery_threshold or DEFAULT_BATTERY_THRESHOLD)))
        self.battery_threshold = self._config_battery_threshold

        self._config_battery_excluded = normalize_battery_exclusions(battery_excluded_devices)
        self.battery_excluded_devices: list[str] = list(self._config_battery_excluded)

        self._config_silent_hours = max(1, min(168, int(silent_hours or DEFAULT_SILENT_HOURS)))
        self.silent_hours = self._config_silent_hours

        self._config_battery_push_enabled = bool(battery_push_enabled)
        self.battery_push_enabled = self._config_battery_push_enabled

        valid_mode = (
            battery_push_mode
            if battery_push_mode in (BATTERY_PUSH_MODE_SCHEDULED, BATTERY_PUSH_MODE_IMMEDIATE)
            else DEFAULT_BATTERY_PUSH_MODE
        )
        self._config_battery_push_mode = valid_mode
        self.battery_push_mode = valid_mode

        norm_time = parse_hhmm_time(battery_push_time).strftime("%H:%M")
        self._config_battery_push_time = norm_time
        self.battery_push_time = norm_time

        self._config_notify_services = list(notify_services)
        self.notify_services = list(notify_services)
        self._config_battery_notify_services: list[str] | None = (
            normalize_notify_services(battery_notify_services)
            if battery_notify_services is not None
            else None
        )
        self.battery_notify_services: list[str] | None = (
            list(self._config_battery_notify_services)
            if self._config_battery_notify_services is not None
            else None
        )
        self._config_monitoring_notify_services: list[str] | None = (
            normalize_notify_services(monitoring_notify_services)
            if monitoring_notify_services is not None
            else None
        )
        self.monitoring_notify_services: list[str] | None = (
            list(self._config_monitoring_notify_services)
            if self._config_monitoring_notify_services is not None
            else None
        )
        self._config_monitoring_push_enabled: bool = bool(monitoring_push_enabled)

        self._store: Store[dict] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self._seen_guids: set[str] | None = None
        self._seen_alert_ids: set[str] = set()
        self._remote_bp_cache: dict[str, dict] = {}
        self._tracked_issue_ids: set[str] = set()
        self.notified_low_batteries: dict[str, dict] = {}
        self._unsub_battery_timer: CALLBACK_TYPE | None = None

        self.notifications_enabled: bool = True
        self.alerts_enabled: bool = True
        self.selected_episode_guid: str | None = None
        self.acknowledged_latest_guid: str | None = None
        self.acknowledged_latest_title: str = ""
        self.selected_blueprint_id: str | None = None
        self.target_entity: str = default_target or BROWSER_TARGET
        self.playback_state: str = "idle"
        self.play_command_id: int = 0
        self.last_command_action: str = "idle"
        self.blueprints_last_error: str | None = None
        self.battery_check_result: dict = {
            "status": "Ausstehend",
            "summary_text": "Prüfung ausstehend",
            "low_battery_count": 0,
            "battery_threshold": self.battery_threshold,
            "checked_at": "",
            "geraete": [],
            "devices": [],
            "excluded_count": 0,
            "excluded_names": [],
            "excluded_devices": [],
            "all_battery_levels": {},
        }
        self.silent_sensors_result: dict = {
            "status": "Ausstehend",
            "summary_text": "Prüfung ausstehend",
            "silent_count": 0,
            "silent_hours": self.silent_hours,
            "checked_at": "",
            "geraete": [],
            "devices": [],
        }
        self.presence_config_request_id: int = 0
        self.presence_config_request_user: str | None = None
        self.wakeup_config_request_id: int = 0
        self.wakeup_config_request_user: str | None = None
        self.pv_config_request_id: int = 0
        self.pv_config_request_user: str | None = None
        self.presence_sensors_config_request_id: int = 0
        self.presence_sensors_config_request_user: str | None = None
        self.monitoring_config_request_id: int = 0
        self.monitoring_config_request_user: str | None = None
        self.home_daily_config_request_id: int = 0
        self.home_daily_config_request_user: str | None = None
        self._persisted_presence_enabled: bool = False
        self._persisted_paused_automations: list[str] = []
        self.presence_manager = PresenceSimulationManager(
            hass=hass,
            on_update=self.async_update_listeners,
            entities=normalize_presence_entities(presence_entities),
            manual_pause_automations=normalize_automation_entities(
                presence_pause_automations
            ),
            auto_pause_motion=presence_auto_pause_motion,
            jitter_minutes=presence_jitter_minutes,
        )

        self._config_wakeup_alarm_entity = normalize_wakeup_alarm_entity(wakeup_alarm_entity)
        self._config_wakeup_mode = str(wakeup_mode or DEFAULT_WAKEUP_MODE)
        self._config_wakeup_time = parse_wakeup_time(wakeup_time).strftime("%H:%M")
        self._config_wakeup_duration = max(1, min(120, int(wakeup_duration or DEFAULT_WAKEUP_DURATION)))
        self._config_wakeup_auto_off_minutes = max(0, min(180, int(wakeup_auto_off_minutes or 0)))
        self._config_wakeup_days = str(wakeup_days or DEFAULT_WAKEUP_DAYS)
        self._config_wakeup_auto_pause = bool(wakeup_auto_pause)
        self._config_wakeup_sunrise_color = bool(wakeup_sunrise_color)
        self._config_wakeup_post_mode = normalize_post_wakeup_mode(wakeup_post_mode)
        self._config_wakeup_post_brightness_pct = max(1, min(100, int(wakeup_post_brightness_pct or DEFAULT_WAKEUP_POST_BRIGHTNESS_PCT)))
        self._config_wakeup_post_kelvin = max(1500, min(9000, int(wakeup_post_kelvin or DEFAULT_WAKEUP_POST_KELVIN)))
        self._config_wakeup_post_color_hex = normalize_post_wakeup_hex(wakeup_post_color_hex)
        self._persisted_wakeup_enabled: bool = True
        self._persisted_wakeup_paused: list[str] = []

        self.wakeup_manager = WakeUpLightManager(
            hass=hass,
            on_update=self.async_update_listeners,
            on_persist=self._async_save_state,
            entities=normalize_wakeup_lights(wakeup_entities),
            alarm_entity=self._config_wakeup_alarm_entity,
            mode=self._config_wakeup_mode,
            wakeup_time=self._config_wakeup_time,
            duration_minutes=self._config_wakeup_duration,
            auto_off_minutes=self._config_wakeup_auto_off_minutes,
            weekdays=self._config_wakeup_days,
            auto_pause=self._config_wakeup_auto_pause,
            manual_pause_automations=normalize_wakeup_automations(
                wakeup_pause_automations
            ),
            sunrise_color=self._config_wakeup_sunrise_color,
            post_mode=self._config_wakeup_post_mode,
            post_brightness_pct=self._config_wakeup_post_brightness_pct,
            post_kelvin=self._config_wakeup_post_kelvin,
            post_color_hex=self._config_wakeup_post_color_hex,
        )

        self._persisted_pv_enabled: bool = False
        self._persisted_pv_triggered_today: dict[str, str] = {}
        self._persisted_pv_active_rules: list[str] = []
        self.pv_manager = PvSurplusManager(
            hass=hass,
            on_update=self.async_update_listeners,
            on_persist=self._async_save_state,
            surplus_entity=normalize_sensor_entity(pv_surplus_entity),
            battery_entity=normalize_sensor_entity(pv_battery_entity),
            invert_surplus=bool(pv_invert_surplus),
            rules=normalize_pv_rules(pv_rules or []),
        )

        self._persisted_ps_motion_ts: dict[str, float] = {}
        self._persisted_ps_states: dict[str, bool] = {}
        self.presence_sensors_manager = PresenceSensorsManager(
            hass=hass,
            on_update=self.async_update_listeners,
            on_persist=self._async_save_state,
            sensor_defs=normalize_presence_sensor_defs(presence_sensors or []),
        )

        self._persisted_monitoring_enabled: bool = True
        self.monitoring_manager = DeviceMonitoringManager(
            hass=hass,
            on_update=self.async_update_listeners,
            on_persist=self._async_save_state,
            get_notify_services=self._resolve_active_monitoring_notify_services,
            rules=normalize_monitoring_rules(monitoring_rules or []),
            push_enabled=self._config_monitoring_push_enabled,
        )

        self._config_ls_color = normalize_signal_color_hex(light_signal_color)
        self._config_ls_brightness = max(1, min(100, int(light_signal_brightness_pct or DEFAULT_LIGHT_SIGNAL_BRIGHTNESS_PCT)))
        self._config_ls_blinks = max(1, min(10, int(light_signal_blinks or DEFAULT_LIGHT_SIGNAL_BLINKS)))
        self._config_ls_pulse_ms = max(200, min(2000, int(light_signal_pulse_ms or DEFAULT_LIGHT_SIGNAL_PULSE_MS)))
        self.light_signal_manager = LightSignalManager(
            hass=hass,
            on_update=self.async_update_listeners,
            on_persist=self._async_save_state,
            default_entities=normalize_signal_entities(light_signal_entities or []),
            default_color=self._config_ls_color,
            default_brightness_pct=self._config_ls_brightness,
            default_blinks=self._config_ls_blinks,
            default_pulse_ms=self._config_ls_pulse_ms,
            presets=normalize_signal_presets(light_signal_presets or []),
        )
        self._presence_initialized: bool = False
        self._wakeup_initialized: bool = False
        self._pv_initialized: bool = False
        self._ps_initialized: bool = False
        self._monitoring_initialized: bool = False
        self._state_loaded: bool = False

    async def _async_load_state(self) -> None:
        if self._state_loaded:
            return
        stored = await self._store.async_load()
        if isinstance(stored, dict):
            if isinstance(stored.get("guids"), list):
                self._seen_guids = set(stored["guids"])
            if isinstance(stored.get("seen_alert_ids"), list):
                self._seen_alert_ids = set(stored["seen_alert_ids"])
            if isinstance(stored.get("remote_bp_cache"), dict):
                self._remote_bp_cache = stored["remote_bp_cache"]
            if isinstance(stored.get("notified_low_batteries"), dict):
                self.notified_low_batteries = dict(stored["notified_low_batteries"])
            if isinstance(stored.get("notifications_enabled"), bool):
                self.notifications_enabled = stored["notifications_enabled"]
            if isinstance(stored.get("alerts_enabled"), bool):
                self.alerts_enabled = stored["alerts_enabled"]
            if isinstance(stored.get("selected_episode_guid"), str):
                self.selected_episode_guid = stored["selected_episode_guid"]
            if isinstance(stored.get("acknowledged_latest_guid"), str):
                self.acknowledged_latest_guid = stored["acknowledged_latest_guid"]
            if isinstance(stored.get("acknowledged_latest_title"), str):
                self.acknowledged_latest_title = stored["acknowledged_latest_title"]
            if isinstance(stored.get("selected_blueprint_id"), str):
                self.selected_blueprint_id = stored["selected_blueprint_id"]
            if isinstance(stored.get("target_entity"), str) and stored["target_entity"]:
                self.target_entity = stored["target_entity"]

            if (
                isinstance(stored.get("notify_services"), list)
                and stored.get("last_config_notify_services") == self._config_notify_services
            ):
                self.notify_services = [str(s) for s in stored["notify_services"] if s]

            if (
                "battery_notify_services" in stored
                and stored.get("last_config_battery_notify_services")
                == self._config_battery_notify_services
            ):
                raw_bat_notify = stored.get("battery_notify_services")
                if raw_bat_notify is None:
                    self.battery_notify_services = None
                elif isinstance(raw_bat_notify, list):
                    self.battery_notify_services = [
                        str(s) for s in raw_bat_notify if s
                    ]

            if (
                isinstance(stored.get("battery_threshold"), int)
                and stored.get("last_config_battery_threshold") == self._config_battery_threshold
            ):
                self.battery_threshold = max(5, min(50, stored["battery_threshold"]))

            if (
                isinstance(stored.get("battery_excluded_devices"), list)
                and stored.get("last_config_battery_excluded") == self._config_battery_excluded
            ):
                self.battery_excluded_devices = normalize_battery_exclusions(
                    stored["battery_excluded_devices"]
                )

            if (
                isinstance(stored.get("silent_hours"), int)
                and stored.get("last_config_silent_hours") == self._config_silent_hours
            ):
                self.silent_hours = max(1, min(168, stored["silent_hours"]))

            if (
                isinstance(stored.get("battery_push_enabled"), bool)
                and stored.get("last_config_battery_push_enabled") == self._config_battery_push_enabled
            ):
                self.battery_push_enabled = stored["battery_push_enabled"]

            if (
                isinstance(stored.get("battery_push_mode"), str)
                and stored["battery_push_mode"] in (BATTERY_PUSH_MODE_SCHEDULED, BATTERY_PUSH_MODE_IMMEDIATE)
                and stored.get("last_config_battery_push_mode") == self._config_battery_push_mode
            ):
                self.battery_push_mode = stored["battery_push_mode"]

            if (
                isinstance(stored.get("battery_push_time"), str)
                and stored.get("last_config_battery_push_time") == self._config_battery_push_time
            ):
                self.battery_push_time = parse_hhmm_time(stored["battery_push_time"]).strftime("%H:%M")

            if isinstance(stored.get("presence_enabled"), bool):
                self._persisted_presence_enabled = stored["presence_enabled"]
            if isinstance(stored.get("presence_paused_automations"), list):
                self._persisted_paused_automations = normalize_automation_entities(
                    stored["presence_paused_automations"]
                )
            if isinstance(stored.get("wakeup_enabled"), bool):
                self._persisted_wakeup_enabled = stored["wakeup_enabled"]
            if isinstance(stored.get("wakeup_paused_automations"), list):
                self._persisted_wakeup_paused = normalize_wakeup_automations(
                    stored["wakeup_paused_automations"]
                )
            if (
                isinstance(stored.get("wakeup_alarm_entity"), str)
                and stored.get("last_config_wakeup_alarm_entity") == self._config_wakeup_alarm_entity
            ):
                self.wakeup_manager.alarm_entity = normalize_wakeup_alarm_entity(
                    stored["wakeup_alarm_entity"]
                )
            if (
                isinstance(stored.get("wakeup_mode"), str)
                and stored.get("last_config_wakeup_mode") == self._config_wakeup_mode
            ):
                self.wakeup_manager.mode = stored["wakeup_mode"]
            if (
                isinstance(stored.get("wakeup_time"), str)
                and stored.get("last_config_wakeup_time") == self._config_wakeup_time
            ):
                self.wakeup_manager.wakeup_time = parse_wakeup_time(stored["wakeup_time"]).strftime("%H:%M")
            if (
                isinstance(stored.get("wakeup_duration"), int)
                and stored.get("last_config_wakeup_duration") == self._config_wakeup_duration
            ):
                self.wakeup_manager.duration_minutes = max(1, min(120, stored["wakeup_duration"]))
            if (
                isinstance(stored.get("wakeup_auto_off_minutes"), int)
                and stored.get("last_config_wakeup_auto_off_minutes") == self._config_wakeup_auto_off_minutes
            ):
                self.wakeup_manager.auto_off_minutes = max(0, min(180, stored["wakeup_auto_off_minutes"]))
            if (
                isinstance(stored.get("wakeup_days"), str)
                and stored.get("last_config_wakeup_days") == self._config_wakeup_days
            ):
                self.wakeup_manager.weekdays = stored["wakeup_days"]
            if (
                isinstance(stored.get("wakeup_auto_pause"), bool)
                and stored.get("last_config_wakeup_auto_pause") == self._config_wakeup_auto_pause
            ):
                self.wakeup_manager.auto_pause = stored["wakeup_auto_pause"]
            if (
                isinstance(stored.get("wakeup_sunrise_color"), bool)
                and stored.get("last_config_wakeup_sunrise_color") == self._config_wakeup_sunrise_color
            ):
                self.wakeup_manager.sunrise_color = stored["wakeup_sunrise_color"]
            if (
                isinstance(stored.get("wakeup_post_mode"), str)
                and stored.get("last_config_wakeup_post_mode") == self._config_wakeup_post_mode
            ):
                self.wakeup_manager.post_mode = normalize_post_wakeup_mode(stored["wakeup_post_mode"])
            if (
                isinstance(stored.get("wakeup_post_brightness_pct"), int)
                and stored.get("last_config_wakeup_post_brightness_pct") == self._config_wakeup_post_brightness_pct
            ):
                self.wakeup_manager.post_brightness_pct = max(1, min(100, stored["wakeup_post_brightness_pct"]))
            if (
                isinstance(stored.get("wakeup_post_kelvin"), int)
                and stored.get("last_config_wakeup_post_kelvin") == self._config_wakeup_post_kelvin
            ):
                self.wakeup_manager.post_kelvin = max(1500, min(9000, stored["wakeup_post_kelvin"]))
            if (
                isinstance(stored.get("wakeup_post_color_hex"), str)
                and stored.get("last_config_wakeup_post_color_hex") == self._config_wakeup_post_color_hex
            ):
                self.wakeup_manager.post_color_hex = normalize_post_wakeup_hex(stored["wakeup_post_color_hex"])
            if isinstance(stored.get("pv_enabled"), bool):
                self._persisted_pv_enabled = stored["pv_enabled"]
            if isinstance(stored.get("pv_triggered_today"), dict):
                self._persisted_pv_triggered_today = dict(stored["pv_triggered_today"])
            if isinstance(stored.get("pv_active_rules"), list):
                self._persisted_pv_active_rules = [str(x) for x in stored["pv_active_rules"]]
            if isinstance(stored.get("presence_sensors_motion_ts"), dict):
                self._persisted_ps_motion_ts = dict(stored["presence_sensors_motion_ts"])
            if isinstance(stored.get("presence_sensors_states"), dict):
                self._persisted_ps_states = dict(stored["presence_sensors_states"])
            if isinstance(stored.get("monitoring_enabled"), bool):
                self._persisted_monitoring_enabled = stored["monitoring_enabled"]
            if (
                isinstance(stored.get("monitoring_push_enabled"), bool)
                and stored.get("last_config_monitoring_push_enabled")
                == self._config_monitoring_push_enabled
            ):
                self.monitoring_manager.push_enabled = stored["monitoring_push_enabled"]
            if (
                "monitoring_notify_services" in stored
                and stored.get("last_config_monitoring_notify_services")
                == self._config_monitoring_notify_services
            ):
                raw_mon_notify = stored.get("monitoring_notify_services")
                if raw_mon_notify is None:
                    self.monitoring_notify_services = None
                elif isinstance(raw_mon_notify, list):
                    self.monitoring_notify_services = [
                        str(s) for s in raw_mon_notify if s
                    ]
            if (
                isinstance(stored.get("light_signal_color"), str)
                and stored.get("last_config_ls_color") == self._config_ls_color
            ):
                self.light_signal_manager.default_color = normalize_signal_color_hex(
                    stored["light_signal_color"]
                )
            if (
                isinstance(stored.get("light_signal_brightness"), int)
                and stored.get("last_config_ls_brightness") == self._config_ls_brightness
            ):
                self.light_signal_manager.default_brightness_pct = max(
                    1, min(100, stored["light_signal_brightness"])
                )
            if (
                isinstance(stored.get("light_signal_blinks"), int)
                and stored.get("last_config_ls_blinks") == self._config_ls_blinks
            ):
                self.light_signal_manager.default_blinks = max(
                    1, min(10, stored["light_signal_blinks"])
                )
            if isinstance(stored.get("light_signal_selected_preset"), str):
                pid = stored["light_signal_selected_preset"]
                if not pid or self.light_signal_manager.find_preset(pid) is not None:
                    self.light_signal_manager.selected_preset_id = pid

        self._state_loaded = True

    async def _async_save_state(self) -> None:
        await self._store.async_save(
            {
                "guids": list(self._seen_guids or []),
                "seen_alert_ids": list(self._seen_alert_ids),
                "remote_bp_cache": self._remote_bp_cache,
                "notified_low_batteries": dict(self.notified_low_batteries),
                "notifications_enabled": self.notifications_enabled,
                "alerts_enabled": self.alerts_enabled,
                "selected_episode_guid": self.selected_episode_guid,
                "acknowledged_latest_guid": self.acknowledged_latest_guid,
                "acknowledged_latest_title": self.acknowledged_latest_title,
                "selected_blueprint_id": self.selected_blueprint_id,
                "target_entity": self.target_entity,
                "notify_services": list(self.notify_services),
                "last_config_notify_services": list(self._config_notify_services),
                "battery_notify_services": (
                    list(self.battery_notify_services)
                    if self.battery_notify_services is not None
                    else None
                ),
                "last_config_battery_notify_services": (
                    list(self._config_battery_notify_services)
                    if self._config_battery_notify_services is not None
                    else None
                ),
                "battery_threshold": self.battery_threshold,
                "last_config_battery_threshold": self._config_battery_threshold,
                "battery_excluded_devices": list(self.battery_excluded_devices),
                "last_config_battery_excluded": list(self._config_battery_excluded),
                "silent_hours": self.silent_hours,
                "last_config_silent_hours": self._config_silent_hours,
                "battery_push_enabled": self.battery_push_enabled,
                "last_config_battery_push_enabled": self._config_battery_push_enabled,
                "battery_push_mode": self.battery_push_mode,
                "last_config_battery_push_mode": self._config_battery_push_mode,
                "battery_push_time": self.battery_push_time,
                "last_config_battery_push_time": self._config_battery_push_time,
                "presence_enabled": (
                    self.presence_manager.enabled
                    if self._presence_initialized
                    else self._persisted_presence_enabled
                ),
                "presence_paused_automations": list(
                    self.presence_manager.paused_automations
                    if self._presence_initialized
                    else self._persisted_paused_automations
                ),
                "wakeup_enabled": (
                    self.wakeup_manager.enabled
                    if self._wakeup_initialized
                    else self._persisted_wakeup_enabled
                ),
                "wakeup_paused_automations": list(
                    self.wakeup_manager.paused_automations
                    if self._wakeup_initialized
                    else self._persisted_wakeup_paused
                ),
                "wakeup_alarm_entity": self.wakeup_manager.alarm_entity,
                "last_config_wakeup_alarm_entity": self._config_wakeup_alarm_entity,
                "wakeup_mode": self.wakeup_manager.mode,
                "last_config_wakeup_mode": self._config_wakeup_mode,
                "wakeup_time": self.wakeup_manager.wakeup_time,
                "last_config_wakeup_time": self._config_wakeup_time,
                "wakeup_duration": self.wakeup_manager.duration_minutes,
                "last_config_wakeup_duration": self._config_wakeup_duration,
                "wakeup_auto_off_minutes": self.wakeup_manager.auto_off_minutes,
                "last_config_wakeup_auto_off_minutes": self._config_wakeup_auto_off_minutes,
                "wakeup_days": self.wakeup_manager.weekdays,
                "last_config_wakeup_days": self._config_wakeup_days,
                "wakeup_auto_pause": self.wakeup_manager.auto_pause,
                "last_config_wakeup_auto_pause": self._config_wakeup_auto_pause,
                "wakeup_sunrise_color": self.wakeup_manager.sunrise_color,
                "last_config_wakeup_sunrise_color": self._config_wakeup_sunrise_color,
                "wakeup_post_mode": self.wakeup_manager.post_mode,
                "last_config_wakeup_post_mode": self._config_wakeup_post_mode,
                "wakeup_post_brightness_pct": self.wakeup_manager.post_brightness_pct,
                "last_config_wakeup_post_brightness_pct": self._config_wakeup_post_brightness_pct,
                "wakeup_post_kelvin": self.wakeup_manager.post_kelvin,
                "last_config_wakeup_post_kelvin": self._config_wakeup_post_kelvin,
                "wakeup_post_color_hex": self.wakeup_manager.post_color_hex,
                "last_config_wakeup_post_color_hex": self._config_wakeup_post_color_hex,
                "pv_enabled": (
                    self.pv_manager.enabled
                    if self._pv_initialized
                    else self._persisted_pv_enabled
                ),
                "pv_triggered_today": (
                    dict(self.pv_manager.triggered_today)
                    if self._pv_initialized
                    else dict(self._persisted_pv_triggered_today)
                ),
                "pv_active_rules": (
                    list(self.pv_manager.active_rule_ids)
                    if self._pv_initialized
                    else list(self._persisted_pv_active_rules)
                ),
                "presence_sensors_motion_ts": (
                    self.presence_sensors_manager.get_persisted_state_payload()["motion_ts"]
                    if self._ps_initialized
                    else dict(self._persisted_ps_motion_ts)
                ),
                "presence_sensors_states": (
                    self.presence_sensors_manager.get_persisted_state_payload()["states"]
                    if self._ps_initialized
                    else dict(self._persisted_ps_states)
                ),
                "monitoring_enabled": (
                    self.monitoring_manager.enabled
                    if self._monitoring_initialized
                    else self._persisted_monitoring_enabled
                ),
                "monitoring_push_enabled": self.monitoring_manager.push_enabled,
                "last_config_monitoring_push_enabled": self._config_monitoring_push_enabled,
                "monitoring_notify_services": (
                    list(self.monitoring_notify_services)
                    if self.monitoring_notify_services is not None
                    else None
                ),
                "last_config_monitoring_notify_services": (
                    list(self._config_monitoring_notify_services)
                    if self._config_monitoring_notify_services is not None
                    else None
                ),
                "light_signal_color": self.light_signal_manager.default_color,
                "last_config_ls_color": self._config_ls_color,
                "light_signal_brightness": self.light_signal_manager.default_brightness_pct,
                "last_config_ls_brightness": self._config_ls_brightness,
                "light_signal_blinks": self.light_signal_manager.default_blinks,
                "last_config_ls_blinks": self._config_ls_blinks,
                "light_signal_selected_preset": self.light_signal_manager.selected_preset_id,
            }
        )

    async def async_init_presence_simulation(self) -> None:
        """Initialisiert Verlauf, Listener und stellt ggf. eine aktive Simulation wieder her."""
        await self._async_load_state()
        await self.presence_manager.async_initialize(
            was_enabled=self._persisted_presence_enabled,
            persisted_paused_automations=self._persisted_paused_automations,
        )
        self._presence_initialized = True
        await self._async_save_state()
        self.async_update_listeners()

    async def async_set_presence_simulation_enabled(self, enabled: bool) -> None:
        """Hauptschalter für die Anwesenheitssimulation."""
        if enabled:
            await self.presence_manager.async_turn_on(is_restore=False)
        else:
            await self.presence_manager.async_turn_off()
        await self._async_save_state()
        self.async_update_listeners()

    async def async_shutdown_presence(self) -> None:
        """Beendet Simulationstimer und speichert ausstehenden Verlauf sauber."""
        await self.presence_manager.async_shutdown()

    async def async_init_wakeup_light(self) -> None:
        """Initialisiert den Wake-Up-Light-Zeitplan (nach Neustart automatisch AN, sobald Lampen gewählt sind)."""
        await self._async_load_state()
        await self.wakeup_manager.async_initialize(
            was_enabled=True,
            persisted_paused_automations=self._persisted_wakeup_paused,
        )
        self._wakeup_initialized = True
        await self._async_save_state()
        self.async_update_listeners()

    async def async_shutdown_wakeup_light(self) -> None:
        """Beendet laufende Wake-Up-Light-Tasks & Timer sauber."""
        await self.wakeup_manager.async_shutdown()

    async def async_init_pv_surplus(self) -> None:
        """Initialisiert den PV-Überschuss-Manager inkl. Tageszähler & Listener."""
        await self._async_load_state()
        await self.pv_manager.async_initialize(
            was_enabled=self._persisted_pv_enabled,
            persisted_triggered_today=self._persisted_pv_triggered_today,
            persisted_active_rule_ids=self._persisted_pv_active_rules,
        )
        self._pv_initialized = True
        await self._async_save_state()
        self.async_update_listeners()

    async def async_shutdown_pv_surplus(self) -> None:
        """Beendet PV-Listener und Timer sauber."""
        await self.pv_manager.async_shutdown()

    async def async_init_presence_sensors(self) -> None:
        """Initialisiert alle kombinierten Anwesenheitssensoren inkl. Bewegungs-Zeitstempeln."""
        await self._async_load_state()
        await self.presence_sensors_manager.async_initialize(
            persisted_motion_ts=self._persisted_ps_motion_ts,
            persisted_states=self._persisted_ps_states,
        )
        self._ps_initialized = True
        await self._async_save_state()
        self.async_update_listeners()

    async def async_shutdown_presence_sensors(self) -> None:
        """Beendet alle Listener & Timer der Anwesenheitssensoren sauber."""
        await self.presence_sensors_manager.async_shutdown()

    async def async_init_device_monitoring(self) -> None:
        """Initialisiert das Geräte Monitoring inkl. Protokoll & Echtzeit-Listener."""
        await self._async_load_state()
        await self.monitoring_manager.async_initialize(
            was_enabled=self._persisted_monitoring_enabled
        )
        self._monitoring_initialized = True
        await self._async_save_state()
        self.async_update_listeners()

    async def async_shutdown_device_monitoring(self) -> None:
        """Beendet alle Listener & Timer des Geräte Monitorings sauber."""
        await self.monitoring_manager.async_shutdown()

    def get_battery_reset_threshold(self) -> int:
        """Ab diesem Prozentwert gilt eine Batterie als gewechselt (Anti-Spam-Hysterese)."""
        return max(DEFAULT_BATTERY_RESET_MIN, self.battery_threshold + 15)

    def get_battery_push_time_obj(self) -> time:
        return parse_hhmm_time(self.battery_push_time)

    def setup_battery_push_schedule(self) -> None:
        """Registriert bzw. aktualisiert den täglichen Timer für gebündelte Batterie-Pushes."""
        if self._unsub_battery_timer is not None:
            self._unsub_battery_timer()
            self._unsub_battery_timer = None

        if not self.battery_push_enabled or self.battery_push_mode != BATTERY_PUSH_MODE_SCHEDULED:
            return

        push_t = self.get_battery_push_time_obj()

        async def _scheduled_callback(_now: datetime) -> None:
            await self.async_run_battery_check(notify=False, is_scheduled_trigger=True)

        self._unsub_battery_timer = async_track_time_change(
            self.hass,
            _scheduled_callback,
            hour=push_t.hour,
            minute=push_t.minute,
            second=0,
        )

    def async_shutdown_timers(self) -> None:
        """Beendet interne Timer sauber beim Entladen der Integration."""
        if self._unsub_battery_timer is not None:
            self._unsub_battery_timer()
            self._unsub_battery_timer = None

    async def async_set_battery_threshold(self, threshold: int) -> None:
        """Ändert die Batterie-Grenze (%) live und prüft sofort neu."""
        self.battery_threshold = max(5, min(50, int(threshold)))
        await self._async_save_state()
        await self.async_run_battery_check(notify=False)

    async def async_set_silent_hours(self, hours: int) -> None:
        """Ändert die Stille-Sensoren-Grenze (h) live und prüft sofort neu."""
        self.silent_hours = max(1, min(168, int(hours)))
        await self._async_save_state()
        await self.async_run_silent_sensors_check(notify=False)

    async def async_set_battery_push_enabled(self, enabled: bool) -> None:
        """Schaltet den proaktiven Batterie-Push ein oder aus."""
        self.battery_push_enabled = bool(enabled)
        self.setup_battery_push_schedule()
        await self._async_save_state()
        self.async_update_listeners()
        if self.battery_push_enabled and self.battery_push_mode == BATTERY_PUSH_MODE_IMMEDIATE:
            await self.async_run_battery_check(notify=False)

    async def async_set_battery_push_mode(self, mode: str) -> None:
        """Schaltet zwischen 'Gebündelt (Uhrzeit)' und 'Sofort' um."""
        if mode not in (BATTERY_PUSH_MODE_SCHEDULED, BATTERY_PUSH_MODE_IMMEDIATE):
            return
        self.battery_push_mode = mode
        self.setup_battery_push_schedule()
        await self._async_save_state()
        self.async_update_listeners()
        if self.battery_push_enabled and mode == BATTERY_PUSH_MODE_IMMEDIATE:
            await self.async_run_battery_check(notify=False)

    async def async_set_battery_push_time(self, push_time: time) -> None:
        """Speichert die feste Tageszeit für den gebündelten Batterie-Push."""
        self.battery_push_time = time(push_time.hour, push_time.minute).strftime("%H:%M")
        self.setup_battery_push_schedule()
        await self._async_save_state()
        self.async_update_listeners()

    async def async_reset_battery_push_memory(self) -> None:
        """Setzt den Anti-Spam-Speicher zurück, sodass schwache Batterien neu gemeldet werden."""
        self.notified_low_batteries = {}
        await self._async_save_state()
        self.async_update_listeners()

    async def async_exclude_battery_device(self, identifier: str) -> dict:
        """Schließt ein Gerät explizit vom Batterie-Check (und Batterie-Push) aus."""
        key = resolve_exclusion_key(self.hass, identifier)
        if not key:
            raise HomeAssistantError("Bitte ein gültiges Gerät oder eine Entität angeben.")

        if key not in self.battery_excluded_devices:
            self.battery_excluded_devices.append(key)

        # Eventuell gespeicherten Push-Eintrag direkt mit entfernen
        self.notified_low_batteries.pop(key, None)
        await self._async_save_state()
        return await self.async_run_battery_check(notify=False)

    async def async_include_battery_device(self, identifier: str) -> dict:
        """Nimmt ein zuvor ausgeschlossenes Gerät wieder in den Batterie-Check auf."""
        raw = (identifier or "").strip()
        resolved = resolve_exclusion_key(self.hass, raw)
        targets = {t for t in (raw, resolved) if t}
        if raw.startswith(("dev:", "ent:")):
            targets.add(raw[4:])

        self.battery_excluded_devices = [
            item for item in self.battery_excluded_devices if item not in targets
        ]
        await self._async_save_state()
        return await self.async_run_battery_check(notify=False)

    async def async_clear_battery_exclusions(self) -> dict:
        """Entfernt alle Ausschlüsse aus dem Batterie-Check."""
        self.battery_excluded_devices = []
        await self._async_save_state()
        return await self.async_run_battery_check(notify=False)

    async def async_set_notifications_enabled(self, enabled: bool) -> None:
        """Aktiviert oder deaktiviert Benachrichtigungen persistent."""
        self.notifications_enabled = enabled
        await self._async_save_state()
        self.async_update_listeners()

    async def async_set_alerts_enabled(self, enabled: bool) -> None:
        """Aktiviert oder deaktiviert Smart-Home-Eilmeldungen inkl. Repair-Issues."""
        self.alerts_enabled = enabled
        self._tracked_issue_ids = sync_alert_repair_issues(
            self.hass,
            self.get_alerts(),
            self.alerts_enabled,
            self._tracked_issue_ids,
        )
        await self._async_save_state()
        self.async_update_listeners()

    async def async_set_notify_target(self, service_id: str) -> None:
        """Speichert das ausgewählte Handy bzw. Benachrichtigungsziel persistent."""
        if not service_id or service_id == NOTIFY_NONE:
            self.notify_services = []
        else:
            self.notify_services = [service_id]
        await self._async_save_state()
        self.async_update_listeners()

    def get_effective_battery_notify_services(self) -> list[str]:
        """Liefert die aktiven Push-Ziele für den Batterie-Check (Fallback: globales Push-Gerät)."""
        if self.battery_notify_services is not None:
            return list(self.battery_notify_services)
        return list(self.notify_services)

    async def async_set_battery_notify_target(self, service_id: str) -> None:
        """Speichert das ausgewählte Push-Gerät gezielt für den Batterie-Check persistent."""
        if not service_id or service_id == NOTIFY_NONE:
            self.battery_notify_services = []
        else:
            self.battery_notify_services = [service_id]
        await self._async_save_state()
        self.async_update_listeners()

    def get_effective_monitoring_notify_services(self) -> list[str]:
        """Liefert die aktiven Push-Ziele für das Geräte Monitoring (Fallback: globales Push-Gerät)."""
        if self.monitoring_notify_services is not None:
            return list(self.monitoring_notify_services)
        return list(self.notify_services)

    async def async_set_monitoring_notify_target(self, service_id: str) -> None:
        """Speichert das ausgewählte Push-Gerät gezielt für das Geräte Monitoring persistent."""
        if not service_id or service_id == NOTIFY_NONE:
            self.monitoring_notify_services = []
        else:
            self.monitoring_notify_services = [service_id]
        await self._async_save_state()
        self.async_update_listeners()

    async def async_set_target_entity(self, target_entity: str) -> None:
        """Speichert das ausgewählte Wiedergabe-Gerät."""
        self.target_entity = target_entity or BROWSER_TARGET
        await self._async_save_state()
        self.async_update_listeners()

    async def async_set_selected_blueprint(self, bp_id: str) -> None:
        """Speichert den im Dropdown gewählten Blueprint."""
        self.selected_blueprint_id = bp_id
        await self._async_save_state()
        self.async_update_listeners()

    def get_episodes(self) -> list[dict]:
        return (self.data or {}).get("episodes", [])

    def get_blueprints(self) -> list[dict]:
        return (self.data or {}).get("blueprints", [])

    def get_infographics(self) -> list[dict]:
        return (self.data or {}).get("infographics", [])

    def get_alerts(self) -> list[dict]:
        return (self.data or {}).get("alerts", [])

    def get_latest_infographic(self) -> dict | None:
        """Liefert immer die aktuellste Episoden-Infografik (höchste Folgennummer, z. B. 23)."""
        infographics = self.get_infographics()
        if not infographics:
            return None
        return infographics[0]

    def get_current_infographic(self, episode: dict | None = None) -> dict | None:
        if episode is None:
            return self.get_latest_infographic()
        return match_episode_infographic(episode, self.get_infographics())

    def get_public_push_image(self, episode: dict | None = None) -> str:
        """Liefert eine öffentlich per HTTPS erreichbare Bild-URL für Push-Vorschauen."""
        ep = episode or self.get_selected_episode()
        info = self.get_current_infographic(ep)
        if info and info.get("url", "").startswith("https://"):
            return info["url"]
        if ep and ep.get("rss_image", "").startswith("https://"):
            return ep["rss_image"]
        rss_img = (self.data or {}).get("rss_image", "")
        if rss_img.startswith("https://"):
            return rss_img
        return ""

    def get_selected_blueprint(self) -> dict | None:
        blueprints = self.get_blueprints()
        if not blueprints:
            return None
        if self.selected_blueprint_id:
            for bp in blueprints:
                if bp["id"] == self.selected_blueprint_id:
                    return bp
        return blueprints[0]

    def get_selected_episode(self) -> dict | None:
        episodes = self.get_episodes()
        if not episodes:
            return None
        if self.selected_episode_guid:
            for ep in episodes:
                if ep["guid"] == self.selected_episode_guid:
                    return ep
        return episodes[0]

    def get_selected_index(self) -> int:
        episodes = self.get_episodes()
        if not episodes:
            return 0
        if self.selected_episode_guid:
            for idx, ep in enumerate(episodes):
                if ep["guid"] == self.selected_episode_guid:
                    return idx
        return 0

    def has_newer_episode(self) -> bool:
        episodes = self.get_episodes()
        if not episodes:
            return False
        latest = episodes[0]
        if self.acknowledged_latest_guid:
            return latest["guid"] != self.acknowledged_latest_guid
        return False

    def newer_episodes_count(self) -> int:
        episodes = self.get_episodes()
        if not episodes or not self.acknowledged_latest_guid:
            return 0
        count = 0
        for ep in episodes:
            if ep["guid"] == self.acknowledged_latest_guid:
                break
            count += 1
        return count

    async def async_mark_latest_episode_seen(self) -> None:
        """Markiert die aktuell neueste Folge als bekannt/gesehen (Sensor -> NEIN)."""
        episodes = self.get_episodes()
        if not episodes:
            return
        latest = episodes[0]
        self.acknowledged_latest_guid = latest["guid"]
        self.acknowledged_latest_title = latest["title"]
        await self._async_save_state()
        self.async_update_listeners()

    async def _async_process_battery_push(
        self, result: dict, is_scheduled_trigger: bool = False
    ) -> list[dict]:
        """Anti-Spam-Hysterese & proaktiver Push für neu unter den Schwellwert gefallene Batterien."""
        all_levels = result.get("all_battery_levels") or {}
        reset_threshold = self.get_battery_reset_threshold()
        memory_changed = False

        # 1. Batteriewechsel erkennen: wieder >= reset_threshold (z. B. 50 %) -> freigeben
        for key in list(self.notified_low_batteries.keys()):
            current_val = all_levels.get(key)
            if current_val is not None and current_val >= reset_threshold:
                self.notified_low_batteries.pop(key, None)
                memory_changed = True

        # 2. Noch nicht gemeldete schwache Geräte ermitteln
        pending = [
            dev
            for dev in result.get("devices", [])
            if dev.get("dedup_key")
            and dev["dedup_key"] not in self.notified_low_batteries
        ]

        should_send = (
            self.battery_push_enabled
            and bool(pending)
            and (
                self.battery_push_mode == BATTERY_PUSH_MODE_IMMEDIATE
                or is_scheduled_trigger
            )
        )

        sent_devices: list[dict] = []
        if should_send:
            services = self._resolve_active_battery_notify_services()
            if services:
                threshold = result.get("battery_threshold", self.battery_threshold)
                if len(pending) == 1:
                    d = pending[0]
                    title = f"🔋 Batterie schwach (< {threshold} %)"
                    message = f"{d['name']} hat nur noch {d['level_formatted']}."
                else:
                    title = f"🔋 {len(pending)} Batterien unter {threshold} %"
                    lines = [
                        f"• {d['name']}: {d['level_formatted']}" for d in pending[:12]
                    ]
                    if len(pending) > 12:
                        lines.append(f"• +{len(pending) - 12} weitere Geräte")
                    message = "\n".join(lines)

                delivered = False
                for svc in services:
                    if "." in svc:
                        domain, service = svc.split(".", 1)
                    else:
                        domain, service = "notify", svc
                    payload: dict = {"title": title, "message": message}
                    if domain == "notify" and service.startswith("mobile_app_"):
                        payload["data"] = {
                            "tag": "wohnsinnig_vernetzt_battery_low",
                            "group": "wohnsinnig_vernetzt",
                        }
                    try:
                        await self.hass.services.async_call(
                            domain, service, payload, blocking=False
                        )
                        delivered = True
                    except Exception as err:
                        _LOGGER.warning(
                            "Batterie-Push über %s.%s fehlgeschlagen: %s",
                            domain,
                            service,
                            err,
                        )

                if delivered:
                    now_str = datetime.now().strftime("%d.%m.%Y %H:%M")
                    for d in pending:
                        self.notified_low_batteries[d["dedup_key"]] = {
                            "name": d["name"],
                            "level": d["level"],
                            "notified_at": now_str,
                        }
                    sent_devices = pending
                    memory_changed = True
                    self.hass.bus.async_fire(
                        EVENT_BATTERY_PUSH_SENT,
                        {
                            "threshold": threshold,
                            "reset_threshold": reset_threshold,
                            "devices": pending,
                        },
                    )

        if memory_changed:
            await self._async_save_state()

        return sent_devices

    async def async_run_battery_check(
        self, notify: bool = False, is_scheduled_trigger: bool = False
    ) -> dict:
        """Führt den lokalen Batterie-Check (< Schwellwert) inkl. Anti-Spam-Push aus."""
        result = run_battery_check(
            self.hass,
            battery_threshold=self.battery_threshold,
            excluded_keys=self.battery_excluded_devices,
        )
        self.battery_check_result = result
        await self._async_process_battery_push(
            result, is_scheduled_trigger=is_scheduled_trigger
        )
        self.hass.bus.async_fire(
            EVENT_BATTERY_CHECK_COMPLETED,
            {k: v for k, v in result.items() if k != "all_battery_levels"},
        )
        self.async_update_listeners()

        if notify:
            threshold = result["battery_threshold"]
            if result["devices"]:
                lines = [
                    f"**Geräte unter {threshold} %** (Stand: {result['checked_at']}):",
                    "",
                ]
                for dev in result["devices"]:
                    lines.append(f"- **{dev['name']}:** {dev['level_formatted']}")
                msg = "\n".join(lines)
            else:
                msg = (
                    f"Alle geprüften Batterien liegen bei mindestens {threshold} % "
                    f"(Stand: {result['checked_at']})."
                )
            await self.hass.services.async_call(
                "persistent_notification",
                "create",
                {
                    "title": f"🔋 Batterie-Check ({result['status']})",
                    "message": msg,
                },
                blocking=False,
            )

        return result

    async def async_run_silent_sensors_check(self, notify: bool = False) -> dict:
        """Führt den lokalen Stille-Sensoren-Wächter (> silent_hours h ohne Update) aus."""
        result = run_silent_sensors_check(self.hass, silent_hours=self.silent_hours)
        self.silent_sensors_result = result
        self.hass.bus.async_fire(EVENT_SILENT_SENSORS_COMPLETED, result)
        self.async_update_listeners()

        if notify:
            hours = result["silent_hours"]
            if result["devices"]:
                lines = [
                    f"**Sensoren ohne Update seit > {hours} h** (Stand: {result['checked_at']}):",
                    "",
                ]
                for dev in result["devices"]:
                    lines.append(
                        f"- **{dev['name']}:** seit {dev['duration_formatted']} "
                        f"(zuletzt {dev['last_seen']})"
                    )
                msg = "\n".join(lines)
            else:
                msg = (
                    f"Alle überwachten Sensoren haben sich innerhalb der letzten {hours} h "
                    f"gemeldet (Stand: {result['checked_at']})."
                )
            await self.hass.services.async_call(
                "persistent_notification",
                "create",
                {
                    "title": f"🤫 Stille Sensoren ({result['status']})",
                    "message": msg,
                },
                blocking=False,
            )

        return result

    async def _async_check_blueprint_updates(
        self, session: aiohttp.ClientSession, blueprints: list[dict]
    ) -> list[dict]:
        """Prüft für alle lokal installierten Blueprints per Hash/ETag auf Updates."""
        cache_dirty = False
        updated: list[dict] = []

        for bp in blueprints:
            if not bp.get("installed"):
                updated.append(bp)
                continue

            url = bp["url"]
            cached = self._remote_bp_cache.get(url, {})
            headers = dict(HTTP_HEADERS)
            if cached.get("etag"):
                headers["If-None-Match"] = cached["etag"]
            if cached.get("last_modified"):
                headers["If-Modified-Since"] = cached["last_modified"]

            remote_hash = cached.get("sha256", "")
            try:
                async with session.get(
                    url,
                    timeout=aiohttp.ClientTimeout(total=15),
                    headers=headers,
                ) as resp:
                    if resp.status == 304 and remote_hash:
                        pass
                    elif resp.status == 200:
                        yaml_text = await resp.text(errors="replace")
                        remote_hash = compute_yaml_hash(yaml_text)
                        new_entry = {
                            "sha256": remote_hash,
                            "etag": resp.headers.get("ETag", ""),
                            "last_modified": resp.headers.get("Last-Modified", ""),
                        }
                        if new_entry != cached:
                            self._remote_bp_cache[url] = new_entry
                            cache_dirty = True
            except (aiohttp.ClientError, TimeoutError):
                pass

            local_hash = bp.get("local_hash", "")
            update_available = bool(
                local_hash and remote_hash and local_hash != remote_hash
            )
            updated.append(
                {
                    **bp,
                    "remote_hash": remote_hash,
                    "update_available": update_available,
                }
            )

        if cache_dirty:
            await self._async_save_state()

        return updated

    async def _async_fetch_website_assets(
        self, session: aiohttp.ClientSession
    ) -> tuple[list[dict], list[dict]]:
        """Lädt wohnsinnigvernetzt.de einmalig und extrahiert Blueprints + Infografiken."""
        if not self.blueprints_url:
            self.blueprints_last_error = "Keine Blueprints-URL konfiguriert."
            return [], []

        self.blueprints_last_error = None
        try:
            async with session.get(
                self.blueprints_url,
                timeout=aiohttp.ClientTimeout(total=20),
                headers=HTTP_HEADERS,
            ) as response:
                response.raise_for_status()
                raw_text = await response.text(errors="replace")
                final_url = str(response.url)
        except (aiohttp.ClientError, TimeoutError) as err:
            self.blueprints_last_error = f"Abruf fehlgeschlagen: {err}"
            _LOGGER.warning(
                "Webseite %s konnte nicht geladen werden: %s",
                self.blueprints_url,
                err,
            )
            prev = self.data or {}
            return prev.get("blueprints", []), prev.get("infographics", [])

        try:
            parsed, ext_scripts, subpages = await self.hass.async_add_executor_job(
                parse_blueprints_catalog_with_hints, raw_text, final_url
            )
            infographics = await self.hass.async_add_executor_job(
                parse_infographics_from_html, raw_text, final_url
            )

            if not parsed and ext_scripts:
                seen_urls: set[str] = set()
                for script_url in ext_scripts[:6]:
                    try:
                        async with session.get(
                            script_url,
                            timeout=aiohttp.ClientTimeout(total=15),
                            headers=HTTP_HEADERS,
                        ) as s_resp:
                            if s_resp.status == 200:
                                js_text = await s_resp.text(errors="replace")
                                found_js = await self.hass.async_add_executor_job(
                                    extract_blueprints_from_js_blob,
                                    js_text,
                                    final_url,
                                    seen_urls,
                                )
                                parsed.extend(found_js)
                    except (aiohttp.ClientError, TimeoutError):
                        continue

            if not parsed and subpages:
                for sub_url in subpages[:3]:
                    try:
                        async with session.get(
                            sub_url,
                            timeout=aiohttp.ClientTimeout(total=15),
                            headers=HTTP_HEADERS,
                        ) as sub_resp:
                            if sub_resp.status == 200:
                                sub_text = await sub_resp.text(errors="replace")
                                sub_bps, _, _ = await self.hass.async_add_executor_job(
                                    parse_blueprints_catalog_with_hints,
                                    sub_text,
                                    str(sub_resp.url),
                                )
                                if sub_bps:
                                    parsed.extend(sub_bps)
                                    break
                    except (aiohttp.ClientError, TimeoutError):
                        continue

            if not parsed:
                self.blueprints_last_error = (
                    f"Keine .yaml-Links auf {final_url} erkannt "
                    f"({len(raw_text)} Bytes geladen)."
                )
                _LOGGER.warning("%s", self.blueprints_last_error)

            annotated = await self.hass.async_add_executor_job(
                annotate_installed_status, parsed, self.hass.config.config_dir
            )
            checked = await self._async_check_blueprint_updates(session, annotated)
            return checked, infographics
        except Exception as err:
            self.blueprints_last_error = f"Parse-Fehler: {err}"
            _LOGGER.warning("Fehler beim Parsen von Website-Assets: %s", err)
            prev = self.data or {}
            return prev.get("blueprints", []), prev.get("infographics", [])

    async def _async_ensure_episode_infographic(
        self,
        session: aiohttp.ClientSession,
        episode_number: int,
        infographics: list[dict],
    ) -> list[dict]:
        """Prüft direkt auf <episode_number>.jpeg/.jpg/.png, falls index.html noch nicht aktualisiert wurde."""
        if any(item.get("episode_number") == episode_number for item in infographics):
            return infographics
        if not self.blueprints_url:
            return infographics

        base_dir = self.blueprints_url.rstrip("/") + "/"
        for ext in ("jpeg", "jpg", "png", "webp"):
            candidate_url = f"{base_dir}{episode_number}.{ext}"
            try:
                async with session.head(
                    candidate_url,
                    timeout=aiohttp.ClientTimeout(total=8),
                    headers=HTTP_HEADERS,
                    allow_redirects=True,
                ) as resp:
                    ctype = (resp.headers.get("Content-Type") or "").lower()
                    if resp.status == 200 and ctype.startswith("image/"):
                        found = {
                            "episode_number": episode_number,
                            "filename": f"{episode_number}.{ext}",
                            "url": str(resp.url),
                            "title": f"Folge {episode_number} – Infografik",
                        }
                        return sorted(
                            [found, *infographics],
                            key=lambda item: item["episode_number"],
                            reverse=True,
                        )
            except (aiohttp.ClientError, TimeoutError):
                continue
        return infographics

    async def _async_fetch_alerts(self, session: aiohttp.ClientSession) -> list[dict]:
        """Lädt optionale Smart-Home-Eilmeldungen (leise bei 404, kein Log-Spam)."""
        if not self.alerts_url:
            return []
        try:
            async with session.get(
                self.alerts_url,
                timeout=aiohttp.ClientTimeout(total=15),
                headers=HTTP_HEADERS,
            ) as response:
                if response.status == 404:
                    return []
                response.raise_for_status()
                raw_text = await response.text(errors="replace")
        except (aiohttp.ClientError, TimeoutError):
            return (self.data or {}).get("alerts", [])

        return parse_alerts_payload(raw_text)

    async def _handle_alerts(self, alerts: list[dict]) -> None:
        """Synchronisiert Repair-Issues und schickt Push-Meldungen für neue Eilmeldungen."""
        self._tracked_issue_ids = sync_alert_repair_issues(
            self.hass, alerts, self.alerts_enabled, self._tracked_issue_ids
        )

        if not self.alerts_enabled or not alerts:
            return

        new_alerts = [a for a in alerts if a["id"] not in self._seen_alert_ids]
        if not new_alerts:
            return

        for alert in new_alerts:
            self._seen_alert_ids.add(alert["id"])
            self.hass.bus.async_fire(EVENT_ALERT_RECEIVED, alert)
            if self.notifications_enabled:
                await self._async_send_alert_notification(alert)

        await self._async_save_state()

    def _reset_ha_blueprint_cache(self, bp_domain: str) -> None:
        try:
            bp_data = self.hass.data.get("blueprint")
            if isinstance(bp_data, dict):
                domain_bps = bp_data.get(bp_domain)
                if domain_bps is not None and hasattr(domain_bps, "async_reset_cache"):
                    domain_bps.async_reset_cache()
        except Exception as err:
            _LOGGER.debug("Blueprint-Cache-Reset übersprungen: %s", err)

    async def async_import_blueprint(
        self, url: str | None = None, blueprint_id: str | None = None
    ) -> dict:
        """Lädt eine Blueprint-YAML herunter, validiert sie und speichert sie direkt in HA."""
        target_bp = None
        if blueprint_id:
            for bp in self.get_blueprints():
                if bp["id"] == blueprint_id or bp["filename"] == blueprint_id:
                    target_bp = bp
                    break
        elif url:
            norm_check = normalize_blueprint_url(url, self.blueprints_url)
            for bp in self.get_blueprints():
                if bp["url"] == norm_check or bp["url"] == url:
                    target_bp = bp
                    break
        else:
            target_bp = self.get_selected_blueprint()

        raw_url = url or (target_bp["url"] if target_bp else "")
        resolved_url = normalize_blueprint_url(raw_url, self.blueprints_url)
        if not resolved_url:
            raise HomeAssistantError("Keine gültige Blueprint-URL angegeben.")

        session = async_get_clientsession(self.hass)
        try:
            async with session.get(
                resolved_url,
                timeout=aiohttp.ClientTimeout(total=20),
                headers=HTTP_HEADERS,
            ) as response:
                response.raise_for_status()
                yaml_text = await response.text(errors="replace")
                etag = response.headers.get("ETag", "")
                last_mod = response.headers.get("Last-Modified", "")
        except (aiohttp.ClientError, TimeoutError) as err:
            raise HomeAssistantError(
                f"Blueprint konnte nicht heruntergeladen werden: {err}"
            ) from err

        try:
            bp_domain, bp_name = await self.hass.async_add_executor_job(
                validate_blueprint_yaml, yaml_text
            )
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err

        filename = (
            target_bp["filename"]
            if target_bp
            else build_safe_filename(resolved_url, bp_name or "")
        )

        rel_path = await self.hass.async_add_executor_job(
            write_blueprint_file,
            self.hass.config.config_dir,
            bp_domain,
            filename,
            yaml_text,
        )

        new_hash = compute_yaml_hash(yaml_text)
        self._remote_bp_cache[resolved_url] = {
            "sha256": new_hash,
            "etag": etag,
            "last_modified": last_mod,
        }

        self._reset_ha_blueprint_cache(bp_domain)

        if self.data and "blueprints" in self.data:
            refreshed = []
            for bp in self.data["blueprints"]:
                if bp["url"] == resolved_url:
                    bp = {**bp, "remote_hash": new_hash}
                refreshed.append(bp)
            self.data["blueprints"] = await self.hass.async_add_executor_job(
                annotate_installed_status,
                refreshed,
                self.hass.config.config_dir,
            )

        await self._async_save_state()

        result = {
            "title": (target_bp["title"] if target_bp else None) or bp_name or filename,
            "filename": filename,
            "domain": bp_domain,
            "path": rel_path,
            "url": resolved_url,
        }

        self.hass.bus.async_fire(EVENT_BLUEPRINT_IMPORTED, result)
        self.async_update_listeners()
        return result

    async def async_import_all_blueprints(self) -> list[dict]:
        """Importiert alle Blueprints von wohnsinnigvernetzt.de auf einmal."""
        blueprints = self.get_blueprints()
        if not blueprints:
            raise HomeAssistantError(
                "Aktuell wurden keine Blueprints auf der Webseite gefunden."
            )

        imported: list[dict] = []
        errors: list[str] = []
        for bp in blueprints:
            try:
                res = await self.async_import_blueprint(
                    url=bp["url"], blueprint_id=bp["id"]
                )
                imported.append(res)
            except HomeAssistantError as err:
                errors.append(f"{bp['title']}: {err}")

        if errors and not imported:
            raise HomeAssistantError("; ".join(errors))

        if errors:
            _LOGGER.warning(
                "Einige Blueprints konnten nicht importiert werden: %s",
                "; ".join(errors),
            )

        return imported

    async def async_update_outdated_blueprints(self) -> list[dict]:
        """Aktualisiert alle lokal installierten Blueprints, für die ein Update vorliegt."""
        outdated = [
            bp
            for bp in self.get_blueprints()
            if bp.get("installed") and bp.get("update_available")
        ]
        if not outdated:
            return []

        updated: list[dict] = []
        for bp in outdated:
            res = await self.async_import_blueprint(
                url=bp["url"], blueprint_id=bp["id"]
            )
            updated.append(res)
        return updated

    async def async_play_episode(
        self, guid: str | None = None, from_browser: bool = False
    ) -> None:
        """Wählt eine Episode aus und startet sofort die Wiedergabe."""
        episodes = self.get_episodes()
        if not episodes:
            return

        ep = None
        if guid:
            for item in episodes:
                if item["guid"] == guid or item["audio_url"] == guid:
                    ep = item
                    break
        if ep is None:
            ep = self.get_selected_episode() or episodes[0]

        self.selected_episode_guid = ep["guid"]
        self.playback_state = "playing"
        if episodes and ep["guid"] == episodes[0]["guid"]:
            self.acknowledged_latest_guid = ep["guid"]
            self.acknowledged_latest_title = ep["title"]

        if self.target_entity != BROWSER_TARGET:
            await self._async_play_on_ha_target(ep)
        elif not from_browser:
            self.play_command_id += 1
            self.last_command_action = "play"

        await self._async_save_state()
        self.async_update_listeners()

    async def async_play_latest_episode(self) -> None:
        """Startet gezielt die allerneueste Episode (z. B. über Push-Action-Button)."""
        episodes = self.get_episodes()
        if episodes:
            await self.async_play_episode(episodes[0]["guid"])

    async def async_pause(self, from_browser: bool = False) -> None:
        self.playback_state = "paused"
        if self.target_entity != BROWSER_TARGET:
            await self._async_call_target_service("media_pause")
        elif not from_browser:
            self.play_command_id += 1
            self.last_command_action = "pause"
        self.async_update_listeners()

    async def async_resume(self, from_browser: bool = False) -> None:
        if self.playback_state == "idle":
            await self.async_play_episode(
                self.selected_episode_guid, from_browser=from_browser
            )
            return

        self.playback_state = "playing"
        if self.target_entity != BROWSER_TARGET:
            await self._async_call_target_service("media_play")
        elif not from_browser:
            self.play_command_id += 1
            self.last_command_action = "play"
        self.async_update_listeners()

    async def async_stop(self, from_browser: bool = False) -> None:
        self.playback_state = "idle"
        if self.target_entity != BROWSER_TARGET:
            await self._async_call_target_service("media_stop")
        elif not from_browser:
            self.play_command_id += 1
            self.last_command_action = "stop"
        self.async_update_listeners()

    async def async_next_episode(self) -> None:
        episodes = self.get_episodes()
        if not episodes:
            return
        idx = self.get_selected_index()
        next_idx = (idx + 1) % len(episodes)
        await self.async_play_episode(episodes[next_idx]["guid"])

    async def async_previous_episode(self) -> None:
        episodes = self.get_episodes()
        if not episodes:
            return
        idx = self.get_selected_index()
        prev_idx = (idx - 1) % len(episodes)
        await self.async_play_episode(episodes[prev_idx]["guid"])

    async def async_sync_browser_state(
        self, state: str, guid: str | None = None
    ) -> None:
        if guid:
            self.selected_episode_guid = guid
            episodes = self.get_episodes()
            if state == "playing" and episodes and guid == episodes[0]["guid"]:
                self.acknowledged_latest_guid = episodes[0]["guid"]
                self.acknowledged_latest_title = episodes[0]["title"]
        if state in ("playing", "paused", "idle"):
            self.playback_state = state
        await self._async_save_state()
        self.async_update_listeners()

    async def _async_play_on_ha_target(self, episode: dict) -> None:
        target = self.target_entity
        if not target or target == BROWSER_TARGET:
            return
        thumb = episode.get("image") or (self.data or {}).get("image") or ""
        service_data = {
            "entity_id": target,
            "media_content_id": episode["audio_url"],
            "media_content_type": "music",
            "extra": {
                "title": episode["title"],
                "thumb": thumb,
                "metadata": {
                    "metadataType": 3,
                    "title": episode["title"],
                    "artist": "Wohnsinnig vernetzt",
                    "images": [{"url": thumb}] if thumb else [],
                },
            },
        }
        try:
            await self.hass.services.async_call(
                "media_player", "play_media", service_data, blocking=False
            )
        except Exception as err:
            _LOGGER.warning("Wiedergabe auf %s fehlgeschlagen: %s", target, err)

    async def _async_call_target_service(self, service: str) -> None:
        target = self.target_entity
        if not target or target == BROWSER_TARGET:
            return
        try:
            await self.hass.services.async_call(
                "media_player", service, {"entity_id": target}, blocking=False
            )
        except Exception as err:
            _LOGGER.warning(
                "Dienst media_player.%s auf %s fehlgeschlagen: %s",
                service,
                target,
                err,
            )

    async def _async_update_data(self) -> dict:
        """Lädt RSS-Feed, Blueprints, Infografiken, Eilmeldungen und führt den Batterie-Check aus."""
        await self._async_load_state()
        session = async_get_clientsession(self.hass)
        try:
            async with session.get(
                self.rss_url, timeout=aiohttp.ClientTimeout(total=20)
            ) as response:
                response.raise_for_status()
                xml_text = await response.text()
        except (aiohttp.ClientError, TimeoutError) as err:
            raise UpdateFailed(f"Feed konnte nicht geladen werden: {err}") from err

        try:
            data = await self.hass.async_add_executor_job(
                _parse_rss, xml_text, self.logo_url
            )
        except Exception as err:
            raise UpdateFailed(
                f"RSS-Feed konnte nicht verarbeitet werden: {err}"
            ) from err

        blueprints, infographics = await self._async_fetch_website_assets(session)
        probe_numbers: list[int] = []
        if data["episodes"]:
            latest_num = data["episodes"][0].get("episode_number")
            if isinstance(latest_num, int) and latest_num > 0:
                probe_numbers.append(latest_num)
        if infographics:
            highest_found = infographics[0].get("episode_number")
            if isinstance(highest_found, int) and highest_found > 0:
                probe_numbers.append(highest_found + 1)
        for num_to_probe in dict.fromkeys(probe_numbers):
            infographics = await self._async_ensure_episode_infographic(
                session, num_to_probe, infographics
            )
        alerts = await self._async_fetch_alerts(session)

        data["blueprints"] = blueprints
        data["infographics"] = infographics
        data["alerts"] = alerts

        if data["episodes"]:
            latest_guid = data["episodes"][0]["guid"]
            prev_episodes = (self.data or {}).get("episodes", [])
            prev_latest_guid = prev_episodes[0]["guid"] if prev_episodes else None
            if not self.selected_episode_guid:
                self.selected_episode_guid = latest_guid
            elif (
                prev_latest_guid
                and prev_latest_guid != latest_guid
                and self.selected_episode_guid == prev_latest_guid
            ):
                self.selected_episode_guid = latest_guid

        if blueprints and not self.selected_blueprint_id:
            self.selected_blueprint_id = blueprints[0]["id"]

        if self.hass.is_running:
            self.battery_check_result = run_battery_check(
                self.hass,
                battery_threshold=self.battery_threshold,
                excluded_keys=self.battery_excluded_devices,
            )
            await self._async_process_battery_push(
                self.battery_check_result, is_scheduled_trigger=False
            )
            self.silent_sensors_result = run_silent_sensors_check(
                self.hass, silent_hours=self.silent_hours
            )

        await self._handle_new_episodes(data["episodes"], data)
        await self._handle_alerts(alerts)
        return data

    async def _handle_new_episodes(
        self, episodes: list[dict], fresh_data: dict | None = None
    ) -> None:
        if not episodes:
            return

        if self.acknowledged_latest_guid is None and episodes:
            matched_prev = None
            prev_state = self.hass.states.get("sensor.wohnsinnig_vernetzt_neueste_folge")
            if prev_state and prev_state.state not in (
                "unknown",
                "unavailable",
                "Keine Folgen gefunden",
            ):
                for ep in episodes:
                    if ep["title"][:255] == prev_state.state:
                        matched_prev = ep
                        break
            baseline = matched_prev or episodes[0]
            self.acknowledged_latest_guid = baseline["guid"]
            self.acknowledged_latest_title = baseline["title"]

        if self._seen_guids is None:
            self._seen_guids = {ep["guid"] for ep in episodes}
            await self._async_save_state()
            return

        new_episodes = [ep for ep in episodes if ep["guid"] not in self._seen_guids]
        if not new_episodes:
            await self._async_save_state()
            return

        for ep in reversed(new_episodes):
            self._seen_guids.add(ep["guid"])
            self.hass.bus.async_fire(EVENT_NEW_EPISODE, ep)
            async_dispatcher_send(self.hass, SIGNAL_NEW_EPISODE, ep)
            if self.notifications_enabled:
                await self.async_send_notification(
                    ep, is_test=False, data_override=fresh_data
                )

        await self._async_save_state()

    def _resolve_notify_list(self, raw_services: list[str]) -> list[str]:
        resolved: list[str] = []
        for svc in raw_services:
            if not svc or svc == NOTIFY_NONE:
                continue
            if svc == NOTIFY_ALL_MOBILE_APPS:
                for m_svc in get_mobile_app_services(self.hass):
                    if m_svc not in resolved:
                        resolved.append(m_svc)
            elif svc not in resolved:
                resolved.append(svc)
        return resolved

    def _resolve_active_notify_services(self) -> list[str]:
        return self._resolve_notify_list(self.notify_services)

    def _resolve_active_battery_notify_services(self) -> list[str]:
        return self._resolve_notify_list(self.get_effective_battery_notify_services())

    def _resolve_active_monitoring_notify_services(self) -> list[str]:
        return self._resolve_notify_list(self.get_effective_monitoring_notify_services())

    async def async_send_notification(
        self,
        episode: dict,
        is_test: bool = False,
        data_override: dict | None = None,
    ) -> None:
        """Sendet eine interaktive Push-Benachrichtigung mit Infografik & Action-Buttons."""
        services = self._resolve_active_notify_services()
        if not services:
            if is_test:
                services = ["persistent_notification.create"]
            else:
                return

        prefix = "[Test] " if is_test else ""
        duration_part = f" ({episode['duration']})" if episode.get("duration") else ""
        title = f"{prefix}🎙️ Neue Folge: Wohnsinnig vernetzt"
        message = f"{episode['title']}{duration_part}"
        ep_link = episode.get("link") or "https://www.wohnsinnigvernetzt.de"

        source_data = data_override or self.data or {}
        matched_info = match_episode_infographic(
            episode, source_data.get("infographics", [])
        )
        image_url = ""
        if matched_info and matched_info.get("url", "").startswith("https://"):
            image_url = matched_info["url"]
        elif episode.get("rss_image", "").startswith("https://"):
            image_url = episode["rss_image"]
        elif source_data.get("rss_image", "").startswith("https://"):
            image_url = source_data["rss_image"]

        for svc in services:
            if "." in svc:
                domain, service = svc.split(".", 1)
            else:
                domain, service = "notify", svc

            payload: dict = {
                "title": title,
                "message": message,
            }
            if domain == "notify" and service.startswith("mobile_app_"):
                mobile_data: dict = {
                    "clickAction": ep_link,
                    "url": ep_link,
                    "tag": "wohnsinnig_vernetzt_new_episode",
                    "actions": [
                        {
                            "action": ACTION_PLAY_LATEST,
                            "title": "▶️ Folge abspielen",
                        },
                        {
                            "action": ACTION_MARK_SEEN,
                            "title": "✅ Als gesehen markieren",
                        },
                    ],
                }
                if image_url:
                    mobile_data["image"] = image_url
                    mobile_data["attachment"] = {"url": image_url}
                payload["data"] = mobile_data

            try:
                await self.hass.services.async_call(
                    domain, service, payload, blocking=False
                )
            except Exception as err:
                _LOGGER.warning(
                    "Benachrichtigung über %s.%s fehlgeschlagen: %s",
                    domain,
                    service,
                    err,
                )

    async def _async_send_alert_notification(self, alert: dict) -> None:
        """Schickt eine Push-Meldung für eine neue Smart-Home-Eilmeldung."""
        services = self._resolve_active_notify_services()
        if not services:
            return

        icon_prefix = "🚨" if alert["severity"] == "critical" else "⚠️" if alert["severity"] == "warning" else "ℹ️"
        title = f"{icon_prefix} Niels & Patrick warnen: {alert['title']}"
        message = alert["message"] or alert["title"]
        url = alert.get("url") or "https://www.wohnsinnigvernetzt.de/"

        for svc in services:
            if "." in svc:
                domain, service = svc.split(".", 1)
            else:
                domain, service = "notify", svc

            payload: dict = {"title": title, "message": message}
            if domain == "notify" and service.startswith("mobile_app_"):
                payload["data"] = {
                    "clickAction": url,
                    "url": url,
                    "tag": f"wohnsinnig_vernetzt_alert_{alert['id']}",
                }
            try:
                await self.hass.services.async_call(
                    domain, service, payload, blocking=False
                )
            except Exception as err:
                _LOGGER.warning(
                    "Eilmeldung über %s.%s fehlgeschlagen: %s", domain, service, err
                )

    async def async_send_test_notification(self) -> None:
        """Sendet eine Test-Benachrichtigung inkl. Infografik & Action-Buttons."""
        episodes = self.get_episodes()
        ep = (
            episodes[0]
            if episodes
            else {"title": "Test-Folge", "duration": "00:42", "pub_date": ""}
        )
        await self.async_send_notification(ep, is_test=True)

    async def async_send_test_battery_push(self) -> None:
        """Sendet sofort einen Test-Batterie-Push an das gewählte Batterie-Push-Zielgerät."""
        result = run_battery_check(
            self.hass,
            battery_threshold=self.battery_threshold,
            excluded_keys=self.battery_excluded_devices,
        )
        threshold = result.get("battery_threshold", self.battery_threshold)
        low_devices = result.get("devices", [])

        services = self._resolve_active_battery_notify_services()
        fallback_used = False
        if not services:
            services = ["persistent_notification.create"]
            fallback_used = True

        title = f"[Test] 🔋 Batterie-Check (< {threshold} %)"
        if low_devices:
            lines = [
                f"• {d['name']}: {d['level_formatted']}" for d in low_devices[:12]
            ]
            if len(low_devices) > 12:
                lines.append(f"• +{len(low_devices) - 12} weitere Geräte")
            message = "\n".join(lines)
        else:
            message = (
                f"Test erfolgreich! Aktuell liegen alle überwachten Batterien "
                f"bei mindestens {threshold} %."
            )

        if fallback_used:
            message += (
                "\n(Hinweis: Unter Konfiguration ist aktuell kein "
                "Batterie-Push Gerät ausgewählt.)"
            )

        for svc in services:
            if "." in svc:
                domain, service = svc.split(".", 1)
            else:
                domain, service = "notify", svc
            payload: dict = {"title": title, "message": message}
            if domain == "notify" and service.startswith("mobile_app_"):
                payload["data"] = {
                    "tag": "wohnsinnig_vernetzt_battery_low_test",
                    "group": "wohnsinnig_vernetzt",
                }
            try:
                await self.hass.services.async_call(
                    domain, service, payload, blocking=False
                )
            except Exception as err:
                _LOGGER.warning(
                    "Test-Batterie-Push über %s.%s fehlgeschlagen: %s",
                    domain,
                    service,
                    err,
                )
