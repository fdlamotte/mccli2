"""Declarative bindings for companion settings exposed by meshcore_py."""
import json
import time
from dataclasses import dataclass

from meshcore import MeshCore
from meshcore.events import Event, EventType

from ..helpers.errors import CmdError, ERR_DEVICE, ERR_USAGE, cli_reply
from ..helpers.json_tools import event_to_dict
from .base import command

def _usage(name, message):
    raise CmdError(f"{name}: {message}", ERR_USAGE)

def _text(name, value):
    if not isinstance(value, str):
        _usage(name, "needs text")
    return value

def _int(name, value):
    try:
        return int(value)
    except (TypeError, ValueError):
        _usage(name, "needs an integer")

def _bool(name, value):
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str) and value.lower() in ("on", "true", "yes", "1", "off", "false", "no", "0"):
        return value.lower() in ("on", "true", "yes", "1")
    _usage(name, "needs on/off")

def _telemetry_mode(name, value):
    try:
        mode = int(value)
    except (TypeError, ValueError):
        text = str(value).lower()
        if text in ("all", "always", "yes", "on"):
            return 2
        if text in ("selected", "device", "dev"):
            return 1
        if text in ("never", "no", "off"):
            return 0
        _usage(name, "needs all/always, selected/device, or never/off")
    if mode in (0, 1, 2):
        return mode
    _usage(name, "needs a mode from 0 to 2")

def _structured(value):
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return value

def _coords(value):
    value = _structured(value)
    if isinstance(value, dict):
        try:
            return {"lat": float(value["lat"]), "lon": float(value["lon"])}
        except (KeyError, TypeError, ValueError):
            pass
    elif isinstance(value, str):
        try:
            lat, lon = value.split(",")
            return {"lat": float(lat), "lon": float(lon)}
        except (TypeError, ValueError):
            pass
    _usage("coords", "needs lat,lon or an object with lat and lon")

def _radio(value):
    value = _structured(value)
    if isinstance(value, dict):
        try:
            result = {key: value[key] for key in ("freq", "bw", "sf", "cr")}
            result.update(freq=float(result["freq"]), bw=float(result["bw"]),
                          sf=int(result["sf"]), cr=int(result["cr"]))
            if "repeat" in value:
                result["repeat"] = _bool("radio.repeat", value["repeat"])
            return result
        except (KeyError, TypeError, ValueError):
            pass
    elif isinstance(value, str):
        parts = value.split(",")
        if 1 <= len(parts) <= 5:
            try:
                names = ("freq", "bw", "sf", "cr")
                result = dict(zip(names, parts))
                converters = {"freq": float, "bw": float, "sf": int, "cr": int}
                for name, converter in converters.items():
                    if name in result:
                        result[name] = converter(result[name])
                if len(parts) == 5:
                    result["repeat"] = _bool("radio.repeat", parts[4])
                return result
            except (TypeError, ValueError):
                pass
    _usage("radio", "needs freq[,bw[,sf[,cr[,repeat]]]]")

def _tuning(value):
    value = _structured(value)
    if isinstance(value, dict):
        try:
            return {
                "rx_delay": int(value["rx_delay"]),
                "airtime_factor": int(value["airtime_factor"]),
            }
        except (KeyError, TypeError, ValueError):
            pass
    _usage("tuning", "needs an object with rx_delay and airtime_factor")

def _auto_add_config(_name, value):
    value = _structured(value)
    if isinstance(value, dict):
        try:
            result = {"config": _int("auto_add_config.config", value["config"])}
            if "max_hops" in value and value["max_hops"] is not None:
                result["max_hops"] = _int("auto_add_config.max_hops", value["max_hops"])
            return result
        except KeyError:
            pass
    return {"config": _int("auto_add_config", value)}

AUTO_ADD_BITS = {"overwrite_oldest": 0x01, "chat": 0x02, "repeater": 0x04, "room": 0x08, "sensor": 0x10}

async def _read_auto_add(mc, name):
    result = await _call(mc, "get_autoadd_config")
    if name.endswith(".max_hops"):
        return result.payload.get("max_hops", 0)
    field = name.rsplit(".", 1)[1]
    if field == "config":
        return result.payload["config"]
    return bool(result.payload["config"] & AUTO_ADD_BITS[field])

async def _write_auto_add(mc, name, value):
    current = await _call(mc, "get_autoadd_config")
    payload = current.payload
    if name.endswith(".max_hops"):
        value = _int(name, value)
        if not 0 <= value <= 64:
            _usage(name, "needs a value from 0 to 64")
        args = (payload["config"], value)
    else:
        field = name.rsplit(".", 1)[1]
        if field == "config":
            value = _int(name, value)
            if not 0 <= value <= 0xFF:
                _usage(name, "needs a value from 0 to 255")
            config = value
        else:
            value = _bool(name, value)
            bit = AUTO_ADD_BITS[field]
            config = payload["config"] | bit if value else payload["config"] & ~bit
        args = (config, payload["max_hops"]) if "max_hops" in payload else (config,)
    await _call(mc, "set_autoadd_config", *args)
    return value

@dataclass(frozen=True)
class Binding:
    source: str
    key: str | None = None
    setter: str | None = None
    parser: object = lambda _name, value: value
    group: str | None = None
    view: str | None = None
    snapshot_key: str | None = None

def field(key, setter=None, parser=lambda _name, value: value, group=None, view=None):
    return Binding("snapshot", key, setter, parser, group, view)

def query(method, key=None, setter=None, parser=lambda _name, value: value, group=None,
          view=None, snapshot_key=None):
    return Binding(method, key, setter, parser, group, view, snapshot_key)

GROUPS = {
    "coords": ("set_coords", _coords),
    "radio": ("set_radio", _radio),
    "tuning": ("set_tuning", _tuning),
}

BINDINGS = {
    "name": field("name", "set_name", _text, view="name"),
    "public_key": field("public_key", view="public_key"),
    "model": field("model", view="device.model"),
    "adv_type": field("adv_type", view="device.adv_type"),
    "ver": field("ver", view="device.ver"),
    "fw": field("fw ver", view="device.fw"),
    "fw_build": field("fw_build", view="device.fw_build"),
    "max_contacts": field("max_contacts", view="device.max_contacts"),
    "max_channels": field("max_channels", view="device.max_channels"),
    "max_tx_power": field("max_tx_power", view="device.max_tx_power"),
    "allowed_repeat_freqs": query("get_allowed_repeat_freq", "freqs",
                                   view="device.allowed_repeat_freqs",
                                   snapshot_key="allowed_repeat_freqs"),
    "battery": query("get_bat", "level", view="device.battery",
                     snapshot_key="battery"),
    "fs_used_kb": query("get_bat", "used_kb", view="device.fs_used_kb",
                        snapshot_key="fs_used_kb"),
    "fs_total_kb": query("get_bat", "total_kb", view="device.fs_total_kb",
                         snapshot_key="fs_total_kb"),
    "ble_pin": field("ble_pin", "set_devicepin", _int, view="params.ble_pin"),
    "radio.freq": field("radio_freq", group="radio", view="params.radio.freq"),
    "radio.bw": field("radio_bw", group="radio", view="params.radio.bw"),
    "radio.sf": field("radio_sf", group="radio", view="params.radio.sf"),
    "radio.cr": field("radio_cr", group="radio", view="params.radio.cr"),
    "radio.repeat": field("repeat", group="radio", view="params.radio.repeat"),
    "tx_power": field("tx_power", "set_tx_power", _int,
                           view="params.tx_power"),
    "telemetry_mode.base": field("telemetry_mode_base", "set_telemetry_mode_base",
                                 _telemetry_mode, view="params.telemetry_mode.base"),
    "telemetry_mode.loc": field("telemetry_mode_loc", "set_telemetry_mode_loc",
                                _telemetry_mode, view="params.telemetry_mode.loc"),
    "telemetry_mode.env": field("telemetry_mode_env", "set_telemetry_mode_env",
                                _telemetry_mode, view="params.telemetry_mode.env"),
    "adv_loc_policy": field("adv_loc_policy", "set_advert_loc_policy", _int,
                            view="params.adv_loc_policy"),
    "manual_add_contacts": field("manual_add_contacts", "set_manual_add_contacts",
                                 _bool, view="params.manual_add_contacts"),
    "multi_acks": field("multi_acks", "set_multi_acks", _int, view="params.multi_acks"),
    "path_hash_mode": query("get_path_hash_mode", setter="set_path_hash_mode",
                            parser=_int, view="params.path_hash_mode",
                            snapshot_key="path_hash_mode"),
    "coords.lat": field("adv_lat", group="coords", view="coords.lat"),
    "coords.lon": field("adv_lon", group="coords", view="coords.lon"),
    "time": query("get_time", "time", "set_time", _int, view="device.time"),
    "tuning.rx_delay": query("get_tuning", "rx_delay", group="tuning",
                             view="params.tuning.rx_delay"),
    "tuning.airtime_factor": query("get_tuning", "airtime_factor", group="tuning",
                                   view="params.tuning.airtime_factor"),
    "default_scope": query("get_default_flood_scope", setter="set_default_flood_scope",
                           parser=_text, view="params.default_scope",
                           snapshot_key="default_scope"),
    "auto_add_config": query("get_autoadd_config", setter="set_autoadd_config",
                             parser=_auto_add_config, view="params.auto_add_config",
                             snapshot_key="auto_add_config"),
    "custom": query("get_custom_vars", view="custom", snapshot_key="custom"),
}

VIEW_BINDINGS = {
    binding.view: binding
    for binding in BINDINGS.values()
    if binding.view
}

VIEW_GROUPS = {
    ".".join(view.split(".")[:index])
    for view in VIEW_BINDINGS
    for index in range(1, len(view.split(".")))
}
STATS_METHODS = {
    "core": "get_stats_core",
    "radio": "get_stats_radio",
    "packets": "get_stats_packets",
}
STATS_FIELDS = {
    "core": ("battery_mv", "uptime_secs", "errors", "queue_len"),
    "radio": ("noise_floor", "last_rssi", "last_snr", "tx_air_secs", "rx_air_secs"),
    "packets": ("recv", "sent", "flood_tx", "direct_tx", "flood_rx", "direct_rx", "recv_errors"),
}
STATS_NAMES = {
    "stats", *(f"stats.{group}" for group in STATS_METHODS),
    *(f"stats.{group}.{field}" for group, fields in STATS_FIELDS.items() for field in fields),
}
TELEMETRY_NAMES = {"telemetry", "telemetry.lpp", "lpp"}
TELEMETRY_MODE_GROUP = "telemetry_mode"
AUTO_ADD_NAMES = {f"auto_add_config.{name}" for name in AUTO_ADD_BITS} | {
    "auto_add_config.config",
    "auto_add_config.max_hops",
}

def _device_error(result, method):
    error = event_to_dict(result)
    return CmdError(error.get("error", f"{method} failed"),
                    error.get("error_code", ERR_DEVICE))

async def _call(mc, method, *args):
    result = await getattr(mc.commands, method)(*args)
    if isinstance(result, Event) and result.type == EventType.ERROR:
        raise _device_error(result, method)
    return result

async def _optional(mc, method):
    """Payload of a getter, or None if the firmware does not support it."""
    result = await getattr(mc.commands, method)()
    if not isinstance(result, Event):
        return result
    if result.type != EventType.ERROR:
        return result.payload
    if result.payload.get("code_string") == "ERR_CODE_UNSUPPORTED_CMD":
        return None
    raise _device_error(result, method)

def _telemetry_measurement_name(name):
    return name.lower().replace(" ", "_")

def _telemetry_view(payload):
    result = {}
    for reading in payload.get("lpp", []):
        channel = result.setdefault(f"chan{reading['channel']}", {})
        channel[_telemetry_measurement_name(reading["type"])] = reading["value"]
    result["lpp"] = payload.get("lpp", [])
    if "lpp_undecoded" in payload:
        result["lpp_undecoded"] = payload["lpp_undecoded"]
    return result

async def _read_telemetry(mc):
    return _telemetry_view((await _call(mc, "get_self_telemetry")).payload)

async def _optional_telemetry(mc, include_lpp=True):
    result = await mc.commands.get_self_telemetry()
    if isinstance(result, Event) and result.type == EventType.ERROR:
        return None
    payload = result.payload if isinstance(result, Event) else result
    telemetry = _telemetry_view(payload)
    if not include_lpp:
        telemetry.pop("lpp", None)
    return telemetry

async def _snapshot(mc, include_tuning=False, include_auto=False, include_custom=False,
                    include_telemetry=False, include_telemetry_lpp=True,
                    include_battery=False, include_time=False,
                    include_default_scope=False, include_stats=False):
    appstart = await _call(mc, "send_appstart")
    result = await _call(mc, "send_device_query")
    info = appstart.payload if isinstance(appstart, Event) else {}
    snapshot = {**(mc.self_info or {}), **info, **result.payload}
    if include_tuning:
        snapshot.update(await _optional(mc, "get_tuning") or {})
    if include_auto:
        auto_add = await _optional(mc, "get_autoadd_config")
        if auto_add is not None:
            snapshot["auto_add_config"] = auto_add
    if include_custom:
        custom = await _optional(mc, "get_custom_vars")
        if custom is not None:
            snapshot["custom"] = custom
    if include_battery:
        battery = await _optional(mc, "get_bat")
        if battery is not None:
            snapshot.update({
                **({"battery": battery["level"]} if "level" in battery else {}),
                **({"fs_used_kb": battery["used_kb"]} if "used_kb" in battery else {}),
                **({"fs_total_kb": battery["total_kb"]} if "total_kb" in battery else {}),
            })
    if include_time:
        current_time = await _optional(mc, "get_time")
        if current_time is not None and "time" in current_time:
            snapshot["time"] = current_time["time"]
    if include_default_scope:
        scope = await _optional(mc, "get_default_flood_scope")
        if scope is not None:
            snapshot["default_scope"] = scope
    if include_stats:
        stats = await _read_stats(mc, optional=True)
        if stats:
            snapshot["stats"] = stats
    if include_stats:
        freqs = await _optional(mc, "get_allowed_repeat_freq")
        if freqs is not None:
            snapshot["allowed_repeat_freqs"] = freqs.get("freqs", freqs)
    if include_telemetry:
        telemetry = await _optional_telemetry(mc, include_telemetry_lpp)
        if telemetry is not None:
            snapshot["telemetry"] = telemetry
    return snapshot

def _snapshot_view(snapshot):
    settings = {}
    for binding in BINDINGS.values():
        source = binding.snapshot_key or binding.key
        if binding.view and source in snapshot:
            target = settings
            parts = binding.view.split(".")
            for part in parts[:-1]:
                target = target.setdefault(part, {})
            target[parts[-1]] = snapshot[source]
    if "telemetry" in snapshot:
        settings["telemetry"] = snapshot["telemetry"]
    if "stats" in snapshot:
        settings["stats"] = snapshot["stats"]
    return settings

def _value(result, key):
    value = result.payload if isinstance(result, Event) else result
    return value if key is None else value[key]

async def _read_binding(mc, binding):
    source = await _snapshot(mc) if binding.source == "snapshot" else await _call(mc, binding.source)
    return _value(source, binding.key)

def _children(prefix):
    return {name[len(prefix) + 1:]: binding for name, binding in BINDINGS.items()
            if name.startswith(prefix + ".")}

async def _read_stats(mc, group=None, optional=False):
    groups = (group,) if group else tuple(STATS_METHODS)
    result = {}
    for name in groups:
        value = await (_optional(mc, STATS_METHODS[name]) if optional
                       else _call(mc, STATS_METHODS[name]))
        if value is not None:
            result[name] = _value(value, None)
    if group:
        return result[group]
    flat = {}
    for value in result.values():
        flat.update(value)
    return flat

async def _read_group(mc, prefix):
    children = _children(prefix)
    values = {}
    source = None
    for key, binding in children.items():
        if source is None:
            source = await (_snapshot(mc) if binding.source == "snapshot"
                            else _call(mc, binding.source))
        try:
            values[key] = _value(source, binding.key)
        except KeyError:
            if prefix == "radio" and binding.key == "repeat":
                continue
            raise
    return values

async def _write_group(mc, group, values):
    method, parser = GROUPS[group]
    values = parser(values)
    if group == "coords":
        args = (values["lat"], values["lon"])
    elif group == "tuning":
        args = (values["rx_delay"], values["airtime_factor"])
    else:
        keys = ("freq", "bw", "sf", "cr")
        if any(key not in values for key in (*keys, "repeat")):
            values = {**await _read_group(mc, "radio"), **values}
        args = tuple(values[key] for key in keys)
        if values.get("repeat") is not None:
            args += (values["repeat"],)
    await _call(mc, method, *args)
    return values

async def _write_binding(mc, name, binding, value):
    if binding.group in GROUPS:
        values = await _read_group(mc, binding.group)
        values[name.rsplit(".", 1)[1]] = binding.parser(name, value)
        return await _write_group(mc, binding.group, values)
    if binding.setter is None:
        raise CmdError(f"{name} is read-only", ERR_USAGE)
    value = binding.parser(name, value)
    if name == "auto_add_config":
        args = (value["config"], value["max_hops"]) if "max_hops" in value else (value["config"],)
    else:
        args = (value,)
    await _call(mc, binding.setter, *args)
    return value

async def _firmware_setting(mc, operation, name, value=None):
    text = f"{operation} {name}" if value is None else f"{operation} {name} {value}"
    result = await _call(mc, "run_cli_command", text)
    if result.type == EventType.CLI_REPLY:
        cli_reply(result.payload["text"])
    return result

def _formatted(result, json_output):
    return {**result, "_json": True} if json_output else result

def _resolve(name):
    return name, BINDINGS.get(name) or VIEW_BINDINGS.get(name)

def _view_value(value, path):
    for part in path.split("."):
        value = value[part]
    return value

def setting_names(ctx):
    names = {*BINDINGS, *GROUPS, *VIEW_BINDINGS, *VIEW_GROUPS, *STATS_NAMES,
             *TELEMETRY_NAMES, *AUTO_ADD_NAMES,
             TELEMETRY_MODE_GROUP}
    top = {"coords": 0, "params": 1, "radio": 2, "tuning": 3, "device": 4}

    def order(name):
        if name in top:
            return 0, top[name], name
        if "." in name or name in VIEW_GROUPS:
            return 1, 0, name
        return 2, 0, name

    return [(name, "companion setting") for name in sorted(names, key=order)]

def setting_values(ctx):
    if ctx.args and ctx.args[0] in {
            "telemetry_mode.base", "telemetry_mode.loc", "telemetry_mode.env"}:
        return ("all", "dev", "no")
    return ()

@command(on=MeshCore, shorts={"j": "json"}, complete={"name": setting_names})
async def get(mc, name=None, json=False):
    """Get a companion setting, or the complete companion snapshot."""
    if name is None:
        return _formatted({"settings": _snapshot_view(
            await _snapshot(mc, include_tuning=True, include_auto=True,
                            include_custom=True, include_telemetry=True,
                            include_telemetry_lpp=False,
                            include_battery=True,
                            include_time=True,
                            include_default_scope=True, include_stats=True))}, json)
    if name in TELEMETRY_NAMES or name.startswith("telemetry."):
        telemetry = await _read_telemetry(mc)
        path = "telemetry" if name == "telemetry" else name.removeprefix("telemetry.")
        if name == "lpp":
            path = "lpp"
        try:
            value = _view_value(telemetry, path) if path != "telemetry" else telemetry
        except (KeyError, TypeError):
            raise CmdError(f"companion does not report {name}", ERR_DEVICE) from None
        return _formatted({"setting": name, "value": value}, json)
    if name == TELEMETRY_MODE_GROUP:
        settings = _snapshot_view(await _snapshot(mc))
        return _formatted({"setting": name, "value": settings["params"][name]}, json)
    if name in STATS_NAMES:
        parts = name.split(".")
        value = await _read_stats(mc, parts[1] if len(parts) > 1 else None)
        if len(parts) == 3:
            try:
                value = value[parts[2]]
            except KeyError:
                raise CmdError(f"companion does not report {name}", ERR_DEVICE) from None
        return _formatted({"setting": name, "value": value}, json)
    if name in AUTO_ADD_NAMES:
        value = await _read_auto_add(mc, name)
        return _formatted({"setting": name, "value": value}, json)
    name, binding = _resolve(name)
    if binding is not None:
        return _formatted({"setting": name, "value": await _read_binding(mc, binding)}, json)
    if name in GROUPS:
        return _formatted({"setting": name, "value": await _read_group(mc, name)}, json)
    if name in VIEW_GROUPS:
        if name == "params.radio":
            result = {"setting": name, "value": await _read_group(mc, "radio")}
        else:
            result = {"setting": name, "value": _view_value(
                _snapshot_view(await _snapshot(
                    mc,
                    include_tuning=name in ("params", "params.tuning"),
                    include_auto=name == "params",
                    include_battery=name == "device",
                    include_time=name == "device",
                    include_default_scope=name == "params")), name)}
        return _formatted(result, json)
    if "." in name and (name.split(".", 1)[0] in GROUPS or
                        name.split(".", 1)[0] in VIEW_GROUPS):
        raise CmdError(f"companion does not report {name}", ERR_DEVICE)
    key = name.removeprefix("custom.")
    variables = await _optional(mc, "get_custom_vars")
    if variables is not None and key in variables:
        return _formatted({"setting": name, "value": variables[key]}, json)
    return await _firmware_setting(mc, "get", name)

@command(on=MeshCore, shorts={"j": "json"},
         complete={"name": setting_names, "value": setting_values})
async def set(mc, name, value=None, json=False):
    """Set a companion setting, or fall back to the companion CLI."""
    if name in AUTO_ADD_NAMES:
        value = await _write_auto_add(mc, name, value)
        return _formatted({"setting": name, "value": value}, json)
    name, binding = _resolve(name)
    if binding is not None:
        if name == "time" and value is None:
            value = int(time.time())
        result = await _write_binding(mc, name, binding, value)
        if binding.source == "snapshot":   # cached in mc.self_info
            await _call(mc, "send_appstart")
        return _formatted({"setting": name, "value": result}, json)
    if name in GROUPS:
        result = await _write_group(mc, name, value)
        await _call(mc, "send_appstart")   # refreshes mc.self_info
        return _formatted({"setting": name, "value": result}, json)
    key = name.removeprefix("custom.")
    variables = await _optional(mc, "get_custom_vars")
    if variables is not None and key in variables:
        await _call(mc, "set_custom_var", key, str(value))
        return _formatted({"setting": name, "value": value}, json)
    return await _firmware_setting(mc, "set", name, value)

@command(on=MeshCore, shorts={"s": "sync"})
async def clock(mc, value=None, sync=False):
    """Get the companion time, or set it from a value or the host clock.

    value: Unix time, or sync to set the host time
    sync: -s; set the host time
    """
    if sync or value == "sync":
        value = None
    if value is None:
        return await set(mc, "time")
    return await set(mc, "time", value)