"""Scoped native Lovelace data and optional single-entity controls."""

import math
import re
from ipaddress import ip_address

from .access import check

# These fields are displayed by native cards even outside the more-info dialog.
DISPLAY = set(
    """
friendly_name icon unit_of_measurement device_class state_class supported_features
brightness color_mode supported_color_modes rgb_color hs_color xy_color color_temp_kelvin
min_color_temp_kelvin max_color_temp_kelvin min max step mode options
temperature current_temperature current_humidity hvac_modes hvac_action min_temp max_temp
target_temp_step target_temp_high target_temp_low preset_modes preset_mode fan_modes fan_mode
current_position percentage percentage_step wind_speed wind_speed_unit wind_bearing
humidity pressure pressure_unit visibility visibility_unit temperature_unit precipitation_unit
attribution media_title media_artist media_duration media_position volume_level is_volume_muted
""".split()
)
# Additional built-in fields require the detail permission.
EXTRA = set(
    "last_triggered battery_level color_temp remaining duration finishes_at next_dawn next_dusk next_rising next_setting".split()
)


PRIVATE = re.compile(
    r"token|secret|password|credential|api_?key|auth|cookie|entity_picture|url|signature|session|address",
    re.I,
)


def selectable(state):
    """Offer extra scalar values. Recheck types and names on every read."""
    return sorted(
        k
        for k, v in state.attributes.items()
        if k not in DISPLAY
        and isinstance(k, str)
        and not PRIVATE.search(k)
        and (
            type(v) in (bool, int, float)
            or (
                isinstance(v, str)
                and len(v) <= 1024
                and "://" not in v
                and not PRIVATE.search(v)
            )
        )
    )


def compressed(state, details, attributes, picture=None, control=False):
    keys = DISPLAY | EXTRA if details else DISPLAY
    if control:
        keys = keys | CONTROL
    if attributes:
        keys = keys | set(selectable(state)).intersection(attributes)
    shown = {k: v for k, v in state.attributes.items() if k in keys}
    if picture:
        shown["entity_picture"] = picture
    return {
        "s": state.state,
        "a": shown,
        "lc": state.last_changed.timestamp() if details else 0,
        "lu": state.last_updated.timestamp() if details else 0,
        "c": "guest",
    }


CANDIDATE = re.compile(
    r"candidate:\S+ \d+ (?i:udp|tcp) \d+ (\S+) \d+ typ [a-z]+(?: [!-~]+)*"
)
CODEC = re.compile(r"a=rtpmap:\d+ [^/]+/\d+(?:/\d+)?")


def outside(candidate):
    """Tell whether go2rtc may contact this address. Keep guests out of the home.

    Browsers hide local addresses behind random names. A guest at home still
    connects, because go2rtc answers the address a browser calls from.
    """
    found = CANDIDATE.fullmatch(candidate)
    if not found:
        # An empty candidate ends the list.
        return not candidate
    if re.fullmatch(r"[0-9a-f-]{36}\.local", found[1]):
        return True
    try:
        address = ip_address(found[1])
    except ValueError:
        return False
    return address.is_global and not (address.is_multicast or address.is_reserved)


def harmless(line):
    name = line.lower()
    if name.startswith("a=candidate"):
        return outside(line[2:])
    # A codec without a clock rate crashes go2rtc before 1.11.
    return not name.startswith("a=rtpmap") or CODEC.fullmatch(line)


def clean_offer(offer):
    """Drop lines that make go2rtc contact devices in the home or crash."""
    return "\r\n".join([*filter(harmless, offer.splitlines()), ""])


def receive_only(offer):
    """Let guests without control watch and listen, but never talk through a camera."""
    result = []
    media = undecided = False
    for line in [*offer.splitlines(), "m="]:
        name = line.lower()
        if line.startswith("m="):
            # Without a direction, a media section sends and receives.
            if undecided:
                result.append("a=recvonly")
            media = undecided = name.startswith(("m=audio", "m=video"))
        # Parsers accept a value behind the name, as in "a=sendrecv:x".
        elif media and name.startswith(("a=sendrecv", "a=recvonly")):
            undecided, line = False, "a=recvonly"
        elif media and name.startswith(("a=sendonly", "a=inactive")):
            undecided, line = False, "a=inactive"
        result.append(line)
    return "\r\n".join([*result[:-1], ""])


def between(low, high):
    """Accept numbers within limits. A name refers to a limit that the device reports."""

    def valid(value, attributes):
        limits = [attributes.get(x) if isinstance(x, str) else x for x in (low, high)]
        return (
            all(type(n) in (int, float) for n in (value, *limits))
            and limits[0] <= value <= limits[1]
            and math.isfinite(value)
        )

    return valid


def listed(name):
    """Accept what the device itself offers."""
    return lambda value, attributes: (
        isinstance(value, str) and value in (attributes.get(name) or ())
    )


def matching(pattern):
    return lambda value, attributes: (
        isinstance(value, str) and re.fullmatch(pattern, value, re.ASCII) is not None
    )


def numbers(*limits):
    return lambda value, attributes: (
        isinstance(value, list)
        and len(value) == len(limits)
        and all(
            between(0, limit)(n, attributes)
            for n, limit in zip(value, limits, strict=True)
        )
    )


def flag(value, attributes):
    return type(value) is bool


DAY = r"\d{4}-\d\d-\d\d"
TIME = r"\d\d:\d\d(:\d\d(\.\d{1,6})?)?"
MOMENT = matching(DAY + "[T ]" + TIME + r"(Z|[+-]\d\d:\d\d)?")
PERCENT = between(0, 100)
ON_OFF = {"turn_on": {}, "turn_off": {}, "toggle": {}}
# Every action with the only values that it accepts. The first domains belong to the
# right to control since it exists. All others need their entity to be selected.
BASIC = {
    "light": {
        **ON_OFF,
        "turn_on": {
            "brightness": between(0, 255),
            "brightness_pct": PERCENT,
            "color_temp_kelvin": between(1000, 10000),
        },
    },
    "switch": ON_OFF,
    "input_boolean": ON_OFF,
    "fan": ON_OFF,
    "input_number": {"set_value": {"value": between("min", "max")}},
    "input_select": {"select_option": {"option": listed("options")}},
}
CONTROLS = {
    **BASIC,
    "light": {
        **ON_OFF,
        "turn_on": {
            **BASIC["light"]["turn_on"],
            "rgb_color": numbers(255, 255, 255),
            "hs_color": numbers(360, 100),
        },
    },
    "fan": {
        **ON_OFF,
        "set_percentage": {"percentage": PERCENT},
        "set_preset_mode": {"preset_mode": listed("preset_modes")},
        "oscillate": {"oscillating": flag},
        "set_direction": {"direction": matching("forward|reverse")},
    },
    "number": BASIC["input_number"],
    "select": BASIC["input_select"],
    "button": {"press": {}},
    "input_button": {"press": {}},
    "scene": {"turn_on": {}},
    "script": ON_OFF,
    "climate": {
        **ON_OFF,
        "set_temperature": {
            "temperature": between("min_temp", "max_temp"),
            "target_temp_low": between("min_temp", "max_temp"),
            "target_temp_high": between("min_temp", "max_temp"),
            "hvac_mode": listed("hvac_modes"),
        },
        "set_humidity": {"humidity": between("min_humidity", "max_humidity")},
        "set_hvac_mode": {"hvac_mode": listed("hvac_modes")},
        "set_preset_mode": {"preset_mode": listed("preset_modes")},
        "set_fan_mode": {"fan_mode": listed("fan_modes")},
        "set_swing_mode": {"swing_mode": listed("swing_modes")},
    },
    "water_heater": {
        **dict.fromkeys(("turn_on", "turn_off"), {}),
        "set_temperature": {"temperature": between("min_temp", "max_temp")},
        "set_operation_mode": {"operation_mode": listed("operation_list")},
    },
    "humidifier": {
        **ON_OFF,
        "set_humidity": {"humidity": between("min_humidity", "max_humidity")},
        "set_mode": {"mode": listed("available_modes")},
    },
    "cover": {
        **dict.fromkeys(("open_cover", "close_cover", "stop_cover", "toggle"), {}),
        **dict.fromkeys(("open_cover_tilt", "close_cover_tilt", "stop_cover_tilt"), {}),
        "set_cover_position": {"position": PERCENT},
        "set_cover_tilt_position": {"tilt_position": PERCENT},
    },
    "valve": {
        **dict.fromkeys(("open_valve", "close_valve", "stop_valve", "toggle"), {}),
        "set_valve_position": {"position": PERCENT},
    },
    "lock": dict.fromkeys(("lock", "unlock", "open"), {"code": matching(r"\w{1,20}")}),
    "media_player": {
        **ON_OFF,
        **dict.fromkeys(("media_play", "media_pause", "media_play_pause"), {}),
        **dict.fromkeys(("media_stop", "media_next_track"), {}),
        **dict.fromkeys(("media_previous_track", "volume_up", "volume_down"), {}),
        "volume_set": {"volume_level": between(0, 1)},
        "volume_mute": {"is_volume_muted": flag},
    },
    "vacuum": dict.fromkeys(("start", "pause", "stop", "return_to_base", "locate"), {}),
    "lawn_mower": dict.fromkeys(("start_mowing", "pause", "dock"), {}),
    "input_datetime": {
        "set_datetime": {
            "date": matching(DAY),
            "time": matching(TIME),
            "datetime": MOMENT,
        }
    },
    "date": {"set_value": {"date": matching(DAY)}},
    "time": {"set_value": {"time": matching(TIME)}},
    "datetime": {"set_value": {"datetime": MOMENT}},
}
# Values that these controls need in addition to what cards display anyway.
CONTROL = set(
    """
swing_modes swing_mode min_humidity max_humidity available_modes operation_list
operation_mode current_tilt_position oscillating direction code_format has_date has_time
reports_position
""".split()
)


def control_kind(eid):
    domain = eid.split(".", 1)[0]
    return "basic" if domain in BASIC else "more" if domain in CONTROLS else None


def action(state, request, controls=CONTROLS):
    """No generic service forwarding, templates, areas, device targets or free text."""
    eid = state.entity_id
    domain = eid.split(".", 1)[0]
    op = request.get("service")
    args = request.get("data", {})
    check(
        isinstance(args, dict)
        and isinstance(op, str)
        and request.get("domain") == domain
        and op in controls.get(domain, {}),
        "forbidden",
        403,
    )
    accepted = controls[domain][op]
    check(
        all(
            name in accepted and accepted[name](value, state.attributes)
            for name, value in args.items()
        )
        # An action that sets something needs a value, except for simply turning on.
        and (args or not accepted or op in ("turn_on", "lock", "unlock", "open"))
    )
    return domain, op, {"entity_id": eid, **args}
