import asyncio
import logging
import unittest
from datetime import timedelta
from unittest.mock import patch

from aiohttp.test_utils import TestClient, TestServer
from support import BASE, LAMP, NOW, PASSWORD, TEMP, account, app, fixture

from share.access import Denied, fingerprint, network
from share.http_api import COOKIE

STRANGER = "203.0.113.9"


class SignInTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.s = fixture()

    async def save(self, name="gast", **changes):
        version = self.s.accounts.get(name, {}).get("version")
        await self.s.admin(account(username=name, version=version, **changes))
        return self.s.accounts[name].get("key")

    async def sign_in(self, name="gast", remote=STRANGER, password=PASSWORD, **link):
        data = {"op": "login", "username": name, "password": password, **link}
        return (await self.s.guest(data, "", remote))["token"]

    async def refused(self, message="login_failed", status=403, **data):
        with self.assertRaises(Denied) as error:
            await self.sign_in(**data)
        self.assertEqual(
            (str(error.exception), error.exception.status), (message, status)
        )

    async def test_personal_link_is_required(self):
        key = await self.save(personal=True)
        self.assertRegex(key, "^[0-9a-f]{32}$")
        for link in ({}, {"key": ""}, {"key": "0" * 32}, {"key": key[:-1]}):
            with self.subTest(link=link):
                await self.refused(**link)
        await self.refused(key=key, password="wrong password")
        token = await self.sign_in(key=key)
        data = await self.s.guest({"op": "open", "board": "house"}, token, STRANGER)
        self.assertIn(TEMP, data["states"])
        self.assertNotIn(key, str(data))
        with self.assertRaises(Denied):
            await self.save(personal="yes")

    async def test_strangers_cause_no_work_and_learn_nothing(self):
        await self.save(personal=True)
        hashed = []

        async def count(*args):
            hashed.append(args)

        self.s.hash = count
        for name in ("gast", "nobody"):
            for _ in range(60):
                await self.refused(name=name)
        self.assertEqual(hashed, [])

    async def test_strangers_cannot_lock_out_a_personal_link(self):
        key = await self.save(personal=True)
        await self.save("open")
        # An account without a link keeps the shared limits. An unknown name and one
        # that needs its link get the same answers.
        for name in ("gast", "nobody", "gast", "nobody", "gast", "nobody"):
            await self.refused(name=name)
        for name in ("gast", "nobody", "open"):
            await self.refused("too_many", 429, name=name)
        self.assertTrue(await self.sign_in(key=key))

    async def test_strangers_keep_nobody_waiting(self):
        self.key = await self.save(personal=True)
        await self.save("open")
        token = await self.sign_in(key=self.key)
        executor, checked, finish = self.s.executor, [], asyncio.Event()

        async def slow(work, password, *args):
            checked.append(password)
            if password == "wrong password":
                await finish.wait()
            return await executor(work, password, *args)

        self.s.executor = slow
        refused = [
            asyncio.create_task(self.refused(name=name, password="wrong password"))
            for name in ("open", "gast", "nobody")
        ]
        async with asyncio.timeout(5):
            while not checked:
                await asyncio.sleep(0.01)
            # Neither guests with their link nor the owner stand in line behind them.
            self.assertTrue(await self.sign_in(key=self.key))
            await self.save("another")
            # An account that changes meanwhile looks like an unknown name.
            await self.save("open")
        self.assertEqual(checked.count("wrong password"), 1)
        # A guest is not held up while the owner waits for a new password.
        saving = asyncio.create_task(self.save("last", password="wrong password"))
        await asyncio.sleep(0.05)
        async with asyncio.timeout(2):
            await self.s.guest({"op": "update", "board": "house"}, token, STRANGER)
        self.assertFalse(saving.done())
        finish.set()
        await asyncio.gather(*refused, saving)

    async def test_changes_outlive_the_browser(self):
        await self.save()
        saving, finish = asyncio.Event(), asyncio.Event()

        async def slow(accounts):
            saving.set()
            await finish.wait()

        self.s.store.async_save = slow
        version = self.s.accounts["gast"]["version"]
        change = {"op": "disable", "username": "gast", "version": version}
        async with TestClient(TestServer(app(self.s, admin=True))) as client:
            with self.assertNoLogs():
                # The second one fails when nobody is left to hear about it.
                hung_up = [
                    asyncio.create_task(client.post(BASE + "/admin", json=change))
                    for _ in range(2)
                ]
                await saving.wait()
                await asyncio.sleep(0.05)
                for task in hung_up:
                    task.cancel()
                await asyncio.sleep(0.05)
                finish.set()
                await asyncio.sleep(0.05)
        self.assertFalse(self.s.accounts["gast"]["active"])

    async def test_damaged_upload_gets_an_answer(self):
        # The web server writes about the damage as well.
        logging.disable()
        self.addCleanup(logging.disable, logging.NOTSET)
        headers = {"Content-Type": "application/json", "Content-Encoding": "gzip"}
        async with TestClient(TestServer(app(self.s))) as client:
            url = BASE + "/session"
            async with client.post(url, data=b"no gzip", headers=headers) as response:
                self.assertEqual(response.status, 400)

    async def test_attempts_through_a_link_are_limited(self):
        key = await self.save(personal=True)
        for _ in range(10):
            await self.refused(key=key, password="wrong password")
        await self.refused("too_many", 429, key=key)
        # Another account goes on.
        other = await self.save("other", personal=True)
        self.assertTrue(await self.sign_in("other", key=other))

    async def test_new_link_replaces_the_old_one(self):
        old = await self.save(personal=True)
        token = await self.sign_in(key=old)
        # Other changes keep the link that guests already have.
        self.assertEqual(await self.save(personal=True, minutes=20), old)
        with self.assertRaises(Denied):
            await self.s.guest({"op": "list"}, token, STRANGER)
        token = await self.sign_in(key=old)
        version = self.s.accounts["gast"]["version"]
        request = {"op": "renew_link", "username": "gast", "version": version}
        await self.s.admin(request)
        with self.assertRaises(Denied):
            await self.s.guest({"op": "list"}, token, STRANGER)
        await self.refused(key=old)
        users = (await self.s.admin({"op": "list"}))["users"]
        self.assertNotEqual(users[0]["key"], old)
        self.assertTrue(await self.sign_in(key=users[0]["key"]))
        with self.assertRaises(Denied):
            await self.s.admin(request)
        self.assertIsNone(await self.save(personal=False))
        self.assertTrue(await self.sign_in())

    async def test_disabled_accounts_give_strangers_nothing_to_guess(self):
        await self.save(active=False)
        self.s.hash = None
        await self.refused()

    async def test_sessions_of_an_account_are_limited(self):
        key = await self.save(personal=True, permanent=True)
        other = await self.sign_in("other", key=await self.save("other", personal=True))
        with patch.object(self.s.sessions, "throttle"):
            tokens = [await self.sign_in(key=key) for _ in range(22)]

        async def works(token):
            try:
                return bool(await self.s.guest({"op": "list"}, token, STRANGER))
            except Denied:
                return False

        self.assertEqual(
            [await works(token) for token in tokens], [False] * 2 + [True] * 20
        )
        self.assertTrue(await works(other))

    async def test_owner_sees_who_signed_in(self):
        key = await self.save(personal=True)

        async def overview():
            users = (await self.s.admin({"op": "list"}))["users"]
            return [users[0][name] for name in ("signed_in", "latest", "failures")]

        self.assertEqual(await overview(), [0, None, 0])
        tokens = [await self.sign_in(key=key) for _ in range(2)]
        self.assertEqual(self.s.source.events, [("sign_in", {"username": "gast"})] * 2)
        await self.s.guest({"op": "logout"}, tokens[0], STRANGER)
        self.assertEqual(await overview(), [1, NOW.isoformat(), 0])
        with patch.object(self.s.sessions, "throttle"):
            for _ in range(9):
                await self.refused(key=key, password="wrong password")
            await self.refused()
            await self.refused(name="nobody")
            self.assertFalse(hasattr(self.s.source, "warnings"))
            for _ in range(2):
                await self.refused(key=key, password="wrong password")
        self.assertEqual(self.s.source.warnings, ["gast"])
        self.assertEqual(await overview(), [1, NOW.isoformat(), 11])
        self.assertEqual(len(self.s.source.events), 2)
        version = self.s.accounts["gast"]["version"]
        request = {"username": "gast", "version": version}
        await self.s.admin({"op": "sign_out", **request})
        self.assertEqual((await overview())[0], 0)
        with self.assertRaises(Denied):
            await self.s.guest({"op": "list"}, tokens[1], STRANGER)
        # The account itself stays as it is.
        self.assertTrue(await self.sign_in(key=key))
        request["version"] = self.s.accounts["gast"]["version"]
        await self.s.admin({"op": "delete", **request})
        await self.save(personal=True)
        self.assertEqual(await overview(), [0, None, 0])

    async def remember(self, **changes):
        """Let the account remember devices and sign in one."""
        self.key = await self.save(personal=True, remember=True, **changes)
        return await self.device()

    async def device(self):
        data = {"username": "gast", "password": PASSWORD, "key": self.key}
        answer = await self.s.guest(
            {"op": "login", "remember": True, **data}, "", STRANGER
        )
        self.assertTrue(await self.s.guest({"op": "list"}, answer["token"], STRANGER))
        return answer["device"]

    async def resumes(self, device, **data):
        try:
            answer = await self.s.guest({"op": "resume", **data}, "", STRANGER, device)
        except Denied as error:
            self.assertIn(str(error), ("expired", "login_failed"))
            return False
        self.assertEqual((answer["device"], answer["username"]), (device, "gast"))
        self.assertTrue(await self.s.guest({"op": "list"}, answer["token"], STRANGER))
        return True

    async def test_device_stays_signed_in(self):
        device = await self.remember(minutes=1)
        self.assertNotIn(device, str(self.s.store.data))
        users = (await self.s.admin({"op": "list"}))["users"]
        self.assertEqual(users[0]["remembered"], 1)
        self.assertNotIn("devices", users[0])
        # The key of the device survives a restart, sessions do not.
        self.s.sessions.tokens.clear()
        self.assertTrue(await self.resumes(device))
        self.assertTrue(await self.resumes(device, username="gast"))
        self.assertFalse(await self.resumes(device, username="other"))
        for wrong in ("", device[:-1], fingerprint(device), "\udcff"):
            self.assertFalse(await self.resumes(wrong))
        # Changed rights apply without a new password.
        await self.save(personal=True, remember=True, password="", minutes=20)
        self.assertTrue(await self.resumes(device))

    async def test_owner_ends_remembered_devices(self):
        async def act(op):
            version = self.s.accounts["gast"]["version"]
            await self.s.admin({"op": op, "username": "gast", "version": version})

        same = {"personal": True, "remember": True, "password": ""}
        for change in (
            lambda: act("sign_out"),
            lambda: act("renew_link"),
            lambda: act("disable"),
            lambda: self.save(personal=True, remember=True),
            lambda: self.save(personal=False, remember=True, password=""),
            lambda: self.save(personal=True, remember=False, password=""),
            lambda: self.save(**same, active=False),
        ):
            device = await self.remember()
            await self.save(**same)
            self.assertTrue(await self.resumes(device))
            await change()
            self.assertFalse(await self.resumes(device))
            # Undoing the change does not bring the device back.
            await self.save(**same)
            self.assertFalse(await self.resumes(device))

    async def test_devices_are_only_remembered_with_both_consents(self):
        key = await self.save(personal=True)
        data = {"op": "login", "username": "gast", "password": PASSWORD, "key": key}
        answer = await self.s.guest({**data, "remember": True}, "", STRANGER)
        self.assertEqual(list(answer), ["token"])
        await self.save(personal=True, remember=True)
        for value in (False, None, "true"):
            answer = await self.s.guest({**data, "remember": value}, "", STRANGER)
            self.assertEqual(list(answer), ["token"])
        for value in (None, 1, "true"):
            with self.assertRaises(Denied):
                await self.save(remember=value)

    async def test_remembered_devices_end_by_time_number_and_choice(self):
        first = await self.remember(start="08:00", end="20:00")
        with patch.object(self.s.sessions, "throttle"):
            others = [await self.device() for _ in range(10)]
        # Ten devices per account. The one that was not used for longest makes room.
        self.assertFalse(await self.resumes(first))
        self.assertTrue(await self.resumes(others[0]))
        self.s.now = lambda: NOW.replace(hour=21)
        self.assertFalse(await self.resumes(others[0]))
        self.s.now = lambda: NOW + timedelta(days=60)
        self.assertTrue(await self.resumes(others[0]))
        self.s.now = lambda: NOW + timedelta(days=100)
        self.assertTrue(await self.resumes(others[0]))
        self.assertFalse(await self.resumes(others[1]))
        logout = {"op": "logout"}
        self.assertEqual(await self.s.guest(logout, "", STRANGER, others[0]), {})
        self.assertTrue(await self.resumes(others[0]))
        # A visitor who signs out does not sign out the owner of the device.
        await self.save("visitor")
        with patch.object(self.s.sessions, "throttle"):
            token = await self.sign_in("visitor")
        answer = await self.s.guest(
            {**logout, "forget": True}, token, STRANGER, others[0]
        )
        self.assertEqual(answer, {})
        self.assertTrue(await self.resumes(others[0]))
        answer = await self.s.guest({**logout, "forget": True}, "", STRANGER, others[0])
        self.assertEqual(answer, {"device": ""})
        self.assertFalse(await self.resumes(others[0]))

    async def test_key_of_a_device_stays_away_from_scripts(self):
        self.key = await self.save(personal=True, remember=True)
        data = {"username": "gast", "password": PASSWORD, "key": self.key}
        async with TestClient(TestServer(app(self.s))) as client:

            async def post(origin="https://home.example.org", **request):
                response = await client.post(
                    BASE + "/session", json=request, headers={"Origin": origin}
                )
                return response, await response.json()

            response, body = await post(op="login", remember=True, **data)
            self.assertEqual(list(body), ["token"])
            cookie = response.headers["Set-Cookie"]
            for part in (
                "HttpOnly",
                "SameSite=Strict",
                "Secure",
                f"Path={BASE}/session",
            ):
                self.assertIn(part, cookie)
            device = response.cookies[COOKIE].value
            for origin, secure in (("http://192.0.2.1", False), ("https://x", True)):
                response = await client.post(
                    BASE + "/session",
                    json={"op": "resume"},
                    headers={"Origin": origin, "Cookie": f"{COOKIE}={device}"},
                )
                self.assertEqual(list(await response.json()), ["token", "username"])
                self.assertEqual("Secure" in response.headers["Set-Cookie"], secure)
                self.assertIn("Max-Age=7776000", response.headers["Set-Cookie"])
            response = await client.post(
                BASE + "/session",
                json={"op": "logout", "forget": True},
                headers={"Cookie": f"{COOKIE}={device}"},
            )
            self.assertEqual(await response.json(), {})
            self.assertIn("Max-Age=0", response.headers["Set-Cookie"])
            response = await client.post(
                BASE + "/session",
                json={"op": "resume"},
                headers={"Cookie": f"{COOKIE}={device}"},
            )
            self.assertEqual(response.status, 403)
            self.assertNotIn("Set-Cookie", response.headers)

    async def test_right_password_outside_the_window_is_no_guess(self):
        await self.save(first="2030-01-01")
        await self.refused()
        self.assertEqual(self.s.sessions.failures("gast"), 0)

    async def test_floods_end_at_a_limit(self):
        await self.save()
        grant = self.s.accounts["gast"]["grants"]["house"]
        grant["control"] = True
        token = await self.sign_in()
        now = 1000.0

        async def call(**data):
            await self.s.guest({"board": "house", **data}, token, STRANGER)

        async def count(limit, **data):
            for _ in range(limit):
                await call(**data)
            with self.assertRaises(Denied) as error:
                await call(**data)
            self.assertEqual(error.exception.status, 429)

        light = {"op": "control", "entity": LAMP, "domain": "light"}
        with (
            patch("share.access.time.monotonic", side_effect=lambda: now),
            patch.object(
                self.s.sessions, "authorize", return_value=self.s.accounts["gast"]
            ),
        ):
            await count(20, **light, service="toggle")
            # Reading goes on. Invalid actions do not count against valid ones.
            await call(op="update")
            now += 4
            for _ in range(5):
                with self.assertRaises(Denied) as error:
                    await call(**light, service="explode")
                self.assertEqual(error.exception.status, 403)
            await count(2, **light, service="toggle")
            now += 3600
            await count(300, op="list")
            now += 1
            await count(10, op="list")

    def test_ipv6_connection_counts_once(self):
        self.assertEqual(network("2001:db8::1"), network("2001:db8::ffff:1"))
        self.assertNotEqual(network("2001:db8::1"), network("2001:db8:0:1::1"))
        self.assertEqual(network("::ffff:192.0.2.1"), "192.0.2.1")
        for remote, want in (("192.0.2.1", "192.0.2.1"), (None, "unknown"), ("x", "x")):
            self.assertEqual(network(remote), want)
        for last in range(6):
            self.s.sessions.throttle(f"2001:db8::{last}")
        with self.assertRaises(Denied):
            self.s.sessions.throttle("2001:db8::ffff")
        self.s.sessions.throttle("2001:db8:0:1::1")


if __name__ == "__main__":
    unittest.main()
