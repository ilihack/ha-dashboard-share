"""Permissions shared by all transports. No Home Assistant token reaches guests."""

import asyncio
import hmac
import re
import secrets
import time
from collections import defaultdict
from functools import partial

from . import boards, links, native
from .access import (
    Budget,
    Denied,
    Sessions,
    check,
    fingerprint,
    invited,
    password_hash,
    period,
    remembered,
    string,
    validate_rules,
)
from .live import MAX_STREAMS, Live

CAMERA = (
    "camera_info",
    "camera_config",
    "camera_offer",
    "camera_candidate",
    "camera_events",
    "camera_close",
)


class Service:
    def __init__(self, source, store, accounts, now, executor):
        self.source = source
        self.store = store
        self.accounts = accounts
        self.now = now
        self.executor = executor
        self.sessions = Sessions()
        self.live = Live()
        self.revision_key = secrets.token_bytes(32)
        self.lock = asyncio.Lock()
        # One password check at a time. Strangers wait in a queue of their own.
        self.hashing = {trusted: asyncio.Lock() for trusted in (False, True)}
        # History and statistics use two of Core's four database threads. Pictures can
        # start an encoder each and forecasts wait for the internet, so every account
        # loads eight at a time. For the database, it stands in line twice at most.
        self.reads = asyncio.Semaphore(2)
        self.turns = defaultdict(partial(asyncio.Semaphore, 2))
        self.loads = defaultdict(partial(asyncio.Semaphore, 8))
        # Opening a page takes a burst of requests, a script could send them forever.
        # Relays wear out and radio networks stall if someone keeps switching. A script
        # could hold the connection of every live view that it starts.
        self.requests = Budget(300, 10)
        self.changes = Budget(20, 0.5)
        self.starts = Budget(40, 0.2)
        self.rendered = {}
        # Called after every change of an account.
        self.changed = lambda: None
        self.running = True

    async def hash(self, password, salt=None, trusted=False):
        async with self.hashing[trusted]:
            return await self.executor(password_hash, password, salt)

    async def commit(self, user, account, revoke=True):
        check(self.running, "inactive", 503)
        updated = self.accounts.copy()
        if account is None:
            del updated[user]
            self.sessions.latest.pop(user, None)
            self.sessions.wrong.pop(user, None)
        else:
            updated[user] = account
        await self.store.async_save(updated)
        self.accounts = updated
        self.changed()
        if revoke:
            self.revoke(user)

    def revoke(self, user):
        self.sessions.revoke(user)
        self.live.prune(self.sessions.tokens)

    async def admin(self, data):
        op = data.get("op")
        # Supervisor I/O and hashing must never hold the lock shared with guest requests.
        extra = (
            await self.source.app_origins()
            if op in ("list", "origins", "add_origin")
            else ()
        )
        password = string(data.get("password", ""), 256) if op == "save" else ""
        hashed = None
        if len(password.strip()) >= 12:
            hashed = await self.hash(password, trusted=True)
        async with self.lock:
            check(self.running, "inactive", 503)
            if op in ("add_origin", "remove_origin"):
                return links.change_origin(self.source, data, extra)
            if op == "origins":
                return {"origins": links.list_origins(self.source, extra)}
            catalog = self.source.catalog()
            if op == "list":
                return {
                    "boards": catalog,
                    "origins": links.list_origins(self.source, extra),
                    "zone": str(self.now().tzinfo),
                    "users": [
                        {k: v for k, v in a.items() if k not in ("password", "devices")}
                        | self.sessions.overview(name)
                        | {"remembered": len(remembered(a, self.now().date()))}
                        for name, a in self.accounts.items()
                    ],
                }
            if op == "preview":
                key = string(data.get("board"))
                check(key in catalog)
                config = await self.source.load(key)
                whole = boards.references(config)
                tabs = boards.tab_catalog(config) if "strategy" not in config else []
                restricted = boards.guest_cards(config)
                ordinary = boards.references(restricted)
                # Tabs that are hidden from the whole dashboard can be picked by name.
                picked = [config["views"][tab["index"]] for tab in tabs]
                picked = {"views": [boards.unlimited(view) for view in picked]}
                refs = {**boards.references(picked), **whole}
                offered = {
                    action: {**details, "tabs": [], "whole": True}
                    for action, details in boards.actions(restricted).items()
                }
                ordinary_tabs = {eid: [] for eid in refs}
                membership = {eid: [] for eid in refs}
                for tab in tabs:
                    view = config["views"][tab["index"]]
                    tab["hidden"] = view.get("visible", True) is not True
                    view = boards.unlimited(view)
                    safe_view = boards.unlimited(restricted["views"][tab["index"]])
                    tab["fp2"] = safe_view != view
                    for action, details in boards.actions(
                        {"views": [safe_view]}
                    ).items():
                        details |= {"tabs": [], "whole": False}
                        if tab["key"]:
                            offered.setdefault(action, details)["tabs"].append(
                                tab["key"]
                            )
                    for eid in boards.references({"views": [safe_view]}):
                        if eid in ordinary_tabs and tab["key"]:
                            ordinary_tabs[eid].append(tab["key"])
                    for eid in boards.references({"views": [view]}):
                        if eid in membership and tab["key"]:
                            membership[eid].append(tab["key"])
                return {
                    "tabs": tabs,
                    "fp2": restricted != config,
                    "items": [
                        {
                            "entity": eid,
                            "name": boards.display_name(state, ref),
                            "view": ref["view"],
                            "tabs": membership[eid],
                            "whole": eid in whole,
                            "ordinary": eid in ordinary,
                            "ordinary_tabs": ordinary_tabs[eid],
                            "editable": ref["card"] is not None,
                            "attributes": native.selectable(state),
                            "control": native.control_kind(eid),
                        }
                        for eid, ref in refs.items()
                        if (state := self.source.state(eid)) is not None
                    ],
                    "actions": list(offered.values()),
                }
            user = string(data.get("username"))
            existing = self.accounts.get(user)
            if op in ("delete", "disable", "renew_link", "sign_out"):
                check(
                    existing and existing["version"] == data.get("version"),
                    "entry_changed",
                    409,
                )
                change = {
                    "disable": {"active": False},
                    "renew_link": {"key": secrets.token_hex(16)},
                }.get(op, {})
                change |= {"devices": {}, "version": secrets.token_hex(12)}
                await self.commit(
                    user, None if op == "delete" else {**existing, **change}
                )
                return {}
            check(op == "save")
            account = validate_rules(data)
            user = account["username"]
            existing = self.accounts.get(user)
            check(
                data.get("version") == (existing and existing["version"]),
                "user_changed",
                409,
            )
            grants = data.get("grants")
            check(
                isinstance(grants, dict) and 1 <= len(grants) <= 30,
                "choose_dashboard",
            )
            account["grants"] = {}
            for key, grant in grants.items():
                check(key in catalog and isinstance(grant, dict))
                # Saving without an explicit scope must never grant the entire board.
                if "tabs" not in grant:
                    check(grant.get("whole") is True, "invalid_tabs", 409)
                else:
                    check("whole" not in grant, "invalid_tabs", 409)
                config, _ = boards.scoped(await self.source.load(key), grant)
                visible = boards.guest_cards(config, grant.get("fp2") is True)
                refs = boards.references(visible)
                available = {
                    k: v for k, v in refs.items() if self.source.state(k) is not None
                }
                account["grants"][key] = boards.validate_grant(
                    grant, available, catalog[key]["storage"], boards.actions(visible)
                )
                if "tabs" in grant:
                    account["grants"][key]["tabs"] = grant["tabs"]
                attrs = grant.get("attributes", {})
                check(isinstance(attrs, dict))
                for eid, keys in attrs.items():
                    check(eid in grant["entities"] and isinstance(keys, list))
                    allowed = native.selectable(self.source.state(eid))
                    check(all(isinstance(k, str) and k in allowed for k in keys))
                account["grants"][key]["attributes"] = attrs
            check(hashed or existing and not password, "password_short")
            account["password"] = hashed or existing["password"]
            personal = data.get("personal", False)
            check(type(personal) is bool)
            if personal:
                account["key"] = (existing or {}).get("key") or secrets.token_hex(16)
            # A new password or link also locks out devices that skip the password.
            if (
                existing
                and not password
                and account["active"]
                and account["remember"]
                and account.get("key") == existing.get("key")
            ):
                account["devices"] = remembered(existing, self.now().date())
            account["version"] = secrets.token_hex(12)
            await self.commit(user, account)
            return {}

    async def problems(self):
        """Find shares that their dashboard no longer allows as approved."""
        found = []
        catalog = self.source.catalog()
        for username, account in self.accounts.items():
            for key, grant in account["grants"].items():
                if not account["active"] or grant.get("native") is not True:
                    continue
                try:
                    check(key in catalog, "board_missing", 404)
                    config, _ = boards.scoped(await self.source.load(key), grant)
                    visible = boards.guest_cards(config, grant.get("fp2") is True)
                    offered = boards.actions(visible)
                    check(
                        all(a in offered for a in grant.get("actions", ())),
                        "invalid_actions",
                    )
                    continue
                except Denied as err:
                    reason = str(err)
                except Exception:
                    # Guests cannot open it either.
                    reason = "config_missing"
                title = catalog.get(key, {}).get("title") or key
                # Home Assistant adds this to diagnostics. Name nobody.
                share = fingerprint(account["password"]["salt"] + key)[:16]
                found.append((reason, share, username, title))
        return found

    async def login(self, data, remote):
        user = string(data.get("username"), 48).strip().lower()
        password = string(data.get("password"), 256)
        key = string(data.get("key", ""), 64)
        found = self.accounts.get(user)
        personal = bool(found and found.get("key"))
        # Without its personal link, an account looks like an unknown name.
        account = None if personal and not invited(found, key) else found
        if account and personal:
            self.sessions.throttle(remote, user)
        else:
            # Refuse strangers at no cost if every account needs its personal link.
            check(
                any(a["active"] and not a.get("key") for a in self.accounts.values()),
                "login_failed",
                403,
            )
            self.sessions.throttle(remote)
        saved = account["password"] if account else self.sessions.dummy
        digest = await self.hash(password, saved["salt"], bool(account and personal))
        current = self.accounts.get(user) or {}
        check(
            self.running and current.get("version") == (found or {}).get("version"),
            "login_failed",
            403,
        )
        try:
            token = self.sessions.issue(account, self.now(), digest)
        except Denied:
            if account and self.sessions.failures(user) == 10:
                self.source.warn(user)
            raise
        self.live.prune(self.sessions.tokens)
        self.source.fire("sign_in", {"username": user})
        if data.get("remember") is not True or account.get("remember") is not True:
            return {"token": token}
        device = secrets.token_urlsafe(32)
        async with self.lock:
            self.authorized(token)
            await self.use(user, fingerprint(device))
        return {"token": token, "device": device}

    async def use(self, user, device, forget=False):
        """Note when a remembered device was last used, at most once a day."""
        account = self.accounts[user]
        today = self.now().date()
        devices = {k: v for k, v in remembered(account, today).items() if k != device}
        if not forget:
            devices = {device: today.isoformat(), **devices}
        if devices != account.get("devices"):
            await self.commit(user, {**account, "devices": devices}, revoke=False)

    def owner(self, device):
        """Find the account that remembers a device."""
        today = self.now().date()
        for user, account in self.accounts.items():
            if device and fingerprint(device) in remembered(account, today):
                return user
        return None

    async def resume(self, data, device):
        """Sign in a remembered device without its password."""
        async with self.lock:
            check(self.running, "inactive", 503)
            user = self.owner(device)
            # A personal link names its account. Do not open another one instead.
            check(user and data.get("username") in (None, "", user), "expired", 403)
            token = self.sessions.start(self.accounts[user], self.now())
            self.live.prune(self.sessions.tokens)
            await self.use(user, fingerprint(device))
        return {"token": token, "device": device, "username": user}

    async def logout(self, data, token, device):
        name = self.sessions.tokens.pop(token, ("",))[0]
        self.live.prune(self.sessions.tokens)
        if data.get("forget") is not True:
            return {}
        async with self.lock:
            if self.running and (user := self.owner(device)):
                # The browser may remember another account than the one signing out.
                if name not in ("", user):
                    return {}
                await self.use(user, fingerprint(device), forget=True)
        return {"device": ""}

    def authorized(self, token):
        check(self.running, "inactive", 503)
        try:
            return self.sessions.authorize(token, self.accounts, self.now())
        except Denied:
            self.live.prune(self.sessions.tokens)
            raise

    async def scope(self, token, board, right=None):
        """Return the grant and the entities that the guest may name."""
        grant, visible = await self.view(token, board, right)
        return grant, boards.references(visible).keys() & set(grant["entities"])

    async def view(self, token, board, right=None):
        """Recheck session, dashboard and right. Return the grant and its views."""
        async with self.lock:
            grant = self.authorized(token)["grants"].get(string(board), {})
            check(
                grant.get("native") is True
                and (right is None or grant.get(right) is True)
                and board in self.source.catalog(),
                "forbidden",
                403,
            )
            config, _ = boards.scoped(await self.source.load(board), grant)
            self.authorized(token)
            return grant, boards.guest_cards(config, grant.get("fp2") is True)

    async def slow(self, slots, token, read):
        """Read outside the lock shared by all guests, but only a few at a time.

        A read goes on when the guest hangs up, so it keeps its slot until it ends.
        """

        async def run():
            self.authorized(token)
            return await read()

        def ended(task):
            slots.release()
            # Nobody may be left to hear about a failure.
            if not task.cancelled():
                task.exception()

        await slots.acquire()
        task = asyncio.ensure_future(run())
        task.add_done_callback(ended)
        await asyncio.wait([task])
        self.authorized(token)
        return task.result()

    async def recorded(self, token, read):
        """Read the database. Every guest gets a turn, even if one asks for a lot."""
        async with self.turns[self.authorized(token)["username"]]:
            return await self.slow(self.reads, token, read)

    async def statistics(self, data, token):
        requested = await self.requested(data, token, "statistics", 4)
        read = partial(self.source.statistics, requested, data)
        return {"result": await self.recorded(token, read)}

    async def history(self, data, token):
        requested = await self.requested(data, token, "history", 16)
        read = partial(self.source.history, requested)
        return {"states": await self.recorded(token, read)}

    def controls(self, grant, entities):
        """List the entities that the guest may control."""
        chosen = grant.get("controls")
        kinds = ("basic",) if chosen is None else ("basic", "more")
        return [
            eid
            for eid in entities
            if grant.get("control") is True
            and (chosen is None or eid in chosen)
            and native.control_kind(eid) in kinds
        ]

    async def action(self, data, token):
        """Perform an approved action exactly as the dashboard describes it."""
        grant, visible = await self.view(token, data.get("board"))
        action = data.get("id")
        check(
            isinstance(action, str) and action in grant.get("actions", ()),
            "forbidden",
            403,
        )
        # The owner may have edited or removed it since the page was loaded.
        action = boards.actions(visible).get(action)
        check(action, "view_changed", 409)
        username = self.authorized(token)["username"]
        self.changes.spend(username)
        service = action["service"].split(".")
        await self.source.control(username, *service, action["data"])
        return {}

    async def requested(self, data, token, right, limit):
        _, allowed = await self.scope(token, data.get("board"), right)
        requested = data.get("entities")
        check(
            isinstance(requested, list)
            and 1 <= len(requested) <= limit
            and all(isinstance(eid, str) and eid in allowed for eid in requested),
            "forbidden",
            403,
        )
        return requested

    def render(self, user, board, revision, texts, wanted):
        """Evaluate templates of approved views, but spend little time on them.

        Guests only name positions. All values come from the saved dashboard.
        """
        check(
            isinstance(wanted, list)
            and len(wanted) <= 200
            and all(type(i) is int and 0 <= i < len(texts) for i in wanted),
            "forbidden",
            403,
        )
        if self.rendered.get((user, board), (None,))[0] != revision:
            self.rendered[user, board] = (revision, {})
        known = self.rendered[user, board][1]
        for i in wanted:
            now = time.monotonic()
            if i not in known or known[i][0] <= now:
                text, card = texts[i]
                variables = {"config": card, "user": user, "entity": card.get("entity")}
                value = self.source.render(text, variables)
                pause = max(2, 50 * (time.monotonic() - now))
                known[i] = (now + pause, value)
        return {i: known[i][1] for i in wanted}

    async def forecast(self, data, token):
        _, allowed = await self.scope(token, data.get("board"))
        eid = string(data.get("entity"), 256)
        kind = data.get("kind")
        check(
            eid.startswith("weather.")
            and eid in allowed
            and kind in ("hourly", "daily", "twice_daily"),
            "forbidden",
            403,
        )
        slots = self.loads[self.authorized(token)["username"]]
        read = partial(self.source.forecast, eid, kind)
        return {"type": kind, "forecast": await self.slow(slots, token, read)}

    async def calendar(self, data, token):
        """Events of an approved calendar for the weeks that a card shows."""
        grant, allowed = await self.scope(token, data.get("board"), "calendar")
        eid = string(data.get("entity"), 256)
        check(eid.startswith("calendar.") and eid in allowed, "forbidden", 403)
        slots = self.loads[self.authorized(token)["username"]]
        read = partial(self.source.calendar, eid, *period(data, 62))
        shown = ["summary", "start", "end"]
        if grant["details"]:
            shown += ["description", "location"]
        events = await self.slow(slots, token, read)
        return {
            "events": [
                {key: event[key] for key in shown if event.get(key) is not None}
                for event in events[:1000]
            ]
        }

    async def control(self, data, token):
        """Act on one approved entity. A slow device holds up nobody else."""
        grant, allowed = await self.scope(token, data.get("board"), "control")
        eid = string(data.get("entity"), 256)
        state = self.source.state(eid) if eid in allowed else None
        check(state and eid in self.controls(grant, [eid]), "forbidden", 403)
        # Shares from before the choice of single devices keep what they allowed.
        old = grant.get("controls") is None
        action = native.action(state, data, native.BASIC if old else native.CONTROLS)
        username = self.authorized(token)["username"]
        self.changes.spend(username)
        await self.source.control(username, *action)
        return {}

    async def picture(self, eid, query):
        """Return a still picture. The signed link stands in for the session."""
        token, board = self.live.opens(eid, query)
        self.requests.spend(self.authorized(token)["username"])
        _, allowed = await self.scope(token, board, "camera")
        check(eid in allowed, "forbidden", 403)
        size = {
            key: int(query[key])
            for key in ("width", "height")
            if re.fullmatch("[1-9][0-9]{0,2}|[1-3][0-9]{3}", query.get(key, ""))
        }
        slots = self.loads[self.authorized(token)["username"]]
        return await self.slow(slots, token, partial(self.source.picture, eid, **size))

    async def camera(self, op, data, token):
        """Relay the WebRTC setup for approved cameras."""
        board = data.get("board")
        grant, allowed = await self.scope(token, board, "camera")
        if op == "camera_events":
            sessions = data.get("sessions")
            check(isinstance(sessions, list) and len(sessions) <= MAX_STREAMS)
            check(all(isinstance(session, str) for session in sessions))
            events = await self.live.events(token, board, allowed, sessions)
            self.authorized(token)
            return {"events": events}
        session = data.get("session")
        if op == "camera_close":
            self.live.own(token, session)
            self.live.end(session)
            return {}
        eid = string(data.get("entity"), 256)
        check(eid.startswith("camera.") and eid in allowed, "forbidden", 403)
        info = self.source.camera_info(eid)
        if op == "camera_info":
            # Only a guest with control may talk through a camera.
            info["two_way_audio"] = info["two_way_audio"] and grant["control"]
            return info
        check(info["frontend_stream_types"], "no_live_view")
        if op == "camera_config":
            return self.source.camera_config(eid)
        if op == "camera_offer":
            offer = native.clean_offer(string(data.get("offer"), 60000))
            if not grant["control"]:
                offer = native.receive_only(offer)
            username = self.authorized(token)["username"]
            self.starts.spend(username)
            session = self.live.open(token, board, eid, self.sessions.of(username))
            stream = self.live.own(token, session)
            stream.close = self.source.camera_offer(
                eid, offer, session, stream.events.append
            )
            return {"session": session}
        check(self.live.own(token, session).entity == eid, "forbidden", 403)
        candidate = data.get("candidate")
        check(isinstance(candidate, dict))
        if native.outside(string(candidate.get("candidate"), 1000)):
            await self.source.camera_candidate(eid, session, candidate)
        return {}

    async def guest(self, data, token, remote, device=""):
        op = data.get("op")
        if op == "login":
            return await self.login(data, remote)
        if op == "resume":
            return await self.resume(data, device)
        if op == "logout":
            return await self.logout(data, token, device)
        self.requests.spend(self.authorized(token)["username"])
        if op in (
            "statistics",
            "history",
            "forecast",
            "calendar",
            "control",
            "action",
        ):
            return await getattr(self, op)(data, token)
        if op in CAMERA:
            return await self.camera(op, data, token)
        result = await self.show(op, data, token)
        if op == "open":
            result["texts"] = await self.source.texts(
                data.get("lang"), result["entities"]
            )
            self.authorized(token)
        return result

    async def show(self, op, data, token):
        """Everything that reads or edits the dashboard itself."""
        async with self.lock:
            user = self.authorized(token)
            grants = user["grants"]
            catalog = self.source.catalog()
            available = {
                k: catalog[k]["title"]
                for k in grants
                if k in catalog and grants[k].get("native") is True
            }
            if op == "list":
                return {"boards": available}
            key = string(data.get("board"))
            check(key in available, status=403)
            grant = grants[key]
            mode = grant["edit"]
            if op == "detail":
                check(grant["details"], status=403)
            elif op in ("rename", "move"):
                check(mode == "original" and catalog[key]["storage"], status=403)
            else:
                check(op in ("read", "open", "update"))
            original = await self.source.load(key)
            config, positions = boards.scoped(original, grant)
            visible = boards.guest_cards(config, grant.get("fp2") is True)
            refs = boards.references(visible)
            self.authorized(token)
            ids = grant["entities"]
            revision = hmac.digest(
                self.revision_key, repr([key, grant, config]).encode(), "sha256"
            ).hex()
            if op in ("open", "update"):
                metadata = await self.source.native(key) if op == "open" else {}
                self.authorized(token)
                # Right after a restart, some of them have no state yet.
                shared = [eid for eid in ids if eid in refs]
                controls = self.controls(grant, shared)
                # Old shares show what they always did.
                chosen = controls if grant.get("controls") is not None else ()
                states = {
                    eid: native.compressed(
                        state,
                        grant["details"],
                        grant.get("attributes", {}).get(eid),
                        self.live.link(token, key, eid)
                        if grant.get("camera") is True and eid.startswith("camera.")
                        else None,
                        eid in chosen,
                    )
                    for eid in shared
                    if (state := self.source.state(eid)) is not None
                }
                config_id = revision
                if op == "open":
                    offered = boards.actions(visible)
                    metadata["actions"] = [
                        offered[action]
                        for action in grant.get("actions", ())
                        if action in offered
                    ]
                texts = []
                if grant.get("templates") is True:
                    texts = boards.templates(visible)
                # Positions of an outdated page may mean something else by now.
                known = data.get("revision") == revision
                wanted = data.get("templates", []) if known else []
                if op == "open":
                    metadata["entities"] = shared
                    metadata["templates"] = [
                        {"template": text, "config": card} for text, card in texts
                    ]
                    metadata["config"] = boards.guest_cards(
                        config, grant.get("fp2") is True, set(states)
                    )
                return {
                    **metadata,
                    "config_id": config_id,
                    "title": available[key],
                    "states": states,
                    "details": grant["details"],
                    "edit": mode,
                    "control": grant["control"],
                    "controls": controls,
                    "history": grant["history"],
                    "statistics": grant.get("statistics") is True,
                    "camera": grant.get("camera") is True,
                    "calendar": grant.get("calendar") is True,
                    "rendered": self.render(
                        user["username"],
                        key,
                        revision,
                        texts,
                        wanted,
                    ),
                    "revision": revision,
                }
            if op == "read":
                items = []
                indices = {eid: i for i, eid in enumerate(ids)}
                order = refs.keys() if mode == "original" else ids
                for eid in order:
                    if eid not in indices:
                        continue
                    if eid not in refs or (state := self.source.state(eid)) is None:
                        continue
                    item = boards.tile(state, refs[eid], indices[eid], mode, None)
                    if mode == "original" and item["editable"]:
                        item["label"] = refs[eid]["label"]
                        for direction, other in boards.neighbors(
                            refs, eid, indices
                        ).items():
                            if self.source.state(other) is not None:
                                item[direction] = indices[other]
                    items.append(item)
                return {
                    "items": items,
                    "edit": mode,
                    "details": grant["details"],
                    "revision": revision,
                    "complete": len(items) == len(ids),
                }
            check(
                revision == data.get("revision"),
                "view_changed",
                409,
            )
            i = data.get("index")
            check(type(i) is int and 0 <= i < len(ids) and ids[i] in refs, status=403)
            eid = ids[i]
            state = self.source.state(eid)
            check(state is not None, "entity_missing", 404)
            if op == "detail":
                return boards.details(state)
            if op == "move":
                j = data.get("other")
                check(
                    type(j) is int
                    and 0 <= j < len(ids)
                    and self.source.state(ids[j]) is not None,
                    status=403,
                )
                updated = boards.moved_config(config, eid, ids[j], ids)
            elif op == "rename":
                updated = boards.renamed_config(
                    config, eid, data.get("name"), data.get("label")
                )
            else:
                check(False, "forbidden", 403)
            self.authorized(token)
            self.changes.spend(user["username"])
            updated = boards.write_back(original, updated, positions)
            await self.source.save(key, original, updated)
            return {}
