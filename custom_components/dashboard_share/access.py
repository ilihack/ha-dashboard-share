"""Account rules, password hashing and short-lived guest sessions."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import time
from collections import defaultdict, deque
from datetime import date, datetime, timedelta
from ipaddress import ip_address, ip_network

DEVICES = 10
DEVICE_DAYS = 90


class Denied(Exception):
    """Expected, safe-to-display request failure."""

    def __init__(self, message="forbidden", status=403):
        super().__init__(message)
        self.status = status


def check(valid, message="invalid_input", status=400):
    if not valid:
        raise Denied(message, status)


def string(value, limit=100):
    check(isinstance(value, str) and len(value) <= limit)
    return value


def password_hash(password, salt=None):
    """Run only in an executor. scrypt, 32 MiB per computation."""
    salt = salt or secrets.token_hex(16)
    digest = hashlib.scrypt(
        password.encode(),
        salt=bytes.fromhex(salt),
        n=2**15,
        r=8,
        p=3,
        maxmem=64 * 1024**2,
        dklen=32,
    )
    return {"salt": salt, "digest": digest.hex()}


def invited(account, key):
    """Tell whether a sign-in came through the personal link of this account."""
    return hmac.compare_digest(account["key"].encode(), key.encode())


def fingerprint(device):
    """Store no key that would sign in a device. A cookie can hold any bytes."""
    return hashlib.sha256(device.encode(errors="replace")).hexdigest()


def remembered(account, today):
    """Return the devices that may skip the password, last used first."""
    if account.get("remember") is not True:
        return {}
    since = (today - timedelta(days=DEVICE_DAYS)).isoformat()
    used = sorted(account.get("devices", {}).items(), key=lambda d: d[1], reverse=True)
    return {device: day for device, day in used[:DEVICES] if day > since}


def network(remote):
    """Count a whole IPv6 connection as one visitor. It owns 2**64 addresses."""
    try:
        address = ip_address(remote or "")
    except ValueError:
        return remote or "unknown"
    if address.version == 4:
        return str(address)
    return str(address.ipv4_mapped or ip_network((int(address), 64), strict=False))


def period(data, days):
    """Read a start and an end with time zones, not further apart than some days."""
    try:
        start, end = (
            datetime.fromisoformat(string(data.get(key))) for key in ("start", "end")
        )
    except ValueError as err:
        raise Denied("invalid_input", 400) from err
    check(start.tzinfo and end.tzinfo and start < end)
    check(end - start <= timedelta(days=days))
    return start, end


def validate_rules(data):
    user = string(data.get("username"), 48).strip().lower()
    check(
        re.fullmatch(r"[a-z0-9][a-z0-9._-]{1,47}", user),
        "invalid_username",
    )
    active = data.get("active")
    check(type(active) is bool)
    minutes = data.get("minutes")
    permanent = data.get("permanent", False)
    check(type(permanent) is bool, "invalid_duration")
    remember = data.get("remember", False)
    check(type(remember) is bool)
    check(
        type(minutes) is int and 1 <= minutes <= 1440,
        "invalid_duration",
    )
    days = data.get("days")
    check(
        isinstance(days, list)
        and 1 <= len(days) <= 7
        and all(type(d) is int and 0 <= d <= 6 for d in days)
        and len(set(days)) == len(days),
        "invalid_weekdays",
    )
    first, last = (string(data.get(k)) for k in ("first", "last"))
    for value in (first, last):
        if value:
            try:
                check(date.fromisoformat(value).isoformat() == value)
            except ValueError as err:
                raise Denied("invalid_date", 400) from err
    check(not last or first <= last, "invalid_range")
    start, end = (string(data.get(k)) for k in ("start", "end"))
    if start or end:
        check(
            start != end
            and all(
                re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", x, re.ASCII)
                for x in (start, end)
            ),
            "invalid_window",
        )
    return {
        "username": user,
        "active": active,
        "minutes": minutes,
        "permanent": permanent,
        "remember": remember,
        "days": days,
        "first": first,
        "last": last,
        "start": start,
        "end": end,
    }


def window(account, now: datetime):
    """Return the permitted window's start date, or None. Dates bound actual access."""
    today = now.date()
    if (
        not account["active"]
        or today.isoformat() < account["first"]
        or (account["last"] and today.isoformat() > account["last"])
    ):
        return None
    clock = now.strftime("%H:%M")
    start, end = account["start"], account["end"]
    if start and start < end and not start <= clock < end:
        return None
    if start > end:
        if end <= clock < start:
            return None
        if clock < end:
            today -= timedelta(days=1)
    if today.weekday() not in account["days"] or today.isoformat() < account["first"]:
        return None
    return today if start else True


class Budget:
    """Let a guest act in bursts without ever flooding Home Assistant."""

    def __init__(self, burst, per_second):
        self.burst = burst
        self.per_second = per_second
        self.spent = {}

    def spend(self, name):
        now = time.monotonic()
        spent, since = self.spent.get(name, (0, now))
        spent = max(0, spent - (now - since) * self.per_second)
        check(spent < self.burst, "too_many", 429)
        self.spent[name] = (spent + 1, now)


class Sessions:
    """Process-local tokens only. Apply limits before scheduling expensive work."""

    LIMIT = 20

    def __init__(self):
        self.tokens = {}
        self.latest = {}
        self.wrong = defaultdict(lambda: deque(maxlen=999))
        self.attempts = defaultdict(deque)
        self.dummy = {"salt": secrets.token_hex(16), "digest": "0" * 64}

    def throttle(self, remote, guest=None):
        """Limit attempts. Strangers cannot use up those of a personal link."""
        limits = ((None, 40), (network(remote), 6))
        if guest:
            limits = ((("link", guest), 10),)
        now = time.monotonic()
        for key, times in list(self.attempts.items()):
            while times and times[0] <= now - 60:
                times.popleft()
            if not times:
                del self.attempts[key]
        for key, limit in limits:
            check(
                len(self.attempts.get(key, ())) < limit,
                "too_many",
                429,
            )
        for key, _ in limits:
            self.attempts[key].append(now)

    def issue(self, account, now, digest):
        expected = account["password"] if account else self.dummy
        correct = hmac.compare_digest(expected["digest"], digest["digest"])
        if account and not correct:
            self.wrong[account["username"]].append(time.monotonic())
        check(correct and account, "login_failed", 403)
        return self.start(account, now)

    def start(self, account, now):
        allowed = window(account, now)
        check(allowed, "login_failed", 403)
        # Sessions without a time limit would pile up. Drop the oldest ones.
        mine = self.of(account["username"])
        for old in mine[: max(0, len(mine) - self.LIMIT + 1)]:
            del self.tokens[old]
        self.latest[account["username"]] = now.isoformat()
        token = secrets.token_urlsafe(32)
        self.tokens[token] = (
            account["username"],
            None
            if account.get("permanent") is True
            else time.monotonic() + account["minutes"] * 60,
            allowed,
        )
        return token

    def of(self, name):
        """Forget sessions that have run out and list those of an account."""
        now = time.monotonic()
        self.tokens = {
            k: v for k, v in self.tokens.items() if v[1] is None or v[1] > now
        }
        return [k for k, v in self.tokens.items() if v[0] == name]

    def failures(self, name):
        """Count wrong passwords of the last 24 hours."""
        since = time.monotonic() - 86400
        return sum(stamp > since for stamp in self.wrong.get(name, ()))

    def overview(self, name):
        return {
            "signed_in": len(self.of(name)),
            "latest": self.latest.get(name),
            "failures": self.failures(name),
        }

    def authorize(self, token, accounts, now):
        name, deadline, allowed = self.tokens.get(token, ("", 0, None))
        account = accounts.get(name)
        if (
            not account
            or (deadline is not None and deadline <= time.monotonic())
            or window(account, now) != allowed
        ):
            self.tokens.pop(token, None)
            raise Denied("expired", 403)
        return account

    def revoke(self, name):
        self.tokens = {k: v for k, v in self.tokens.items() if v[0] != name}
