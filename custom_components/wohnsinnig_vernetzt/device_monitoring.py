"""Geräte Monitoring: Überwacht Geräte, Sensoren & Zustände inkl. Protokoll und Handy-Push."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
import logging
import re
from typing import Any
import uuid

from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import (
    async_track_point_in_utc_time,
    async_track_state_change_event,
)
from homeassistant.helpers.storage import Store

from .const import (
    DEFAULT_MONITORING_FOR_SECONDS,
    DOMAIN,
    EVENT_MONITORING_ALERT,
    EVENT_MONITORING_RECOVERED,
    MONITORING_LOG_MAX_ENTRIES,
    MONITORING_LOG_STORAGE_KEY,
    MONITORING_LOG_STORAGE_VERSION,
    MONITORING_PRESET_ANY,
    MONITORING_PRESET_CUSTOM,
    MONITORING_PRESET_OFF,
    MONITORING_PRESET_OFFLINE,
    MONITORING_PRESET_ON,
)

_LOGGER = logging.getLogger(__name__)

OFFLINE_STATE_VALUES = ("unavailable", "unknown", "offline", "disconnected")
VALID_PRESETS = (
    MONITORING_PRESET_OFFLINE,
    MONITORING_PRESET_OFF,
    MONITORING_PRESET_ON,
    MONITORING_PRESET_ANY,
    MONITORING_PRESET_CUSTOM,
)

MONITORABLE_DOMAINS = (
    "light",
    "switch",
    "sensor",
    "binary_sensor",
    "climate",
    "cover",
    "lock",
    "fan",
    "media_player",
    "device_tracker",
    "person",
    "vacuum",
    "humidifier",
    "water_heater",
    "alarm_control_panel",
    "input_boolean",
    "input_select",
    "input_number",
    "camera",
    "update",
)


def _utc_now() -> datetime:
    try:
        from homeassistant.util import dt as dt_util

        return dt_util.utcnow()
    except Exception:
        return datetime.now(timezone.utc)


def _local_now() -> datetime:
    try:
        from homeassistant.util import dt as dt_util

        return dt_util.now()
    except Exception:
        return datetime.now().astimezone()


def _normalize_entity_ids(raw: object) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, str):
        items = [p.strip() for p in re.split(r"[,;\n]+", raw) if p.strip()]
    elif isinstance(raw, (list, tuple, set)):
        items = [str(p).strip() for p in raw if str(p).strip()]
    else:
        return []

    seen: set[str] = set()
    out: list[str] = []
    for eid in items:
        if "." not in eid:
            continue
        if f".{DOMAIN}" in eid:
            continue
        if eid not in seen:
            seen.add(eid)
            out.append(eid)
    return out


def normalize_watch_states(raw: object, preset: str = MONITORING_PRESET_OFFLINE) -> list[str]:
    """Bereinigt Ziel-Zustände passend zum gewählten Preset."""
    if preset == MONITORING_PRESET_OFFLINE:
        return ["unavailable", "unknown"]
    if preset == MONITORING_PRESET_OFF:
        return ["off"]
    if preset == MONITORING_PRESET_ON:
        return ["on"]
    if preset == MONITORING_PRESET_ANY:
        return ["*"]

    if not raw:
        return ["unavailable", "unknown"]
    if isinstance(raw, str):
        parts = [p.strip() for p in re.split(r"[,;\n]+", raw) if p.strip()]
    elif isinstance(raw, (list, tuple, set)):
        parts = [str(p).strip() for p in raw if str(p).strip()]
    else:
        parts = []

    seen: set[str] = set()
    cleaned: list[str] = []
    for p in parts:
        key = p.lower()
        if key not in seen:
            seen.add(key)
            cleaned.append(p)
    return cleaned or ["unavailable", "unknown"]


def normalize_monitoring_rule(
    raw: dict[str, Any], index: int = 1
) -> dict[str, Any] | None:
    """Validiert und normalisiert eine Geräte-Monitoring-Regel."""
    if not isinstance(raw, dict):
        return None

    entity_ids = _normalize_entity_ids(
        raw.get("entity_ids") or raw.get("entity_id")
    )
    if not entity_ids:
        return None

    rule_id = str(raw.get("id") or "").strip()
    if not rule_id:
        rule_id = f"mon_{uuid.uuid4().hex[:8]}"
    else:
        rule_id = re.sub(r"[^a-zA-Z0-9_-]+", "_", rule_id).strip("_")[:48] or f"mon_{uuid.uuid4().hex[:8]}"

    name = str(raw.get("name") or "").strip()
    if not name:
        name = f"Überwachung {index}"

    preset = str(raw.get("preset") or MONITORING_PRESET_OFFLINE).strip().lower()
    if preset not in VALID_PRESETS:
        preset = MONITORING_PRESET_OFFLINE

    watch_states = normalize_watch_states(raw.get("watch_states"), preset=preset)

    try:
        for_seconds = max(
            0,
            min(
                3600,
                int(round(float(raw.get("for_seconds", DEFAULT_MONITORING_FOR_SECONDS)))),
            ),
        )
    except (TypeError, ValueError):
        for_seconds = DEFAULT_MONITORING_FOR_SECONDS

    return {
        "id": rule_id,
        "name": name[:80],
        "enabled": bool(raw.get("enabled", True)),
        "entity_ids": entity_ids,
        "preset": preset,
        "watch_states": watch_states,
        "for_seconds": for_seconds,
        "push_enabled": bool(raw.get("push_enabled", True)),
        "notify_recovery": bool(raw.get("notify_recovery", True)),
        "log_all_changes": bool(raw.get("log_all_changes", True)),
    }


def normalize_monitoring_rules(raw: object) -> list[dict[str, Any]]:
    """Normalisiert eine geordnete Liste von Monitoring-Regeln."""
    if not isinstance(raw, list):
        return []
    result: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(raw, start=1):
        norm = normalize_monitoring_rule(item, index=idx)
        if norm is None:
            continue
        if norm["id"] in seen_ids:
            norm["id"] = f"{norm['id'][:40]}_{idx}"
        seen_ids.add(norm["id"])
        result.append(norm)
    return result


def state_matches_rule(state_value: str, rule: dict[str, Any]) -> bool:
    """Prüft, ob ein Entitätszustand das definierte Zielkriterium einer Regel trifft."""
    low = str(state_value or "").strip().lower()
    preset = rule.get("preset", MONITORING_PRESET_OFFLINE)
    if preset == MONITORING_PRESET_ANY:
        return True
    if preset == MONITORING_PRESET_OFFLINE:
        return low in OFFLINE_STATE_VALUES
    targets = [str(s).strip().lower() for s in (rule.get("watch_states") or [])]
    if "*" in targets:
        return True
    return low in targets


def describe_rule_target(rule: dict[str, Any]) -> str:
    preset = rule.get("preset", MONITORING_PRESET_OFFLINE)
    if preset == MONITORING_PRESET_OFFLINE:
        return "Offline / Nicht verfügbar"
    if preset == MONITORING_PRESET_OFF:
        return "Zustand: AUS (off)"
    if preset == MONITORING_PRESET_ON:
        return "Zustand: AN (on)"
    if preset == MONITORING_PRESET_ANY:
        return "Jede Änderung"
    states = rule.get("watch_states") or []
    return f"Zustand: {', '.join(states)}"


def get_monitorable_entities(hass: HomeAssistant) -> list[dict[str, Any]]:
    """Sammelt alle sinnvoll überwachbaren Entitäten aus Home Assistant."""
    items: list[dict[str, Any]] = []
    for dom in MONITORABLE_DOMAINS:
        for st in hass.states.async_all(dom):
            eid = st.entity_id
            if f".{DOMAIN}" in eid:
                continue
            attrs = st.attributes or {}
            if attrs.get("restored") is True:
                continue
            friendly = str(attrs.get("friendly_name") or eid).strip()
            items.append(
                {
                    "entity_id": eid,
                    "domain": dom,
                    "name": friendly,
                    "state": str(st.state or ""),
                }
            )
    items.sort(key=lambda x: (x["name"].lower(), x["entity_id"]))
    return items


class DeviceMonitoringManager:
    """Überwacht gewählte Geräte/Sensoren, protokolliert Änderungen und sendet Handy-Pushes."""

    def __init__(
        self,
        hass: HomeAssistant,
        on_update: Callable[[], None],
        on_persist: Callable[[], Any],
        get_notify_services: Callable[[], list[str]],
        rules: list[dict[str, Any]] | None = None,
        push_enabled: bool = True,
    ) -> None:
        self.hass = hass
        self._on_update = on_update
        self._on_persist = on_persist
        self._get_notify_services = get_notify_services

        self.rules: list[dict[str, Any]] = normalize_monitoring_rules(rules or [])
        self.push_enabled: bool = bool(push_enabled)
        self.enabled: bool = True

        # Persistentes Protokoll (neueste zuerst)
        self._log_store: Store[dict] = Store(
            hass, MONITORING_LOG_STORAGE_VERSION, MONITORING_LOG_STORAGE_KEY
        )
        self._log_loaded: bool = False
        self.protocol: list[dict[str, Any]] = []

        # Laufzeit-Zustände: {(rule_id, entity_id): alert_state_str}
        self._active_alerts: dict[tuple[str, str], str] = {}
        self._pending_timers: dict[tuple[str, str], CALLBACK_TYPE] = {}
        self._unsub_state: CALLBACK_TYPE | None = None
        self.last_event_text: str = ""

    async def _persist_coordinator(self) -> None:
        res = self._on_persist()
        if asyncio.iscoroutine(res):
            await res

    async def _async_load_log(self) -> None:
        if self._log_loaded:
            return
        stored = await self._log_store.async_load()
        if isinstance(stored, dict) and isinstance(stored.get("entries"), list):
            self.protocol = [
                e for e in stored["entries"] if isinstance(e, dict)
            ][:MONITORING_LOG_MAX_ENTRIES]
            if self.protocol:
                top = self.protocol[0]
                self.last_event_text = (
                    f"{top.get('time', '')} · {top.get('name', top.get('entity_id', ''))}: "
                    f"{top.get('old_state', '?')} → {top.get('new_state', '?')}"
                ).strip(" ·")
        self._log_loaded = True

    async def _async_save_log(self) -> None:
        await self._log_store.async_save(
            {"entries": self.protocol[:MONITORING_LOG_MAX_ENTRIES]}
        )

    def _append_protocol_entry(
        self,
        rule: dict[str, Any],
        entity_id: str,
        friendly_name: str,
        old_state: str,
        new_state: str,
        kind: str,  # "alert" | "recovered" | "change"
        pushed: bool = False,
    ) -> dict[str, Any]:
        now_local = _local_now()
        entry = {
            "id": uuid.uuid4().hex[:10],
            "timestamp": now_local.isoformat(timespec="seconds"),
            "date": now_local.strftime("%d.%m."),
            "time": now_local.strftime("%H:%M:%S"),
            "hhmm": now_local.strftime("%H:%M"),
            "rule_id": rule["id"],
            "rule_name": rule["name"],
            "entity_id": entity_id,
            "name": friendly_name,
            "old_state": old_state,
            "new_state": new_state,
            "kind": kind,
            "pushed": pushed,
        }
        self.protocol.insert(0, entry)
        if len(self.protocol) > MONITORING_LOG_MAX_ENTRIES:
            del self.protocol[MONITORING_LOG_MAX_ENTRIES:]

        self.last_event_text = (
            f"{entry['hhmm']} · {friendly_name}: {old_state} → {new_state}"
        )
        return entry

    def get_all_watched_entities(self) -> list[str]:
        watched: set[str] = set()
        for rule in self.rules:
            if rule.get("enabled", True):
                watched.update(rule["entity_ids"])
        return sorted(watched)

    def _cancel_pending_timer(self, key: tuple[str, str]) -> None:
        unsub = self._pending_timers.pop(key, None)
        if unsub is not None:
            unsub()

    def _cancel_all_pending_timers(self) -> None:
        for unsub in list(self._pending_timers.values()):
            unsub()
        self._pending_timers.clear()

    def _detach_listeners(self) -> None:
        if self._unsub_state is not None:
            self._unsub_state()
            self._unsub_state = None
        self._cancel_all_pending_timers()

    def _attach_listeners(self) -> None:
        self._detach_listeners()
        if not self.enabled:
            return
        watched = self.get_all_watched_entities()
        if not watched:
            return

        self._unsub_state = async_track_state_change_event(
            self.hass, watched, self._handle_state_changed
        )

    def _seed_initial_alerts(self) -> None:
        """Merkt bereits beim Start bestehende Auffälligkeiten (ohne doppelten Boot-Spam)."""
        self._active_alerts.clear()
        for rule in self.rules:
            if not rule.get("enabled", True):
                continue
            if rule.get("preset") == MONITORING_PRESET_ANY:
                continue
            for eid in rule["entity_ids"]:
                st = self.hass.states.get(eid)
                if st is not None and state_matches_rule(st.state, rule):
                    self._active_alerts[(rule["id"], eid)] = str(st.state)

    async def async_initialize(self, was_enabled: bool = True) -> None:
        """Lädt das Protokoll, prüft Startzustände und aktiviert die Echtzeit-Überwachung."""
        await self._async_load_log()
        self.enabled = bool(was_enabled)
        self._seed_initial_alerts()
        self._attach_listeners()
        self._on_update()

    async def async_set_enabled(self, enabled: bool) -> None:
        """Hauptschalter für das Geräte Monitoring."""
        self.enabled = bool(enabled)
        if self.enabled:
            self._seed_initial_alerts()
            self._attach_listeners()
        else:
            self._detach_listeners()
        await self._persist_coordinator()
        self._on_update()

    async def async_set_push_enabled(self, push_enabled: bool) -> None:
        """Aktiviert oder deaktiviert Push-Nachrichten für das Geräte Monitoring."""
        self.push_enabled = bool(push_enabled)
        await self._persist_coordinator()
        self._on_update()

    async def async_clear_log(self) -> None:
        """Leert das gesamte Monitoring-Protokoll."""
        self.protocol = []
        self.last_event_text = ""
        await self._async_save_log()
        self._on_update()

    async def _async_send_push(
        self, title: str, message: str, tag: str = "wohnsinnig_vernetzt_monitoring"
    ) -> bool:
        """Sendet eine Push-Nachricht an die gewählten Monitoring-Zielgeräte."""
        services = self._get_notify_services()
        if not services:
            return False

        delivered = False
        for svc in services:
            if "." in svc:
                domain, service = svc.split(".", 1)
            else:
                domain, service = "notify", svc
            payload: dict[str, Any] = {"title": title, "message": message}
            if domain == "notify" and service.startswith("mobile_app_"):
                payload["data"] = {
                    "tag": tag,
                    "group": "wohnsinnig_vernetzt_monitoring",
                }
            try:
                await self.hass.services.async_call(
                    domain, service, payload, blocking=False
                )
                delivered = True
            except Exception as err:
                _LOGGER.warning(
                    "Geräte-Monitoring Push über %s.%s fehlgeschlagen: %s",
                    domain,
                    service,
                    err,
                )
        return delivered

    async def async_send_test_push(self) -> None:
        """Sendet sofort einen Test-Push an das gewählte Monitoring-Push-Zielgerät."""
        snap = self.get_status_snapshot()
        services = self._get_notify_services()
        fallback = False
        if not services:
            services = ["persistent_notification.create"]
            fallback = True

        title = "[Test] 📡 Geräte Monitoring"
        if snap["alert_count"] > 0:
            names = ", ".join(snap["alert_names"][:6])
            message = (
                f"Test erfolgreich! Aktuell {snap['alert_count']} auffällige(s) Gerät(e): {names}."
            )
        else:
            message = (
                f"Test erfolgreich! Alle {snap['watched_entities_count']} überwachten Geräte sind im Normalzustand."
            )
        if fallback:
            message += (
                "\n(Hinweis: Unter Konfiguration ist aktuell kein Monitoring-Push Gerät ausgewählt.)"
            )

        for svc in services:
            if "." in svc:
                domain, service = svc.split(".", 1)
            else:
                domain, service = "notify", svc
            payload: dict[str, Any] = {"title": title, "message": message}
            if domain == "notify" and service.startswith("mobile_app_"):
                payload["data"] = {
                    "tag": "wohnsinnig_vernetzt_monitoring_test",
                    "group": "wohnsinnig_vernetzt_monitoring",
                }
            try:
                await self.hass.services.async_call(
                    domain, service, payload, blocking=False
                )
            except Exception as err:
                _LOGGER.warning(
                    "Test-Monitoring-Push über %s.%s fehlgeschlagen: %s",
                    domain,
                    service,
                    err,
                )

    async def _async_trigger_alert(
        self,
        rule: dict[str, Any],
        entity_id: str,
        friendly_name: str,
        old_state: str,
        new_state: str,
    ) -> None:
        key = (rule["id"], entity_id)
        is_any = rule.get("preset") == MONITORING_PRESET_ANY
        if not is_any:
            self._active_alerts[key] = new_state

        should_push = self.push_enabled and bool(rule.get("push_enabled", True))
        pushed = False
        if should_push:
            if rule.get("preset") == MONITORING_PRESET_OFFLINE:
                title = f"📡 Gerät offline: {friendly_name}"
                message = (
                    f"{friendly_name} hat die Verbindung verloren "
                    f"({old_state} → {new_state}).\nRegel: {rule['name']}"
                )
            else:
                title = f"📡 Monitoring: {friendly_name}"
                message = (
                    f"{friendly_name} hat den Zustand geändert: "
                    f"{old_state} → {new_state}.\nRegel: {rule['name']}"
                )
            pushed = await self._async_send_push(
                title=title,
                message=message,
                tag=f"wv_mon_{rule['id']}_{entity_id.replace('.', '_')}"[:64],
            )

        self._append_protocol_entry(
            rule=rule,
            entity_id=entity_id,
            friendly_name=friendly_name,
            old_state=old_state,
            new_state=new_state,
            kind="alert",
            pushed=pushed,
        )
        await self._async_save_log()

        self.hass.bus.async_fire(
            EVENT_MONITORING_ALERT,
            {
                "rule_id": rule["id"],
                "rule_name": rule["name"],
                "entity_id": entity_id,
                "name": friendly_name,
                "old_state": old_state,
                "new_state": new_state,
                "pushed": pushed,
            },
        )
        self._on_update()

    async def _handle_state_changed(self, event: Event) -> None:
        """Reagiert in Echtzeit auf Zustandsänderungen überwachter Geräte & Sensoren."""
        if not self.enabled:
            return

        entity_id = event.data.get("entity_id")
        new_st = event.data.get("new_state")
        old_st = event.data.get("old_state")
        if not entity_id or new_st is None:
            return

        new_val = str(new_st.state or "")
        old_val = str(old_st.state or "unbekannt") if old_st is not None else "unbekannt"
        if new_val == old_val:
            return

        friendly = str((new_st.attributes or {}).get("friendly_name") or entity_id).strip()
        log_changed = False

        for rule in self.rules:
            if not rule.get("enabled", True):
                continue
            if entity_id not in rule["entity_ids"]:
                continue

            key = (rule["id"], entity_id)
            preset = rule.get("preset", MONITORING_PRESET_OFFLINE)
            matches = state_matches_rule(new_val, rule)
            for_sec = int(rule.get("for_seconds", 0) or 0)

            # Spezialfall: Jede Änderung überwachen
            if preset == MONITORING_PRESET_ANY:
                await self._async_trigger_alert(rule, entity_id, friendly, old_val, new_val)
                continue

            if matches:
                # Bereits im Alarmzustand -> nur ggf. normal protokollieren, nicht doppelt pushen
                if key in self._active_alerts:
                    self._active_alerts[key] = new_val
                    if rule.get("log_all_changes", True):
                        self._append_protocol_entry(
                            rule, entity_id, friendly, old_val, new_val, kind="change", pushed=False
                        )
                        log_changed = True
                    continue

                if for_sec > 0:
                    # Entprellung: erst nach for_sec auslösen, falls Zustand weiter zutrifft
                    self._cancel_pending_timer(key)
                    fire_dt = _utc_now() + timedelta(seconds=for_sec)

                    async def _delayed_alert(
                        _now: datetime,
                        r_ref: dict = rule,
                        eid_ref: str = entity_id,
                        fn_ref: str = friendly,
                        old_ref: str = old_val,
                        k_ref: tuple[str, str] = key,
                    ) -> None:
                        self._pending_timers.pop(k_ref, None)
                        if not self.enabled:
                            return
                        cur = self.hass.states.get(eid_ref)
                        if cur is None or not state_matches_rule(cur.state, r_ref):
                            return
                        await self._async_trigger_alert(
                            r_ref, eid_ref, fn_ref, old_ref, str(cur.state)
                        )

                    self._pending_timers[key] = async_track_point_in_utc_time(
                        self.hass, _delayed_alert, fire_dt
                    )
                    if rule.get("log_all_changes", True):
                        self._append_protocol_entry(
                            rule, entity_id, friendly, old_val, new_val, kind="change", pushed=False
                        )
                        log_changed = True
                else:
                    await self._async_trigger_alert(
                        rule, entity_id, friendly, old_val, new_val
                    )
            else:
                # Zustand ist wieder normal -> laufenden Verzögerungs-Timer abbrechen
                self._cancel_pending_timer(key)
                if key in self._active_alerts:
                    self._active_alerts.pop(key, None)
                    pushed = False
                    if (
                        self.push_enabled
                        and bool(rule.get("push_enabled", True))
                        and bool(rule.get("notify_recovery", True))
                    ):
                        title = f"✅ Wieder OK: {friendly}"
                        message = (
                            f"{friendly} ist wieder im Normalzustand "
                            f"({old_val} → {new_val}).\nRegel: {rule['name']}"
                        )
                        pushed = await self._async_send_push(
                            title=title,
                            message=message,
                            tag=f"wv_mon_{rule['id']}_{entity_id.replace('.', '_')}"[:64],
                        )
                    self._append_protocol_entry(
                        rule, entity_id, friendly, old_val, new_val, kind="recovered", pushed=pushed
                    )
                    log_changed = True
                    self.hass.bus.async_fire(
                        EVENT_MONITORING_RECOVERED,
                        {
                            "rule_id": rule["id"],
                            "rule_name": rule["name"],
                            "entity_id": entity_id,
                            "name": friendly,
                            "old_state": old_val,
                            "new_state": new_val,
                            "pushed": pushed,
                        },
                    )
                elif rule.get("log_all_changes", True):
                    self._append_protocol_entry(
                        rule, entity_id, friendly, old_val, new_val, kind="change", pushed=False
                    )
                    log_changed = True

        if log_changed:
            await self._async_save_log()
            self._on_update()

    async def async_shutdown(self) -> None:
        self._detach_listeners()

    def get_status_snapshot(self) -> dict[str, Any]:
        """Liefert alle Live-Daten für Sensoren, Switch und moderne Dashboard-Karte."""
        watched_items: list[dict[str, Any]] = []
        alert_names: list[str] = []
        seen_alert_eids: set[str] = set()
        watched_unique: set[str] = set()

        for rule in self.rules:
            if not rule.get("enabled", True):
                continue
            target_desc = describe_rule_target(rule)
            for eid in rule["entity_ids"]:
                watched_unique.add(eid)
                st = self.hass.states.get(eid)
                cur_state = str(st.state) if st is not None else "unbekannt"
                fname = (
                    str((st.attributes or {}).get("friendly_name") or eid).strip()
                    if st is not None
                    else eid
                )
                is_alert = (
                    rule.get("preset") != MONITORING_PRESET_ANY
                    and state_matches_rule(cur_state, rule)
                )
                if is_alert and eid not in seen_alert_eids:
                    seen_alert_eids.add(eid)
                    alert_names.append(f"{fname} ({cur_state})")

                watched_items.append(
                    {
                        "rule_id": rule["id"],
                        "rule_name": rule["name"],
                        "entity_id": eid,
                        "name": fname,
                        "state": cur_state,
                        "target_desc": target_desc,
                        "is_alert": is_alert,
                        "push_enabled": bool(rule.get("push_enabled", True)),
                    }
                )

        alert_count = len(alert_names)
        watched_count = len(watched_unique)

        if not self.rules:
            status_text = "Keine Geräte überwacht"
        elif not self.enabled:
            status_text = "Aus"
        elif alert_count > 0:
            preview = ", ".join(alert_names[:2])
            if alert_count > 2:
                preview += f" (+{alert_count - 2})"
            status_text = f"⚠️ {alert_count} Auffällig ({preview})"
        else:
            status_text = f"Alle OK ({watched_count} überwacht)"

        return {
            "enabled": self.enabled,
            "push_enabled": self.push_enabled,
            "status": status_text,
            "rules_count": len(self.rules),
            "watched_entities_count": watched_count,
            "alert_count": alert_count,
            "alert_names": alert_names,
            "watched_items": watched_items,
            "protocol_count": len(self.protocol),
            "protocol_recent": self.protocol[:30],
            "last_event": self.last_event_text,
        }
