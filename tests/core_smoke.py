"""Run in the official HA image with a disposable, offline test configuration."""

import asyncio
import gc
import json
import logging
import secrets
import shutil
import sys
import tempfile
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import voluptuous as vol
from aiohttp import ClientSession
from homeassistant import bootstrap, loader
from homeassistant.auth.const import GROUP_ID_ADMIN
from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.components.calendar.const import DATA_COMPONENT as CALENDARS
from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.components.camera.const import DATA_COMPONENT
from homeassistant.components.camera.webrtc import (
    WebRTCAnswer,
    WebRTCCandidate,
    WebRTCError,
)
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.components.lovelace.dashboard import LovelaceStorage, LovelaceYAML
from homeassistant.components.persistent_notification import (
    _async_get_or_create_notifications,
)
from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.statistics import async_import_statistics
from homeassistant.const import __version__
from homeassistant.core import HomeAssistant, SupportsResponse, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.recorder import get_instance
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from webrtc_models import RTCIceCandidateInit


class Requests(logging.Handler):
    """Collect what Home Assistant asks the author of this integration to change."""

    def __init__(self):
        super().__init__()
        self.found = []

    def emit(self, record):
        message = record.getMessage()
        if "author of the 'dashboard_share' custom integration" in message:
            self.found.append(message)


def collect(hass, event_type):
    events = []
    hass.bus.async_listen(event_type, callback(lambda event: events.append(event)))
    return events


async def authorization(hass, groups=(GROUP_ID_ADMIN,)):
    """Sign in to Home Assistant itself, by default as an administrator."""
    user = await hass.auth.async_create_user("Test", group_ids=[*groups])
    refresh = await hass.auth.async_create_refresh_token(
        user, client_id="https://example.com/"
    )
    token = hass.auth.async_create_access_token(refresh)
    return {"Authorization": "Bearer " + token}


async def check_routes(hass, credentials):
    base = "http://127.0.0.1:8123/api/dashboard_share"
    async with ClientSession() as client:
        async with client.get(base + "/languages.json") as response:
            assert response.status == 200, response.status
            assert (await response.json())["en"]["ui"]["access"] == "Guest access"
        async with client.get(base + "/icon.png") as response:
            assert response.status == 200 and response.content_type == "image/png"
            assert (await response.read()).startswith(b"\x89PNG\r\n\x1a\n")
        async with client.get(base + "/guest") as response:
            assert response.status == 200, response.status
            assert "Dashboard Share" in await response.text()
        for groups, expected in [([GROUP_ID_ADMIN], 200), ([], 403)]:
            async with client.post(
                base + "/admin",
                json={"op": "list"},
                headers=await authorization(hass, groups),
            ) as response:
                assert response.status == expected, response.status
                assert "digest" not in await response.text()
        async with client.post(
            base + "/session",
            json={"op": "login", "remember": True, **credentials},
        ) as response:
            assert response.status == 200, response.status
            guest = (await response.json())["token"]
            device = response.cookies["dashboard_share_device"].value
        async with client.post(
            base + "/session",
            json={"op": "read", "board": "storage:test"},
            headers={"X-Guest-Session": guest},
        ) as response:
            assert response.status == 200, response.status
            assert (await response.json())["items"][0]["value"] == "21"
        async with client.post(
            base + "/session",
            json={"op": "open", "board": "storage:test"},
            headers={"X-Guest-Session": guest},
        ) as response:
            assert response.status == 200, response.status
            config = await response.json()
            assert config["config"]["views"][0]["cards"][0]["type"] == "tile"
        async with client.get("http://127.0.0.1:8123" + config["app"]) as response:
            assert response.status == 200, response.status
        print("HTTP guest login, live state, admin and non-admin passed.")
        return device


class TestCamera(Camera):
    """Answer an offer itself, like cameras with their own WebRTC support."""

    _attr_supported_features = CameraEntityFeature.STREAM

    def __init__(self, name):
        super().__init__()
        self.entity_id = "camera." + name
        self.log = []

    async def async_camera_image(self, width=None, height=None):
        return b"picture"

    async def async_handle_async_webrtc_offer(self, offer_sdp, session_id, send):
        self.log.append(("offer", session_id, offer_sdp))
        reason = "rtsp://user:secret@192.0.2.1 is offline"
        match offer_sdp.strip():
            case "known":
                raise HomeAssistantError(reason)
            case "unknown":
                raise ConnectionError(reason)
            case "message":
                return send(WebRTCError("offline", reason))
        send(WebRTCAnswer("answer"))
        send(WebRTCCandidate(RTCIceCandidateInit("candidate:1")))

    async def async_on_webrtc_candidate(self, session_id, candidate):
        self.log.append(("candidate", session_id, candidate.candidate))

    def close_webrtc_session(self, session_id):
        self.log.append(("closed", session_id))
        # Like the go2rtc integration of Core 2026.5 for a session it does not know.
        raise KeyError(session_id)


class StillCamera(Camera):
    """Offers pictures only."""

    entity_id = "camera.still"

    async def async_camera_image(self, width=None, height=None):
        return b"picture"


async def denied(request, status):
    try:
        await request
    except Exception as err:
        assert getattr(err, "status", None) == status, repr(err)
    else:
        raise AssertionError("Not denied")


async def check_cameras(camera, call):
    states = (await call("open"))["states"]
    async with ClientSession() as client:
        for eid in ("camera.test", "camera.still"):
            link = states[eid]["a"]["entity_picture"]
            for url, expected in ((link, 200), (link + "0", 403)):
                async with client.get("http://127.0.0.1:8123" + url) as response:
                    assert response.status == expected, response.status
                    body = await response.read()
                    assert body == (b"picture" if expected == 200 else b"")
    info = await call("camera_info", entity="camera.test")
    assert info["frontend_stream_types"] == ["web_rtc"], info
    info = await call("camera_info", entity="camera.still")
    assert info["frontend_stream_types"] == [], info
    config = await call("camera_config", entity="camera.test")
    assert "configuration" in config, config
    offer = "v=0\r\nm=audio 9 X 8\r\na=sendrecv\r\n"
    view = await call("camera_offer", entity="camera.test", offer=offer)
    session = view["session"]
    events = (await call("camera_events", sessions=[session]))["events"][session]
    assert [event["type"] for event in events] == ["answer", "candidate"], events
    candidate = "candidate:2 1 udp 1 8.8.8.8 9 typ host"
    await call(
        "camera_candidate",
        entity="camera.test",
        session=session,
        candidate={"candidate": candidate, "sdpMid": "0"},
    )
    for invalid in (None, [], "text", {}):
        await denied(
            call(
                "camera_candidate",
                entity="camera.test",
                session=session,
                candidate=invalid,
            ),
            400,
        )
    await call("camera_close", session=session)
    assert camera.log == [
        ("offer", session, offer.replace("sendrecv", "recvonly")),
        ("candidate", session, candidate),
        ("closed", session),
    ], camera.log
    for reason in ("known", "unknown", "message"):
        view = await call("camera_offer", entity="camera.test", offer=reason)
        session = view["session"]
        events = (await call("camera_events", sessions=[session]))["events"][session]
        assert events == [{"type": "error", "code": "webrtc_offer_failed"}], events
    await denied(call("camera_offer", entity="camera.still", offer="v=0"), 400)
    print("Camera pictures and live view setup passed.")


async def check_texts(hass, source):
    """Translate states without telling guests which integrations are installed."""
    registry = er.async_get(hass)
    sun = registry.async_get_or_create(
        "binary_sensor", "sun", "rising", translation_key="solar_rising"
    )
    power = registry.async_get_or_create("sensor", "shelly", "power")
    options = {"suggested_display_precision": 3, "display_precision": 1}
    registry.async_update_entity_options(power.entity_id, "sensor", options)
    texts = await source.texts("de-AT", [sun.entity_id, power.entity_id, "light.none"])
    assert texts["entities"] == {
        sun.entity_id: {"pl": "p0", "tk": "solar_rising"},
        power.entity_id: {"dp": 1},
    }, texts["entities"]
    names = texts["names"]["entity_component"]
    closed = names["component.binary_sensor.entity_component.door.state.off"]
    assert closed == "Geschlossen", closed
    assert "component.light.entity_component._.state.off" in names
    names = texts["names"]["entity"]
    assert "component.p0.entity.binary_sensor.solar_rising.state.on" in names, names
    assert all(".p0.entity.binary_sensor.solar_rising." in name for name in names)
    icons = texts["icons"]["entity_component"]
    assert set(icons) == {"binary_sensor", "sensor", "light"}, set(icons)
    assert "door" in icons["binary_sensor"]
    assert "component.sun." not in str(texts)
    empty = await source.texts(None, [])
    assert empty["icons"] == {"entity_component": {}, "entity": {}}, empty["icons"]
    print("Translated states and icons passed.")


async def check_templates(source):
    """Evaluate a text of the owner with all functions of Core."""
    card = {"type": "markdown", "entity": "sensor.test"}
    variables = {"config": card, "user": "gast", "entity": card["entity"]}
    for text, want in (
        ("{% for i in (1, 2) %}{{ i }}{{ user }} {% endfor %}", "1gast 2gast"),
        ("{{ config.type }} {{ states(entity) }}", "markdown 21"),
        ("{{ states('sensor.test') | int * 2 }}", 42),
        ("{{ [1, now().year > 2000] }}", "[1, True]"),
        ("{{ float('inf') }}", "inf"),
        ("{{ undefined.value }}", ""),
        ("{% endfor %}", ""),
    ):
        result = source.render(text, variables)
        assert result == want, (text, result)
    print("Templates passed.")


class TestCalendar(CalendarEntity):
    entity_id = "calendar.test"
    event = None

    async def async_get_events(self, hass, start_date, end_date):
        if self.event:
            raise ConnectionError("https://user:secret@192.0.2.1 is offline")
        day = start_date.date()
        return [
            CalendarEvent(day, day + timedelta(days=1), "Waste", "Bin", "Street"),
            CalendarEvent(start_date, end_date, "Holiday"),
        ]


async def check_calendar(source, calendar):
    start = dt_util.start_of_local_day()
    end = start + timedelta(days=7)
    day, holiday = await source.calendar("calendar.test", start, end)
    assert day["start"] == start.date().isoformat(), day
    assert (day["summary"], day["location"]) == ("Waste", "Street"), day
    assert dt_util.parse_datetime(holiday["end"]) == end, holiday
    calendar.event = "broken"
    await denied(source.calendar("calendar.test", start, end), 404)
    print("Calendar passed.")


async def check_control(hass, grant, call):
    """A failing or slow device neither ends the session nor blocks the guest."""
    grant["control"] = True
    finished = asyncio.Event()
    events = collect(hass, "dashboard_share_action")
    contexts = []

    async def act(service_call):
        contexts.append(service_call.context.id)
        state = hass.states.get("switch.test").state
        match state:
            case "broken":
                raise HomeAssistantError("192.0.2.1 is offline")
            case "buggy":
                raise KeyError("secret")
            case "invalid":
                raise vol.Invalid("unknown value")
            case "slow" | "late":
                await asyncio.sleep(0.5)
        finished.set()
        if state == "late":
            raise HomeAssistantError("192.0.2.1 is offline")

    async def toggle():
        await call("control", entity="switch.test", domain="switch", service="toggle")

    hass.services.async_register("switch", "toggle", act)
    for state in ("broken", "buggy", "invalid"):
        hass.states.async_set("switch.test", state)
        try:
            await toggle()
        except Exception as err:
            assert (err.status, str(err)) == (409, "action_failed"), repr(err)
        else:
            raise AssertionError(state)
    # Whatever a device does after its guest has gone stays without consequences.
    lost, handler = [], hass.loop.get_exception_handler()
    hass.loop.set_exception_handler(lambda loop, context: lost.append(context))
    for state in ("slow", "late"):
        finished.clear()
        hass.states.async_set("switch.test", state)
        waiting = asyncio.create_task(toggle())
        await asyncio.sleep(0.1)
        waiting.cancel()
        await asyncio.wait_for(finished.wait(), 2)
    await asyncio.sleep(0)
    gc.collect()
    hass.loop.set_exception_handler(handler)
    assert not lost, lost
    hass.states.async_set("switch.test", "on")
    await toggle()
    grant["control"] = False
    assert [event.context.id for event in events] == contexts, (events, contexts)
    assert events[0].data == {
        "username": "gast",
        "action": "switch.toggle",
        "entity_id": "switch.test",
    }, events[0].data
    logbook = await loader.async_get_loaded_integration(
        hass, "dashboard_share"
    ).async_get_platform("logbook")
    described = {}
    logbook.async_describe_events(
        hass, lambda domain, kind, describe: described.update({kind: describe})
    )
    assert described["dashboard_share_action"](events[0]) == {
        "name": "gast",
        "message": "triggered switch.toggle",
        "entity_id": "switch.test",
    }
    signed_in = SimpleNamespace(
        event_type="dashboard_share_sign_in", data={"username": "gast"}
    )
    entry = described["dashboard_share_sign_in"](signed_in)
    assert entry == {"name": "gast", "message": "signed in"}, entry
    print("Failing and slow devices passed.")


async def check_repairs(hass, entry, board, secrets_):
    """Point out a share that lost its dashboard, and describe it without secrets."""

    async def issues():
        await hass.async_block_till_done()
        return {i for domain, i in ir.async_get(hass).issues if domain == entry.domain}

    assert await issues() == set()
    boards = hass.data[LOVELACE_DATA].dashboards
    config = await board.async_load(False)
    del boards["test-dashboard"]
    hass.bus.async_fire("lovelace_updated", {"url_path": "test-dashboard"})
    found = await issues()
    assert len(found) == 1 and "board_missing_" in str(found), found
    issue = ir.async_get(hass).async_get_issue(entry.domain, *found)
    # Newer frontends show no button for a plain path.
    assert issue.learn_more_url == "homeassistant://dashboard-share", issue
    # Core adds open repairs and more to what the integration tells about itself.
    assert await async_setup_component(hass, "diagnostics", {})
    url = f"http://127.0.0.1:8123/api/diagnostics/config_entry/{entry.entry_id}"
    async with ClientSession(headers=await authorization(hass)) as client:
        async with client.get(url) as response:
            assert response.status == 200, response.status
            text = await response.text()
    data = json.loads(text)["data"]
    assert data["problems"] == {"board_missing": 1}, data
    assert data["accounts"][0]["shares"][0]["entities"]["camera"] == 2, data
    for secret in ("gast", "storage:test", "sensor.", "tunnel.example", *secrets_):
        assert secret not in text, secret
    boards["test-dashboard"] = board
    await board.async_save(config)
    assert await issues() == set()
    print("Repairs and diagnostics passed.")


async def check_yaml_dashboard(hass, service):
    """Core reports some YAML dashboards as changed whenever someone reads them."""
    path = Path(hass.config.path("odd.yaml"))
    path.write_text("# Nothing here yet", encoding="utf-8")
    info = {"filename": path.name, "title": "Odd"}
    boards = hass.data[LOVELACE_DATA].dashboards
    boards["odd"] = LovelaceYAML(hass, "odd", info)
    account = service.accounts["gast"]
    grants = {**account["grants"], "yaml:odd": account["grants"]["storage:test"]}
    changed = collect(hass, "lovelace_updated")
    await service.commit("gast", {**account, "grants": grants}, revoke=False)
    for _ in range(3):
        await boards["odd"].async_load(False)
        await asyncio.sleep(0.1)
    assert 0 < len(changed) < 10, len(changed)
    # A change of another dashboard during a review leads to a second one.
    reviews, finish = [], asyncio.Event()

    async def problems():
        reviews.append(1)
        await finish.wait()
        return []

    service.problems = problems
    for name in ("test-dashboard", "odd", "test-dashboard"):
        hass.bus.async_fire("lovelace_updated", {"url_path": name})
    finish.set()
    await hass.async_block_till_done()
    assert len(reviews) == 2, reviews
    del service.problems
    del boards["odd"]
    await service.commit("gast", account, revoke=False)
    print("YAML dashboard passed.")


async def check_control_names(hass):
    """Core must know every action and every value that guests may send."""
    native = sys.modules["custom_components.dashboard_share.native"]
    samples = {
        **dict.fromkeys(("brightness", "brightness_pct", "percentage", "position"), 50),
        **dict.fromkeys(("tilt_position", "humidity", "value", "temperature"), 50),
        **dict.fromkeys(("target_temp_low", "target_temp_high"), 50),
        **dict.fromkeys(("is_volume_muted", "oscillating"), True),
        **{"color_temp_kelvin": 3000, "rgb_color": [1, 2, 3], "hs_color": [1, 2]},
        **{"volume_level": 0.5, "direction": "forward", "hvac_mode": "heat"},
        **{"date": "2026-12-26", "time": "07:30", "code": "1234"},
        "datetime": "2026-12-26T07:30:00.000Z",
    }
    for domain, services in native.CONTROLS.items():
        assert await async_setup_component(hass, domain, {domain: {}}), domain
        known = hass.services.async_services_for_domain(domain)
        for service, names in services.items():
            assert service in known, (domain, service)
            for name in names:
                values = {name: samples.get(name, "auto")}
                if service == "set_temperature" and name.startswith("target"):
                    values = {"target_temp_low": 10, "target_temp_high": 20}
                elif (domain, service, name) == ("climate", service, "hvac_mode"):
                    values["temperature"] = 20
                    if service == "set_hvac_mode":
                        del values["temperature"]
                known[service].schema({"entity_id": domain + ".x", **values})
    print("Names of controls passed.")


async def check_statistics(hass, call):
    """Read last month's consumption like the statistic and statistics-graph cards."""
    this_month = dt_util.start_of_local_day().replace(day=1)
    last_month = (this_month - timedelta(days=1)).replace(day=1)
    async_import_statistics(
        hass,
        {
            "source": "recorder",
            "statistic_id": "sensor.test",
            "name": None,
            "has_sum": True,
            "mean_type": StatisticMeanType.NONE,
            "unit_class": "energy",
            "unit_of_measurement": "kWh",
        },
        [
            {"start": start + timedelta(hours=hour), "state": total, "sum": total}
            for start, hour, total in (
                (last_month, -1, 100),
                (last_month, 5, 110),
                (last_month, 6, 142),
                (this_month, 0, 150),
            )
        ],
    )
    await get_instance(hass).async_block_till_done()

    async def read(**request):
        data = await call("statistics", entities=["sensor.test"], **request)
        return data["result"]

    month = {"calendar": {"period": "month", "offset": -1}, "types": ["change"]}
    assert await read(kind="period", **month) == {"change": 42}
    series = await read(
        kind="series",
        period="month",
        start_time=last_month.isoformat(),
        types=["change"],
        units={"energy": "Wh"},
    )
    rows = series["sensor.test"]
    assert [row["change"] for row in rows] == [42000, 8000], rows
    assert rows[0]["start"] == last_month.timestamp() * 1000, rows
    metadata = await read(kind="metadata")
    assert [row["statistic_id"] for row in metadata] == ["sensor.test"], metadata
    for invalid in (
        {},
        {"kind": "period"},
        {"kind": "period", "calendar": {"period": "decade"}},
        {**month, "kind": "period", "types": ["price"]},
        {**month, "kind": "period", "units": {"energy": "apples"}},
        {"kind": "series", "period": "month"},
        {"kind": "series", "period": "month", "start_time": "2026-02-31 10:00"},
        {"kind": "series", "period": "decade", "start_time": "2026-01-01"},
    ):
        try:
            await read(**invalid)
        except Exception as err:
            assert getattr(err, "status", None) == 400, (invalid, repr(err))
        else:
            raise AssertionError(invalid)
    print("Long-term statistics passed.")


async def run(folder):
    print("Home Assistant", __version__, flush=True)
    requests = Requests()
    logging.getLogger().addHandler(requests)
    hass = HomeAssistant(folder)
    loader.async_setup(hass)
    hass.config.skip_pip = True
    assert await bootstrap.async_from_config_dict(
        dict.fromkeys(("frontend", "lovelace", "recorder", "camera", "calendar"), {}),
        hass,
    )
    assert "recorder" in hass.config.components
    await hass.async_start()
    try:
        flow = hass.config_entries.flow
        step = await flow.async_init("dashboard_share", context={"source": "user"})
        assert step["type"] == "form", step
        result = await flow.async_configure(step["flow_id"], {})
        assert result["type"] == "create_entry", result
        entry = result["result"]
        assert entry.state.value == "loaded", entry
        board = LovelaceStorage(
            hass, {"id": "test", "url_path": "test-dashboard", "title": "Test"}
        )
        hass.data[LOVELACE_DATA].dashboards["test-dashboard"] = board
        await board.async_save(
            {
                "views": [
                    {
                        "title": "Test",
                        "cards": [
                            {"type": "tile", "entity": "sensor.test"},
                            {"type": "weather-forecast", "entity": "weather.test"},
                            {"type": "picture-entity", "entity": "camera.test"},
                            {"type": "picture-entity", "entity": "camera.still"},
                            {"type": "tile", "entity": "switch.test"},
                        ],
                    }
                ]
            }
        )
        hass.states.async_set("sensor.test", "21")
        hass.states.async_set("switch.test", "on")
        hass.states.async_set("weather.test", "unavailable")
        camera = TestCamera("test")
        await hass.data[DATA_COMPONENT].async_add_entities([camera, StillCamera()])
        service = entry.runtime_data
        password = secrets.token_urlsafe(16)
        await service.admin(
            {
                "op": "save",
                "username": "gast",
                "password": password,
                "personal": True,
                "remember": True,
                "active": True,
                "minutes": 10,
                "first": "",
                "last": "",
                "start": "",
                "end": "",
                "days": list(range(7)),
                "grants": {
                    "storage:test": {
                        "entities": [
                            "sensor.test",
                            "weather.test",
                            "camera.test",
                            "camera.still",
                            "switch.test",
                        ],
                        "edit": "original",
                        "native": True,
                        "whole": True,
                        "history": True,
                        "statistics": True,
                        "camera": True,
                        "details": True,
                    }
                },
            }
        )
        await service.admin(
            {"op": "add_origin", "origin": "https://tunnel.example.org"}
        )
        key = service.accounts["gast"]["key"]
        credentials = {"username": "gast", "password": password, "key": key}
        signed_in = collect(hass, "dashboard_share_sign_in")
        device = await check_routes(hass, credentials)
        assert signed_in[0].data == {"username": "gast"}, signed_in
        service.source.warn("gast")
        notes = _async_get_or_create_notifications(hass)
        assert "gast" in notes["dashboard_share_gast"]["message"], notes
        login = await service.guest({"op": "login", **credentials}, "", "localhost")
        native = await service.guest(
            {"op": "open", "board": "storage:test"}, login["token"], "localhost"
        )
        history = await service.guest(
            {"op": "history", "board": "storage:test", "entities": ["sensor.test"]},
            login["token"],
            "localhost",
        )
        assert "states" in history
        forecast = await service.guest(
            {
                "op": "forecast",
                "board": "storage:test",
                "entity": "weather.test",
                "kind": "daily",
            },
            login["token"],
            "localhost",
        )
        assert forecast["forecast"] == [], forecast

        async def broken(service_call):
            raise KeyError("no session")

        hass.services.async_register(
            "weather",
            "get_forecasts",
            broken,
            supports_response=SupportsResponse.ONLY,
        )
        assert await service.source.forecast("weather.test", "daily") == []

        async def call(op, **request):
            return await service.guest(
                {"op": op, "board": "storage:test", **request},
                login["token"],
                "localhost",
            )

        grant = service.accounts["gast"]["grants"]["storage:test"]
        await check_control(hass, grant, call)
        await check_control_names(hass)
        await check_texts(hass, service.source)
        await check_templates(service.source)
        calendar = TestCalendar()
        await hass.data[CALENDARS].async_add_entities([calendar])
        await check_calendar(service.source, calendar)
        account = service.accounts["gast"]
        hidden = (password, key, device, account["password"]["digest"])
        await check_repairs(hass, entry, board, hidden)
        await check_yaml_dashboard(hass, service)
        await check_statistics(hass, call)
        await check_cameras(camera, call)
        assert native["app"].endswith(".js") and "sensor.test" in native["states"]
        assert "temperature" in native["numeric"] and "date" not in native["numeric"]
        data = await service.guest(
            {"op": "read", "board": "storage:test"}, login["token"], "localhost"
        )
        assert data["items"][0]["value"] == "21", data
        await service.guest(
            {
                "op": "rename",
                "board": "storage:test",
                "revision": data["revision"],
                "index": 0,
                "name": "Zimmer",
                "label": "",
            },
            login["token"],
            "localhost",
        )
        assert (await board.async_load(False))["views"][0]["cards"][0][
            "name"
        ] == "Zimmer"
        assert await hass.config_entries.async_reload(entry.entry_id)
        assert "gast" in entry.runtime_data.accounts
        saved = await entry.runtime_data.admin({"op": "list"})
        assert {"origin": "https://tunnel.example.org", "kind": "custom"} in saved[
            "origins"
        ]
        assert not entry.runtime_data.sessions.tokens
        data = await entry.runtime_data.guest({"op": "resume"}, "", None, device)
        assert data["token"] in entry.runtime_data.sessions.tokens
        await hass.config_entries.async_remove(entry.entry_id)
        assert not hass.config_entries.async_loaded_entries("dashboard_share")
        async with ClientSession() as client:
            async with client.post(
                "http://127.0.0.1:8123/api/dashboard_share/session", json={"op": "list"}
            ) as response:
                assert response.status == 503, response.status
        print("Setup, Lovelace read/write, reload and removal passed.")
        assert not requests.found, requests.found
    finally:
        await hass.async_stop()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copytree(
            Path(__file__).resolve().parents[1] / "custom_components",
            Path(tmp) / "custom_components",
        )
        sys.path.insert(0, tmp)
        asyncio.run(run(tmp))
