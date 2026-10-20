"""The voice widget in a real headless Chromium: resume a paused session from any tab.

The page under test is the widget's own HTML and script, served at a fake
origin. The LiveKit client library is replaced by an in-page stub (`__lk`
records every Room and lets a test fire room events), the frontend's
`/session/live`, `/token` and `/session/end` routes are answered by the test,
and NiceGUI's `emitEvent` bridge is recorded in `__emitted`. Assertions read
the DOM and the requests the page made, so the widget's internals can change
freely.
"""

import json
import re

import pytest

from frontend.livekit_widget import _AUDIO_WIDGET_HTML, _AUDIO_WIDGET_JS
from playwright.async_api import async_playwright

ORIGIN = "http://glean.test"
ROOM = "newsletter-a184df0f1562"

# Stand-in for livekit-client's UMD bundle: just enough surface for the widget.
_LIVEKIT_STUB = """
<script>
window.__emitted = [];
window.emitEvent = (name, args) => window.__emitted.push({ name, args });
window.__lk = { rooms: [], agentPresent: true };
(() => {
class Room {
  constructor() {
    this.handlers = {}; this.state = 'disconnected';
    this.remoteParticipants = new Map();
    this.localParticipant = {
      identity: null,
      publishTrack: async () => {},
      sendText: async () => {},
    };
    window.__lk.rooms.push(this);
  }
  on(ev, fn) { (this.handlers[ev] ||= []).push(fn); return this; }
  once(ev, fn) { return this.on(ev, fn); }
  off(ev, fn) { this.handlers[ev] = (this.handlers[ev] || []).filter(f => f !== fn); return this; }
  emit(ev, ...args) { for (const fn of this.handlers[ev] || []) fn(...args); }
  async connect(url, token) {
    this.url = url; this.token = token; this.state = 'connected';
    this.localParticipant.identity = JSON.parse(atob(token)).identity;
    if (window.__lk.agentPresent) this.remoteParticipants.set('agent', { trackPublications: new Map() });
  }
  async disconnect() {
    // __lk.deferDisconnect: hold the leave until the test calls __lk.finishDisconnect().
    if (window.__lk.deferDisconnect) {
      await new Promise((resolve) => { window.__lk.finishDisconnect = resolve; });
    }
    this.state = 'disconnected'; this.emit('disconnected', 'CLIENT_INITIATED');
  }
  async startAudio() {}
  get canPlaybackAudio() { return true; }
}
window.LivekitClient = {
  Room,
  RoomEvent: {
    TrackSubscribed: 'trackSubscribed', TrackUnsubscribed: 'trackUnsubscribed',
    DataReceived: 'dataReceived', TranscriptionReceived: 'transcriptionReceived',
    AudioPlaybackStatusChanged: 'audioPlaybackChanged', Disconnected: 'disconnected',
    Reconnecting: 'reconnecting', Reconnected: 'reconnected',
    ParticipantConnected: 'participantConnected',
  },
  Track: { Kind: { Audio: 'audio' } },
  ParticipantKind: { AGENT: 'agent' },
  DisconnectReason: {
    CLIENT_INITIATED: 'CLIENT_INITIATED', DUPLICATE_IDENTITY: 'DUPLICATE_IDENTITY',
    ROOM_DELETED: 'ROOM_DELETED', ROOM_CLOSED: 'ROOM_CLOSED',
  },
  createLocalAudioTrack: async () => ({
    isMuted: false,
    // __lk.deferMute: hold the first mute until the test calls __lk.finishMute().
    mute: async function () {
      if (window.__lk.deferMute) {
        await new Promise((resolve) => { window.__lk.finishMute = resolve; });
      }
      this.isMuted = true;
    },
    unmute: async function () { this.isMuted = false; },
    stop: () => { window.__lk.micStops = (window.__lk.micStops || 0) + 1; },
  }),
};
})();
</script>
"""


def _page_html() -> str:
    # The real bundle is pinned with SRI, so it can't be swapped on the wire.
    widget_js = re.sub(
        r"<script src=\"[^\"]*livekit-client[^\"]*\"[^>]*></script>",
        "",
        _AUDIO_WIDGET_JS,
    )
    return f"<!doctype html><html><head><meta charset='utf-8'></head><body>{_LIVEKIT_STUB}{_AUDIO_WIDGET_HTML}{widget_js}</body></html>"


def _fake_token(room: str, identity: str) -> str:
    import base64

    return base64.b64encode(
        json.dumps({"room": room, "identity": identity}).encode()
    ).decode()


class Server:
    """Answers the frontend routes and records every request the page made."""

    def __init__(self) -> None:
        self.live: dict = {"state": "none", "now": "2026-10-18T07:40:00+00:00"}
        self.token_status = 200
        self.token_statuses: list[int] = []  # served first, one per /token call
        self.requests: list[str] = []
        self.ended: list[str] = []
        self.live_gate = None  # an asyncio.Event holding /session/live open
        self.token_gate = None  # an asyncio.Event holding /token open
        self.live_fails = False  # /session/live drops the connection

    async def handle(self, route) -> None:
        req = route.request
        path = req.url.removeprefix(ORIGIN)
        if path == "/":
            await route.fulfill(content_type="text/html", body=_page_html())
            return
        self.requests.append(f"{req.method} {path}")
        if path.startswith("/session/live"):
            if self.live_fails:
                await route.abort()
                return
            if self.live_gate:
                await self.live_gate.wait()
            await route.fulfill(json=self.live)
        elif path.startswith("/token"):
            if self.token_gate:
                await self.token_gate.wait()
            room = re.search(r"room=([^&]+)", path)
            name = room.group(1) if room else "newsletter-fresh0000000"
            identity = self.live.get("identity") if room else "user-fresh000"
            status = (
                self.token_statuses.pop(0) if self.token_statuses else self.token_status
            )
            if status != 200:
                await route.fulfill(status=status, json={"error": "Session ended"})
            else:
                await route.fulfill(
                    json={
                        "token": _fake_token(name, identity),
                        "url": "wss://lk.test",
                        "room": name,
                    }
                )
        elif path.startswith("/session/end"):
            self.ended.append(json.loads(req.post_data)["room"])
            await route.fulfill(json={"ended": self.ended[-1]})
        else:
            await route.fulfill(status=404)

    def calls(self, prefix: str) -> list[str]:
        return [r for r in self.requests if r.split(" ", 1)[1].startswith(prefix)]


@pytest.fixture
async def browser():
    async with async_playwright() as p:
        b = await p.chromium.launch()
        yield b
        await b.close()


@pytest.fixture
async def open_page(browser):
    """Open the widget with `server` answering its routes; returns (page, server)."""
    pages = []

    async def _open(server: Server, *, at: str | None = None, init: str = ""):
        ctx = await browser.new_context()
        if at:
            await ctx.add_init_script(f"Date.now = () => Date.parse('{at}');")
        if init:
            await ctx.add_init_script(init)
        page = await ctx.new_page()
        page.set_default_timeout(5000)
        await page.route(f"{ORIGIN}/**", server.handle)
        await page.goto(f"{ORIGIN}/")
        pages.append(ctx)
        return page

    yield _open
    for ctx in pages:
        await ctx.close()


async def _visible(page, selector: str) -> bool:
    return await page.locator(selector).is_visible()


def _paused() -> dict:
    return {
        "state": "paused",
        "room": ROOM,
        "identity": "user-43c9c244",
        "left_at": "2026-10-18T07:39:21+00:00",
        "now": "2026-10-18T07:39:52+00:00",
    }


async def _offered(page, button: str = "#lk-resume") -> None:
    await page.wait_for_function(
        f"document.querySelector('{button}').offsetParent !== null"
    )


async def test_returning_to_a_paused_session_offers_resume_without_connecting(
    open_page,
):
    server = Server()
    server.live = _paused()

    page = await open_page(server, at="2026-10-18T07:39:52+00:00")
    await _offered(page)

    assert (
        await page.locator("#lk-status").text_content()
        == "Session paused · ends in 2:29"
    )
    assert await _visible(page, "#lk-resume")
    assert await _visible(page, "#lk-new")
    assert not await _visible(page, "#lk-connect")
    assert server.calls("/token") == []
    assert await page.evaluate("__lk.rooms.length") == 0
    emitted = await page.evaluate("__emitted")
    assert {"name": "lk_restore", "args": {"room": ROOM, "preview": True}} in emitted


async def test_refreshing_the_same_tab_offers_resume_instead_of_auto_connecting(
    open_page,
):
    server = Server()
    server.live = _paused()
    saved = json.dumps({"room": ROOM, "identity": "user-43c9c244"})

    page = await open_page(
        server, init=f"sessionStorage.setItem('lk_session', '{saved}')"
    )
    await _offered(page)
    await page.wait_for_timeout(1000)  # the old auto-reconnect fired after 600ms

    assert server.calls("/token") == []
    assert await page.evaluate("__lk.rooms.length") == 0


async def test_resume_joins_the_paused_room_as_the_user_who_left(open_page):
    server = Server()
    server.live = _paused()

    page = await open_page(server)
    await _offered(page)
    await page.click("#lk-resume")
    await page.wait_for_function(
        "document.getElementById('lk-disconnect').offsetParent !== null"
    )
    await page.wait_for_timeout(1500)  # a stale countdown would overwrite the status

    assert server.calls("/token") == [f"GET /token?room={ROOM}"]
    assert (
        await page.evaluate("__lk.rooms[0].localParticipant.identity")
        == "user-43c9c244"
    )
    assert await page.locator("#lk-status").text_content() == "Connected — mic muted"
    assert not await _visible(page, "#lk-resume")
    assert not await _visible(page, "#lk-new")
    emitted = await page.evaluate("__emitted")
    assert {"name": "lk_status", "args": {"connected": True, "room": ROOM}} in emitted


async def test_resume_after_the_session_closed_says_so_and_starts_nothing(open_page):
    server = Server()
    server.live = _paused()
    server.token_status = 409

    page = await open_page(server)
    await _offered(page)
    await page.click("#lk-resume")
    await page.wait_for_function(
        "document.getElementById('lk-connect').offsetParent !== null"
    )
    await page.wait_for_timeout(2500)  # the network-drop retry's first backoff is 2s

    assert await page.locator("#lk-status").text_content() == "Session ended"
    assert server.calls("/token") == [f"GET /token?room={ROOM}"]
    assert await page.evaluate("__lk.rooms.length") == 0
    assert not await _visible(page, "#lk-resume")


async def test_new_session_starts_fresh_and_clears_the_preview(open_page):
    server = Server()
    server.live = _paused()

    page = await open_page(server)
    await _offered(page)
    await page.click("#lk-new")
    await page.wait_for_function(
        "document.getElementById('lk-disconnect').offsetParent !== null"
    )

    assert server.calls("/token") == ["GET /token"]
    assert not await _visible(page, "#lk-resume")
    assert not await _visible(page, "#lk-new")
    emitted = await page.evaluate("__emitted")
    clear = emitted.index(
        {"name": "lk_status", "args": {"connected": False, "explicit": True}}
    )
    connected = next(i for i, e in enumerate(emitted) if e["args"].get("connected"))
    assert clear < connected


async def test_end_closes_the_session_room_and_wipes_the_transcript(open_page):
    server = Server()

    page = await open_page(server)
    await page.click("#lk-connect")
    await page.wait_for_function(
        "document.getElementById('lk-disconnect').offsetParent !== null"
    )
    await page.click("#lk-disconnect")
    await page.wait_for_timeout(300)

    assert server.ended == ["newsletter-fresh0000000"]
    emitted = await page.evaluate("__emitted")
    assert {
        "name": "lk_status",
        "args": {"connected": False, "explicit": True},
    } in emitted


async def _connect_fresh(page) -> None:
    await page.click("#lk-connect")
    await page.wait_for_function(
        "document.getElementById('lk-disconnect').offsetParent !== null"
    )


async def test_pause_leaves_the_room_without_ending_the_session(open_page):
    server = Server()

    page = await open_page(server)
    await _connect_fresh(page)
    await page.evaluate("lkPause()")  # Android: another app took the audio for good
    await page.wait_for_timeout(2500)  # the network-drop retry's first backoff is 2s

    assert server.ended == []
    assert await page.evaluate("__lk.rooms[0].state") == "disconnected"
    assert server.calls("/token") == ["GET /token"]
    emitted = await page.evaluate("__emitted")
    assert {
        "name": "lk_status",
        "args": {"connected": False, "explicit": True},
    } not in emitted


async def test_pause_offers_resume_without_waiting_for_a_lookup(open_page):
    server = Server()  # /session/live keeps answering "none"

    page = await open_page(server, at="2026-10-18T07:39:52+00:00")
    await _connect_fresh(page)
    await page.evaluate("lkPause()")
    await _offered(page)

    assert (
        await page.locator("#lk-status").text_content()
        == "Session paused · ends in 3:00"
    )
    assert not await _visible(page, "#lk-connect")
    assert await _visible(page, "#lk-new")


async def test_a_lookup_answered_after_a_pause_keeps_the_resume_offer(open_page):
    import asyncio

    server = Server()
    page = await open_page(server)
    await _connect_fresh(page)
    await page.evaluate("__lk.deferDisconnect = true")
    await page.evaluate("lkPause(); 0")  # the leave is still in flight
    server.live_gate = asyncio.Event()
    await _bring_to_front(page)  # lookup in flight, will answer "none"
    await page.evaluate("__lk.finishDisconnect()")
    await _offered(page)
    server.live_gate.set()
    await page.wait_for_timeout(500)

    assert await _visible(page, "#lk-resume")
    assert not await _visible(page, "#lk-connect")


async def test_returning_after_a_paused_session_closed_says_it_ended(open_page):
    server = Server()  # /session/live answers "none": the room has closed
    page = await open_page(server)
    await _connect_fresh(page)
    await page.evaluate("lkPause()")
    await _offered(page)
    await _bring_to_front(page)
    await page.wait_for_function(
        "document.getElementById('lk-connect').offsetParent !== null"
    )

    assert await page.locator("#lk-status").text_content() == "Session ended"
    assert not await _visible(page, "#lk-resume")


# Records the Android foreground-service calls the widget makes.
_NATIVE_AUDIO = """
window.__native = [];
window.NativeAudio = {
  startSession: () => window.__native.push('start'),
  stopSession: () => window.__native.push('stop'),
};
"""


async def test_resume_after_a_pause_rejoins_the_room_and_restarts_the_service(
    open_page,
):
    server = Server()

    page = await open_page(server, init=_NATIVE_AUDIO)
    await _connect_fresh(page)
    await page.evaluate("lkPause()")
    await _offered(page)
    server.live = {"state": "paused", "identity": "user-fresh000"}  # the leave mark
    await page.click("#lk-resume")
    await page.wait_for_function(
        "document.getElementById('lk-disconnect').offsetParent !== null"
    )

    assert server.calls("/token") == [
        "GET /token",
        "GET /token?room=newsletter-fresh0000000",
    ]
    assert (
        await page.evaluate("__lk.rooms[1].localParticipant.identity")
        == "user-fresh000"
    )
    assert await page.evaluate("__native") == ["start", "stop", "start"]


@pytest.mark.parametrize(
    "reason", ["ROOM_DELETED", "ROOM_CLOSED", "DUPLICATE_IDENTITY"]
)
async def test_a_room_closed_or_taken_over_elsewhere_is_not_rejoined(open_page, reason):
    server = Server()
    page = await open_page(server)
    await _connect_fresh(page)

    await page.evaluate(f"__lk.rooms[0].emit('disconnected', '{reason}')")
    await page.wait_for_timeout(2500)  # the retry's first backoff is 2s

    assert server.calls("/token") == ["GET /token"]
    assert await page.locator("#lk-status").text_content() == "Disconnected"


async def test_a_network_drop_on_a_live_page_still_rejoins_the_same_room(open_page):
    server = Server()
    page = await open_page(server)
    await _connect_fresh(page)
    server.live = {"state": "paused", "identity": "user-fresh000"}

    await page.evaluate("__lk.rooms[0].emit('disconnected', 'SIGNAL_CLOSE')")
    await page.wait_for_function("__lk.rooms.length === 2")

    assert server.calls("/token") == [
        "GET /token",
        "GET /token?room=newsletter-fresh0000000",
    ]


async def _bring_to_front(page) -> None:
    await page.evaluate(
        "Object.defineProperty(document, 'visibilityState', {value: 'visible', configurable: true});"
        "document.dispatchEvent(new Event('visibilitychange'))"
    )


async def test_a_page_brought_back_to_the_front_rechecks_for_a_paused_session(
    open_page,
):
    server = Server()
    page = await open_page(server)
    await page.wait_for_function(
        "document.getElementById('lk-connect').offsetParent !== null"
    )
    server.live = (
        _paused()
    )  # this page's session was dropped while it was in the background

    await _bring_to_front(page)
    await _offered(page)

    assert len(server.calls("/session/live")) == 2


async def test_a_connected_page_brought_to_the_front_does_not_look_itself_up(open_page):
    server = Server()
    page = await open_page(server)
    await _connect_fresh(page)

    await _bring_to_front(page)
    await page.wait_for_timeout(300)

    assert len(server.calls("/session/live")) == 1
    assert await _visible(page, "#lk-disconnect")


async def test_countdown_reaching_zero_ends_the_offer(open_page):
    server = Server()
    server.live = {**_paused(), "now": "2026-10-18T07:42:20+00:00"}  # 1s left

    page = await open_page(server)
    await _offered(page)  # the server keeps reporting paused: zero alone ends it
    await page.wait_for_function(
        "document.getElementById('lk-connect').offsetParent !== null"
    )

    assert await page.locator("#lk-status").text_content() == "Session ended"
    assert not await _visible(page, "#lk-resume")
    assert len(server.calls("/session/live")) == 1


async def test_resuming_into_a_room_the_agent_has_left_ends_instead_of_starting_fresh(
    open_page,
):
    server = Server()
    server.live = _paused()

    page = await open_page(server)
    await page.evaluate("__lk.agentPresent = false")
    await _offered(page)
    await page.click("#lk-resume")
    await page.wait_for_function(
        "document.getElementById('lk-status').textContent === 'Session ended'",
        timeout=8000,  # the widget waits 5s for the agent
    )

    assert server.calls("/token") == [f"GET /token?room={ROOM}"]
    assert await _visible(page, "#lk-connect")
    # The preview is dimmed again (#4): the last restore follows the connect.
    emitted = await page.evaluate("__emitted")
    last_connect = max(
        i for i, e in enumerate(emitted) if e["args"].get("connected") is True
    )
    assert {"name": "lk_restore", "args": {"room": ROOM, "preview": True}} in emitted[
        last_connect:
    ]


async def test_a_session_live_on_another_device_offers_take_over(open_page):
    server = Server()
    server.live = {
        "state": "active",
        "room": ROOM,
        "identity": "user-6cd8895e",
        "now": "2026-10-18T07:50:00+00:00",
    }

    page = await open_page(server)
    await _offered(page, "#lk-takeover")
    await page.wait_for_timeout(1200)  # no countdown may rewrite the status

    assert (
        await page.locator("#lk-status").text_content()
        == "Session active on another device"
    )
    assert await _visible(page, "#lk-new")
    assert not await _visible(page, "#lk-resume")
    assert not await _visible(page, "#lk-connect")

    await page.click("#lk-takeover")
    await page.wait_for_function(
        "document.getElementById('lk-disconnect').offsetParent !== null"
    )
    assert server.calls("/token") == [f"GET /token?room={ROOM}"]
    assert (
        await page.evaluate("__lk.rooms[0].localParticipant.identity")
        == "user-6cd8895e"
    )


async def test_a_lookup_answered_after_connect_does_not_repaint_the_page(open_page):
    import asyncio

    server = Server()
    page = await open_page(server)
    await page.wait_for_function(
        "document.getElementById('lk-connect').offsetParent !== null"
    )
    server.live_gate = asyncio.Event()
    await _bring_to_front(page)  # lookup now in flight
    await _connect_fresh(page)
    server.live = _paused()
    server.live_gate.set()
    await page.wait_for_timeout(500)

    assert await _visible(page, "#lk-disconnect")
    assert not await _visible(page, "#lk-resume")
    assert not any(e["name"] == "lk_restore" for e in await page.evaluate("__emitted"))


async def test_a_resume_that_fails_transiently_offers_resume_again(open_page):
    server = Server()
    server.live = _paused()
    server.token_status = 503

    page = await open_page(server)
    await _offered(page)
    await page.click("#lk-resume")
    await page.wait_for_timeout(500)
    await _offered(page)

    assert not await _visible(page, "#lk-connect")
    assert server.calls("/token") == [f"GET /token?room={ROOM}"]


async def test_a_network_drop_retry_survives_a_409_before_the_leave_is_recorded(
    open_page,
):
    server = Server()
    page = await open_page(server)
    await _connect_fresh(page)
    server.live = {"state": "paused", "identity": "user-fresh000"}
    server.token_statuses = [409]  # the agent hasn't written left_at yet

    await page.evaluate("__lk.rooms[0].emit('disconnected', 'SIGNAL_CLOSE')")
    await page.wait_for_function("__lk.rooms.length === 2", timeout=10000)

    assert server.calls("/token") == [
        "GET /token",
        "GET /token?room=newsletter-fresh0000000",
        "GET /token?room=newsletter-fresh0000000",
    ]


async def test_leaving_the_page_tells_livekit_so_a_refresh_finds_the_session_paused(
    open_page,
):
    server = Server()
    page = await open_page(server)
    await _connect_fresh(page)

    await page.evaluate("window.dispatchEvent(new Event('beforeunload'))")

    assert await page.evaluate("__lk.rooms[0].state") == "disconnected"
    assert server.calls("/session/end") == []


async def test_a_pause_during_a_network_drop_retry_stops_the_retry_joining(open_page):
    import asyncio

    server = Server()
    page = await open_page(server, init=_NATIVE_AUDIO)
    await _connect_fresh(page)
    server.live = {"state": "paused", "identity": "user-fresh000"}
    server.token_gate = asyncio.Event()
    await page.evaluate("__lk.rooms[0].emit('disconnected', 'SIGNAL_CLOSE')")
    while len(server.calls("/token")) < 2:  # the retry is waiting on /token
        await asyncio.sleep(0.05)
    await page.evaluate("lkPause()")
    server.token_gate.set()
    await page.wait_for_timeout(500)

    assert await page.evaluate("__lk.rooms.length") == 1
    assert await page.evaluate("__native") == ["start", "stop"]
    assert await _visible(page, "#lk-resume")


async def test_a_pause_while_resuming_keeps_the_resume_offer(open_page):
    import asyncio

    server = Server()
    server.live = _paused()
    page = await open_page(server)
    await _offered(page)
    server.token_gate = asyncio.Event()
    await page.click("#lk-resume")
    while not server.calls("/token"):  # the Resume is waiting on /token
        await asyncio.sleep(0.05)
    await page.evaluate("lkPause()")
    server.token_gate.set()
    await page.wait_for_timeout(500)

    assert await _visible(page, "#lk-resume")
    assert not await _visible(page, "#lk-connect")


async def test_resume_works_while_an_abandoned_retry_is_still_in_flight(open_page):
    import asyncio

    server = Server()
    page = await open_page(server)
    await _connect_fresh(page)
    server.live = {"state": "paused", "identity": "user-fresh000"}
    server.token_gate = asyncio.Event()
    await page.evaluate("__lk.rooms[0].emit('disconnected', 'SIGNAL_CLOSE')")
    while len(server.calls("/token")) < 2:  # the retry is waiting on /token
        await asyncio.sleep(0.05)
    await page.evaluate("lkPause()")
    await _offered(page)
    await page.click("#lk-resume")
    server.token_gate.set()
    await page.wait_for_function(
        "document.getElementById('lk-disconnect').offsetParent !== null"
    )

    assert len(server.calls("/token")) == 3
    assert (
        await page.evaluate("__lk.rooms.at(-1).localParticipant.identity")
        == "user-fresh000"
    )


async def test_a_pause_while_the_mic_is_starting_stops_the_mic(open_page):
    server = Server()
    page = await open_page(server)
    await page.evaluate("__lk.deferMute = true")
    await page.click("#lk-connect")
    await page.wait_for_function("typeof __lk.finishMute === 'function'")
    await page.evaluate("lkPause()")
    await page.evaluate("__lk.finishMute()")
    await page.wait_for_timeout(300)

    assert await page.evaluate("__lk.micStops") == 1


async def test_a_pause_while_a_fresh_session_starts_offers_resume(open_page):
    server = Server()
    page = await open_page(server)
    await page.evaluate("__lk.deferMute = true")
    await page.click("#lk-connect")
    await page.wait_for_function("typeof __lk.finishMute === 'function'")
    await page.evaluate("lkPause()")
    await page.evaluate("__lk.finishMute()")
    await page.wait_for_timeout(300)

    assert await _visible(page, "#lk-resume")
    assert not await _visible(page, "#lk-connect")


async def test_returning_while_an_abandoned_retry_is_in_flight_still_looks_up(
    open_page,
):
    import asyncio

    server = Server()
    page = await open_page(server)
    await _connect_fresh(page)
    server.live = {"state": "paused", "identity": "user-fresh000"}
    server.token_gate = asyncio.Event()
    await page.evaluate("__lk.rooms[0].emit('disconnected', 'SIGNAL_CLOSE')")
    while len(server.calls("/token")) < 2:  # the retry is waiting on /token
        await asyncio.sleep(0.05)
    await page.evaluate("lkPause()")
    await _offered(page)
    server.live = {"state": "none", "now": "2026-10-18T07:40:00+00:00"}
    await _bring_to_front(page)
    await page.wait_for_timeout(500)

    assert await page.locator("#lk-status").text_content() == "Session ended"
    server.token_gate.set()


async def test_connect_stays_hidden_until_the_session_check_answers(open_page):
    import asyncio

    server = Server()
    server.live_gate = asyncio.Event()  # the check on load is still waiting
    page = await open_page(server)
    await page.wait_for_timeout(300)

    assert not await _visible(page, "#lk-connect")
    assert await page.locator("#lk-status").text_content() == "Checking for a session…"
    server.live_gate.set()


async def test_no_session_to_resume_offers_connect_and_says_disconnected(open_page):
    server = Server()  # /session/live answers "none"
    page = await open_page(server)
    await page.wait_for_function(
        "document.getElementById('lk-connect').offsetParent !== null"
    )

    assert await page.locator("#lk-status").text_content() == "Disconnected"


async def test_a_failed_session_check_keeps_connect_hidden_and_retries(open_page):
    server = Server()
    server.live_fails = True
    page = await open_page(server)
    await page.wait_for_timeout(500)

    assert not await _visible(page, "#lk-connect")
    assert (
        await page.locator("#lk-status").text_content()
        == "Can't reach the server, retrying…"
    )
    server.live_fails = False
    await page.wait_for_function(
        "document.getElementById('lk-connect').offsetParent !== null",
        timeout=5000,
    )
    assert await page.locator("#lk-status").text_content() == "Disconnected"


async def test_a_session_check_that_never_answers_is_retried_after_5s(open_page):
    import asyncio

    server = Server()
    server.live_gate = asyncio.Event()  # the first check hangs
    page = await open_page(server)
    await page.wait_for_function(
        "document.getElementById('lk-status').textContent"
        ' === "Can\'t reach the server, retrying…"',
        timeout=7000,
    )
    assert not await _visible(page, "#lk-connect")
    server.live_gate.set()
    await page.wait_for_function(
        "document.getElementById('lk-connect').offsetParent !== null",
        timeout=5000,
    )


async def test_a_pause_before_the_first_check_answers_still_offers_connect(
    open_page,
):
    import asyncio

    server = Server()
    server.live_gate = asyncio.Event()  # the check on load is still waiting
    page = await open_page(server)
    await page.evaluate("lkPause()")  # the shell's service outlived a reload
    server.live_gate.set()
    await page.wait_for_timeout(500)

    assert await _visible(page, "#lk-connect")


async def test_the_session_check_runs_without_abortsignal_timeout(open_page):
    server = Server()
    server.live = _paused()
    page = await open_page(
        server, init="delete AbortSignal.timeout;"
    )  # pre-124 WebView
    await _offered(page)

    assert server.calls("/session/live")


async def test_a_pause_while_a_fresh_connect_awaits_its_token_says_disconnected(
    open_page,
):
    import asyncio

    server = Server()
    page = await open_page(server)
    await page.wait_for_function(
        "document.getElementById('lk-connect').offsetParent !== null"
    )
    server.token_gate = asyncio.Event()
    await page.click("#lk-connect")
    while not server.calls("/token"):  # the fresh connect is waiting on /token
        await asyncio.sleep(0.05)
    await page.evaluate("lkPause()")
    server.token_gate.set()
    await page.wait_for_timeout(500)

    assert await page.locator("#lk-status").text_content() == "Disconnected"
    assert await _visible(page, "#lk-connect")
