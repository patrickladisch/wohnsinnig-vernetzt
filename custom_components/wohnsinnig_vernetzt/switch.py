"""Switch-Entitäten für Benachrichtigungen und Smart-Home-Eilmeldungen."""

from __future__ import annotations

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    DEVICE_SECTION_CHECKS,
    DEVICE_SECTION_MONITORING,
    DEVICE_SECTION_PRESENCE,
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
    """Erstellt die Konfigurationsschalter."""
    coordinator: WohnsinnigVernetztCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            WohnsinnigVernetztPresenceSimulationSwitch(coordinator, entry.entry_id),
            WohnsinnigVernetztNotifySwitch(coordinator, entry.entry_id),
            WohnsinnigVernetztAlertsSwitch(coordinator, entry.entry_id),
            WohnsinnigVernetztBatteryPushSwitch(coordinator, entry.entry_id),
            WohnsinnigVernetztWakeUpLightSwitch(coordinator, entry.entry_id),
            WohnsinnigVernetztWakeUpAutoPauseSwitch(coordinator, entry.entry_id),
            WohnsinnigVernetztWakeUpSunriseColorSwitch(coordinator, entry.entry_id),
            WohnsinnigVernetztPvSurplusSwitch(coordinator, entry.entry_id),
            WohnsinnigVernetztDeviceMonitoringSwitch(coordinator, entry.entry_id),
            WohnsinnigVernetztMonitoringPushSwitch(coordinator, entry.entry_id),
        ]
    )


class WohnsinnigVernetztNotifySwitch(WohnsinnigVernetztEntity, SwitchEntity):
    """Schaltet automatische Benachrichtigungen bei neuen Folgen ein oder aus."""

    _attr_name = "Benachrichtigungen aktiv"
    _attr_icon = "mdi:bell-ring"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "notifications_enabled")

    @property
    def is_on(self) -> bool:
        return self.coordinator.notifications_enabled

    @property
    def extra_state_attributes(self) -> dict:
        return {
            "notify_services": self.coordinator.notify_services,
        }

    async def async_turn_on(self, **kwargs) -> None:
        await self.coordinator.async_set_notifications_enabled(True)

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.async_set_notifications_enabled(False)


class WohnsinnigVernetztAlertsSwitch(WohnsinnigVernetztEntity, SwitchEntity):
    """Schaltet Smart-Home-Eilmeldungen („Niels & Patrick warnen“) ein oder aus."""

    _attr_name = "Eilmeldungen aktiv"
    _attr_icon = "mdi:shield-alert-outline"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "alerts_enabled")

    @property
    def is_on(self) -> bool:
        return self.coordinator.alerts_enabled

    async def async_turn_on(self, **kwargs) -> None:
        await self.coordinator.async_set_alerts_enabled(True)

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.async_set_alerts_enabled(False)


class WohnsinnigVernetztBatteryPushSwitch(WohnsinnigVernetztEntity, SwitchEntity):
    """Schaltet proaktive Batterie-Push-Meldungen (ohne Spam) ein oder aus."""

    _device_section = DEVICE_SECTION_CHECKS
    _attr_name = "Batterie-Push aktiv"
    _attr_icon = "mdi:battery-alert"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "battery_push_enabled")

    @property
    def is_on(self) -> bool:
        return self.coordinator.battery_push_enabled

    @property
    def extra_state_attributes(self) -> dict:
        return {
            "push_geraete": self.coordinator.get_effective_battery_notify_services(),
            "modus": self.coordinator.battery_push_mode,
            "uhrzeit": self.coordinator.battery_push_time,
            "grenze": f"< {self.coordinator.battery_threshold} %",
            "reset_ab": f"≥ {self.coordinator.get_battery_reset_threshold()} %",
            "bereits_gemeldet_anzahl": len(self.coordinator.notified_low_batteries),
            "bereits_gemeldet": [
                f"{info.get('name', key)} ({info.get('level', '?')} %)"
                for key, info in self.coordinator.notified_low_batteries.items()
            ],
        }

    async def async_turn_on(self, **kwargs) -> None:
        await self.coordinator.async_set_battery_push_enabled(True)

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.async_set_battery_push_enabled(False)


class WohnsinnigVernetztPresenceSimulationSwitch(WohnsinnigVernetztEntity, SwitchEntity):
    """HAUPTSCHALTER für die Anwesenheitssimulation (1:1 Verlauf vor 2 Wochen ± 7 Min)."""

    _device_section = DEVICE_SECTION_PRESENCE
    _attr_name = "Anwesenheitssimulation"

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "presence_simulation_enabled")

    @property
    def is_on(self) -> bool:
        return self.coordinator.presence_manager.enabled

    @property
    def icon(self) -> str:
        return (
            "mdi:home-account"
            if self.coordinator.presence_manager.enabled
            else "mdi:home-outline"
        )

    @property
    def extra_state_attributes(self) -> dict:
        snap = self.coordinator.presence_manager.get_status_snapshot()
        return {
            "status": snap["status"],
            "geraete_anzahl": snap["entities_count"],
            "ausgewaehlte_geraete": snap["entity_names"],
            "versatz": f"vor {snap['days_offset']} Tagen",
            "zufall_abweichung": f"± {snap['jitter_minutes']} Min",
            "datenquelle": snap["data_source"],
            "naechste_schaltung": snap["next_event"],
            "pausierte_automationen": snap["paused_automation_names"],
            "abgewehrte_eingriffe": snap["blocked_interferences"],
        }

    async def async_turn_on(self, **kwargs) -> None:
        await self.coordinator.async_set_presence_simulation_enabled(True)

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.async_set_presence_simulation_enabled(False)


class WohnsinnigVernetztWakeUpLightSwitch(WohnsinnigVernetztEntity, SwitchEntity):
    """HAUPTSCHALTER für das automatische Wake-Up Light."""

    _device_section = DEVICE_SECTION_WAKEUP
    _attr_name = "Wake-Up Light"

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "wakeup_light_enabled")

    @property
    def is_on(self) -> bool:
        return self.coordinator.wakeup_manager.enabled

    @property
    def icon(self) -> str:
        if self.coordinator.wakeup_manager.is_running:
            return "mdi:weather-sunny"
        return (
            "mdi:weather-sunset-up"
            if self.coordinator.wakeup_manager.enabled
            else "mdi:weather-night"
        )

    @property
    def extra_state_attributes(self) -> dict:
        snap = self.coordinator.wakeup_manager.get_status_snapshot()
        return {
            "status": snap["status"],
            "lampen_anzahl": snap["lamps_count"],
            "ausgewaehlte_lampen": snap["lamp_names"],
            "wecker_quelle": snap["alarm_source"],
            "handy_wecker_zeit": snap["alarm_time_full"],
            "startzeit": snap["start_hhmm"],
            "zielzeit": snap["end_hhmm"],
            "dauer_minuten": snap["duration_minutes"],
            "nach_weck_zustand": snap["post_summary"],
            "auto_aus_minuten": snap["auto_off_minutes"],
            "auto_aus_um": snap["auto_off_hhmm"],
            "pausierte_automationen": snap["paused_automation_names"],
        }

    async def async_turn_on(self, **kwargs) -> None:
        await self.coordinator.wakeup_manager.async_set_enabled(True)

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.wakeup_manager.async_set_enabled(False)


class WohnsinnigVernetztWakeUpAutoPauseSwitch(WohnsinnigVernetztEntity, SwitchEntity):
    """Deaktiviert betroffene Lampen-Automationen während der Dimm-Phase automatisch."""

    _device_section = DEVICE_SECTION_WAKEUP
    _attr_name = "Automationen pausieren"
    _attr_icon = "mdi:shield-lock-outline"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "wakeup_auto_pause")

    @property
    def is_on(self) -> bool:
        return self.coordinator.wakeup_manager.auto_pause

    async def async_turn_on(self, **kwargs) -> None:
        await self.coordinator.wakeup_manager.async_set_auto_pause(True)

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.wakeup_manager.async_set_auto_pause(False)


class WohnsinnigVernetztWakeUpSunriseColorSwitch(WohnsinnigVernetztEntity, SwitchEntity):
    """Dimmt bei unterstützten Lampen zusätzlich von warmem Sonnenaufgang auf Tageslicht."""

    _device_section = DEVICE_SECTION_WAKEUP
    _attr_name = "Sonnenaufgangs-Farbe"
    _attr_icon = "mdi:palette-outline"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "wakeup_sunrise_color")

    @property
    def is_on(self) -> bool:
        return self.coordinator.wakeup_manager.sunrise_color

    async def async_turn_on(self, **kwargs) -> None:
        await self.coordinator.wakeup_manager.async_set_sunrise_color(True)

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.wakeup_manager.async_set_sunrise_color(False)


class WohnsinnigVernetztPvSurplusSwitch(WohnsinnigVernetztEntity, SwitchEntity):
    """HAUPTSCHALTER für die automatische PV-Überschuss-Steuerung."""

    _device_section = DEVICE_SECTION_PV
    _attr_name = "PV-Überschuss"

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "pv_surplus_enabled")

    @property
    def is_on(self) -> bool:
        return self.coordinator.pv_manager.enabled

    @property
    def icon(self) -> str:
        return (
            "mdi:solar-power-variant"
            if self.coordinator.pv_manager.enabled
            else "mdi:solar-power-variant-outline"
        )

    @property
    def extra_state_attributes(self) -> dict:
        snap = self.coordinator.pv_manager.get_status_snapshot()
        return {
            "status": snap["status"],
            "ueberschuss_w": snap["surplus_w"],
            "akku_prozent": snap["battery_soc"],
            "aktionen_anzahl": snap["rules_count"],
            "aktive_aktionen": snap["active_count"],
            "aktionen": snap["rules_summary"],
        }

    async def async_turn_on(self, **kwargs) -> None:
        await self.coordinator.pv_manager.async_set_enabled(True)

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.pv_manager.async_set_enabled(False)


class WohnsinnigVernetztDeviceMonitoringSwitch(WohnsinnigVernetztEntity, SwitchEntity):
    """HAUPTSCHALTER für das Geräte Monitoring."""

    _device_section = DEVICE_SECTION_MONITORING
    _attr_name = "Geräte Monitoring"

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "device_monitoring_enabled")

    @property
    def is_on(self) -> bool:
        return self.coordinator.monitoring_manager.enabled

    @property
    def icon(self) -> str:
        return (
            "mdi:radar"
            if self.coordinator.monitoring_manager.enabled
            else "mdi:eye-off-outline"
        )

    @property
    def extra_state_attributes(self) -> dict:
        snap = self.coordinator.monitoring_manager.get_status_snapshot()
        return {
            "status": snap["status"],
            "regeln_anzahl": snap["rules_count"],
            "ueberwachte_geraete": snap["watched_entities_count"],
            "auffaellige_geraete": snap["alert_count"],
            "protokoll_eintraege": snap["protocol_count"],
        }

    async def async_turn_on(self, **kwargs) -> None:
        await self.coordinator.monitoring_manager.async_set_enabled(True)

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.monitoring_manager.async_set_enabled(False)


class WohnsinnigVernetztMonitoringPushSwitch(WohnsinnigVernetztEntity, SwitchEntity):
    """Aktiviert oder deaktiviert Handy-Push-Meldungen für das Geräte Monitoring."""

    _device_section = DEVICE_SECTION_MONITORING
    _attr_name = "Monitoring-Push aktiv"
    _attr_icon = "mdi:bell-ring-outline"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "monitoring_push_enabled")

    @property
    def is_on(self) -> bool:
        return self.coordinator.monitoring_manager.push_enabled

    @property
    def extra_state_attributes(self) -> dict:
        return {
            "push_geraete": self.coordinator.get_effective_monitoring_notify_services(),
        }

    async def async_turn_on(self, **kwargs) -> None:
        await self.coordinator.monitoring_manager.async_set_push_enabled(True)

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.monitoring_manager.async_set_push_enabled(False)
