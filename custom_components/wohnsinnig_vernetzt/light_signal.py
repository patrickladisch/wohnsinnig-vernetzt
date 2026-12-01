"""Heim & Alltag – 1-Klick-Lichtsignal mit automatischem Snapshot & exakter Wiederherstellung."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime
import logging
import re
from typing import Any
import uuid

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .const import (
    DEFAULT_LIGHT_SIGNAL_BLINKS,
    DEFAULT_LIGHT_SIGNAL_BRIGHTNESS_PCT,
    DEFAULT_LIGHT_SIGNAL_COLOR,
    DEFAULT_LIGHT_SIGNAL_PULSE_MS,
    DOMAIN,
    EVENT_LIGHT_SIGNAL_FINISHED,
    EVENT_LIGHT_SIGNAL_STARTED,
    LIGHT_SIGNAL_COLOR_PRESETS,
)

_LOGGER = logging.getLogger(__name__)

SIGNAL_DOMAINS = ("light", "switch")

_COLOR_NAME_MAP: dict[str, tuple[int, int, int]] = {
    "rot": (255, 59, 48),
    "red": (255, 59, 48),
    "blau": (0, 122, 255),
    "blue": (0, 122, 255),
    "gruen": (52, 199, 89),
    "grün": (52, 199, 89),
    "green": (52, 199, 89),
    "gelb": (255, 204, 0),
    "yellow": (255, 204, 0),
    "orange": (255, 149, 0),
    "lila": (175, 82, 222),
    "violett": (175, 82, 222),
    "purple": (175, 82, 222),
    "tuerkis": (50, 173, 230),
    "türkis": (50, 173, 230),
    "cyan": (50, 173, 230),
    "pink": (255, 45, 85),
    "rosa": (255, 45, 85),
    "magenta": (255, 45, 85),
    "weiss": (255, 255, 255),
    "weiß": (255, 255, 255),
    "white": (255, 255, 255),
    "warmweiss": (255, 214, 153),
    "warmweiß": (255, 214, 153),
    "kaltweiss": (220, 238, 255),
    "kaltweiß": (220, 238, 255),
}


def _ha_slugify(text: str) -> str:
    """Erzeugt einen zu Home Assistant identischen Entitäts-Slug."""
    try:
        from homeassistant.util import slugify as ha_slugify

        return ha_slugify(str(text or ""))
    except Exception:
        s = str(text or "").strip().lower()
        for src, dst in (("ä", "a"), ("ö", "o"), ("ü", "u"), ("ß", "ss")):
            s = s.replace(src, dst)
        return re.sub(r"[^a-z0-9]+", "_", s).strip("_")


def build_preset_button_unique_id(entry_id: str, preset_id: str) -> str:
    """Eindeutige unique_id für den automatischen Button einer Lichtsignal-Vorlage."""
    return f"{entry_id}_home_daily_preset_btn_{preset_id}"


def predict_preset_button_entity_id(preset_name: str, preset_id: str = "") -> str:
    """Berechnet die erwartete HA-Button-Entitäts-ID (z. B. button.wohnsinnig_vernetzt_heim_alltag_lichtsignal_pink_test)."""
    slug = _ha_slugify(preset_name) or _ha_slugify(preset_id) or "vorlage"
    return f"button.wohnsinnig_vernetzt_heim_alltag_lichtsignal_{slug}"


def resolve_preset_button_entity_id(
    hass: HomeAssistant,
    entry_id: str | None,
    preset: dict[str, Any],
) -> str:
    """Liefert die echte registrierte button.*-Entity-ID aus HA (oder die exakte Vorschau-ID)."""
    if entry_id:
        try:
            from homeassistant.helpers import entity_registry as er

            ent_reg = er.async_get(hass)
            uid = build_preset_button_unique_id(entry_id, str(preset.get("id") or ""))
            existing = ent_reg.async_get_entity_id("button", DOMAIN, uid)
            if existing:
                return existing
        except Exception:
            pass
    return predict_preset_button_entity_id(
        str(preset.get("name") or ""), str(preset.get("id") or "")
    )


def _local_hhmm() -> str:
    try:
        from homeassistant.util import dt as dt_util

        return dt_util.now().strftime("%H:%M")
    except Exception:
        return datetime.now().strftime("%H:%M")


def parse_signal_rgb(
    rgb_color: object = None, color: object = None
) -> tuple[int, int, int] | None:
    """Parst [R, G, B], Hex (#RRGGBB) oder Farbnamen (rot, blau, grün, ...) zu einem RGB-Tupel."""
    if isinstance(rgb_color, (list, tuple)) and len(rgb_color) == 3:
        try:
            r, g, b = (max(0, min(255, int(round(float(c))))) for c in rgb_color)
            return (r, g, b)
        except (TypeError, ValueError):
            pass

    if color is None:
        return None

    if isinstance(color, (list, tuple)) and len(color) == 3:
        try:
            r, g, b = (max(0, min(255, int(round(float(c))))) for c in color)
            return (r, g, b)
        except (TypeError, ValueError):
            return None

    text = str(color).strip()
    if not text:
        return None
    low = text.lower()
    if low in _COLOR_NAME_MAP:
        return _COLOR_NAME_MAP[low]

    # Auch Presets wie "🔵 Blau" unterstützen
    for key, (label, hex_val) in LIGHT_SIGNAL_COLOR_PRESETS.items():
        if low == key or low == label.lower():
            text = hex_val
            break

    s = text.lstrip("#")
    if len(s) == 3 and re.fullmatch(r"[0-9a-fA-F]{3}", s):
        s = "".join(ch * 2 for ch in s)
    if re.fullmatch(r"[0-9a-fA-F]{6}", s):
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    return None


def rgb_to_hex(rgb: tuple[int, int, int] | None, fallback: str = DEFAULT_LIGHT_SIGNAL_COLOR) -> str:
    if rgb is None:
        return fallback
    return f"#{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}"


def normalize_signal_color_hex(raw: object, fallback: str = DEFAULT_LIGHT_SIGNAL_COLOR) -> str:
    rgb = parse_signal_rgb(color=raw)
    return rgb_to_hex(rgb, fallback=fallback)


def normalize_signal_entities(raw: object) -> list[str]:
    """Validiert und dedupliziert Ziel-Entitäten (light.*, switch.*)."""
    if not raw:
        return []
    if isinstance(raw, str):
        items = [p.strip() for p in re.split(r"[,;\n]+", raw) if p.strip()]
    elif isinstance(raw, (list, tuple, set)):
        items = [str(p).strip() for p in raw if str(p).strip()]
    else:
        return []

    seen: set[str] = set()
    cleaned: list[str] = []
    for eid in items:
        if "." not in eid:
            continue
        dom = eid.split(".", 1)[0].lower()
        if dom not in SIGNAL_DOMAINS:
            continue
        if f".{DOMAIN}" in eid:
            continue
        if eid not in seen:
            seen.add(eid)
            cleaned.append(eid)
    return cleaned


def _safe_int(val: object, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(round(float(val)))))
    except (TypeError, ValueError):
        return default


def normalize_signal_preset(raw: dict[str, Any], index: int = 1) -> dict[str, Any] | None:
    """Validiert eine benannte Lichtsignal-Vorlage (z. B. Klingel, Briefkasten, Mülltonne)."""
    if not isinstance(raw, dict):
        return None
    name = str(raw.get("name") or "").strip()
    if not name:
        name = f"Signal {index}"

    pid = str(raw.get("id") or "").strip()
    if not pid:
        slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:20] or "signal"
        pid = f"{slug}_{uuid.uuid4().hex[:5]}"
    else:
        pid = re.sub(r"[^a-zA-Z0-9_-]+", "_", pid).strip("_")[:48] or f"sig_{uuid.uuid4().hex[:6]}"

    icon = str(raw.get("icon") or "💡").strip()[:8] or "💡"
    entities = normalize_signal_entities(raw.get("entity_ids") or raw.get("entities"))
    color_hex = normalize_signal_color_hex(raw.get("color"), fallback=DEFAULT_LIGHT_SIGNAL_COLOR)
    brightness_pct = _safe_int(
        raw.get("brightness_pct"), DEFAULT_LIGHT_SIGNAL_BRIGHTNESS_PCT, 1, 100
    )
    blinks = _safe_int(raw.get("blinks"), DEFAULT_LIGHT_SIGNAL_BLINKS, 1, 10)
    pulse_ms = _safe_int(raw.get("pulse_ms"), DEFAULT_LIGHT_SIGNAL_PULSE_MS, 200, 2000)

    return {
        "id": pid,
        "name": name[:64],
        "icon": icon,
        "entity_ids": entities,
        "color": color_hex,
        "brightness_pct": brightness_pct,
        "blinks": blinks,
        "pulse_ms": pulse_ms,
    }


def normalize_signal_presets(raw: object) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, item in enumerate(raw, start=1):
        norm = normalize_signal_preset(item, index=idx)
        if norm is None:
            continue
        if norm["id"] in seen:
            norm["id"] = f"{norm['id'][:40]}_{idx}"
        seen.add(norm["id"])
        result.append(norm)
    return result


def capture_entity_snapshot(state_obj: Any) -> dict[str, Any]:
    """Friert den exakten aktuellen Zustand einer Lampe oder Steckdose ein."""
    if state_obj is None:
        return {"exists": False, "state": "off"}

    eid = str(state_obj.entity_id)
    dom = eid.split(".", 1)[0].lower()
    st = str(state_obj.state or "off").lower()
    attrs = dict(getattr(state_obj, "attributes", {}) or {})

    snap: dict[str, Any] = {
        "exists": True,
        "entity_id": eid,
        "domain": dom,
        "state": "on" if st == "on" else "off",
        "supported_color_modes": list(attrs.get("supported_color_modes") or []),
    }

    if dom == "light" and snap["state"] == "on":
        color_mode = str(attrs.get("color_mode") or "").lower()
        snap["color_mode"] = color_mode
        if isinstance(attrs.get("brightness"), (int, float)):
            snap["brightness"] = max(1, min(255, int(round(attrs["brightness"]))))
        if attrs.get("effect") not in (None, "", "none", "None"):
            snap["effect"] = str(attrs["effect"])

        # Exakte Farb-/Kelvin-Daten passend zum aktiven color_mode sichern
        if color_mode == "color_temp" and isinstance(attrs.get("color_temp_kelvin"), (int, float)):
            snap["color_temp_kelvin"] = int(round(attrs["color_temp_kelvin"]))
        elif color_mode == "rgbww" and isinstance(attrs.get("rgbww_color"), (list, tuple)) and len(attrs["rgbww_color"]) == 5:
            snap["rgbww_color"] = [int(v) for v in attrs["rgbww_color"]]
        elif color_mode == "rgbw" and isinstance(attrs.get("rgbw_color"), (list, tuple)) and len(attrs["rgbw_color"]) == 4:
            snap["rgbw_color"] = [int(v) for v in attrs["rgbw_color"]]
        elif color_mode == "rgb" and isinstance(attrs.get("rgb_color"), (list, tuple)) and len(attrs["rgb_color"]) == 3:
            snap["rgb_color"] = [int(v) for v in attrs["rgb_color"]]
        elif color_mode == "hs" and isinstance(attrs.get("hs_color"), (list, tuple)) and len(attrs["hs_color"]) == 2:
            snap["hs_color"] = [float(v) for v in attrs["hs_color"]]
        elif color_mode == "xy" and isinstance(attrs.get("xy_color"), (list, tuple)) and len(attrs["xy_color"]) == 2:
            snap["xy_color"] = [float(v) for v in attrs["xy_color"]]
        else:
            # Fallback, falls color_mode leer ist
            if isinstance(attrs.get("color_temp_kelvin"), (int, float)):
                snap["color_temp_kelvin"] = int(round(attrs["color_temp_kelvin"]))
            elif isinstance(attrs.get("rgb_color"), (list, tuple)) and len(attrs["rgb_color"]) == 3:
                snap["rgb_color"] = [int(v) for v in attrs["rgb_color"]]
            elif isinstance(attrs.get("hs_color"), (list, tuple)) and len(attrs["hs_color"]) == 2:
                snap["hs_color"] = [float(v) for v in attrs["hs_color"]]

    return snap


def build_restore_service_call(snap: dict[str, Any]) -> tuple[str, str, dict[str, Any]] | None:
    """Erzeugt den exakten Home-Assistant-Service-Call zum Wiederherstellen eines Snapshots."""
    if not snap.get("exists"):
        return None
    eid = snap["entity_id"]
    dom = snap["domain"]

    if snap["state"] != "on":
        data: dict[str, Any] = {"entity_id": eid}
        if dom == "light" and set(snap.get("supported_color_modes") or []) != {"onoff"}:
            data["transition"] = 0
        return (dom, "turn_off", data)

    if dom != "light":
        return (dom, "turn_on", {"entity_id": eid})

    svc_data: dict[str, Any] = {"entity_id": eid}
    supported = set(snap.get("supported_color_modes") or [])
    if supported != {"onoff"}:
        svc_data["transition"] = 0

    if "brightness" in snap:
        svc_data["brightness"] = snap["brightness"]

    if "color_temp_kelvin" in snap:
        svc_data["color_temp_kelvin"] = snap["color_temp_kelvin"]
    elif "rgbww_color" in snap:
        svc_data["rgbww_color"] = snap["rgbww_color"]
    elif "rgbw_color" in snap:
        svc_data["rgbw_color"] = snap["rgbw_color"]
    elif "rgb_color" in snap:
        svc_data["rgb_color"] = snap["rgb_color"]
    elif "hs_color" in snap:
        svc_data["hs_color"] = snap["hs_color"]
    elif "xy_color" in snap:
        svc_data["xy_color"] = snap["xy_color"]

    if "effect" in snap:
        svc_data["effect"] = snap["effect"]

    return ("light", "turn_on", svc_data)


def get_signal_light_candidates(hass: HomeAssistant) -> list[dict[str, Any]]:
    """Liefert alle steuerbaren Lampen (light.*) und Schaltsteckdosen (switch.*) für Lichtsignale."""
    items: list[dict[str, Any]] = []
    for dom in SIGNAL_DOMAINS:
        for st in hass.states.async_all(dom):
            eid = st.entity_id
            if f".{DOMAIN}" in eid:
                continue
            attrs = st.attributes or {}
            if attrs.get("restored") is True:
                continue
            supported = set(attrs.get("supported_color_modes") or [])
            supports_rgb = dom == "light" and bool(
                {"rgb", "rgbw", "rgbww", "hs", "xy"} & supported
            )
            items.append(
                {
                    "entity_id": eid,
                    "domain": dom,
                    "name": str(attrs.get("friendly_name") or eid).strip(),
                    "state": str(st.state or ""),
                    "supports_rgb": supports_rgb,
                    "tier": 0 if dom == "light" else 1,
                }
            )
    items.sort(key=lambda x: (x["tier"], x["name"].lower(), x["entity_id"]))
    return items


class LightSignalManager:
    """Steuert 1-Klick-Lichtsignale mit automatischem Snapshot, Überlappungsschutz und Vorlagen."""

    def __init__(
        self,
        hass: HomeAssistant,
        on_update: Callable[[], None],
        on_persist: Callable[[], Any],
        default_entities: list[str] | None = None,
        default_color: str = DEFAULT_LIGHT_SIGNAL_COLOR,
        default_brightness_pct: int = DEFAULT_LIGHT_SIGNAL_BRIGHTNESS_PCT,
        default_blinks: int = DEFAULT_LIGHT_SIGNAL_BLINKS,
        default_pulse_ms: int = DEFAULT_LIGHT_SIGNAL_PULSE_MS,
        presets: list[dict[str, Any]] | None = None,
    ) -> None:
        self.hass = hass
        self._on_update = on_update
        self._on_persist = on_persist

        self.default_entities: list[str] = normalize_signal_entities(default_entities or [])
        self.default_color: str = normalize_signal_color_hex(default_color)
        self.default_brightness_pct: int = _safe_int(
            default_brightness_pct, DEFAULT_LIGHT_SIGNAL_BRIGHTNESS_PCT, 1, 100
        )
        self.default_blinks: int = _safe_int(
            default_blinks, DEFAULT_LIGHT_SIGNAL_BLINKS, 1, 10
        )
        self.default_pulse_ms: int = _safe_int(
            default_pulse_ms, DEFAULT_LIGHT_SIGNAL_PULSE_MS, 200, 2000
        )
        self.presets: list[dict[str, Any]] = normalize_signal_presets(presets or [])
        self.selected_preset_id: str = ""  # leer = Standard-Einstellungen

        # Snapshot-Locking (verhindert Überschreiben des Originalzustands bei parallelen Signalen)
        self._active_snapshots: dict[str, dict[str, Any]] = {}
        self._entity_refcount: dict[str, int] = {}
        self._entity_locks: dict[str, asyncio.Lock] = {}
        self._running_count: int = 0
        self._active_label: str = ""
        self.last_signal_info: str = ""

    async def _persist(self) -> None:
        res = self._on_persist()
        if asyncio.iscoroutine(res):
            await res

    def _get_lock(self, eid: str) -> asyncio.Lock:
        lock = self._entity_locks.get(eid)
        if lock is None:
            lock = asyncio.Lock()
            self._entity_locks[eid] = lock
        return lock

    def find_preset(self, preset_ref: str | None) -> dict[str, Any] | None:
        if not preset_ref:
            return None
        needle = str(preset_ref).strip().lower()
        for p in self.presets:
            if p["id"].lower() == needle or p["name"].lower() == needle:
                return p
        return None

    async def async_set_default_color(self, color: str) -> None:
        self.default_color = normalize_signal_color_hex(color)
        await self._persist()
        self._on_update()

    async def async_set_default_brightness(self, pct: int) -> None:
        self.default_brightness_pct = _safe_int(pct, DEFAULT_LIGHT_SIGNAL_BRIGHTNESS_PCT, 1, 100)
        await self._persist()
        self._on_update()

    async def async_set_default_blinks(self, blinks: int) -> None:
        self.default_blinks = _safe_int(blinks, DEFAULT_LIGHT_SIGNAL_BLINKS, 1, 10)
        await self._persist()
        self._on_update()

    async def async_set_selected_preset(self, preset_id: str) -> None:
        if not preset_id or preset_id == "__default__":
            self.selected_preset_id = ""
        elif self.find_preset(preset_id) is not None:
            self.selected_preset_id = self.find_preset(preset_id)["id"]
        await self._persist()
        self._on_update()

    async def _async_apply_blink_on(
        self,
        eid: str,
        rgb: tuple[int, int, int] | None,
        brightness_255: int,
        kelvin: int | None,
    ) -> None:
        dom = eid.split(".", 1)[0].lower()
        if dom != "light":
            await self.hass.services.async_call(
                dom, "turn_on", {"entity_id": eid}, blocking=False
            )
            return

        st = self.hass.states.get(eid)
        attrs = (st.attributes or {}) if st is not None else {}
        supported = set(attrs.get("supported_color_modes") or [])

        if supported == {"onoff"}:
            await self.hass.services.async_call(
                "light", "turn_on", {"entity_id": eid}, blocking=False
            )
            return

        svc_data: dict[str, Any] = {
            "entity_id": eid,
            "brightness": brightness_255,
            "transition": 0,
        }
        supports_rgb = bool({"rgb", "rgbw", "rgbww", "hs", "xy"} & supported) or not supported
        supports_kelvin = "color_temp" in supported or (
            attrs.get("min_color_temp_kelvin") is not None
            and attrs.get("max_color_temp_kelvin") is not None
        )

        if rgb is not None and supports_rgb:
            svc_data["rgb_color"] = [rgb[0], rgb[1], rgb[2]]
        elif kelvin is not None and supports_kelvin:
            min_k = attrs.get("min_color_temp_kelvin")
            max_k = attrs.get("max_color_temp_kelvin")
            k = kelvin
            if isinstance(min_k, (int, float)) and isinstance(max_k, (int, float)):
                k = max(int(min_k), min(int(max_k), k))
            svc_data["color_temp_kelvin"] = k

        await self.hass.services.async_call(
            "light", "turn_on", svc_data, blocking=False
        )

    async def _async_apply_blink_off(self, eid: str) -> None:
        dom = eid.split(".", 1)[0].lower()
        data: dict[str, Any] = {"entity_id": eid}
        if dom == "light":
            st = self.hass.states.get(eid)
            attrs = (st.attributes or {}) if st is not None else {}
            if set(attrs.get("supported_color_modes") or []) != {"onoff"}:
                data["transition"] = 0
        await self.hass.services.async_call(dom, "turn_off", data, blocking=False)

    async def async_trigger_signal(
        self,
        entity_ids: object = None,
        preset: str | None = None,
        rgb_color: object = None,
        color: object = None,
        color_temp_kelvin: int | None = None,
        brightness_pct: int | None = None,
        blinks: int | None = None,
        pulse_ms: int | None = None,
        label: str = "",
    ) -> None:
        """Friert den aktuellen Zustand ein, blinkt X-mal und stellt exakt den Urzustand wieder her."""
        matched_preset = self.find_preset(preset) if preset else None

        # Ziel-Entitäten auflösen: explizit > Vorlage > Standard-Lampen
        targets = normalize_signal_entities(entity_ids)
        if not targets and matched_preset:
            targets = list(matched_preset.get("entity_ids") or [])
        if not targets:
            targets = list(self.default_entities)
        if not targets:
            raise HomeAssistantError(
                "Keine Lampen oder Schalter für das Lichtsignal angegeben. "
                "Übergib entity_id im Dienst oder lege unter „Heim & Alltag → Konfiguration öffnen“ Standard-Lampen fest."
            )

        # Parameter auflösen: explizit > Vorlage > Standard
        eff_rgb = parse_signal_rgb(rgb_color=rgb_color, color=color)
        if eff_rgb is None and color_temp_kelvin is None:
            fallback_hex = (
                matched_preset["color"] if matched_preset else self.default_color
            )
            eff_rgb = parse_signal_rgb(color=fallback_hex)

        eff_bri_pct = _safe_int(
            brightness_pct
            if brightness_pct is not None
            else (
                matched_preset["brightness_pct"]
                if matched_preset
                else self.default_brightness_pct
            ),
            DEFAULT_LIGHT_SIGNAL_BRIGHTNESS_PCT,
            1,
            100,
        )
        eff_blinks = _safe_int(
            blinks
            if blinks is not None
            else (matched_preset["blinks"] if matched_preset else self.default_blinks),
            DEFAULT_LIGHT_SIGNAL_BLINKS,
            1,
            10,
        )
        eff_pulse_ms = _safe_int(
            pulse_ms
            if pulse_ms is not None
            else (
                matched_preset["pulse_ms"]
                if matched_preset
                else self.default_pulse_ms
            ),
            DEFAULT_LIGHT_SIGNAL_PULSE_MS,
            200,
            2000,
        )
        eff_kelvin = (
            _safe_int(color_temp_kelvin, 4000, 1500, 9000)
            if color_temp_kelvin is not None
            else None
        )
        signal_name = label or (matched_preset["name"] if matched_preset else "Lichtsignal")
        bri_255 = max(1, min(255, int(round((eff_bri_pct / 100.0) * 255))))
        pulse_sec = eff_pulse_ms / 1000.0

        # 1. Original-Snapshot atomar sichern (nur wenn noch kein aktives Signal auf dieser Entität läuft!)
        for eid in targets:
            if self._entity_refcount.get(eid, 0) == 0:
                self._active_snapshots[eid] = capture_entity_snapshot(
                    self.hass.states.get(eid)
                )
            self._entity_refcount[eid] = self._entity_refcount.get(eid, 0) + 1

        self._running_count += 1
        self._active_label = f"{signal_name} ({eff_blinks}×)"
        self._on_update()

        self.hass.bus.async_fire(
            EVENT_LIGHT_SIGNAL_STARTED,
            {
                "name": signal_name,
                "entity_ids": targets,
                "color": rgb_to_hex(eff_rgb),
                "brightness_pct": eff_bri_pct,
                "blinks": eff_blinks,
                "pulse_ms": eff_pulse_ms,
            },
        )

        # Locks in deterministischer Reihenfolge akquirieren (Deadlock-frei)
        sorted_targets = sorted(targets)
        acquired: list[asyncio.Lock] = []
        try:
            for eid in sorted_targets:
                lk = self._get_lock(eid)
                await lk.acquire()
                acquired.append(lk)

            # 2. Blink-Sequenz sauber abfahren
            for idx in range(eff_blinks):
                await asyncio.gather(
                    *(
                        self._async_apply_blink_on(eid, eff_rgb, bri_255, eff_kelvin)
                        for eid in targets
                    ),
                    return_exceptions=True,
                )
                await asyncio.sleep(pulse_sec)

                await asyncio.gather(
                    *(self._async_apply_blink_off(eid) for eid in targets),
                    return_exceptions=True,
                )
                # Kurze Pause vor nächstem Blink oder Restore
                await asyncio.sleep(pulse_sec * (0.85 if idx < eff_blinks - 1 else 0.45))

        finally:
            # 3. Exakten Originalzustand wiederherstellen, sobald letztes Signal auf der Entität endet
            restore_tasks = []
            for eid in targets:
                rem = max(0, self._entity_refcount.get(eid, 1) - 1)
                if rem == 0:
                    self._entity_refcount.pop(eid, None)
                    snap = self._active_snapshots.pop(eid, None)
                    if snap:
                        call_spec = build_restore_service_call(snap)
                        if call_spec is not None:
                            dom, svc, data = call_spec
                            restore_tasks.append(
                                self.hass.services.async_call(
                                    dom, svc, data, blocking=False
                                )
                            )
                else:
                    self._entity_refcount[eid] = rem

            if restore_tasks:
                await asyncio.gather(*restore_tasks, return_exceptions=True)

            for lk in reversed(acquired):
                lk.release()

            self._running_count = max(0, self._running_count - 1)
            if self._running_count == 0:
                self._active_label = ""
            self.last_signal_info = (
                f"{_local_hhmm()} · {signal_name} ({eff_blinks}× · {len(targets)} "
                f"{'Lampe' if len(targets) == 1 else 'Lampen'})"
            )
            self.hass.bus.async_fire(
                EVENT_LIGHT_SIGNAL_FINISHED,
                {
                    "name": signal_name,
                    "entity_ids": targets,
                    "blinks": eff_blinks,
                },
            )
            self._on_update()

    async def async_trigger_selected_or_default(self) -> None:
        """Startet die auf dem Gerät gewählte Vorlage oder das Standard-Lichtsignal."""
        if self.selected_preset_id:
            await self.async_trigger_signal(preset=self.selected_preset_id)
        else:
            await self.async_trigger_signal(label="Standard-Lichtsignal")

    def get_status_snapshot(self) -> dict[str, Any]:
        """Liefert Statusdaten für Entitäten & Dashboard-Karte."""
        lamp_names: list[str] = []
        for eid in self.default_entities:
            st = self.hass.states.get(eid)
            lamp_names.append(
                str((st.attributes or {}).get("friendly_name") or eid).strip()
                if st is not None
                else eid
            )

        if self._running_count > 0:
            status_text = f"Blinkt · {self._active_label}"
        elif not self.default_entities and not self.presets:
            status_text = "Bereit (Dienst aktiv)"
        else:
            status_text = (
                f"Bereit · {len(self.default_entities)} Std.-Lampen"
                if self.default_entities
                else f"Bereit · {len(self.presets)} Vorlagen"
            )

        return {
            "status": status_text,
            "is_running": self._running_count > 0,
            "active_label": self._active_label,
            "default_entities": list(self.default_entities),
            "default_lamp_names": lamp_names,
            "default_color": self.default_color,
            "default_brightness_pct": self.default_brightness_pct,
            "default_blinks": self.default_blinks,
            "default_pulse_ms": self.default_pulse_ms,
            "selected_preset_id": self.selected_preset_id,
            "presets": [
                {
                    **p,
                    "button_entity_id": resolve_preset_button_entity_id(
                        self.hass,
                        getattr(self, "entry_id", None),
                        p,
                    ),
                }
                for p in self.presets
            ],
            "presets_count": len(self.presets),
            "last_signal": self.last_signal_info,
        }
