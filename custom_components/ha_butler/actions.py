"""Short descriptions of the device commands Butler ran, for the summary in the panel."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from .policy import BULK_TOOL, SERVICE_TOOL

# Noun forms, so the label needs no gender agreement with the device name.
SERVICE_LABELS = {
    "turn_on": "Accensione",
    "turn_off": "Spegnimento",
    "toggle": "Cambio di stato",
    "open_cover": "Apertura",
    "close_cover": "Chiusura",
    "stop_cover": "Stop",
    "open_valve": "Apertura",
    "close_valve": "Chiusura",
    "media_play": "Riproduzione",
    "media_pause": "Pausa",
    "media_stop": "Stop",
    "media_next_track": "Brano successivo",
    "media_previous_track": "Brano precedente",
    "volume_mute": "Audio",
    "press": "Pressione",
    "start": "Avvio",
    "pause": "Pausa",
    "stop": "Stop",
    "return_to_base": "Ritorno alla base",
}
VALUE_LABELS = {
    "set_temperature": ("Temperatura", "temperature", "°"),
    "set_hvac_mode": ("Modalità", "hvac_mode", ""),
    "set_cover_position": ("Posizione", "position", "%"),
    "set_percentage": ("Velocità", "percentage", "%"),
    "set_value": ("Valore", "value", ""),
    "select_option": ("Scelta", "option", ""),
    "set_humidity": ("Umidità", "humidity", "%"),
}
BULK_ACTIONS = {"on": "turn_on", "off": "turn_off", "toggle": "toggle"}
INTENT_LABELS = {"HassTurnOn": "Accensione", "HassTurnOff": "Spegnimento", "HassLightSet": "Luce regolata"}


def _names(hass: HomeAssistant, entity_ids: Any) -> str:
    if isinstance(entity_ids, str):
        entity_ids = [e.strip() for e in entity_ids.split(",") if e.strip()]
    if not isinstance(entity_ids, list) or not entity_ids:
        return ""
    names = []
    for entity_id in entity_ids:
        state = hass.states.get(str(entity_id))
        names.append(state.name if state else str(entity_id))
    return ", ".join(names)


def _service_label(service: str, data: dict[str, Any]) -> str:
    if service in VALUE_LABELS:
        label, key, unit = VALUE_LABELS[service]
        if key in data:
            return f"{label} {data[key]}{unit}"
        return label
    if service == "turn_on" and "brightness_pct" in data:
        return f"Accensione al {data['brightness_pct']}%"
    if service == "volume_set" and isinstance(data.get("volume_level"), int | float):
        return f"Volume {round(data['volume_level'] * 100)}%"
    return SERVICE_LABELS.get(service, service.replace("_", " ").capitalize())


def describe(hass: HomeAssistant, tool: str, args: dict[str, Any]) -> list[str]:
    """One line per device the command touched, like 'Spegnimento · Luce cucina'."""
    if tool == SERVICE_TOOL:
        data = args.get("data") if isinstance(args.get("data"), dict) else {}
        label = _service_label(str(args.get("service", "")), data)
        target = _names(hass, args.get("entity_id") or data.get("entity_id"))
        return [f"{label} · {target}" if target else label]
    if tool == BULK_TOOL:
        lines = []
        for op in args.get("operations") or []:
            if isinstance(op, dict):
                params = op.get("parameters") if isinstance(op.get("parameters"), dict) else {}
                service = BULK_ACTIONS.get(str(op.get("action")), str(op.get("action", "")))
                lines.append(f"{_service_label(service, params)} · {_names(hass, [op.get('entity_id', '')])}")
        selector = args.get("selector")
        if isinstance(selector, dict):
            service = BULK_ACTIONS.get(str(args.get("action")), str(args.get("action", "")))
            where = ", ".join(str(a) for a in (selector.get("area_ids") or selector.get("floor_ids") or []))
            what = f"{selector.get('domain', '')} in {where}" if where else str(selector.get("domain", ""))
            lines.append(f"{_service_label(service, args.get('parameters') or {})} · {what}")
        return lines
    label = INTENT_LABELS.get(tool, tool.removeprefix("Hass"))
    target = " ".join(str(args[k]) for k in ("name", "area", "floor") if isinstance(args.get(k), str))
    return [f"{label} · {target}" if target else label]
