import asyncio
import unittest

from support import PASSWORD, TEMP, account, fixture

from share.access import Denied, network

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
