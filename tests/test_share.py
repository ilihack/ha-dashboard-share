import asyncio
import time
import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from aiohttp.test_utils import TestClient, TestServer
from support import BASE, HIDDEN, LAMP, NOW, PASSWORD, TEMP, account, app, fixture

from share import links
from share.access import Denied, validate_rules, window


class TimeTests(unittest.TestCase):
    def test_overnight_and_date_bounds(self):
        a = account(
            days=[0], start="22:00", end="06:00", first="2026-12-14", last="2026-12-15"
        )
        monday = NOW.replace(hour=22)
        self.assertTrue(window(a, monday))
        self.assertFalse(window(a, monday - timedelta(minutes=1)))
        self.assertTrue(window(a, monday + timedelta(hours=7, minutes=59)))
        self.assertFalse(window(a, monday + timedelta(hours=8)))
        a["last"] = "2026-12-14"
        self.assertFalse(window(a, monday + timedelta(hours=3)))

    def test_invalid_rules(self):
        for changes in (
            {"days": []},
            {"days": [False]},
            {"minutes": 0},
            {"start": "12:00"},
            {"first": "2026-02-29"},
            {"first": "2027-01-01", "last": "2026-12-15"},
            {"start": "05:00", "end": "05:00"},
            {"active": "on"},
        ):
            with self.subTest(changes=changes), self.assertRaises(Denied):
                validate_rules(account(**changes))

    def test_daylight_saving(self):
        a = account(days=[6], start="02:00", end="03:00")
        sunday = NOW.replace(month=10, day=25, hour=2, minute=30)
        for fold in (0, 1):
            self.assertTrue(window(a, sunday.replace(fold=fold)))


class AccessTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.s = fixture()
        self.token = ""
        self.rev = None

    async def setup_guest(self, mode="none", details=False, **rules):
        data = account(**rules)
        data["grants"]["house"].update(edit=mode, details=details)
        await self.s.admin(data)
        self.token = (await self.call("login", username="gast", password=PASSWORD))[
            "token"
        ]
        self.rev = (await self.call("read"))["revision"]

    async def call(self, op, **args):
        return await self.s.guest(
            {"board": "house", "revision": self.rev, "op": op, **args},
            self.token,
            "127.0.0.1",
        )

    async def test_tab_scope_and_write_back(self):
        views = self.s.source.config["views"]
        views[0]["path"] = "living"
        private = {"title": "Office", "cards": [{"type": "tile", "entity": HIDDEN}]}
        views.insert(0, private)
        preview = await self.s.admin({"op": "preview", "board": "house"})
        self.assertEqual(preview["tabs"][1]["key"], "path:living")
        data = account()
        grant = data["grants"]["house"]
        grant.pop("whole")
        grant.update(tabs=["path:living"], history=True, control=True)
        grant["entities"].append(HIDDEN)
        with self.assertRaises(Denied):
            await self.s.admin(data)
        grant["entities"].remove(HIDDEN)
        await self.setup_guest(mode="original", grants=data["grants"])
        result = await self.call("open")
        self.assertEqual(result["config"]["views"], [views[1]])
        self.assertNotIn("Office", str(result))
        self.assertNotIn(HIDDEN, result["states"])
        with self.assertRaises(Denied):
            await self.call("history", entities=[HIDDEN])
        with self.assertRaises(Denied):
            await self.call("control", entity=HIDDEN)
        await self.call("rename", index=0, name="Room", label="")
        views = self.s.source.config["views"]
        self.assertEqual(views[0], private)
        self.assertEqual(len(views), 3)
        views.reverse()
        self.assertEqual(
            (await self.call("open"))["config"]["views"][0]["path"], "living"
        )
        views.append({"path": "living", "title": "Private duplicate"})
        with self.assertRaises(Denied):
            await self.call("open")
        views.pop()
        views.pop(1)
        with self.assertRaises(Denied):
            await self.call("update")

    async def test_tabs_limited_to_certain_users(self):
        limit = [{"user": "0123456789abcdef"}]
        house = {
            "title": "House",
            "path": "house",
            "visible": limit,
            "cards": [{"type": "tile", "entity": TEMP}],
        }
        hidden = {"title": "Hidden", "visible": False, "cards": [{"entity": LAMP}]}
        self.s.source.config["views"] = [house, hidden]
        preview = await self.s.admin({"op": "preview", "board": "house"})
        self.assertEqual([tab["hidden"] for tab in preview["tabs"]], [True, True])
        items = {row["entity"]: row for row in preview["items"]}
        self.assertEqual(items[TEMP]["tabs"], ["path:house"])
        self.assertEqual(items[LAMP]["ordinary_tabs"], ["title:Hidden"])
        # Sharing the whole dashboard leaves them hidden, as in Home Assistant.
        self.assertFalse(items[TEMP]["whole"] or items[TEMP]["ordinary"])
        with self.assertRaises(Denied):
            await self.s.admin(account())
        # A guest sees tabs that the owner picked by name.
        data = account()
        grant = data["grants"]["house"]
        grant.pop("whole")
        grant.update(tabs=["path:house"], entities=[TEMP, LAMP])
        with self.assertRaises(Denied):
            await self.s.admin(data)
        grant["entities"].remove(LAMP)
        await self.setup_guest(mode="original", grants=data["grants"])
        result = await self.call("open")
        self.assertEqual(list(result["states"]), [TEMP])
        self.assertNotIn("visible", result["config"]["views"][0])
        self.assertNotIn(limit[0]["user"], str(result))
        # Edits of a guest keep the limit for everyone else.
        await self.call("rename", index=0, name="Room", label="")
        cards = [{"type": "tile", "entity": TEMP, "name": "Room"}]
        self.assertEqual(
            self.s.source.config["views"], [{**house, "cards": cards}, hidden]
        )

    async def test_invalid_tab_scope_and_legacy_editor(self):
        data = account()
        grant = data["grants"]["house"]
        grant.pop("whole")
        with self.assertRaises(Denied):
            await self.s.admin(data)
        key = "title:Wohnbereich"
        for tabs in ([], None, [None], [key, key], ["unknown"], [{}], key):
            grant["tabs"] = tabs
            with self.assertRaises(Denied):
                await self.s.admin(data)
        grant["tabs"] = [key]
        await self.s.admin(data)
        data["version"] = self.s.accounts["gast"]["version"]
        del grant["tabs"]
        with self.assertRaises(Denied):
            await self.s.admin(data)
        grant["whole"] = True
        await self.s.admin(data)
        self.assertNotIn("tabs", self.s.accounts["gast"]["grants"]["house"])

    async def test_dynamic_routes_only_for_ha(self):
        api = SimpleNamespace(local_ip="2001:db8::5", port=8123, use_ssl=False)
        self.assertEqual(links.local_address(api), "http://[2001:db8::5]:8123")
        info = SimpleNamespace(
            state="started",
            options={
                "external_hostname": "ha.example.org",
                "additional_hosts": [
                    {"hostname": "other.example.org", "service": "http://other:8123"},
                    {
                        "hostname": "second.example.org",
                        "service": "http://homeassistant:8123/",
                    },
                    {
                        "hostname": "home.example.org",
                        "service": "http://[2001:db8::5]:8123",
                    },
                    {
                        "hostname": "*.example.org",
                        "service": "http://homeassistant:8123",
                    },
                    None,
                ],
            },
        )

        def routes():
            return list(links.app_addresses(links.CLOUDFLARED, info, api, None))

        self.s.source.apps = routes()

        async def current():
            return [
                r["origin"]
                for r in (await self.s.admin({"op": "origins"}))["origins"]
                if r["kind"] == "cloudflare"
            ]

        self.assertEqual(
            await current(), ["https://ha.example.org", "https://second.example.org"]
        )
        with self.assertRaises(Denied):
            await self.s.admin({"op": "add_origin", "origin": "https://ha.example.org"})
        info.options["tunnel_token"] = "secret"
        self.s.source.apps = routes()
        self.assertEqual(await current(), [])
        info.options = {"domain": "proxy.example.org"}
        info.network = {"443/tcp": 8443}
        self.assertEqual(
            list(links.app_addresses(links.NGINX, info, api, None)),
            [("nginx", "https://proxy.example.org:8443")],
        )
        info.state = "stopped"
        self.assertEqual(routes(), [])
        api.use_ssl = True
        self.assertIsNone(links.local_address(api))

    async def test_guest_origins_are_admin_only(self):
        await self.setup_guest()
        original = self.s.source.automatic_origins()
        self.s.source.automatic_origins = lambda: (
            original
            + [
                ("external", "https://DEMO.ui.nabu.casa:443/"),
                ("external", "http://insecure.example.org"),
            ]
        )
        rows = (await self.s.admin({"op": "list"}))["origins"]
        self.assertEqual([x["kind"] for x in rows], ["local", "cloud", "external"])
        await self.s.admin(
            {"op": "add_origin", "origin": "https://TUNNEL.example.org:443/"}
        )
        address = "https://tunnel.example.org"
        self.assertEqual(self.s.source.custom_origins(), [address])
        with self.assertRaises(Denied):
            await self.s.admin({"op": "add_origin", "origin": address})
        for op in ("list", "open", "update"):
            result = await self.call(op)
            self.assertNotIn("origins", result)
            self.assertNotIn(address, str(result))
        with self.assertRaises(Denied):
            await self.call("remove_origin", origin=address)
        self.assertEqual(self.s.source.custom_origins(), [address])
        await self.s.admin({"op": "remove_origin", "origin": address})
        self.assertEqual(self.s.source.custom_origins(), [])
        self.assertIn("house", (await self.call("list"))["boards"])

    async def test_origin_validation(self):
        for value in (
            None,
            [],
            "",
            "http://external.example.org",
            "javascript:alert(1)",
            "https://user:password@example.org",
            "https://example.org/path",
            "https://example.org?token=secret",
            "https://example.org/#secret",
            "https://example.org:65536",
            "https://[::1",
            "https://bad host",
            "https://example.org\\@evil.example",
            "https://127.1",
        ):
            with self.subTest(value=value), self.assertRaises(Denied):
                await self.s.admin({"op": "add_origin", "origin": value})
        await self.s.admin({"op": "add_origin", "origin": "https://[::1]:9443"})
        self.assertEqual(self.s.source.custom_origins(), ["https://[::1]:9443"])

    async def test_password_and_read_only(self):
        await self.setup_guest()
        self.assertNotIn(PASSWORD, str(self.s.store.data))
        self.assertNotIn("digest", str(await self.s.admin({"op": "list"})))
        self.assertEqual((await self.call("list"))["boards"], {"house": "Wohnung"})
        data = str(await self.call("read"))
        for key in ["secret", "tap_action", "device_class", TEMP, "attributes"]:
            self.assertNotIn(key, data)
        for op, params in [
            ("detail", {"index": 0}),
            ("layout", {}),
            ("rename", {}),
            ("read", {"board": "other"}),
            ("login", {"username": "gast", "password": "wrong"}),
        ]:
            with self.assertRaises(Denied):
                await self.call(op, **params)
        await self.call("logout")
        with self.assertRaises(Denied):
            await self.call("read")

    async def test_detail_and_removed_entities(self):
        await self.setup_guest(details=True)
        detail = await self.call("detail", index=0)
        self.assertEqual(detail["entity"], TEMP)
        self.assertNotIn("secret", detail["attributes"])
        for index in [-1, False, 2]:
            with self.assertRaises(Denied):
                await self.call("detail", index=index)
        self.s.source.config["views"][0]["sections"][0]["cards"] = [{"entity": HIDDEN}]
        self.assertFalse((await self.call("read"))["items"])
        with self.assertRaises(Denied):
            await self.call("detail", index=0)

    async def test_fp2_requires_separate_approval(self):
        plan = {
            "type": "custom:fp2-floorplan-card-v2",
            "device": "private-device",
            "floorplan": {
                "type": "picture-elements",
                "image": "/private-plan.png",
                "elements": [
                    {"type": "state-label", "entity": TEMP},
                    {"type": "state-icon", "entity": HIDDEN},
                ],
            },
        }
        self.s.source.config["views"].append({"title": "Floor", "cards": [plan]})
        preview = await self.s.admin({"op": "preview", "board": "house"})
        self.assertTrue(preview["fp2"])
        items = {row["entity"]: row for row in preview["items"]}
        self.assertIn("title:Floor", items[TEMP]["tabs"])
        self.assertNotIn("title:Floor", items[TEMP]["ordinary_tabs"])
        self.assertFalse(items[HIDDEN]["ordinary"])
        data = account()
        grant = data["grants"]["house"]
        grant["entities"].append(HIDDEN)
        for value in (False, "true", 1):
            grant["fp2"] = value
            with self.assertRaises(Denied):
                await self.s.admin(data)
        await self.setup_guest()
        stored = self.s.accounts["gast"]["grants"]["house"]
        del stored["fp2"]
        result = await self.call("open")
        self.assertIn(TEMP, result["states"])
        self.assertNotIn("private-plan", str(result))
        self.assertNotIn("private-device", str(result))
        self.assertNotIn("custom:fp2", str(result))
        self.assertNotIn(HIDDEN, (await self.call("update"))["states"])
        self.assertEqual(len(plan["floorplan"]["elements"]), 2)
        stored["fp2"] = True
        result = await self.call("open")
        shared = result["config"]["views"][-1]["cards"][0]["floorplan"]
        self.assertEqual([x["entity"] for x in shared["elements"]], [TEMP])
        self.assertEqual(len(plan["floorplan"]["elements"]), 2)
        stored["tabs"] = ["title:Floor"]
        stored["fp2"] = False
        self.assertEqual((await self.call("open"))["states"], {})
        self.assertEqual((await self.call("read"))["items"], [])

    async def test_only_home_includes_nested_floorplan_sensors(self):
        plan = {
            "type": "custom:fp2-floorplan-card-v2",
            "floorplan": {
                "type": "picture-elements",
                "elements": [{"type": "state-label", "entity": TEMP}],
            },
        }
        self.s.source.config["views"] = [
            {"title": "Home", "cards": [plan]},
            {"title": "Temperature", "cards": [{"type": "tile", "entity": TEMP}]},
            {"title": "Power", "cards": [{"type": "tile", "entity": LAMP}]},
            {"title": "Presence", "cards": [{"type": "tile", "entity": HIDDEN}]},
        ]
        preview = await self.s.admin({"op": "preview", "board": "house"})
        item = next(i for i in preview["items"] if i["entity"] == TEMP)
        self.assertEqual(item["tabs"], ["title:Home", "title:Temperature"])
        data = account()
        grant = data["grants"]["house"]
        grant.update(tabs=["title:Home"], entities=[TEMP], fp2=True)
        with self.assertRaises(Denied):
            await self.s.admin(data)
        grant.pop("whole")
        await self.setup_guest(grants=data["grants"])
        for op in ("open", "update"):
            result = await self.call(op)
            self.assertEqual(set(result["states"]), {TEMP})
            self.assertNotIn(HIDDEN, str(result))
            self.assertNotIn(LAMP, str(result))
        self.assertEqual(
            (await self.call("open"))["config"]["views"],
            [{"title": "Home", "cards": [plan]}],
        )

    async def test_native_config_and_states(self):
        await self.setup_guest()
        data = await self.call("open")
        self.assertEqual(data["config"], self.s.source.config)
        self.assertEqual(set(data["states"]), {LAMP, TEMP})
        # Right after a restart, an approved entity may not have a state yet.
        lamp = self.s.source.states.pop(LAMP)
        data = await self.call("open")
        self.assertEqual(set(data["states"]), {TEMP})
        self.assertEqual(data["entities"], [TEMP, LAMP])
        self.s.source.states[LAMP] = lamp
        self.assertEqual(set((await self.call("update"))["states"]), {LAMP, TEMP})
        self.assertNotIn("never-export", str(data))
        with self.assertRaises(Denied):
            await self.call("control", domain="light", service="toggle", entity=LAMP)
        del self.s.accounts["gast"]["grants"]["house"]["native"]
        with self.assertRaises(Denied):
            await self.call("open")

    async def test_update_tracks_configuration_and_states(self):
        await self.setup_guest()
        original = await self.call("open")
        self.s.source.states[TEMP].state = "25.1"
        poll = await self.call("update")
        self.assertNotIn("config", poll)
        self.assertEqual(poll["config_id"], original["config_id"])
        self.assertEqual(poll["states"][TEMP]["s"], "25.1")
        self.s.source.config["views"][0]["title"] = "Changed"
        self.assertNotEqual(
            (await self.call("update"))["config_id"], original["config_id"]
        )

    async def test_approved_attributes(self):
        state = self.s.source.states[TEMP]
        state.attributes.update(heat_index=21, access_token="hidden")
        data = account()
        grant = data["grants"]["house"]
        grant["attributes"] = {TEMP: ["access_token"]}
        with self.assertRaises(Denied):
            await self.s.admin(data)
        grant["attributes"] = {TEMP: ["heat_index"]}
        await self.s.admin(data)
        self.token = (await self.call("login", username="gast", password=PASSWORD))[
            "token"
        ]
        fields = (await self.call("open"))["states"][TEMP]["a"]
        self.assertEqual(fields["heat_index"], 21)
        self.assertNotIn("access_token", fields)
        state.attributes["heat_index"] = {"private": "new shape"}
        self.assertNotIn("heat_index", (await self.call("update"))["states"][TEMP]["a"])

    async def test_templates_come_from_the_saved_dashboard(self):
        text = "{{ states('sensor.room') }} for {{ user }}"
        cards = self.s.source.config["views"][0]["sections"][0]["cards"]
        shown = {"type": "markdown", "content": text}
        cards.append(shown)
        cards.append({"type": "custom:x", "entity": LAMP, "tiles": [{"name": text}]})
        plan = {"elements": [{"entity": HIDDEN, "label": "{{ private }}"}]}
        cards.append({"type": "custom:fp2-x", "title": text, "floorplan": plan})
        secret = {"type": "markdown", "content": "{{ secret }}"}
        limited = [{"condition": "user", "users": ["x"]}]
        both = [{"condition": "and", "conditions": limited}]
        cards.append({**secret, "visibility": limited})
        cards.append({**secret, "visibility": both})
        cards.append({"type": "conditional", "conditions": limited, "card": secret})
        hidden = {"type": "markdown", "content": "{{ hidden }}"}
        self.s.source.config["views"][1]["cards"].append(hidden)
        cards.append({"type": "markdown", "content": "Plain { text }"})
        await self.setup_guest()
        result = await self.call("open")
        self.assertEqual((result["templates"], result["rendered"]), ([], {}))
        with self.assertRaises(Denied):
            await self.call("update", revision=result["revision"], templates=[0])
        grant = self.s.accounts["gast"]["grants"]["house"]
        del grant["templates"]
        self.assertEqual((await self.call("open"))["templates"], [])
        grant["templates"] = True
        # Floor plans, cards for others and hidden tabs keep theirs to themselves.
        grant["fp2"] = True
        plans = (await self.call("open"))["templates"]
        grant["fp2"] = False
        result = await self.call("open")
        self.assertEqual(result["templates"], plans)
        self.assertEqual(
            result["templates"],
            [
                {"template": text, "config": shown},
                {"template": text, "config": {"name": text}},
            ],
        )
        self.assertFalse(hasattr(self.s.source, "asked"))

        async def update(*wanted, **changes):
            request = {"revision": result["revision"], "templates": [*wanted]}
            return (await self.call("update", **{**request, **changes}))["rendered"]

        now = time.monotonic()
        with (
            patch("share.service.time.monotonic", side_effect=lambda: now),
            patch.object(
                self.s.sessions, "authorize", return_value=self.s.accounts["gast"]
            ),
        ):
            self.assertEqual(await update(0, 1), dict.fromkeys((0, 1), "21.7 for gast"))
            self.assertEqual(
                self.s.source.asked[0],
                {"config": shown, "user": "gast", "entity": None},
            )
            # Many requests cause little work.
            self.s.source.states[TEMP].state = "25"
            self.assertEqual(await update(0), {0: "21.7 for gast"})
            self.assertEqual(len(self.s.source.asked), 2)
            now += 2
            self.assertEqual(await update(0), {0: "25 for gast"})
            for wanted in ((2,), (-1,), (True,), ("0",), (0,) * 201):
                with self.assertRaises(Denied):
                    await update(*wanted)
            with self.assertRaises(Denied):
                await update(templates="0")
            # An outdated page learns about the change instead of a wrong text.
            self.assertEqual(await update(5, revision="old"), {})

            def slow(text, variables):
                nonlocal now
                now += 0.5
                return "slow"

            self.s.source.render = slow
            now += 2
            self.assertEqual(await update(0), {0: "slow"})
            self.s.source.render = None
            now += 24
            self.assertEqual(await update(0), {0: "slow"})

    async def test_history_is_optional_and_scoped(self):
        await self.setup_guest()
        with self.assertRaises(Denied):
            await self.call("history", entities=[TEMP])
        self.s.accounts["gast"]["grants"]["house"]["history"] = True
        data = await self.call("history", entities=[TEMP])
        self.assertEqual(list(data["states"]), [TEMP])
        for invalid in [[], [HIDDEN], [TEMP, HIDDEN]]:
            with self.assertRaises(Denied):
                await self.call("history", entities=invalid)

    async def test_statistics_are_optional_and_scoped(self):
        await self.setup_guest()
        grant = self.s.accounts["gast"]["grants"]["house"]
        self.assertFalse((await self.call("open"))["statistics"])
        with self.assertRaises(Denied):
            await self.call("statistics", entities=[TEMP])
        # Shares saved before this right existed stay closed.
        del grant["statistics"]
        with self.assertRaises(Denied):
            await self.call("statistics", entities=[TEMP])
        grant["statistics"] = True
        self.assertTrue((await self.call("open"))["statistics"])
        data = await self.call("statistics", entities=[TEMP])
        self.assertEqual(list(data["result"]), [TEMP])
        for invalid in (None, TEMP, [], [None], [HIDDEN], [TEMP, HIDDEN], [TEMP] * 5):
            with self.subTest(invalid=invalid), self.assertRaises(Denied):
                await self.call("statistics", entities=invalid)
        with self.assertRaises(Denied):
            await self.call("statistics", entities=[TEMP], board="other")
        self.s.source.config["views"][0]["sections"][0]["cards"].pop(0)
        with self.assertRaises(Denied):
            await self.call("statistics", entities=[TEMP])

    async def test_calendar_is_optional_and_scoped(self):
        source = self.s.source
        for eid in ("calendar.waste", "calendar.private"):
            source.states[eid] = source.states[TEMP]
            source.config["views"][0]["sections"][0]["cards"].append(
                {"type": "calendar", "entities": [eid]}
            )
        await self.setup_guest()
        grant = self.s.accounts["gast"]["grants"]["house"]
        grant["entities"].append("calendar.waste")
        first, last = "2026-12-01T00:00:00.000Z", "2027-01-05T00:00:00+01:00"
        request = {"entity": "calendar.waste", "start": first, "end": last}
        for right in (False, None):
            grant["calendar"] = right
            with self.assertRaises(Denied):
                await self.call("calendar", **request)
        grant["calendar"] = True
        events = (await self.call("calendar", **request))["events"]
        day = {"summary": "Müll", "start": "2026-12-01", "end": "2026-12-01"}
        self.assertEqual(events[0], day)
        self.assertEqual(set(events[1]), {"start", "end"})
        grant["details"] = True
        events = (await self.call("calendar", **request))["events"]
        self.assertEqual(events[0], {**day, "description": "secret"})
        late = {"start": "9999-12-30T00:00:00Z", "end": "9999-12-31T00:00:00Z"}
        self.assertTrue(await self.call("calendar", **{**request, **late}))
        for invalid in (
            {"entity": "calendar.private"},
            {"entity": TEMP},
            {"start": last, "end": first},
            {"start": "2026-10-01T00:00:00Z"},
            {"start": "0001-01-01T00:00:00Z"},
            {"start": "2026-12-01T00:00:00"},
            {"start": "December"},
            {"end": None},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(Denied):
                await self.call("calendar", **{**request, **invalid})

    async def test_long_reads_keep_other_guests_responsive(self):
        await self.setup_guest()
        self.s.accounts["gast"]["grants"]["house"]["statistics"] = True
        started, finish = 0, asyncio.Event()

        async def slow(entities, request):
            nonlocal started
            started += 1
            await finish.wait()
            return {}

        async def settle():
            async with asyncio.timeout(2):
                self.assertIn(TEMP, (await self.call("update"))["states"])
            await asyncio.sleep(0.05)

        def read():
            return asyncio.create_task(self.call("statistics", entities=[TEMP]))

        self.s.source.statistics = slow
        reads = [read() for _ in range(3)]
        await settle()
        self.assertEqual(started, 2)
        # Hanging up does not stop a database read, so it does not make room either.
        for task in reads[:2]:
            task.cancel()
        reads.append(read())
        await settle()
        self.assertEqual(started, 2)
        await self.call("logout")
        finish.set()
        for task in reads[2:]:
            with self.assertRaises(Denied):
                await task
        # Reads that were still waiting never reach the database.
        self.assertEqual(started, 2)

    async def test_every_guest_gets_a_turn_at_the_database(self):
        tokens = []
        for name in ("gast", "other"):
            await self.s.admin(account(username=name))
            self.s.accounts[name]["grants"]["house"]["history"] = True
            data = {"op": "login", "username": name, "password": PASSWORD}
            tokens.append((await self.s.guest(data, "", name))["token"])
        started = []

        async def slow(entities):
            started.append(entities)
            await asyncio.sleep(0.02)
            return {}

        self.s.source.history = slow

        def read(token):
            request = {"op": "history", "board": "house", "entities": [TEMP]}
            return asyncio.create_task(self.s.guest(request, token, "127.0.0.1"))

        many = [read(tokens[0]) for _ in range(20)]
        await asyncio.sleep(0.01)
        self.assertEqual(len(started), 2)
        await read(tokens[1])
        self.assertLess(len(started), 8)
        await asyncio.gather(*many)
        self.assertEqual(len(started), 21)

    async def test_slow_devices_keep_other_guests_responsive(self):
        await self.setup_guest()
        source = self.s.source
        source.states["weather.home"] = source.states[TEMP]
        source.config["views"][0]["sections"][0]["cards"].append(
            {"type": "weather-forecast", "entity": "weather.home"}
        )
        grant = self.s.accounts["gast"]["grants"]["house"]
        grant.update(control=True, history=True)
        grant["entities"].append("weather.home")
        started, finish = [], asyncio.Event()

        async def slow(*args):
            started.append(args)
            await finish.wait()
            return {}

        source.control = source.history = source.forecast = slow
        light = {"entity": LAMP, "domain": "light", "service": "toggle"}
        waiting = [
            asyncio.create_task(call)
            for call in (
                self.call("control", **light),
                self.call("history", entities=[TEMP]),
                self.call("forecast", entity="weather.home", kind="daily"),
            )
        ]
        async with asyncio.timeout(2):
            while len(started) < 3:
                await asyncio.sleep(0.01)
            self.assertIn(TEMP, (await self.call("update"))["states"])
        finish.set()
        control, history, forecast = await asyncio.gather(*waiting)
        self.assertEqual((control, history), ({}, {"states": {}}))
        self.assertEqual(forecast, {"type": "daily", "forecast": {}})
        for invalid in ({"entity": TEMP}, {"entity": LAMP}, {"kind": "yearly"}):
            with self.assertRaises(Denied):
                await self.call(
                    "forecast", **{"entity": "weather.home", "kind": "daily", **invalid}
                )

    async def test_constrained_control(self):
        await self.setup_guest()
        self.s.accounts["gast"]["grants"]["house"]["control"] = True
        await self.call(
            "control",
            entity=LAMP,
            domain="light",
            service="turn_on",
            data={"brightness": 123},
        )
        self.assertEqual(
            self.s.source.called,
            ("light", "turn_on", {"entity_id": LAMP, "brightness": 123}),
        )
        for invalid in [{"entity_id": HIDDEN}, {"area_id": "all"}, {"brightness": 900}]:
            with self.assertRaises(Denied):
                await self.call(
                    "control",
                    entity=LAMP,
                    domain="light",
                    service="turn_on",
                    data=invalid,
                )
        with self.assertRaises(Denied):
            await self.call("control", entity=HIDDEN, domain="light", service="turn_on")

    async def test_single_devices_can_be_controlled(self):
        source = self.s.source
        source.states["lock.door"] = SimpleNamespace(
            **{**vars(source.states[LAMP]), "entity_id": "lock.door"}
        )
        source.states["lock.door"].attributes = {"code_format": "number", "x": 1}
        source.config["views"][0]["cards"] = [{"type": "tile", "entity": "lock.door"}]
        preview = await self.s.admin({"op": "preview", "board": "house"})
        kinds = {item["entity"]: item["control"] for item in preview["items"]}
        self.assertEqual(kinds.pop(HIDDEN), None)
        self.assertEqual(kinds, {TEMP: None, LAMP: "basic", "lock.door": "more"})
        data = account()
        grant = data["grants"]["house"]
        grant["entities"].append("lock.door")
        for invalid in ([HIDDEN], [None], "lock.door", {}):
            with self.subTest(invalid=invalid), self.assertRaises(Denied):
                grant["controls"] = invalid
                await self.s.admin(data)
        grant["controls"] = ["lock.door", TEMP]
        await self.setup_guest(grants=data["grants"])
        stored = self.s.accounts["gast"]["grants"]["house"]

        async def controls(entity, service, **values):
            request = {"domain": entity.split(".")[0], "service": service}
            try:
                await self.call("control", entity=entity, data=values, **request)
            except Denied as error:
                return error.status
            self.assertEqual(source.called[2], {"entity_id": entity, **values})
            return 200

        self.assertEqual((await self.call("open"))["controls"], [])
        self.assertEqual(await controls("lock.door", "unlock"), 403)
        stored["control"] = True
        result = await self.call("open")
        self.assertEqual(result["controls"], ["lock.door"])
        lock = source.states.pop("lock.door")
        self.assertEqual((await self.call("open"))["controls"], ["lock.door"])
        self.assertEqual(await controls("lock.door", "unlock"), 403)
        source.states["lock.door"] = lock
        # A device that may be controlled also tells what its controls need.
        self.assertEqual(result["states"]["lock.door"]["a"], {"code_format": "number"})
        self.assertEqual(await controls("lock.door", "unlock", code="1234"), 200)
        self.assertEqual(await controls("lock.door", "unlock", code="1 or 1"), 400)
        self.assertEqual(await controls(LAMP, "toggle"), 403)
        self.assertEqual(await controls(TEMP, "turn_on"), 403)
        self.assertEqual(await controls(HIDDEN, "turn_on"), 403)
        # Shares from before this choice neither lose nor gain anything.
        for old in (
            lambda: stored.update(controls=None),
            lambda: stored.pop("controls"),
        ):
            old()
            source.states[LAMP].attributes["direction"] = "forward"
            result = await self.call("open")
            self.assertEqual(result["controls"], [LAMP])
            self.assertNotIn("direction", result["states"][LAMP]["a"])
            self.assertEqual(result["states"]["lock.door"]["a"], {})
            self.assertEqual(await controls(LAMP, "toggle"), 200)
            self.assertEqual(await controls(LAMP, "turn_on", rgb_color=[1, 2, 3]), 400)
            self.assertEqual(await controls("lock.door", "unlock"), 403)

    async def test_approved_actions_run_exactly_as_saved(self):
        door = {
            "type": "button",
            "name": "Open door",
            "tap_action": {
                "action": "perform-action",
                "perform_action": "door.open",
                "data": {"channel": 1, "force": 1.0},
                "target": {"entity_id": "lock.house"},
            },
        }
        old = {
            "type": "entities",
            "title": "Scenes",
            "entities": [
                {
                    "type": "call-service",
                    "service": "scene.turn_on",
                    "service_data": {"entity_id": "scene.evening"},
                }
            ],
        }
        limited = {**door, "visibility": [{"condition": "user", "users": ["x"]}]}
        limited["tap_action"] = {"action": "call-service", "service": "secret.run"}
        # YAML allows names that are no text, and cards have settings of their own.
        odd = {"type": "custom:x", "visibility": True}
        odd["tap_action"] = {**old["entities"][0], "action": "call-service"}
        odd["tap_action"]["service_data"] = {1: "a", "b": 2}
        odd["holidays"] = {NOW.date(): "Christmas"}
        views = self.s.source.config["views"]
        views[0]["cards"] = [door, old, limited, odd, door]
        views.append({"title": "Extra", "path": "extra", "cards": [door]})
        views[1]["cards"].append({"hold_action": {**limited["tap_action"]}})
        offered = (await self.s.admin({"op": "preview", "board": "house"}))["actions"]
        self.assertEqual(
            [(a["label"], a["service"], a["whole"]) for a in offered],
            [
                ("Open door", "door.open", True),
                ("Scenes", "scene.turn_on", True),
                ("", "secret.run", False),
            ],
        )
        self.assertEqual(offered[0]["tabs"], ["title:Wohnbereich", "path:extra"])
        self.assertEqual(offered[2]["tabs"], ["title:Privat"])
        wanted = {"channel": 1, "force": 1.0, "entity_id": "lock.house"}
        self.assertEqual(offered[0]["data"], wanted)
        door_id, scene_id, secret_id = (action["id"] for action in offered)
        data = account()
        grant = data["grants"]["house"]
        for invalid in ([secret_id], ["x"], [door_id] * 2, [None], door_id, None):
            grant["actions"] = invalid
            with self.subTest(invalid=invalid), self.assertRaises(Denied):
                await self.s.admin(data)
        grant["actions"] = [door_id]
        await self.setup_guest(grants=data["grants"])
        shown = (await self.call("open"))["actions"]
        self.assertEqual([action["id"] for action in shown], [door_id])
        await self.call("action", id=door_id, data={"channel": 2}, service="lock.lock")
        self.assertEqual(self.s.source.called, ("door", "open", wanted))
        del self.s.source.called
        for invalid in (scene_id, secret_id, "", None, [door_id]):
            with self.subTest(invalid=invalid), self.assertRaises(Denied):
                await self.call("action", id=invalid)
        with self.assertRaises(Denied):
            await self.call("control", domain="light", service="toggle", entity=LAMP)
        # An edited action needs a new approval.
        door["tap_action"]["data"]["channel"] = 2
        self.assertEqual((await self.call("open"))["actions"], [])
        with self.assertRaises(Denied) as error:
            await self.call("action", id=door_id)
        self.assertEqual(error.exception.status, 409)
        stored = self.s.accounts["gast"]["grants"]["house"]
        door["tap_action"]["data"]["channel"] = 1
        del stored["actions"]
        self.assertEqual((await self.call("open"))["actions"], [])
        with self.assertRaises(Denied):
            await self.call("action", id=door_id)
        self.assertFalse(hasattr(self.s.source, "called"))

    async def test_shares_that_need_another_look(self):
        changes = []
        self.s.changed = lambda: changes.append(1)
        view = self.s.source.config["views"][0]
        card = {"action": "perform-action", "perform_action": "door.open"}
        view["cards"] = [{"type": "button", "tap_action": card}]
        offered = (await self.s.admin({"op": "preview", "board": "house"}))["actions"]
        data = account()
        grant = data["grants"]["house"]
        grant.pop("whole")
        grant.update(tabs=["title:Wohnbereich"], actions=[offered[0]["id"]])
        await self.setup_guest(grants=data["grants"])
        self.assertEqual(len(changes), 1)

        async def problems():
            found = await self.s.problems()
            shares.update(share for _, share, *_ in found)
            return [(reason, *names) for reason, _, *names in found]

        shares = set()
        self.assertEqual(await problems(), [])
        card["data"] = {"channel": 1}
        want = ("gast", "Wohnung")
        self.assertEqual(await problems(), [("invalid_actions", *want)])
        view["title"] = "Renamed"
        self.assertEqual(await problems(), [("invalid_tabs", *want)])
        load, self.s.source.load = self.s.source.load, None
        self.assertEqual(await problems(), [("config_missing", *want)])
        self.s.source.load = load
        self.s.source.catalog = dict
        self.assertEqual(await problems(), [("board_missing", "gast", "house")])
        # The notice keeps its identity, which names nobody.
        self.assertEqual(len(shares), 1)
        self.assertRegex(*shares, "^[0-9a-f]{16}$")
        # A disabled account waits for nobody.
        await self.s.commit("gast", {**self.s.accounts["gast"], "active": False})
        self.assertEqual((await problems(), len(changes)), ([], 2))

    async def test_original_limited_change(self):
        await self.setup_guest("original")
        for idx, name in [(1, "Test"), (0, "<img>")]:
            with self.assertRaises(Denied):
                await self.call("rename", index=idx, name=name, label="")
        await self.call("rename", index=0, name="Wintergarten", label="")
        card = self.s.source.config["views"][0]["sections"][0]["cards"][0]
        self.assertEqual(card["name"], "Wintergarten")
        self.assertEqual(card["entity"], TEMP)
        self.assertIn("tap_action", card)
        with self.assertRaises(Denied):
            await self.call("rename", index=0, name="Alt", label="")

    async def test_original_revision_tracks_external_changes(self):
        await self.setup_guest("original")
        self.s.source.config["views"][0]["title"] = "Another editor"
        with self.assertRaises(Denied) as err:
            await self.call("rename", index=0, name="Zimmer", label="")
        self.assertEqual(err.exception.status, 409)
        self.assertNotIn(
            "name", self.s.source.config["views"][0]["sections"][0]["cards"][0]
        )

    async def test_password_change_ends_old_sessions(self):
        await self.setup_guest()
        await self.s.admin(
            account(
                version=self.s.accounts["gast"]["version"],
                password="replacement-fixture-only",
            )
        )
        with self.assertRaises(Denied):
            await self.call("read")
        with self.assertRaises(Denied):
            await self.call("login", username="gast", password=PASSWORD)

    async def test_move_only_selected_neighbors(self):
        cards = self.s.source.config["views"][0]["sections"][0]["cards"]
        cards[1] = {"type": "tile", "entity": LAMP}
        await self.setup_guest("original")
        self.assertEqual((await self.call("read"))["items"][0]["down"], 1)
        with self.assertRaises(Denied):
            await self.call("move", index=0, other=2)
        cards.insert(1, {"type": "heading", "heading": "Header"})
        with self.assertRaises(Denied):
            await self.call("move", index=0, other=1)
        cards.pop(1)
        await self.call("move", index=0, other=1)
        self.assertEqual((await self.call("read"))["items"][0]["index"], 1)
        self.assertEqual(
            self.s.source.config["views"][0]["sections"][0]["cards"][0]["entity"], LAMP
        )

    async def test_disable_and_revoke(self):
        await self.setup_guest()
        a = self.s.accounts["gast"]
        await self.s.admin(
            {"op": "disable", "username": "gast", "version": a["version"]}
        )
        with self.assertRaises(Denied):
            await self.call("read")
        with self.assertRaises(Denied):
            await self.call("login", username="gast", password=PASSWORD)

    async def test_expiry(self):
        await self.setup_guest(minutes=1)
        with (
            patch("share.access.time.monotonic", return_value=float("inf")),
            self.assertRaises(Denied),
        ):
            await self.call("read")

    async def test_schedule_enforced_mid_session(self):
        await self.setup_guest(start="14:00", end="14:01")
        self.s.now = lambda: NOW + timedelta(minutes=1)
        with self.assertRaises(Denied):
            await self.call("read")

    async def test_permanent_session_still_respects_schedule(self):
        await self.setup_guest(permanent=True, minutes=1, start="14:00", end="14:02")
        with patch("share.access.time.monotonic", return_value=float("inf")):
            await self.call("read")
        self.s.now = lambda: NOW + timedelta(minutes=2)
        with self.assertRaises(Denied):
            await self.call("read")

    async def test_right_validation(self):
        for right in (
            "control",
            "history",
            "statistics",
            "camera",
            "templates",
            "calendar",
        ):
            for value in (None, 1, "true"):
                data = account()
                data["grants"]["house"][right] = value
                with self.subTest(right, value=value), self.assertRaises(Denied):
                    await self.s.admin(data)

    async def test_grant_validation(self):
        for entity in (HIDDEN, "unknown.invalid"):
            data = account()
            data["grants"]["house"]["entities"] = [entity]
            with self.assertRaises(Denied):
                await self.s.admin(data)

    async def test_throttle(self):
        for i in range(6):
            self.s.sessions.throttle("client")
        with self.assertRaises(Denied) as err:
            self.s.sessions.throttle("client")
        self.assertEqual(err.exception.status, 429)

    async def test_http(self):
        await self.setup_guest()
        async with TestClient(TestServer(app(self.s))) as c:
            r = await c.post(BASE + "/admin", json={"op": "list"})
            self.assertEqual(r.status, 403)
            r = await c.post(BASE + "/session", json={"op": "list"})
            self.assertEqual(r.status, 403)
            r = await c.post(
                BASE + "/session",
                json={"op": "read", "board": "house"},
                headers={"X-Guest-Session": self.token},
            )
            self.assertEqual(r.status, 200)
            self.assertEqual(r.headers["Cache-Control"], "no-store")
            self.assertEqual(r.headers["Content-Encoding"], "deflate")
            self.assertTrue((await r.json())["items"])
            r = await c.post(BASE + "/session", data="not json")
            self.assertEqual(r.status, 415)
