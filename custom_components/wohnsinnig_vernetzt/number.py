"""Number-Entitäten für Batterie-Grenze (%) und Stille-Sensoren-Grenze (h)."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, PERCENTAGE, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DEVICE_SECTION_CHECKS, DEVICE_SECTION_HOME_DAILY, DEVICE_SECTION_WAKEUP, DOMAIN
from .coordinator import WohnsinnigVernetztCoordinator
from .entity import WohnsinnigVernetztEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Erstellt die einstellbaren Schwellwerte unter Konfiguration."""
    coordinator: WohnsinnigVernetztCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            WohnsinnigVernetztBatteryThresholdNumber(coordinator, entry.entry_id),
            WohnsinnigVernetztSilentHoursNumber(coordinator, entry.entry_id),
            WohnsinnigVernetztWakeUpDurationNumber(coordinator, entry.entry_id),
            WohnsinnigVernetztWakeUpAutoOffNumber(coordinator, entry.entry_id),
            WohnsinnigVernetztWakeUpPostBrightnessNumber(coordinator, entry.entry_id),
            WohnsinnigVernetztWakeUpPostKelvinNumber(coordinator, entry.entry_id),
            WohnsinnigVernetztLightSignalBrightnessNumber(coordinator, entry.entry_id),
            WohnsinnigVernetztLightSignalBlinksNumber(coordinator, entry.entry_id),
        ]
    )


class WohnsinnigVernetztBatteryThresholdNumber(WohnsinnigVernetztEntity, NumberEntity):
    """Stellt die Batterie-Warngrenze (Standard: 15 %) direkt ein."""

    _device_section = DEVICE_SECTION_CHECKS
    _attr_name = "Batterie-Grenze"
    _attr_icon = "mdi:battery-alert-variant-outline"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_min_value = 5
    _attr_native_max_value = 50
    _attr_native_step = 1
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_mode = NumberMode.BOX

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "battery_threshold")

    @property
    def native_value(self) -> float:
        return float(self.coordinator.battery_threshold)

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_set_battery_threshold(int(round(value)))


class WohnsinnigVernetztSilentHoursNumber(WohnsinnigVernetztEntity, NumberEntity):
    """Stellt ein, ab wie vielen Stunden ohne Update ein Sensor als still gilt."""

    _device_section = DEVICE_SECTION_CHECKS
    _attr_name = "Stille-Sensoren-Grenze"
    _attr_icon = "mdi:timer-sand"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_min_value = 1
    _attr_native_max_value = 168
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfTime.HOURS
    _attr_mode = NumberMode.BOX

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "silent_hours_threshold")

    @property
    def native_value(self) -> float:
        return float(self.coordinator.silent_hours)

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_set_silent_hours(int(round(value)))


class WohnsinnigVernetztWakeUpDurationNumber(WohnsinnigVernetztEntity, NumberEntity):
    """Stellt den Dimm-Zeitraum des Wake-Up Lights (0 % auf 100 %) in Minuten ein."""

    _device_section = DEVICE_SECTION_WAKEUP
    _attr_name = "Dimm-Dauer"
    _attr_icon = "mdi:timer-outline"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_min_value = 1
    _attr_native_max_value = 120
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_mode = NumberMode.BOX

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "wakeup_duration")

    @property
    def native_value(self) -> float:
        return float(self.coordinator.wakeup_manager.duration_minutes)

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.wakeup_manager.async_set_duration(int(round(value)))


class WohnsinnigVernetztWakeUpAutoOffNumber(WohnsinnigVernetztEntity, NumberEntity):
    """Optionale Auto-Aus-Zeit nach Erreichen von 100 % Helligkeit (0 = deaktiviert)."""

    _device_section = DEVICE_SECTION_WAKEUP
    _attr_name = "Auto-Aus nach 100 %"
    _attr_icon = "mdi:lightbulb-auto-outline"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_min_value = 0
    _attr_native_max_value = 180
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_mode = NumberMode.BOX

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "wakeup_auto_off_minutes")

    @property
    def native_value(self) -> float:
        return float(self.coordinator.wakeup_manager.auto_off_minutes)

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.wakeup_manager.async_set_auto_off_minutes(
            int(round(value))
        )


class WohnsinnigVernetztWakeUpPostBrightnessNumber(WohnsinnigVernetztEntity, NumberEntity):
    """Ziel-Helligkeit in % nach abgeschlossenem Wake-Up Light (z. B. 80 %)."""

    _device_section = DEVICE_SECTION_WAKEUP
    _attr_name = "Nach-Weck-Helligkeit"
    _attr_icon = "mdi:brightness-6"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_min_value = 1
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_mode = NumberMode.BOX

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "wakeup_post_brightness_pct")

    @property
    def native_value(self) -> float:
        return float(self.coordinator.wakeup_manager.post_brightness_pct)

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.wakeup_manager.async_set_post_brightness_pct(
            int(round(value))
        )


class WohnsinnigVernetztWakeUpPostKelvinNumber(WohnsinnigVernetztEntity, NumberEntity):
    """Ziel-Farbtemperatur in Kelvin nach abgeschlossenem Wake-Up Light (z. B. 4000 K)."""

    _device_section = DEVICE_SECTION_WAKEUP
    _attr_name = "Nach-Weck-Farbtemperatur"
    _attr_icon = "mdi:thermometer"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_min_value = 1500
    _attr_native_max_value = 9000
    _attr_native_step = 50
    _attr_native_unit_of_measurement = "K"
    _attr_mode = NumberMode.BOX

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "wakeup_post_kelvin")

    @property
    def native_value(self) -> float:
        return float(self.coordinator.wakeup_manager.post_kelvin)

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.wakeup_manager.async_set_post_kelvin(int(round(value)))


class WohnsinnigVernetztLightSignalBrightnessNumber(WohnsinnigVernetztEntity, NumberEntity):
    """Standard-Helligkeit (%) für das 1-Klick-Lichtsignal."""

    _device_section = DEVICE_SECTION_HOME_DAILY
    _attr_name = "Lichtsignal-Helligkeit"
    _attr_icon = "mdi:brightness-7"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_min_value = 10
    _attr_native_max_value = 100
    _attr_native_step = 5
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_mode = NumberMode.BOX

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "home_daily_signal_brightness")

    @property
    def native_value(self) -> float:
        return float(self.coordinator.light_signal_manager.default_brightness_pct)

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.light_signal_manager.async_set_default_brightness(
            int(round(value))
        )


class WohnsinnigVernetztLightSignalBlinksNumber(WohnsinnigVernetztEntity, NumberEntity):
    """Standard-Blinkanzahl für das 1-Klick-Lichtsignal."""

    _device_section = DEVICE_SECTION_HOME_DAILY
    _attr_name = "Lichtsignal-Blinkanzahl"
    _attr_icon = "mdi:counter"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_min_value = 1
    _attr_native_max_value = 10
    _attr_native_step = 1
    _attr_native_unit_of_measurement = "×"
    _attr_mode = NumberMode.BOX

    def __init__(
        self, coordinator: WohnsinnigVernetztCoordinator, entry_id: str
    ) -> None:
        super().__init__(coordinator, entry_id, "home_daily_signal_blinks")

    @property
    def native_value(self) -> float:
        return float(self.coordinator.light_signal_manager.default_blinks)

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.light_signal_manager.async_set_default_blinks(
            int(round(value))
        )
