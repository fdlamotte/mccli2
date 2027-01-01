from meshcore.events import Event

from .errors import *

def jsonable(o):
    if isinstance(o, dict):
        return {(k.hex() if isinstance(k, (bytes, bytearray)) else k): jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [jsonable(v) for v in o]
    if isinstance(o, (bytes, bytearray)):
        return o.hex()
    if isinstance(o, Event):
        return event_to_dict(o)
    return o if o is None or isinstance(o, (str, int, float, bool)) else str(o)

def to_dict(res):
    if isinstance(res, Event):
        return event_to_dict(res)
    if isinstance(res, dict):
        return jsonable(res)
    return {} if res is None else {"result": jsonable(res)}

def event_to_dict(ev):
    res = {"mc_event_name": ev.type.name, "mc_event_id": ev.type.value}
    payload = ev.payload
    if isinstance(payload, dict):
        payload = dict(payload)
        if ev.is_error() and "error_code" in payload:
            payload["device_error_code"] = payload.pop("error_code")
        res.update(payload)
    elif payload is not None:                       # can't be flattened
        res["payload"] = payload
    if ev.attributes:
        in_payload = ev.payload if isinstance(ev.payload, dict) else {}
        attrs = {k: v for k, v in ev.attributes.items() if k not in in_payload}
        if attrs:
            res["mc_event_attributes"] = attrs
    if ev.is_error():
        reason = res.get("reason") or res.get("error") or res.get("code_string")
        res["error"] = str(reason) if reason else "device error"
        silent = str(reason).startswith(("timeout", "no_event_received"))
        res["error_code"] = ERR_NO_REPLY if silent else ERR_DEVICE
    return jsonable(res)