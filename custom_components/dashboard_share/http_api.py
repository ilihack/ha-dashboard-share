"""HTTP boundary shared with integration tests."""

import asyncio
import json
from collections.abc import Mapping
from datetime import date, time
from functools import partial
from math import isfinite
from pathlib import Path

from aiohttp import web

from .access import DEVICE_DAYS, Denied, check
from .i18n import translate

BASE = "/api/dashboard_share"
COOKIE = "dashboard_share_device"
HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Content-Security-Policy": "default-src 'none'; img-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
}


class ShareEncoder(json.JSONEncoder):
    """Use the standard library for our API and account-store serialization."""

    def default(self, obj):
        if isinstance(obj, (date, time)):
            return obj.isoformat()
        if isinstance(obj, (set, frozenset)):
            return list(obj)
        if isinstance(obj, Mapping):
            return dict(obj)
        if isinstance(obj, Path):
            return obj.as_posix()
        return super().default(obj)


def plain(value):
    """Replace what JSON does not know like Home Assistant: null for NaN, text for dates."""
    if isinstance(value, float):
        return value if isfinite(value) else None
    if isinstance(value, Mapping):
        return {
            str(key) if isinstance(key, date) else key: plain(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple, set, frozenset)):
        return [plain(item) for item in value]
    return value


def encode_response(data):
    encode = partial(
        json.dumps,
        cls=ShareEncoder,
        ensure_ascii=True,
        allow_nan=False,
        separators=(",", ":"),
    )
    try:
        return encode(data)
    except (TypeError, ValueError):
        # One device with an odd value must not take a whole dashboard away.
        return encode(plain(data))


def reject_constant(_value):
    raise ValueError("Non-finite JSON value")


def remember(request, response, device):
    """Keep the key of a remembered device where no script can read it."""
    response.set_cookie(
        COOKIE,
        device,
        max_age=DEVICE_DAYS * 86400 if device else 0,
        path=BASE + "/session",
        httponly=True,
        samesite="Strict",
        # The page knows better than Home Assistant whether a proxy adds encryption.
        secure=not request.headers.get("Origin", "").startswith("http:"),
    )


RUNNING = set()


async def unbroken(work):
    """Finish a change even if the browser hangs up. Core cancels its request then.

    An account could otherwise be saved without taking effect until the next restart.
    """

    async def run():
        try:
            return await work, None
        except Denied as err:
            # Nobody may be left to hear about it.
            return None, err

    task = asyncio.ensure_future(run())
    RUNNING.add(task)
    task.add_done_callback(RUNNING.discard)
    result, err = await asyncio.shield(task)
    if err:
        raise err
    return result


async def respond(request, service, catalogs, *, admin=False):
    lang = "en"
    try:
        check(
            request.headers.get("Sec-Fetch-Site") not in {"cross-site", "same-site"},
            "forbidden",
            403,
        )
        if admin:
            user = request.get("hass_user")
            check(user and user.is_admin, "admin_required", 403)
        check(service is not None, "inactive", 503)
        check(request.content_type == "application/json", status=415)
        limit = 256 * 1024 if admin else 64 * 1024
        check(not request.content_length or request.content_length <= limit, status=413)
        payload = bytearray()
        try:
            async for part in request.content.iter_chunked(8192):
                payload.extend(part)
                check(len(payload) <= limit, status=413)
            data = json.loads(payload.decode(), parse_constant=reject_constant)
            # Reject lone surrogate characters and floating-point overflow.
            json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
        except (ValueError, RecursionError, web.RequestPayloadError) as err:
            raise Denied("invalid_json", 400) from err
        check(isinstance(data, dict))
        lang = data.get("lang")
        device = None
        if admin:
            result = await unbroken(service.admin(data))
        else:
            work = service.guest(
                data,
                request.headers.get("X-Guest-Session", ""),
                request.remote,
                request.cookies.get(COOKIE, ""),
            )
            if data.get("op") in ("login", "resume", "logout"):
                work = unbroken(work)
            result = await work
            device = result.pop("device", None)
        # States make up most of the traffic and shrink to less than a tenth.
        response = web.Response(
            text=encode_response(result),
            content_type="application/json",
            headers=HEADERS,
            zlib_executor_size=32768,
        )
        response.enable_compression()
        if device is not None:
            remember(request, response, device)
        return response
    except Denied as err:
        return web.json_response(
            {
                "message": translate(catalogs, lang, "errors", str(err)),
                "code": str(err),
            },
            status=err.status,
            headers=HEADERS,
            dumps=encode_response,
        )


async def picture(request, service):
    """Answer an image element. Links are signed, denied ones get an empty reply."""
    try:
        check(
            request.headers.get("Sec-Fetch-Site") not in {"cross-site", "same-site"},
            "forbidden",
            403,
        )
        check(service is not None, "inactive", 503)
        image = await service.picture(request.match_info["entity_id"], request.query)
    except Denied as err:
        return web.Response(status=err.status, headers=HEADERS)
    return web.Response(
        body=image.content, content_type=image.content_type, headers=HEADERS
    )


PANEL_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob: https:; font-src 'self' data:; media-src 'self' blob: https:; "
    "worker-src 'self' blob:; frame-src 'self' https:; frame-ancestors 'self'; base-uri 'none'; form-action 'none'"
)
