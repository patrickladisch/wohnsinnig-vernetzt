"""Sensor-Entitäten für Podcast, Blueprints, Eilmeldungen und Batterie-Check."""

from __future__ import annotations

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, UnitOfPower
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    DEVICE_SECTION_BLUEPRINTS,
    DEVICE_SECTION_CHECKS,
    DEVICE_SECTION_HOME_DAILY,
    DEVICE_SECTION_MONITORING,
    DEVICE_SECTION_PRESENCE,
    DEVICE_SECTION_PRESENCE_SENSORS,
    DEVICE_SECTION_PV,
    DEVICE_SECTION_WAKEUP,
    DOMAIN,
)
from .coordinator import WohnsinnigVernetztCoordinator
from .entity import WohnsinnigVernetztEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Erstellt alle Sensoren der Integration."""
    coordinator: WohnsinnigVernetztCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            WohnsinnigVernetztLatestSensor(coordinator, entry.entry_id),
            WohnsinnigVernetztNewEpisodeAvailableSensor(coordinator, entry.entry_id),
            WohnsinnigVernetztEpisodesSensor(coordinator, entry.entry_id),
            WohnsinnigVernetztBlueprintsSensor(coordinator, entry.entry_id),
            WohnsinnigVernetztAlertSensor(coordinator, entry.entry_id),
            WohnsinnigVernetztBatteryCheckSensor(coordinator, entry.entry_id),
            WohnsinnigVernetztSilentSensorsSensor(coordinator, entry.entry_id),
            WohnsinnigVernetztPresenceStatusSensor(coordinator, entry.entry_id),
            WohnsinnigVernetztWakeUpStatusSensor(coordinator, entry.entry_id),
            WohnsinnigVernetztPvStatusSensor(coordinator, entry.entry_id),
            WohnsinnigVernetztPvSurplusPowerSensor(coordinator, entry.entry_id),
            WohnsinnigVernetztPvBatterySocSensor(coordinator, entry.entry_id),
            WohnsinnigVernetztPresenceSensorsOverviewSensor(coordinator, entry.entry_id),
            WohnsinnigVernetztMonitoringStatusSensor(coordinator, entry.entry_id),
            WohnsinnigVernetztMonitoringAlertsCountSensor(coordinator, entry.entry_id),
            WohnsinnigVernetztMonitoringLastEventSensor(coordinator, entry.entry_id),
            WohnsinnigVernetztLightSignalStatusSensor(coordinator, entry.entry_id),
        ]
    )


class WohnsinnigVernetztLatestSensor(WohnsinnigVernetztEntity, SensorEntity):
    """Zeigt die neueste Podcast-Folge an."""

    _attr_name = "Neueste Folge"
    _attr_icon = "mdi:podcast"

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "latest_episode")

    @property
    def native_value(self) -> str | None:
        episodes = (self.coordinator.data or {}).get("episodes", [])
        if not episodes:
            return "Keine Folgen gefunden"
        return episodes[0]["title"][:255]

    @property
    def entity_picture(self) -> str | None:
        data = self.coordinator.data or {}
        if self.coordinator.logo_url:
            return self.coordinator.logo_url
        episodes = data.get("episodes", [])
        if episodes and episodes[0].get("image"):
            return episodes[0]["image"]
        return data.get("image") or None

    @property
    def extra_state_attributes(self) -> dict:
        data = self.coordinator.data or {}
        episodes = data.get("episodes", [])
        latest = episodes[0] if episodes else {}
        return {
            "podcast_title": data.get("title", "Wohnsinnig vernetzt"),
            "episode_count": len(episodes),
            "latest_pub_date": latest.get("pub_date", ""),
            "latest_duration": latest.get("duration", ""),
            "latest_audio_url": latest.get("audio_url", ""),
        }


class WohnsinnigVernetztNewEpisodeAvailableSensor(
    WohnsinnigVernetztEntity, SensorEntity
):
    """Gibt JA oder NEIN aus, je nachdem ob eine neuere Folge erschienen ist."""

    _attr_name = "Neue Folge verfügbar"

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "new_episode_available")

    @property
    def native_value(self) -> str:
        return "JA" if self.coordinator.has_newer_episode() else "NEIN"

    @property
    def icon(self) -> str:
        return (
            "mdi:bell-badge"
            if self.coordinator.has_newer_episode()
            else "mdi:check-circle-outline"
        )

    @property
    def extra_state_attributes(self) -> dict:
        episodes = self.coordinator.get_episodes()
        latest = episodes[0] if episodes else {}
        return {
            "neueste_folge": latest.get("title", ""),
            "letzte_bekannte_folge": self.coordinator.acknowledged_latest_title,
            "neue_folgen_anzahl": self.coordinator.newer_episodes_count(),
            "veroeffentlicht_am": latest.get("pub_date", ""),
        }


class WohnsinnigVernetztEpisodesSensor(WohnsinnigVernetztEntity, SensorEntity):
    """Zeigt die Anzahl und eine vollständige Liste aller Podcast-Folgen."""

    _attr_name = "Alle Folgen"
    _attr_icon = "mdi:playlist-music"
    _attr_native_unit_of_measurement = "Folgen"
    _unrecorded_attributes = frozenset({"episodes"})

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "all_episodes")

    @property
    def native_value(self) -> int:
        return len((self.coordinator.data or {}).get("episodes", []))

    @property
    def extra_state_attributes(self) -> dict:
        episodes = (self.coordinator.data or {}).get("episodes", [])
        compact = [
            {
                "title": ep["title"],
                "pub_date": ep["pub_date"],
                "duration": ep["duration"],
                "audio_url": ep["audio_url"],
            }
            for ep in episodes
        ]
        return {
            "total_episodes": len(episodes),
            "episodes": compact,
        }


class WohnsinnigVernetztBlueprintsSensor(WohnsinnigVernetztEntity, SensorEntity):
    """Zeigt alle verfügbaren Blueprints inkl. Import- und Update-Status."""

    _device_section = DEVICE_SECTION_BLUEPRINTS
    _attr_name = "Verfügbare Blueprints"
    _attr_icon = "mdi:file-code-outline"
    _attr_native_unit_of_measurement = "Blueprints"
    _unrecorded_attributes = frozenset({"blueprints"})

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "blueprints_catalog")

    @property
    def native_value(self) -> int:
        return len(self.coordinator.get_blueprints())

    @property
    def extra_state_attributes(self) -> dict:
        bps = self.coordinator.get_blueprints()
        return {
            "source_url": self.coordinator.blueprints_url,
            "installed_count": sum(1 for bp in bps if bp.get("installed")),
            "updates_available_count": sum(
                1 for bp in bps if bp.get("update_available")
            ),
            "last_error": self.coordinator.blueprints_last_error,
            "blueprints": [
                {
                    "title": bp["title"],
                    "description": bp.get("description", ""),
                    "url": bp["url"],
                    "installed": bp.get("installed", False),
                    "update_available": bp.get("update_available", False),
                    "installed_path": bp.get("installed_path", ""),
                }
                for bp in bps
            ],
        }


class WohnsinnigVernetztAlertSensor(WohnsinnigVernetztEntity, SensorEntity):
    """Zeigt aktive Smart-Home-Eilmeldungen („Niels & Patrick warnen“)."""

    _attr_name = "Eilmeldung"
    _unrecorded_attributes = frozenset({"all_alerts"})

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "community_alert")

    @property
    def native_value(self) -> str:
        if not self.coordinator.alerts_enabled:
            return "Deaktiviert"
        alerts = self.coordinator.get_alerts()
        if not alerts:
            return "Keine Meldung"
        return alerts[0]["title"][:255]

    @property
    def icon(self) -> str:
        if not self.coordinator.alerts_enabled:
            return "mdi:shield-off-outline"
        alerts = self.coordinator.get_alerts()
        if not alerts:
            return "mdi:shield-check-outline"
        sev = alerts[0].get("severity", "info")
        if sev == "critical":
            return "mdi:alert-decagram"
        if sev == "warning":
            return "mdi:alert-circle"
        return "mdi:information-outline"

    @property
    def extra_state_attributes(self) -> dict:
        alerts = self.coordinator.get_alerts() if self.coordinator.alerts_enabled else []
        top = alerts[0] if alerts else {}
        return {
            "active": bool(alerts),
            "alerts_enabled": self.coordinator.alerts_enabled,
            "alerts_count": len(alerts),
            "severity": top.get("severity", "none"),
            "message": top.get("message", ""),
            "url": top.get("url", ""),
            "date": top.get("date", ""),
            "all_alerts": alerts,
        }


class WohnsinnigVernetztBatteryCheckSensor(WohnsinnigVernetztEntity, SensorEntity):
    """Zeigt alle Geräte mit weniger als 15 % Batteriestand an."""

    _device_section = DEVICE_SECTION_CHECKS
    _attr_name = "Batterie-Check"
    _unrecorded_attributes = frozenset({"geraete", "devices", "ausgeschlossene_geraete", "excluded_devices"})

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "battery_check")

    @property
    def native_value(self) -> str:
        res = self.coordinator.battery_check_result
        return res.get("summary_text") or res.get("status", "Ausstehend")

    @property
    def icon(self) -> str:
        count = self.coordinator.battery_check_result.get("low_battery_count", 0)
        return (
            "mdi:battery-alert-variant-outline"
            if count > 0
            else "mdi:battery-check-outline"
        )

    @property
    def extra_state_attributes(self) -> dict:
        res = self.coordinator.battery_check_result
        threshold = res.get("battery_threshold", 15)
        geraete = res.get("geraete", [])
        return {
            "status": res.get("status", "OK"),
            "anzahl": res.get("low_battery_count", 0),
            "schwellwert": f"< {threshold} %",
            "reset_schwellwert": f"≥ {self.coordinator.get_battery_reset_threshold()} %",
            "bereits_gemeldet": len(self.coordinator.notified_low_batteries),
            "geprueft_am": res.get("checked_at", ""),
            "geraete": geraete if geraete else [f"Keine Geräte unter {threshold} %"],
            "devices": res.get("devices", []),
            "ausgeschlossen_anzahl": res.get("excluded_count", 0),
            "ausgeschlossene_geraete": res.get("excluded_names", []),
            "excluded_devices": res.get("excluded_devices", []),
        }


class WohnsinnigVernetztSilentSensorsSensor(WohnsinnigVernetztEntity, SensorEntity):
    """Zeigt alle physischen Sensoren an, die stumm eingefroren sind (> X Stunden ohne Update)."""

    _device_section = DEVICE_SECTION_CHECKS
    _attr_name = "Stille Sensoren"
    _unrecorded_attributes = frozenset({"geraete", "devices"})

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "silent_sensors")

    @property
    def native_value(self) -> str:
        res = self.coordinator.silent_sensors_result
        return res.get("summary_text") or res.get("status", "Ausstehend")

    @property
    def icon(self) -> str:
        count = self.coordinator.silent_sensors_result.get("silent_count", 0)
        return "mdi:sleep" if count > 0 else "mdi:access-point-check"

    @property
    def extra_state_attributes(self) -> dict:
        res = self.coordinator.silent_sensors_result
        hours = res.get("silent_hours", self.coordinator.silent_hours)
        geraete = res.get("geraete", [])
        return {
            "status": res.get("status", "Alle aktiv"),
            "anzahl": res.get("silent_count", 0),
            "schwellwert": f"> {hours} h",
            "geprueft_am": res.get("checked_at", ""),
            "geraete": geraete if geraete else [f"Alle Sensoren aktiv (< {hours} h)"],
            "devices": res.get("devices", []),
        }


class WohnsinnigVernetztPresenceStatusSensor(WohnsinnigVernetztEntity, SensorEntity):
    """Zeigt Status, Datenquelle, geplante Schaltungen und abgewehrte Bewegungsmelder-Eingriffe."""

    _device_section = DEVICE_SECTION_PRESENCE
    _attr_name = "Status"
    _unrecorded_attributes = frozenset(
        {"geplante_schaltungen", "upcoming", "ausgewaehlte_geraete", "pausierte_automationen"}
    )

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "presence_simulation_status")

    @property
    def native_value(self) -> str:
        return self.coordinator.presence_manager.get_status_snapshot()["status"]

    @property
    def icon(self) -> str:
        return (
            "mdi:shield-home"
            if self.coordinator.presence_manager.enabled
            else "mdi:home-clock-outline"
        )

    @property
    def extra_state_attributes(self) -> dict:
        snap = self.coordinator.presence_manager.get_status_snapshot()
        return {
            "aktiv": snap["enabled"],
            "geraete_anzahl": snap["entities_count"],
            "ausgewaehlte_geraete": snap["entity_names"],
            "entity_ids": snap["entities"],
            "versatz_tage": snap["days_offset"],
            "zufall_minuten": snap["jitter_minutes"],
            "datenquelle": snap["data_source"],
            "verlauf_tage": snap["history_days"],
            "naechste_schaltung": snap["next_event"],
            "geplante_anzahl": snap["scheduled_count"],
            "geplante_schaltungen": snap["upcoming_formatted"],
            "upcoming": snap["upcoming"],
            "pausierte_automationen": snap["paused_automation_names"],
            "abgewehrte_eingriffe": snap["blocked_interferences"],
            "letzter_eingriff": snap["last_interference"],
            "letzte_schaltung": snap["last_action"],
        }


class WohnsinnigVernetztWakeUpStatusSensor(WohnsinnigVernetztEntity, SensorEntity):
    """Zeigt Status, Start-/Zielzeit, Fortschritt und pausierte Automationen des Wake-Up Lights."""

    _device_section = DEVICE_SECTION_WAKEUP
    _attr_name = "Status"
    _unrecorded_attributes = frozenset({"ausgewaehlte_lampen", "pausierte_automationen"})

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "wakeup_light_status")

    @property
    def native_value(self) -> str:
        return self.coordinator.wakeup_manager.get_status_snapshot()["status"]

    @property
    def icon(self) -> str:
        wm = self.coordinator.wakeup_manager
        if wm.is_running:
            return "mdi:weather-sunny"
        if wm.auto_off_at_dt is not None:
            return "mdi:timer-off-outline"
        return "mdi:weather-sunset-up" if wm.enabled else "mdi:weather-night"

    @property
    def extra_state_attributes(self) -> dict:
        snap = self.coordinator.wakeup_manager.get_status_snapshot()
        return {
            "aktiv": snap["enabled"],
            "laeuft": snap["is_running"],
            "lampen_anzahl": snap["lamps_count"],
            "ausgewaehlte_lampen": snap["lamp_names"],
            "entity_ids": snap["entities"],
            "wecker_quelle": snap["alarm_source"],
            "handy_wecker_entity": snap["alarm_entity"],
            "handy_wecker_name": snap["alarm_name"],
            "handy_wecker_zeit": snap["alarm_time_full"],
            "modus": snap["mode"],
            "uhrzeit": snap["wakeup_time"],
            "startzeit": snap["start_hhmm"],
            "zielzeit": snap["end_hhmm"],
            "naechster_start": snap["next_start"],
            "dauer_minuten": snap["duration_minutes"],
            "auto_aus_minuten": snap["auto_off_minutes"],
            "auto_aus_aktiv": snap["auto_off_pending"],
            "auto_aus_um": snap["auto_off_hhmm"],
            "wochentage": snap["weekdays"],
            "fortschritt_prozent": snap["progress_percent"],
            "helligkeit_prozent": snap["brightness_percent"],
            "verbleibende_minuten": snap["remaining_minutes"],
            "automationen_pausieren": snap["auto_pause"],
            "pausierte_automationen": snap["paused_automation_names"],
            "sonnenaufgang_farbe": snap["sunrise_color"],
            "nach_weck_modus": snap["post_mode"],
            "nach_weck_zustand": snap["post_summary"],
            "nach_weck_helligkeit_prozent": snap["post_brightness_pct"],
            "nach_weck_kelvin": snap["post_kelvin"],
            "nach_weck_farbe_hex": snap["post_color_hex"],
            "letzter_durchlauf": snap["last_run"],
        }


class WohnsinnigVernetztPvStatusSensor(WohnsinnigVernetztEntity, SensorEntity):
    """Zeigt Status, aktive Aktionen und Details des PV-Überschuss-Managers."""

    _device_section = DEVICE_SECTION_PV
    _attr_name = "Status"
    _unrecorded_attributes = frozenset({"aktionen", "rules_status"})

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "pv_surplus_status")

    @property
    def native_value(self) -> str:
        return self.coordinator.pv_manager.get_status_snapshot()["status"]

    @property
    def icon(self) -> str:
        pm = self.coordinator.pv_manager
        if pm.enabled and pm.active_rule_ids:
            return "mdi:solar-power"
        return (
            "mdi:solar-power-variant"
            if pm.enabled
            else "mdi:solar-power-variant-outline"
        )

    @property
    def extra_state_attributes(self) -> dict:
        snap = self.coordinator.pv_manager.get_status_snapshot()
        return {
            "aktiv": snap["enabled"],
            "ueberschuss_sensor": snap["surplus_entity"],
            "akku_sensor": snap["battery_entity"],
            "ueberschuss_invertiert": snap["invert_surplus"],
            "ueberschuss_w": snap["surplus_w"],
            "akku_prozent": snap["battery_soc"],
            "aktionen_anzahl": snap["rules_count"],
            "aktive_aktionen": snap["active_count"],
            "aktionen": snap["rules_summary"],
            "rules_status": snap["rules_status"],
            "letztes_ereignis": snap["last_event"],
        }


class WohnsinnigVernetztPvSurplusPowerSensor(WohnsinnigVernetztEntity, SensorEntity):
    """Zeigt den normierten PV-Überschuss in Watt (inkl. ggf. Invertierung)."""

    _device_section = DEVICE_SECTION_PV
    _attr_name = "Aktueller Überschuss"
    _attr_icon = "mdi:transmission-tower-export"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfPower.WATT

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "pv_surplus_power")

    @property
    def native_value(self) -> float | None:
        return self.coordinator.pv_manager.get_current_surplus_w()


class WohnsinnigVernetztPvBatterySocSensor(WohnsinnigVernetztEntity, SensorEntity):
    """Zeigt den aktuellen Ladestand des verknüpften PV-Akkus in Prozent."""

    _device_section = DEVICE_SECTION_PV
    _attr_name = "PV-Akku"
    _attr_icon = "mdi:battery-charging-80"
    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = PERCENTAGE

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "pv_battery_soc")

    @property
    def native_value(self) -> float | None:
        return self.coordinator.pv_manager.get_current_battery_soc()


class WohnsinnigVernetztPresenceSensorsOverviewSensor(
    WohnsinnigVernetztEntity, SensorEntity
):
    """Übersichts-Sensor für alle kombinierten Anwesenheitssensoren (Personen & Alarmanlage)."""

    _device_section = DEVICE_SECTION_PRESENCE_SENSORS
    _attr_name = "Status"
    _unrecorded_attributes = frozenset({"sensoren_details"})

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "presence_sensors_overview")

    @property
    def native_value(self) -> str:
        return self.coordinator.presence_sensors_manager.get_overview_snapshot()["status"]

    @property
    def icon(self) -> str:
        snap = self.coordinator.presence_sensors_manager.get_overview_snapshot()
        return "mdi:home-account" if snap["anyone_home"] else "mdi:shield-home-outline"

    @property
    def extra_state_attributes(self) -> dict:
        snap = self.coordinator.presence_sensors_manager.get_overview_snapshot()
        return {
            "jemand_zuhause": snap["anyone_home"],
            "sensoren_gesamt": snap["sensors_count"],
            "zuhause_anzahl": snap["home_count"],
            "abwesend_anzahl": snap["away_count"],
            "personen_zuhause": snap["home_names"],
            "personen_abwesend": snap["away_names"],
            "sensoren_details": snap["sensors"],
        }


class WohnsinnigVernetztMonitoringStatusSensor(WohnsinnigVernetztEntity, SensorEntity):
    """Zeigt Live-Status, überwachte Geräte und aktuelles Protokoll des Geräte Monitorings."""

    _device_section = DEVICE_SECTION_MONITORING
    _attr_name = "Status"
    _unrecorded_attributes = frozenset({"watched_items", "protocol_recent", "auffaellige_liste"})

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "device_monitoring_status")

    @property
    def native_value(self) -> str:
        return self.coordinator.monitoring_manager.get_status_snapshot()["status"]

    @property
    def icon(self) -> str:
        snap = self.coordinator.monitoring_manager.get_status_snapshot()
        if not snap["enabled"]:
            return "mdi:eye-off-outline"
        return "mdi:alert-octagon" if snap["alert_count"] > 0 else "mdi:shield-check-outline"

    @property
    def extra_state_attributes(self) -> dict:
        snap = self.coordinator.monitoring_manager.get_status_snapshot()
        return {
            "aktiv": snap["enabled"],
            "push_aktiv": snap["push_enabled"],
            "push_geraete": self.coordinator.get_effective_monitoring_notify_services(),
            "regeln_anzahl": snap["rules_count"],
            "ueberwachte_geraete": snap["watched_entities_count"],
            "auffaellige_geraete": snap["alert_count"],
            "auffaellige_liste": snap["alert_names"],
            "watched_items": snap["watched_items"],
            "protokoll_anzahl": snap["protocol_count"],
            "protocol_recent": snap["protocol_recent"],
            "letztes_ereignis": snap["last_event"],
        }


class WohnsinnigVernetztMonitoringAlertsCountSensor(WohnsinnigVernetztEntity, SensorEntity):
    """Anzahl der aktuell auffälligen (z. B. offline) überwachten Geräte."""

    _device_section = DEVICE_SECTION_MONITORING
    _attr_name = "Auffällige Geräte"
    _attr_native_unit_of_measurement = "Geräte"

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "device_monitoring_alerts_count")

    @property
    def native_value(self) -> int:
        return int(
            self.coordinator.monitoring_manager.get_status_snapshot()["alert_count"]
        )

    @property
    def icon(self) -> str:
        return "mdi:alert-circle" if self.native_value > 0 else "mdi:check-circle-outline"


class WohnsinnigVernetztMonitoringLastEventSensor(WohnsinnigVernetztEntity, SensorEntity):
    """Zeigt die letzte protokollierte Zustandsänderung im Geräte Monitoring."""

    _device_section = DEVICE_SECTION_MONITORING
    _attr_name = "Letztes Ereignis"
    _attr_icon = "mdi:history"

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "device_monitoring_last_event")

    @property
    def native_value(self) -> str:
        last_ev = self.coordinator.monitoring_manager.last_event_text
        return last_ev[:255] if last_ev else "Keine Ereignisse"


class WohnsinnigVernetztLightSignalStatusSensor(WohnsinnigVernetztEntity, SensorEntity):
    """Zeigt Status, Standard-Lampen, Vorlagen und letztes Signal des 1-Klick-Lichtsignals."""

    _device_section = DEVICE_SECTION_HOME_DAILY
    _attr_name = "Lichtsignal Status"
    _unrecorded_attributes = frozenset({"vorlagen", "standard_lampen"})

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "home_daily_light_signal_status")

    @property
    def native_value(self) -> str:
        return self.coordinator.light_signal_manager.get_status_snapshot()["status"]

    @property
    def icon(self) -> str:
        snap = self.coordinator.light_signal_manager.get_status_snapshot()
        return "mdi:alarm-light" if snap["is_running"] else "mdi:alarm-light-outline"

    @property
    def extra_state_attributes(self) -> dict:
        snap = self.coordinator.light_signal_manager.get_status_snapshot()
        return {
            "laeuft": snap["is_running"],
            "aktives_signal": snap["active_label"],
            "standard_lampen": snap["default_lamp_names"],
            "standard_entity_ids": snap["default_entities"],
            "standard_farbe": snap["default_color"],
            "standard_helligkeit_prozent": snap["default_brightness_pct"],
            "standard_blinks": snap["default_blinks"],
            "standard_puls_ms": snap["default_pulse_ms"],
            "vorlagen_anzahl": snap["presets_count"],
            "vorlagen": snap["presets"],
            "letztes_signal": snap["last_signal"],
        }
