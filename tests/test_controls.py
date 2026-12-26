import math
import unittest
from types import SimpleNamespace

import support  # noqa: F401 - makes the integration importable

from share.access import Denied
from share.native import BASIC, CONTROLS, action

ATTRIBUTES = {
    **{"min": -5, "max": 30.5, "min_temp": 7, "max_temp": 35},
    **{"min_humidity": 30, "max_humidity": 70},
    **dict.fromkeys(
        (
            "options",
            "preset_modes",
            "hvac_modes",
            "fan_modes",
            "swing_modes",
            "operation_list",
            "available_modes",
        ),
        ["auto", "off"],
    ),
}
# Accepted and refused values for every name that a guest may send.
VALUES = {
    "brightness": ([0, 255], [-1, 256, 10**400, "1", True, None, math.nan]),
    "brightness_pct": ([0, 100.0], [101]),
    "color_temp_kelvin": ([1000, 10000], [999, 10001]),
    "rgb_color": ([[0, 128, 255]], [[0, 0], [0, 0, 256], [0, 0, "1"], "000", None]),
    "hs_color": ([[360, 100]], [[361, 0], [0, 101], [0, 0, 0]]),
    "percentage": ([0, 100], [-1, 101, math.inf]),
    "position": ([0, 100], [-1, 101]),
    "tilt_position": ([0, 100], [-1, 101]),
    "volume_level": ([0, 0.5, 1], [1.1]),
    "is_volume_muted": ([True, False], [1, "true"]),
    "oscillating": ([True, False], [0]),
    "direction": (["forward", "reverse"], ["up", "forward\n"]),
    "temperature": ([7, 21.5, 35], [6.9, 35.1, "21"]),
    "target_temp_low": ([7], [6]),
    "target_temp_high": ([35], [36]),
    "humidity": ([30, 70], [29, 71]),
    "code": (["1234", "a_1"], ["", "1" * 21, "{{ 1 }}", 1234, "\u0661"]),
    "date": (["2026-12-26"], ["26.12.2026", "2026-12-26 10:00"]),
    "time": (["07:30", "07:30:15"], ["7:30", "now"]),
    "datetime": (
        ["2026-12-26 07:30:00", "2026-12-26T07:30:00.000Z", "2026-12-26T07:30+01:00"],
        ["2026-12-26", "{{ now() }}"],
    ),
    "option": (["auto"], ["other", ["auto"], None]),
    **dict.fromkeys(
        (
            "preset_mode",
            "hvac_mode",
            "fan_mode",
            "swing_mode",
            "operation_mode",
            "mode",
        ),
        (["off"], ["heat", 0]),
    ),
}


def call(domain, service, data, table=CONTROLS, attributes=ATTRIBUTES):
    state = SimpleNamespace(entity_id=domain + ".x", attributes=attributes)
    request = {"domain": domain, "service": service, "data": data}
    return action(state, request, table)


class ControlTests(unittest.TestCase):
    def refused(self, status, *args, **kwargs):
        with self.assertRaises(Denied, msg=(args, kwargs)) as error:
            call(*args, **kwargs)
        self.assertEqual(error.exception.status, status, (args, kwargs))

    def test_every_value_of_every_action(self):
        for domain, services in CONTROLS.items():
            for service, names in services.items():
                for name in names:
                    for value in VALUES.get(name, ([-5, 30.5], [-6, 31, "1"]))[0]:
                        got = call(domain, service, {name: value})
                        want = {"entity_id": domain + ".x", name: value}
                        self.assertEqual(got, (domain, service, want))
                    for value in VALUES.get(name, ([-5, 30.5], [-6, 31, "1"]))[1]:
                        self.refused(400, domain, service, {name: value})
                for name in ("entity_id", "area_id", "device_id", "variables", "url"):
                    self.refused(400, domain, service, {name: "x"})

    def test_actions_need_their_value(self):
        self.refused(400, "climate", "set_temperature", {})
        self.refused(400, "input_number", "set_value", {})
        self.assertTrue(call("light", "turn_on", {}))
        self.assertTrue(call("lock", "unlock", {}))
        # A device that reports no limits or modes accepts no values.
        self.refused(400, "number", "set_value", {"value": 1}, attributes={})
        self.refused(
            400, "climate", "set_hvac_mode", {"hvac_mode": "off"}, attributes={}
        )

    def test_nothing_else_is_forwarded(self):
        for domain, service in (
            ("homeassistant", "restart"),
            ("shell_command", "x"),
            ("alarm_control_panel", "alarm_disarm"),
            ("siren", "turn_on"),
            ("input_text", "set_value"),
            ("media_player", "play_media"),
            ("light", "set_value"),
            ("light", None),
        ):
            self.refused(403, domain, service, {})
        self.refused(403, "light", "turn_on", None)
        state = SimpleNamespace(entity_id="light.x", attributes={})
        with self.assertRaises(Denied):
            action(state, {"domain": "switch", "service": "turn_on"})

    def test_old_shares_keep_their_actions(self):
        old = {
            "light": {"turn_on", "turn_off", "toggle"},
            "switch": {"turn_on", "turn_off", "toggle"},
            "input_boolean": {"turn_on", "turn_off", "toggle"},
            "fan": {"turn_on", "turn_off", "toggle"},
            "input_number": {"set_value"},
            "input_select": {"select_option"},
        }
        self.assertEqual({k: set(v) for k, v in BASIC.items()}, old)
        self.refused(403, "fan", "set_percentage", {"percentage": 1}, table=BASIC)
        self.refused(400, "light", "turn_on", {"rgb_color": [1, 2, 3]}, table=BASIC)


if __name__ == "__main__":
    unittest.main()
