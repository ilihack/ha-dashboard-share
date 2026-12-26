"""Local UI smoke test. Use synthetic data, loopback and an isolated browser context."""

import asyncio
import os
import re
import time
from types import SimpleNamespace

from aiohttp import web
from aiohttp.test_utils import TestServer
from playwright.async_api import async_playwright, expect
from support import BASE, NOW, PASSWORD, app, fixture

from share.access import Denied


async def admin_page(request):
    return web.Response(
        content_type="text/html",
        text="""
      <meta name="viewport" content="width=device-width, initial-scale=1">
      <dashboard-share-admin></dashboard-share-admin>
      <script type="module">
        if (location.search) await import("/api/dashboard_share/admin.js");
        document.querySelector("dashboard-share-admin").hass = {
          language: location.search.slice(1) || "de-DE",
          async callApi(method,path,body) {
            const r = await fetch('/api/'+path,{method,headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
            const data = await r.json();
            if (!r.ok) throw new Error(data.message);
            return data;
          }
        };
        if (!location.search) await import("/api/dashboard_share/admin.js");
      </script>
    """,
    )


# A second browser page plays the camera. No picture leaves the test.
CAMERA = """async offer => {
  const canvas = Object.assign(document.createElement("canvas"), {width: 320, height: 180});
  const context = canvas.getContext("2d");
  let track, writer;
  if (window.MediaStreamTrackGenerator) {
    // Chrome captures nothing from a canvas while its page is in the background.
    track = new MediaStreamTrackGenerator({kind: "video"});
    writer = track.writable.getWriter();
  } else track = canvas.captureStream(20).getVideoTracks()[0];
  setInterval(() => {
    context.fillRect(0, 0, 320, Date.now() % 180);
    writer?.write(new VideoFrame(canvas, {timestamp: performance.now() * 1000}));
  }, 50);
  const peer = window.camera = new RTCPeerConnection();
  await peer.setRemoteDescription({type: "offer", sdp: offer});
  for (const media of peer.getTransceivers()) {
    if (media.receiver.track.kind !== "video") continue;
    media.direction = "sendonly";
    await media.sender.replaceTrack(track);
  }
  const found = new Promise(done => peer.onicecandidate = done);
  await peer.setLocalDescription(await peer.createAnswer());
  await found;
  return peer.localDescription.sdp;
}"""


async def check_cameras(source, page, guest, frame):
    """Open standard cards with a picture, a live view and a monthly value."""
    tasks = set()
    running = set()

    def camera_offer(eid, offer, session, send):
        async def answer():
            send({"type": "answer", "answer": await page.evaluate(CAMERA, offer)})

        running.add(session)
        task = asyncio.create_task(answer())
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        return lambda: running.remove(session)

    source.camera_offer = camera_offer
    await frame.get_by_role("tab", name="Cameras").click()
    await expect(frame.locator("hui-statistic-card")).to_contain_text("153")
    await expect(frame.locator("hui-history-graph-card canvas").first).to_be_visible()
    door = frame.locator("hui-tile-card").filter(has_text="Kellertür")
    await expect(door).to_contain_text("Offen")
    await expect(door.locator("ha-state-icon ha-icon")).to_have_js_property(
        "icon", "mdi:door-open"
    )
    await expect(frame.locator("hui-image img")).to_have_js_property(
        "naturalWidth", 256
    )
    await expect(frame.locator("hui-calendar-card")).to_contain_text("Müll")
    blind = frame.locator("hui-tile-card").filter(has_text="Jalousie")
    await blind.locator("ha-control-button").first.click()
    async with asyncio.timeout(5):
        while source.called[0] != "cover":
            await asyncio.sleep(0.05)
    assert source.called[1:] == ("open_cover", {"entity_id": "cover.blind"})
    video = frame.locator("ha-web-rtc-player video")
    await expect(video).to_have_count(1)
    # WebKit for Linux comes without codecs for live views.
    if await page.evaluate("RTCRtpReceiver.getCapabilities('video')?.codecs.length"):
        await expect(video).to_have_js_property("videoWidth", 320, timeout=15000)
        assert len(running) == 1, running
        # After an outage, the card starts a new one.
        before = {*running}
        await guest.context.set_offline(True)
        await expect(frame.get_by_text("Verbindung getrennt").first).to_be_visible(
            timeout=9000
        )
        await guest.context.set_offline(False)
        async with asyncio.timeout(15):
            while running == before or len(running) != 1:
                await asyncio.sleep(0.1)
        await video.scroll_into_view_if_needed()
        await expect(video).to_have_js_property("paused", False, timeout=15000)
    await frame.get_by_role("tab", name="Second").click()
    await expect(video).to_have_count(0)
    async with asyncio.timeout(5):
        while running:
            await asyncio.sleep(0.1)


async def check_reads(source, guest):
    """A slow read holds up neither other cards nor actions."""
    statistics, finish = source.statistics, asyncio.Event()

    async def slow(*args):
        await finish.wait()
        return []

    source.statistics = slow
    async with asyncio.timeout(5):
        await guest.frames[1].evaluate(
            """async () => {
            const {connection} = document.querySelector("home-assistant").hass;
            connection.sendMessagePromise({type: "recorder/get_statistics_metadata",
                statistic_ids: ["sensor.heating"]});
            const read = () => connection.sendMessagePromise({
                type: "history/history_during_period", entity_ids: ["sensor.room"]});
            await Promise.all(Array.from({length: 7}, read));
        }"""
        )
    finish.set()
    source.statistics = statistics


async def check_connection(source, guest, frame):
    """Losing the network neither signs the guest out nor closes the dashboard."""
    lost = frame.get_by_text("Verbindung getrennt", exact=False).first
    await guest.context.set_offline(True)
    await expect(lost).to_be_visible(timeout=9000)
    source.states["sensor.room"].state = "19.5"
    await expect(frame.get_by_text("Hello Lovelace 23.5")).to_be_visible()
    # Cards wait for the connection instead of showing an error.
    read = asyncio.create_task(
        guest.frames[1].evaluate(
            """document.querySelector("home-assistant").hass.callWS(
            {type: "recorder/get_statistics_metadata", statistic_ids: ["sensor.heating"]})"""
        )
    )
    await asyncio.sleep(0.5)
    assert not read.done()
    await guest.context.set_offline(False)
    await expect(frame.get_by_text("Hello Lovelace 19.5")).to_be_visible(timeout=9000)
    await expect(lost).to_be_hidden()
    assert (await read)[0]["statistic_id"] == "sensor.heating"
    source.states["sensor.room"].state = "23.5"
    # A dashboard that was still loading starts over.
    await guest.route("**/panel.html", lambda route: route.abort())
    async with guest.expect_event("requestfailed", timeout=9000):
        source.config["views"][1]["title"] = "Second view"
    await guest.context.set_offline(True)
    await asyncio.sleep(5)
    await guest.unroute("**/panel.html")
    await guest.context.set_offline(False)
    await expect(frame.get_by_role("tab", name="Second view")).to_be_visible(
        timeout=18000
    )


async def check_conditions(page):
    """Decide conditions like Core, and leave open what a guest cannot know."""

    def state(entity="a.on", **rest):
        return {"condition": "state", "entity_id": entity, **rest}

    def number(entity="a.n", **rest):
        return {"condition": "numeric_state", "entity_id": entity, **rest}

    def combine(kind, *parts):
        return {"condition": kind, "conditions": [*parts]}

    yes, no, unknown = state(state="on"), state(state="off"), state("a.x", state="on")
    cases = [
        (yes, True),
        (no, False),
        (unknown, None),
        (state(state=["off", "on"]), True),
        (state(state="a.helper"), True),
        (state(attribute="mode", state="eco"), True),
        (state(["a.on", "a.n"], state="on"), False),
        (state(["a.on", "a.n"], state="on", match="any"), True),
        (state(state="on", **{"for": {"minutes": 4}}), True),
        (state(state="on", **{"for": "00:10:00"}), False),
        (state("a.n", state="5", **{"for": 1}), None),
        (number(above=4), True),
        (number(above=5), False),
        (number(above=4, below="a.limit"), True),
        (number(below="4.5"), False),
        (number("a.on", above=0), None),
        (number("a.gone", below=9), False),
        (number(above="a.on"), None),
        (number("a.on", attribute="level", above=6), True),
        (number(above=1, value_template="{{ 1 }}"), None),
        (combine("and"), True),
        (combine("and", yes, unknown), None),
        (combine("and", no, unknown), False),
        (combine("or", yes, unknown), True),
        (combine("or"), False),
        (combine("not", no), True),
        (combine("not", no, unknown), None),
        (combine("not", combine("and", yes, no)), True),
        ({"condition": "template", "value_template": "yes"}, True),
        ({"condition": "template", "value_template": "on"}, False),
        ({"condition": "template", "value_template": "unapproved"}, None),
        ({"condition": "sun", "after": "sunset"}, None),
    ]
    states = {
        "a.on": {"s": "on", "a": {"mode": "eco", "level": 7}, "lc": 300},
        "a.n": {"s": "5", "a": {}, "lc": 0},
        "a.limit": {"s": "6", "a": {}},
        "a.helper": {"s": "on", "a": {}},
        "a.gone": {"s": "unavailable", "a": {}},
    }
    results = await page.evaluate(
        """async ([conditions, states]) => {
        const {decide} = await import("/api/dashboard_share/conditions.js");
        if (states["a.on"].lc) states["a.on"].lc = Date.now() / 1000 - 300;
        const texts = {yes: true, on: "on"};
        return conditions.map(node => decide(node, states, text => texts[text]) ?? null);
        }""",
        [[condition for condition, _ in cases], states],
    )
    for (condition, want), got in zip(cases, results, strict=True):
        assert got == want, (condition, want, got)


async def check_button(source, frame):
    """A guest triggers an approved action, with or without other controls."""
    source.called = None
    await frame.get_by_text("Open door").click()
    async with asyncio.timeout(5):
        while not source.called:
            await asyncio.sleep(0.05)
    data = {"channel": 1, "entity_id": "lock.house"}
    assert source.called == ("door", "open", data), source.called


async def check_templates(service, frame):
    """Without approval, only simple reads work. With it, Home Assistant evaluates."""
    raw = frame.get_by_text("Signed in as {{ user }}")
    await expect(raw).to_be_visible()
    warm = frame.get_by_text("Warm enough")
    await expect(warm).to_be_visible()
    service.accounts["gast"]["grants"]["house"]["templates"] = True
    # The dashboard loads again and returns to the open tab.
    await expect(raw).to_have_count(0, timeout=9000)
    await expect(frame.get_by_text("Signed in as gast")).to_be_visible(timeout=18000)
    await expect(raw).to_have_count(0)
    service.source.states["sensor.room"].state = "20.5"
    await expect(frame.get_by_text("Hello Lovelace 20.5")).to_be_visible(timeout=9000)
    await expect(warm).to_be_hidden()
    service.source.states["sensor.room"].state = "23.5"


async def check_remembered_device(service, guest, frame):
    """Neither a restart nor a new page asks for the password again."""
    tile = frame.locator("hui-tile-card")
    await frame.get_by_role("tab", name="Wohnbereich").click()
    await expect(tile).to_be_visible()
    service.sessions.tokens.clear()
    service.source.states["sensor.room"].state = "18.5432"
    await expect(tile).to_contain_text("18,5\N{NO-BREAK SPACE}°C", timeout=9000)
    await guest.reload()
    await expect(tile).to_be_visible(timeout=18000)
    await expect(guest.locator("#login")).to_be_hidden()
    await check_access_time(service, guest, frame, tile)
    # Without a network, the server hears later that this device signed out.
    await guest.context.set_offline(True)
    await guest.locator("#options").click()
    await guest.get_by_text("Abmelden").click()
    await expect(guest.locator("#login")).to_be_visible()
    await expect(guest.get_by_text("Verbindung unterbrochen.")).to_be_visible()
    await guest.context.set_offline(False)
    assert service.accounts["gast"]["devices"]
    await guest.reload()
    await expect(guest.locator("#login")).to_be_visible()
    assert not service.accounts["gast"]["devices"]
    await guest.reload()
    await expect(guest.locator("#login")).to_be_visible()


async def check_access_time(service, guest, frame, tile):
    """A tablet on the wall goes on by itself when its next access time begins."""

    async def hurry(route):
        response = await route.fetch()
        text = (await response.text()).replace("300000", "1000")
        await route.fulfill(response=response, body=text)

    await guest.route("**/guest.js", hurry)
    await guest.reload()
    await expect(tile).to_be_visible(timeout=18000)
    # An action notices the end before the next regular update.
    service.accounts["gast"]["first"] = "2030-01-01"
    await frame.get_by_role("switch").first.press("Space")
    await expect(guest.locator("#login")).to_be_visible(timeout=2000)
    await asyncio.sleep(2)
    await expect(tile).to_have_count(0)
    service.accounts["gast"]["first"] = ""
    await expect(tile).to_be_visible(timeout=18000)
    await guest.unroute("**/guest.js")


FAILURE = "Das Gerät hat den Befehl nicht ausgeführt."


async def check_quick_answer(source, frame):
    """Guests see what they switched without waiting for the next regular update."""
    lamp = source.states["light.room"]
    switch = frame.get_by_role("switch").first
    control = source.control

    async def turn_off(*args):
        await control(*args)
        asyncio.get_running_loop().call_later(0.3, setattr, lamp, "state", "off")

    source.control = turn_off
    await expect(switch).to_be_checked()
    # Right after an update, the next one is four seconds away.
    previous = lamp.attributes["friendly_name"]
    lamp.attributes["friendly_name"] = "Leselampe"
    await expect(frame.get_by_text("Leselampe")).to_be_visible(timeout=9000)
    await switch.press("Space")
    await expect(switch).not_to_be_checked(timeout=1000)
    await asyncio.sleep(2.2)
    await expect(switch).not_to_be_checked(timeout=100)
    assert source.called[:2] == ("light", "turn_off"), source.called
    lamp.attributes["friendly_name"] = previous
    lamp.state = "on"
    source.control = control
    await expect(switch).to_be_checked(timeout=9000)


async def check_failing_device(source, frame):
    """Name a failure where Home Assistant does. The guest stays signed in."""
    control = source.control

    async def fail(*args):
        raise Denied("action_failed", 409)

    source.control = fail
    await frame.get_by_role("switch").first.press("Space")
    await expect(frame.get_by_text(FAILURE, exact=False).first).to_be_visible()
    source.control = control


async def check_save_position(page):
    save = page.locator("form [type=submit]")
    await expect(save).to_have_count(1)
    for width, height in ((375, 810), (1070, 920)):
        await page.set_viewport_size({"width": width, "height": height})
        for fraction in (0, 0.5, 1):
            await page.locator(".page").evaluate(
                "(el, fraction) => el.scrollTop = fraction * (el.scrollHeight - el.clientHeight)",
                fraction,
            )
            box = await save.bounding_box()
            assert box and 0 <= width - box["x"] - box["width"] <= 32, box
            assert 0 <= height - box["y"] - box["height"] <= 32, box
        last = await page.locator(".boards article").last.bounding_box()
        assert last and last["y"] + last["height"] <= box["y"], last
    await page.locator(".page").evaluate("el => el.scrollTop = 0")


async def main():
    service = fixture()
    view = service.source.config["views"][0]
    view["type"] = "sections"
    section = view["sections"][0]
    section["type"] = "grid"
    section["cards"][0].pop("tap_action")
    section["cards"][-1] = {"type": "custom:demo-test", "title": "Custom works"}
    door = {
        "action": "perform-action",
        "perform_action": "door.open",
        "target": {"entity_id": "lock.house"},
        "data": {"channel": 1},
    }
    section["cards"].append(
        {"type": "button", "name": "Open door", "icon": "mdi:door", "tap_action": door}
    )
    service.source.config["views"][1] = {
        "title": "Second",
        "cards": [
            {
                "type": "markdown",
                "content": "Hello Lovelace {{ states('sensor.room') }}",
            },
            {"type": "markdown", "content": "Signed in as {{ user }}"},
            {
                "type": "markdown",
                "content": "Warm enough",
                "visibility": [
                    {"condition": "numeric_state", "entity": "sensor.room", "above": 22}
                ],
            },
        ],
    }
    service.source.config["views"].append(
        {
            "title": "Floor",
            "cards": [
                {
                    "type": "custom:fp2-floorplan-card-v2",
                    "floorplan": {
                        "elements": [{"type": "state-label", "entity": "sensor.room"}]
                    },
                }
            ],
        }
    )
    service.source.config["views"].append(
        {
            "title": "Cameras",
            # Other layouts move cards while they load, which restarts live views in old
            # frontends.
            "type": "sections",
            "sections": [
                {
                    "type": "grid",
                    "cards": [
                        {"type": "picture-entity", "entity": "camera.door"},
                        {
                            "type": "picture-entity",
                            "entity": "camera.door",
                            "camera_view": "live",
                        },
                        {
                            "type": "statistic",
                            "entity": "sensor.heating",
                            "stat_type": "change",
                            "period": {"calendar": {"period": "month"}},
                        },
                        {"type": "history-graph", "entities": ["sensor.heating"]},
                        {"type": "tile", "entity": "binary_sensor.door"},
                        {
                            "type": "tile",
                            "entity": "cover.blind",
                            "features": [{"type": "cover-open-close"}],
                        },
                        {
                            "type": "calendar",
                            "initial_view": "listWeek",
                            "entities": ["calendar.waste"],
                        },
                    ],
                }
            ],
        }
    )
    for eid, name, features in (
        ("camera.door", "Haustür", 2),
        ("sensor.heating", "Heizung", 0),
        ("binary_sensor.door", "Kellertür", 0),
        ("calendar.waste", "Müllabfuhr", 0),
        ("cover.blind", "Jalousie", 3),
    ):
        service.source.states[eid] = SimpleNamespace(
            entity_id=eid,
            state="on",
            last_updated=NOW,
            last_changed=NOW,
            attributes={"friendly_name": name, "supported_features": features},
        )
    service.source.states["binary_sensor.door"].attributes["device_class"] = "door"

    async def history(entities):
        points = [{"lu": time.time() - hour * 3600, "s": str(hour)} for hour in (3, 1)]
        return dict.fromkeys(entities, points)

    service.source.history = history
    test = app(service, admin=True)
    test.router.add_get("/", admin_page)
    async with TestServer(test, host="127.0.0.1") as server, async_playwright() as pw:
        kind = os.getenv("BROWSER", "chromium")
        options = {}
        if kind == "chromium":
            # Both ends of the live view run in this browser.
            options["args"] = ["--disable-features=WebRtcHideLocalIpsWithMdns"]
            options["channel"] = os.getenv("BROWSER_CHANNEL")
        browser = await getattr(pw, kind).launch(headless=True, **options)
        page = await browser.new_page(viewport={"width": 1070, "height": 920})
        page.set_default_timeout(6000)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        await page.goto(str(server.make_url("/")))
        await expect(page.get_by_text("Deine erste Freigabe")).to_be_visible()
        await expect(page.locator(".guest-url a")).to_have_count(4)
        await expect(page.locator("header img")).to_have_js_property(
            "naturalWidth", 256
        )
        await page.set_viewport_size({"width": 375, "height": 810})
        await page.get_by_role("button", name="Neue Freigabe").click()
        assert await page.locator(".page").evaluate(
            "el => el.scrollWidth <= el.clientWidth && el.scrollTop === 0"
        )
        await page.set_viewport_size({"width": 1070, "height": 920})
        await expect(page.locator(".timezone")).to_contain_text("Europe/Berlin")
        await expect(page.locator("form h2 ha-icon")).to_have_count(3)
        await page.locator("[name=username]").fill("gast")
        password = page.locator("[name=password]")
        await page.get_by_role("button", name="Kennwort erzeugen").click()
        await expect(password).to_have_value(
            re.compile("^[a-z2-9]{5}(-[a-z2-9]{5}){3}$")
        )
        await expect(password).to_be_visible()
        await password.fill(PASSWORD)
        await page.get_by_text("Wohnung", exact=True).click()
        whole = page.get_by_role("checkbox", name="Gesamtes Dashboard", exact=False)
        await expect(whole).not_to_be_checked()
        await expect(
            page.get_by_text("Wähle mindestens einen Tab aus.")
        ).to_be_visible()
        await page.get_by_text("Wohnbereich", exact=True).click()
        await expect(
            page.get_by_text("Nur diese Tabs werden freigegeben: Wohnbereich")
        ).to_be_visible()
        await whole.check()
        await expect(page.get_by_text("Ohne Auswahl", exact=False)).to_be_visible()
        fp2 = page.get_by_role("checkbox", name="FP2-Karten", exact=False)
        await expect(fp2).not_to_be_checked()
        await fp2.check()
        await expect(
            page.get_by_text("Wohnbereich / Second / Floor", exact=False)
        ).to_be_visible()
        await fp2.uncheck()
        await expect(
            page.get_by_text("Wohnbereich / Second / Floor", exact=False)
        ).to_have_count(0)
        await page.get_by_text("Alle auswählen").click()
        await expect(page.get_by_text("Ohne Auswahl", exact=False)).to_be_hidden()
        await expect(page.get_by_text("Auswahl aufheben")).to_be_visible()
        await page.get_by_text("Open door · door.open · channel: 1").click()
        await page.get_by_text("Vollständige Lovelace-Konfiguration freigeben").click()
        await page.get_by_text("Geräte bedienen", exact=True).click()
        lamp = page.get_by_role("checkbox", name="Stehlampe (light.room)", exact=True)
        blind = page.get_by_role("checkbox", name="Jalousie (cover.blind)", exact=True)
        await expect(lamp).to_be_checked()
        await expect(blind).not_to_be_checked()
        await blind.check()
        await page.get_by_text("Kameras mit Bild", exact=False).click()
        await page.get_by_text("Verlauf der letzten 24 Stunden").click()
        await page.get_by_text("Termine ausgewählter Kalender").click()
        await page.get_by_text("Monats- und Jahreswerte", exact=False).click()
        await page.get_by_text("Angemeldet bleiben erlauben").click()
        await page.locator("select").select_option("original")
        await page.get_by_text("Entitäten anklickbar", exact=False).click()
        await check_save_position(page)
        await page.locator("[type=submit]").click()
        await expect(page.locator(".save-action")).to_have_count(0)
        await expect(page.get_by_text("Sperren")).to_be_visible()
        await expect(page.get_by_text("Monatswerte · Kameras")).to_be_visible()
        # General links would not work. Only the account offers links to copy.
        await expect(page.get_by_text("Neuen Link erzeugen")).to_be_visible()
        await expect(page.get_by_text("Link kopieren")).to_have_count(4)
        invitation = "/guest#gast/" + service.accounts["gast"]["key"]
        await expect(
            page.get_by_text("Freigabe gespeichert.", exact=False)
        ).to_be_visible()
        await page.set_viewport_size({"width": 375, "height": 810})
        await page.get_by_text("Eigene Remote-URL hinzufügen").click()
        await page.locator(".link-editor input").fill("https://tunnel.example.org/")
        service.source.apps = [("cloudflare", "https://auto.example.org")]
        await page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        await expect(page.get_by_text("Cloudflare Tunnel", exact=True)).to_have_count(2)
        await expect(page.locator(".link-editor input")).to_have_value(
            "https://tunnel.example.org/"
        )
        service.source.apps = []
        await page.get_by_text("Adresse hinzufügen", exact=True).click()
        link = page.get_by_role(
            "link",
            name="https://tunnel.example.org/api/dashboard_share/guest",
            exact=True,
        )
        await expect(link).to_be_visible()
        assert await page.locator(".page").evaluate(
            "el=>el.scrollWidth <= el.clientWidth"
        )
        await page.reload()
        await expect(link).to_be_visible()
        if kind == "chromium":
            await page.context.grant_permissions(["clipboard-read", "clipboard-write"])
        await expect(page.get_by_text("Neuen Link erzeugen")).to_be_hidden()
        await page.get_by_text("Persönlicher Link", exact=True).click()
        await page.get_by_role(
            "button", name="Link kopieren · Eigene externe Adresse"
        ).click()
        await expect(page.get_by_text("Gastlink kopiert.")).to_be_visible()
        if kind == "chromium":
            assert (
                await page.evaluate("navigator.clipboard.readText()")
                == "https://tunnel.example.org/api/dashboard_share" + invitation
            )
        page.once("dialog", lambda dialog: asyncio.create_task(dialog.accept()))
        await page.get_by_role("button", name="Entfernen", exact=True).click()
        await expect(link).to_have_count(0)
        await page.set_viewport_size({"width": 1070, "height": 920})
        guest = await browser.new_page(
            has_touch=True, viewport={"width": 375, "height": 810}
        )
        guest.set_default_timeout(6000)
        guest.on("pageerror", lambda e: errors.append(str(e)))

        for tag, want in (
            ("zz", "en"),
            ("deceptive", "en"),
            ("de-AT", "de"),
            ("EN_us", "en"),
        ):
            await guest.goto(str(server.make_url(BASE + "/guest?lang=" + tag)))
            await expect(guest.locator("#lang")).to_have_value(want)
            await expect(guest.locator("h1")).to_have_text(
                "Guest access" if want == "en" else "Gastzugang"
            )
        await expect(guest.locator("header img")).to_have_js_property(
            "naturalWidth", 256
        )
        await check_conditions(guest)
        await guest.locator("#lang").select_option("de")
        await expect(guest.locator("#login button")).to_have_text("Anmelden")

        rest = []
        guest.on(
            "request",
            lambda r: (
                rest.append(r.url)
                if "/api/" in r.url and BASE + "/" not in r.url
                else None
            ),
        )

        async def sign_in(locale):
            url = str(server.make_url(BASE + "/guest?lang=" + locale))
            await guest.goto(url)
            await expect(guest.locator("[name=username]")).to_be_editable()
            # Pasting the link into the open page does not load it again.
            await guest.goto(url + invitation.removeprefix("/guest"))
            await expect(guest.locator("[name=username]")).to_have_value("gast")
            await expect(guest.locator("[name=username]")).not_to_be_editable()
            await guest.locator("[name=password]").fill(PASSWORD)
            await guest.locator("[name=remember]").check()
            await guest.get_by_text(
                "Anmelden" if locale == "de" else "Sign in", exact=True
            ).click()
            frame = guest.frame_locator("iframe")
            await expect(frame.locator("hui-tile-card")).to_be_visible(timeout=18000)
            for entry in ("sidebar-notifications", "sidebar-profile"):
                item = frame.locator(f"ha-sidebar #{entry}")
                await expect(item).to_have_count(1)
                await expect(item).to_have_css("display", "none")
            await expect(frame.locator("hui-entities-card")).to_be_visible()
            await expect(frame.get_by_text("Custom works")).to_be_visible()
            if locale == "de":
                await expect(
                    frame.get_by_role("tab", name="Wohnbereich")
                ).to_be_visible()
            else:
                await expect(frame.get_by_role("tab", name="Second")).to_have_count(0)
            await expect(
                frame.locator('demo-test[data-checked="true"]')
            ).to_be_visible()
            await expect(guest.locator("dialog")).to_be_hidden()
            await expect(guest.locator("#status")).to_be_empty()
            await frame.get_by_text("Custom works").click()
            await expect(guest.locator("dialog")).to_be_hidden()
            await expect(guest.locator("#status")).to_be_empty()
            assert await guest.frames[1].evaluate(
                """document.querySelector("home-assistant").hass
                .callApi("GET", "states").then(() => false, () => true)"""
            )
            assert not rest, rest
            # Like Core, name the start of saved states. Live ones have none.
            saved = await guest.frames[1].evaluate(
                """start_time => new Promise(done =>
                document.querySelector("home-assistant").hass.connection
                .subscribeMessage(done, {type: "history/stream", start_time,
                    entity_ids: ["sensor.room"]}))""",
                NOW.isoformat(),
            )
            assert saved.get("start_time") == NOW.timestamp(), saved
            clicked = await frame.locator("demo-test").get_attribute("data-clicked")
            assert clicked == ("true" if locale == "de" else None)
            return frame

        frame = await sign_in("de")
        service.source.states["sensor.room"].state = "23.5"
        await expect(frame.get_by_text("23,5", exact=False).first).to_be_visible(
            timeout=9000
        )
        await check_quick_answer(service.source, frame)
        await check_failing_device(service.source, frame)
        await check_button(service.source, frame)
        await frame.locator("hui-tile-card").click()
        await expect(frame.get_by_role("dialog")).to_be_visible()
        await frame.get_by_role("button", name="Schließen").first.click()
        await frame.get_by_role("tab", name="Second").click()
        await expect(frame.get_by_text("Hello Lovelace 23.5")).to_be_visible()
        await check_connection(service.source, guest, frame)
        await frame.get_by_role("tab", name="Second view").click()
        await check_templates(service, frame)
        await check_reads(service.source, guest)
        await check_cameras(service.source, page, guest, frame)
        await page.reload()
        await expect(
            page.get_by_text("Offene Sitzungen: 1 · Gemerkte Geräte: 1 · Letzte")
        ).to_be_visible()
        assert BASE + "/guest" in guest.url
        await guest.locator("#options").click()
        await expect(guest.get_by_text("Umbenennen").first).to_be_visible()
        await guest.locator("#close").click()
        await check_remembered_device(service, guest, frame)
        await page.goto(str(server.make_url("/?zz")))
        await page.get_by_role("button", name="Edit", exact=True).click()
        await page.get_by_role(
            "checkbox", name="Share entire dashboard", exact=False
        ).uncheck()
        await page.get_by_text("Wohnbereich", exact=True).click()
        await page.get_by_text("Share selected tab configurations", exact=False).click()
        await page.locator("select").select_option("none")
        await page.get_by_text("Clickable entities", exact=False).click()
        await page.get_by_text("Control devices", exact=True).click()
        await page.get_by_text("Select all", exact=True).click()
        await page.get_by_text("Open door · door.open · channel: 1").click()
        await check_save_position(page)
        await page.locator("[type=submit]").click()
        await expect(page.locator(".save-action")).to_have_count(0)
        await expect(page.get_by_text("Disable", exact=True)).to_be_visible()
        frame = await sign_in("zz")
        assert (
            await guest.frames[1].evaluate(
                "document.querySelector('home-assistant').hass.language"
            )
            == "en"
        )
        await frame.locator("hui-tile-card").click()
        await frame.locator("hui-tile-card").tap()
        await frame.locator("demo-test").hover()
        await expect(frame.locator("demo-test")).to_have_css("cursor", "default")
        await frame.locator("demo-test").tap()
        assert await frame.locator("demo-test").get_attribute("data-clicked") is None
        await check_button(service.source, frame)
        service.source.called = None
        await frame.get_by_role("switch").first.press("Space")
        await frame.locator("hui-entities-card span.switch").first.click()
        await expect(frame.get_by_role("switch").first).to_be_checked()
        await guest.wait_for_timeout(600)
        assert service.source.called is None
        await expect(guest.locator("dialog")).to_be_hidden()
        await guest.locator("#options").click()
        await expect(guest.locator("dialog")).to_be_visible()
        await guest.locator("#close").click()
        await expect(frame.get_by_role("dialog")).to_have_count(0)
        await page.get_by_text("Disable", exact=True).click()
        await expect(guest.locator("#login")).to_be_visible(timeout=14000)
        await expect(guest.locator("#mount")).to_be_empty()
        # Newer frontends show the message of a failed action and pass the error on.
        # The video player of older ones can start twice after an outage.
        known = (FAILURE, "local offer")
        assert all(any(part in error for part in known) for error in errors), errors
        await browser.close()
        print(
            "DE/EN admin and guest, native Lovelace, custom resource, cameras, statistics, details, navigation, revocation passed."
        )


if __name__ == "__main__":
    asyncio.run(main())
