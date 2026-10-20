# src/frontend/livekit_widget.py
# LiveKit audio widget — HTML structure and JavaScript logic.
#
# NiceGUI 3.x forbids <script> tags inside ui.html().
# The two constants are used separately:
#   _AUDIO_WIDGET_HTML  → ui.html(..., sanitize=False)
#   _AUDIO_WIDGET_JS    → ui.add_body_html(...)
#
# JS class names for the inline mic button are templated from the active theme.

from .theme import theme

# The visible controls — no script tags allowed here.
_AUDIO_WIDGET_HTML = """
<div id="lk-widget">
  <div id="lk-session-header">
    <span id="lk-session-icon" class="material-icons" aria-hidden="true">mic_off</span>
    <!-- title removed — tab already says "Voice", icon+status is enough -->
    <span id="lk-status" aria-live="polite">Checking for a session\u2026</span>
  </div>
  <div id="lk-session-sep"></div>
  <!-- Hidden until /session/live answers: Connect closes every session room,
       so it must not be tappable while a paused session may still be offered. -->
  <button id="lk-connect" class="lk-btn lk-btn-primary" onclick="lkConnect(_getSavedSession()?.room)" style="display:none">
    <span class="material-icons lk-btn-icon" aria-hidden="true" style="font-size:1.1em">mic</span>
    Connect
  </button>
  <button id="lk-resume" class="lk-btn lk-btn-primary" onclick="lkResume()" style="display:none">
    <span class="material-icons lk-btn-icon" aria-hidden="true" style="font-size:1.1em">play_arrow</span>
    Resume session
  </button>
  <button id="lk-takeover" class="lk-btn lk-btn-primary" onclick="lkResume()" style="display:none">
    <span class="material-icons lk-btn-icon" aria-hidden="true" style="font-size:1.1em">swap_horiz</span>
    Take over
  </button>
  <button id="lk-new" class="lk-btn lk-btn-secondary" onclick="lkNewSession()" style="display:none">
    New session
  </button>
  <button id="lk-disconnect" class="lk-btn lk-btn-secondary" onclick="lkDisconnect()" style="display:none">
    <span class="material-icons" aria-hidden="true" style="font-size:0.95em">call_end</span>
    End
  </button>
  <button id="lk-resume-audio" class="lk-btn lk-btn-primary" onclick="lkResumeAudio()" aria-label="Audio blocked by browser — click to enable">Audio blocked — click to enable</button>
</div>
"""

# Script tags injected into <body> via ui.add_body_html() once per page load.
_AUDIO_WIDGET_JS = """
<script src="https://cdn.jsdelivr.net/npm/livekit-client@2.17.2/dist/livekit-client.umd.min.js" integrity="sha384-/mD7z7rB4IlTfTmvxlHzzqhZ0WsTHoGEVPHHLG8UDwfAVCawTfnD9N4xwd7gMTxI" crossorigin="anonymous"></script>
<script>
const { Room, RoomEvent, Track, ParticipantKind, DisconnectReason, createLocalAudioTrack } = LivekitClient;

let _room = null;
let _micTrack = null;
let _wakeLock = null;
let _agentWaitTimer = null;
let _keepaliveCtx = null;  // AudioContext for background audio keepalive
let _connecting = false;   // one connect attempt at a time (timer, online, Connect, restore)
let _connectGen = 0;       // bumped by lkPause; a connect started earlier backs out at its next await
let _connectingRoom = null; // the room a connect in flight is joining, before _saveSession records it
let _connectingGen = 0;    // _connectGen of the newest connect; an abandoned one neither blocks nor ends a newer one

// A connect lkPause abandoned is still awaiting, but no longer counts.
function _connectInFlight() {
  return _connecting && _connectingGen === _connectGen;
}

// Rejoin budget: under the room's 180s departure_timeout (routes.py).
const _REJOIN_BUDGET_MS = 150 * 1000;
let _rejoinTimer = null;
let _rejoinDeadline = 0;   // epoch ms; 0 = not recovering
let _rejoinAttempt = 0;

function _resetRejoin() {
  clearTimeout(_rejoinTimer);
  _rejoinTimer = null;
  _rejoinDeadline = 0;
  _rejoinAttempt = 0;
}

function _scheduleRejoin() {
  if (_rejoinTimer || !_getSavedSession()) return;
  if (!_rejoinDeadline) _rejoinDeadline = Date.now() + _REJOIN_BUDGET_MS;
  const remaining = _rejoinDeadline - Date.now();
  if (remaining <= 0) {
    _resetRejoin();
    _clearSession();
    _nativeAudio.stop();  // else the Android "session active" notification stays forever
    lkSetStatus('Session expired \u2014 click Connect to start a new one');
    lkSetSessionIcon('mic_off', '--clr-muted-foreground');
    return;
  }
  const delay = Math.min(2000 * 2 ** _rejoinAttempt, 30000, remaining);
  _rejoinAttempt++;
  lkSetStatus('Reconnecting\u2026 (attempt ' + _rejoinAttempt + ')');
  lkSetSessionIcon('wifi_tethering', '--clr-accent');
  _rejoinTimer = setTimeout(_fireRejoin, delay);
}

function _fireRejoin() {
  _rejoinTimer = null;
  const saved = _getSavedSession();  // re-read: End may have cleared it meanwhile
  if (saved) lkConnect(saved.room);
}

// Back online: retry now, skip the backoff.
window.addEventListener('online', () => {
  if (!_rejoinTimer) return;
  clearTimeout(_rejoinTimer);
  _fireRejoin();
});

// Capacitor native bridge — available when running inside the Android wrapper.
// Falls back to no-ops in regular browsers.
const _nativeAudio = {
  start: () => {
    console.log('_nativeAudio.start: NativeAudio available =', !!window.NativeAudio);
    try { window.NativeAudio?.startSession(); } catch (e) { console.warn('NativeAudio.start error:', e); }
  },
  stop: () => {
    console.log('_nativeAudio.stop: NativeAudio available =', !!window.NativeAudio);
    try { window.NativeAudio?.stopSession(); } catch (e) { console.warn('NativeAudio.stop error:', e); }
  },
};

// Segment-based transcript ordering: Map preserves insertion order = creation
// order = chronological. We only emit segments to Python in this order, which
// ensures correct display even when user interrupts the assistant.
const _segments = new Map();  // segmentId -> {role, text, final, emitted}
const _SEGMENT_MAX = 200;     // cap to prevent unbounded memory growth
let _segmentFlushTimer = null;

// The room this page is in, kept in memory for the network-drop retry. A new
// page (reload, new tab, another device) asks /session/live instead: browsers
// may discard per-tab storage when they rebuild a backgrounded tab.
let _session = null;  // { room }

function _saveSession(roomName) {
  _session = { room: roomName };
}

function _clearSession() {
  _session = null;
}

function _getSavedSession() {
  return _session;
}

async function _acquireWakeLock() {
  if ('wakeLock' in navigator) {
    try {
      _wakeLock = await navigator.wakeLock.request('screen');
      _wakeLock.addEventListener('release', () => { _wakeLock = null; });
      console.log('Wake Lock acquired');
    } catch (e) {
      console.warn('Wake Lock request failed:', e.message);
    }
  } else {
    console.warn('Wake Lock API not supported by this browser');
  }
}

function _releaseWakeLock() {
  if (_wakeLock) {
    _wakeLock.release();
    _wakeLock = null;
    console.log('Wake Lock released');
  }
}

// Media Session + silent audio keepalive.
// On Android, an active MediaSession with audio triggers the browser to show a
// media notification, which creates a foreground service. This prevents the OS
// from suspending WebRTC audio when the browser is backgrounded.
function _enableBackgroundAudio() {
  if (_keepaliveCtx) return;
  if (!('mediaSession' in navigator)) {
    console.warn('MediaSession API not supported — background keepalive unavailable');
    return;
  }

  _keepaliveCtx = new (window.AudioContext || window.webkitAudioContext)();
  const oscillator = _keepaliveCtx.createOscillator();
  const gain = _keepaliveCtx.createGain();
  gain.gain.value = 0.000001;  // inaudible
  oscillator.connect(gain);
  gain.connect(_keepaliveCtx.destination);
  oscillator.start();

  navigator.mediaSession.metadata = new MediaMetadata({
    title: 'Newsletter Assistant',
    artist: 'Voice Session Active',
  });
  navigator.mediaSession.playbackState = 'playing';

  navigator.mediaSession.setActionHandler('pause', () => {
    if (_micTrack && !_micTrack.isMuted) lkToggleMute();
  });
  navigator.mediaSession.setActionHandler('play', () => {
    if (_micTrack && _micTrack.isMuted) lkToggleMute();
  });

  console.log('Background audio keepalive enabled');
}

function _disableBackgroundAudio() {
  if (_keepaliveCtx) {
    _keepaliveCtx.close();
    _keepaliveCtx = null;
  }
  if ('mediaSession' in navigator) {
    navigator.mediaSession.playbackState = 'none';
    navigator.mediaSession.metadata = null;
  }
}

function lkSetStatus(msg) {
  document.getElementById('lk-status').textContent = msg;
}

// Write streaming text to the caption bar between voice card and transcript.
// Null-safe: #lk-caption may not exist during auto-reconnect before NiceGUI renders it.
// Always use textContent (not innerHTML or ' ') so CSS :empty/:not(:empty) selectors work.
function lkSetCaption(text) {
  const el = document.getElementById('lk-caption');
  if (el) el.textContent = text;
}

function lkSetSessionIcon(iconName, colorVar) {
  const el = document.getElementById('lk-session-icon');
  if (!el) return;
  el.textContent = iconName;
  el.style.color = colorVar ? 'var(' + colorVar + ')' : '';
}

// Emit finalized segments to Python in Map insertion order (= chronological).
// Stops at the first non-final segment to preserve ordering. If a segment
// stays non-final for >2s (e.g. interrupted speech that never finalizes),
// emit it as-is so we don't block the transcript.
function _flushSegments() {
  if (_segmentFlushTimer) { clearTimeout(_segmentFlushTimer); _segmentFlushTimer = null; }
  let blocked = false;
  for (const [id, entry] of _segments) {
    if (entry.emitted) continue;
    if (!entry.final) {
      // Non-final segment blocking the queue — schedule a forced flush.
      if (!_segmentFlushTimer) {
        _segmentFlushTimer = setTimeout(() => {
          // Force-emit stale non-final segments.
          for (const [, e] of _segments) {
            if (!e.emitted && !e.final) e.final = true;
          }
          _flushSegments();
        }, 2000);
      }
      blocked = true;
      break;
    }
    entry.emitted = true;
    emitEvent('transcript', { role: entry.role, text: entry.text });
  }
  // Prune emitted segments to prevent memory growth.
  for (const [id, entry] of _segments) {
    if (entry.emitted) _segments.delete(id);
    else break;
  }
  // Hard cap: if Map still exceeds limit, drop oldest entries.
  while (_segments.size > _SEGMENT_MAX) {
    const oldest = _segments.keys().next().value;
    _segments.delete(oldest);
  }
}

function lkSetButtons(connected) {
  document.getElementById('lk-connect').disabled         = connected;
  const disconnectBtn = document.getElementById('lk-disconnect');
  disconnectBtn.style.display = connected ? '' : 'none';
  disconnectBtn.disabled      = !connected;
  // Inline mic button — enable/disable with connection state.
  // Starts with no color class (grey when disabled). Add muted color on connect.
  const micBtn = document.getElementById('lk-mic-btn');
  if (micBtn) {
    micBtn.disabled = !connected;
    if (connected) {
      micBtn.classList.add('%%FAB_MUTED%%');
    } else {
      micBtn.classList.remove('%%FAB_ACTIVE%%', '%%FAB_MUTED%%');
    }
  }
}

async function lkConnect(rejoinRoom) {
  if (_connectInFlight()) return;
  _connecting = true;
  const gen = _connectGen;
  _connectingGen = gen;
  _connectingRoom = rejoinRoom || null;
  let mic = null;
  _lookupGen++;  // drop any /session/live answer still in flight
  clearTimeout(_rejoinTimer);  // a manual Connect supersedes a pending retry
  _rejoinTimer = null;
  // Disable Connect button immediately to prevent double-clicks.
  document.getElementById('lk-connect').disabled = true;
  lkSetStatus('Connecting\u2026');
  lkSetSessionIcon('wifi_tethering', '--clr-accent');
  try {
    // Rejoining: the server picks the identity that left, so LiveKit drops any
    // page still holding the seat.
    const tokenUrl = rejoinRoom ? `/token?room=${encodeURIComponent(rejoinRoom)}` : '/token';
    const resp = await fetch(tokenUrl);
    if (gen !== _connectGen) return;
    // 409 = the room no longer holds a live session. Final for a Resume tap;
    // during a network-drop retry it may only mean the agent hasn't recorded
    // the leave yet, so that path keeps retrying within its budget.
    if (resp.status === 409 && !_rejoinDeadline) {
      _clearSession();
      lkSetButtons(false);
      lkSetStatus('Session ended');
      lkSetSessionIcon('mic_off', '--clr-muted-foreground');
      return;
    }
    if (!resp.ok) throw new Error(`Token request failed: ${resp.status} ${resp.statusText}`);
    const { token, url, room } = await resp.json();
    if (gen !== _connectGen) return;
    if (!token) throw new Error('No token returned \u2014 check server logs.');
    _connectingRoom = room;  // a fresh session's room is known from here

    _room = new Room({ disconnectOnPageLeave: false });

    // Attach any audio track published by a remote participant (the agent).
    // Guard against double-attach: only attach if no elements are already attached.
    _room.on(RoomEvent.TrackSubscribed, (track, _publication, _participant) => {
      if (track.kind === Track.Kind.Audio && track.attachedElements.length === 0) {
        track.attach();
      }
    });

    // Detach audio elements when a track is unsubscribed to prevent orphaned <audio> tags.
    _room.on(RoomEvent.TrackUnsubscribed, (track) => {
      if (track.kind === Track.Kind.Audio) {
        track.detach();
      }
    });

    // Follow-up chip suggestions pushed by the agent right after a
    // successful extraction (see _publish_followups in
    // services/agent/src/agent/tools/_common.py).
    // Payload: JSON { content_id, questions: string[] }.
    _room.on(RoomEvent.DataReceived, (payload, _participant, _kind, topic) => {
      if (topic !== 'extraction.followups') return;
      try {
        const data = JSON.parse(new TextDecoder().decode(payload));
        emitEvent('followups', data);
      } catch (e) {
        console.warn('followups decode failed:', e);
      }
    });

    _room.on(RoomEvent.TranscriptionReceived, (segments, participant) => {
      const role = (participant?.kind === ParticipantKind.AGENT) ? 'assistant' : 'user';
      for (const seg of segments) {
        // Track each segment by ID. Map insertion order = creation order = chronological.
        if (!_segments.has(seg.id)) {
          _segments.set(seg.id, { role, text: seg.text, final: seg.final, emitted: false });
        } else {
          const entry = _segments.get(seg.id);
          entry.text = seg.text;
          entry.final = seg.final;
        }

        if (!seg.final) {
          lkSetCaption(seg.text);
        } else {
          lkSetCaption('');
          _flushSegments();
        }
      }
    });

    // Chrome autoplay policy blocks audio on auto-reconnect (no user gesture).
    // Show a button so the user can click to resume playback.
    _room.on(RoomEvent.AudioPlaybackStatusChanged, () => {
      const btn = document.getElementById('lk-resume-audio');
      if (btn && _room) btn.style.display = _room.canPlaybackAudio ? 'none' : 'inline-block';
    });

    // Capture reference so the Disconnected handler can check if it's still current.
    const thisRoom = _room;

    _room.on(RoomEvent.Disconnected, (reason) => {
      _releaseWakeLock();
      _disableBackgroundAudio();
      // Do NOT call _nativeAudio.stop() here — keep the foreground service
      // running during temporary disconnects so auto-reconnect can work
      // without hitting ForegroundServiceStartNotAllowedException.
      // Only update UI if this is the current room (not a stale room being torn down).
      if (_room === thisRoom) {
        lkSetStatus('Disconnected');
        lkSetSessionIcon('mic_off', '--clr-muted-foreground');
        lkSetButtons(false);
        emitEvent('lk_status', { connected: false });
        _room = null;
        _micTrack = null;
        clearTimeout(_agentWaitTimer);
        _agentWaitTimer = null;
        // Final, never retried: another page took the seat (retrying would
        // ping-pong), or the room was closed by End / New session elsewhere.
        const final = [
          DisconnectReason.DUPLICATE_IDENTITY,
          DisconnectReason.ROOM_DELETED,
          DisconnectReason.ROOM_CLOSED,
        ].filter((r) => r !== undefined);  // a missing member must not make every drop final
        if (final.includes(reason)) _clearSession();
        else _scheduleRejoin();
      }
    });

    _room.on(RoomEvent.Reconnecting, () => {
      lkSetStatus('Reconnecting\u2026');
      lkSetSessionIcon('wifi_tethering', '--clr-accent');
    });

    _room.on(RoomEvent.Reconnected, () => {
      const micActive = _micTrack && !_micTrack.isMuted;
      const micLabel = micActive ? 'mic active' : 'mic muted';
      lkSetStatus('Connected \u2014 ' + micLabel);
      lkSetSessionIcon(micActive ? 'mic' : 'mic_off', micActive ? '--clr-secondary' : '--clr-destructive');
    });

    await _room.connect(url, token);
    if (gen !== _connectGen) return;  // lkPause already left this room

    // Attach audio tracks already published by remote participants (e.g. agent
    // still active after a page refresh). TrackSubscribed only fires for NEW
    // tracks, so existing ones need to be attached manually on rejoin.
    // Guard against double-attach in case TrackSubscribed already fired.
    for (const p of _room.remoteParticipants.values()) {
      for (const pub of p.trackPublications.values()) {
        if (pub.track && pub.track.kind === Track.Kind.Audio && pub.track.attachedElements.length === 0) {
          pub.track.attach();
        }
      }
    }

    mic = await createLocalAudioTrack();
    if (gen !== _connectGen) return;
    _micTrack = mic;
    await mic.mute();                                    // always start muted
    if (gen !== _connectGen) return;
    await _room.localParticipant.publishTrack(mic);
    if (gen !== _connectGen) return;

    // Check if the agent (remote participant) is present.
    if (_room.remoteParticipants.size > 0) {
      lkSetStatus('Connected \u2014 mic muted');
      lkSetSessionIcon('mic_off', '--clr-destructive');
    } else {
      lkSetStatus('Waiting for assistant\u2026');
      lkSetSessionIcon('sensors', '--clr-accent');
      // Listen for agent joining \u2014 update status immediately when it does.
      const _onAgentJoined = () => {
        // Cancel, or a stale timer can disconnect a later rejoined room.
        clearTimeout(_agentWaitTimer);
        _agentWaitTimer = null;
        lkSetStatus('Connected \u2014 mic muted');
        lkSetSessionIcon('mic_off', '--clr-destructive');
      };
      _room.once(RoomEvent.ParticipantConnected, _onAgentJoined);
      _agentWaitTimer = setTimeout(async () => {
        _agentWaitTimer = null;
        if (!_room || _room.remoteParticipants.size > 0) return;
        _room.off(RoomEvent.ParticipantConnected, _onAgentJoined);
        if (rejoinRoom) {
          // The agent left before this page got back: the session is over.
          // Never start a fresh one without the user asking.
          _clearSession();
          // Null out globals BEFORE disconnect so the Disconnected handler
          // leaves the UI to us.
          const oldRoom = _room;
          _room = null;
          _micTrack = null;
          await oldRoom.disconnect();
          lkSetButtons(false);
          lkSetStatus('Session ended');
          lkSetSessionIcon('mic_off', '--clr-muted-foreground');
          emitEvent('lk_status', { connected: false });
          // Connecting un-dimmed the preview; dim it again until Connect.
          emitEvent('lk_restore', { room: rejoinRoom, preview: true });
        }
        // For fresh connect with no agent: keep waiting \u2014 agent service may be slow.
      }, 5000);
    }

    // Persist session so we can reconnect after a page refresh.
    _saveSession(room);

    await _acquireWakeLock();
    // Dropped during the await: keep Disconnected's scheduled retry.
    if (_room !== thisRoom) return;
    _enableBackgroundAudio();
    _nativeAudio.start();  // Start Android foreground service (no-op in browser)
    lkSetButtons(true);
    _resetRejoin();
    emitEvent('lk_status', { connected: true, room });
  } catch (err) {
    if (gen !== _connectGen) return;  // paused meanwhile: lkPause owns the page
    lkSetStatus('Error: ' + err.message);
    lkSetSessionIcon('error_outline', '--clr-destructive');
    lkSetButtons(false);  // Re-enable Connect button on failure.
    console.error(err);
    // Detach a room that connected before the mic step failed.
    const failed = _room;
    _room = null;
    _micTrack = null;
    failed?.disconnect();
    // A Resume / Take over tap that failed: the session may still be live,
    // so offer it again rather than leave only Connect (which would close it).
    if (rejoinRoom && !_getSavedSession()) _checkLive();
    // A network-drop retry keeps going; _scheduleRejoin expires it when the budget runs out.
    else if (rejoinRoom) _scheduleRejoin();
  } finally {
    if (_connectingGen === gen) _connecting = false;
    if (gen !== _connectGen) mic?.stop();  // abandoned by lkPause: else the mic stays open
  }
}

async function lkToggleMute() {
  if (!_micTrack) return;
  const micBtn = document.getElementById('lk-mic-btn');
  const micIcon = micBtn ? micBtn.querySelector('.q-icon') : null;
  if (_micTrack.isMuted) {
    await _micTrack.unmute();
    if (micBtn) { micBtn.classList.remove('%%FAB_MUTED%%'); micBtn.classList.add('%%FAB_ACTIVE%%'); }
    if (micIcon) micIcon.textContent = 'mic';
    lkSetStatus('Connected \u2014 mic active');
    lkSetSessionIcon('mic', '--clr-secondary');
  } else {
    await _micTrack.mute();
    if (micBtn) { micBtn.classList.remove('%%FAB_ACTIVE%%'); micBtn.classList.add('%%FAB_MUTED%%'); }
    if (micIcon) micIcon.textContent = 'mic_off';
    lkSetStatus('Connected \u2014 mic muted');
    lkSetSessionIcon('mic_off', '--clr-destructive');
  }
}

async function lkResumeAudio() {
  if (_room) {
    await _room.startAudio();
    document.getElementById('lk-resume-audio').style.display = 'none';
  }
}

// Mute / unmute the agent's TTS playback.
// Called by the Android shell on AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK so that
// Google Maps nav prompts, alarms, etc. aren't drowned out by overlapping
// TTS. The LiveKit connection stays open and the mic publication is
// unaffected — only output playback is suppressed.
//
// Uses RemoteAudioTrack.setVolume() — the documented livekit-client API.
// Important: setting `<audio>.muted` / `.volume = 0` on the HTML element is
// NOT sufficient when livekit-client uses its AudioContext path (which it
// does on mobile WebViews and any context with Web Audio routing). In that
// mode the SDK's own `attach()` forces `element.volume = 0` and routes
// playback through a GainNode that only `setVolume()` mutates — bypassing
// any direct element manipulation. Confirmed against client-sdk-js
// src/room/track/RemoteAudioTrack.ts.
//
// Returns a diagnostic string that the Android reverse-bridge logs to
// logcat so we don't need chrome://inspect to confirm it fired.
function lkSetMuted(muted) {
  let lkTracks = 0;
  if (typeof _room !== 'undefined' && _room && _room.remoteParticipants) {
    for (const participant of _room.remoteParticipants.values()) {
      for (const pub of participant.trackPublications.values()) {
        if (pub.track && pub.track.kind === 'audio' && typeof pub.track.setVolume === 'function') {
          try {
            pub.track.setVolume(muted ? 0 : 1);
            lkTracks++;
          } catch (e) {
            console.warn('[Glean] setVolume failed:', e);
          }
        }
      }
    }
  }
  const diag = lkTracks + ' LK audio track(s) setVolume(' + (muted ? 0 : 1) + ')';
  console.log('[Glean] lkSetMuted(' + muted + '): ' + diag);
  return diag;
}

async function lkDisconnect() {
  _releaseWakeLock();
  _disableBackgroundAudio();
  _nativeAudio.stop();  // Stop Android foreground service (no-op in browser)
  // End closes the room now, so no other page is offered to resume it. If the
  // call fails the room still expires on its departure timeout.
  const ended = _getSavedSession();
  if (ended) {
    fetch('/session/end', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ room: ended.room }),
    }).catch((e) => console.warn('session end failed:', e));
  }
  _clearSession();
  _resetRejoin();
  // Cancel any pending agent-wait timer to prevent stale callbacks.
  if (_agentWaitTimer) {
    clearTimeout(_agentWaitTimer);
    _agentWaitTimer = null;
  }
  emitEvent('lk_status', { connected: false, explicit: true });
  if (_room) await _room.disconnect();
}

// Called by the Android shell when another app takes the audio for good (a
// link opening YouTube). Leaves the room without ending the session, so the
// agent's idle timer keeps it resumable until the room's departure timeout.
async function lkPause() {
  _connectGen++;
  _releaseWakeLock();
  _disableBackgroundAudio();
  _nativeAudio.stop();  // the Disconnected handler deliberately keeps the service
  const left = _getSavedSession()?.room || (_connecting ? _connectingRoom : null);
  const identity = _room?.localParticipant?.identity;
  _clearSession();  // no network-drop retry: the user left on purpose
  _resetRejoin();
  clearTimeout(_agentWaitTimer);
  _agentWaitTimer = null;
  // Null out globals BEFORE disconnect so the Disconnected handler leaves the
  // UI to us.
  const oldRoom = _room;
  _room = null;
  _micTrack = null;
  if (oldRoom) await oldRoom.disconnect();
  // A lookup sent while leaving may predate the agent's leave mark.
  _lookupGen++;
  lkSetButtons(false);
  emitEvent('lk_status', { connected: false });
  if (!left) {
    // No room known here (e.g. a reloaded page): let the server say what is
    // live. A "none" answer repaints nothing, so say Disconnected first.
    lkSetStatus('Disconnected');
    lkSetSessionIcon('mic_off', '--clr-muted-foreground');
    _checkLive();
    return;
  }
  // Offered from what this page knows, not a lookup: one that beats the
  // agent's leave mark answers "none" and would leave only Connect, which
  // closes the paused room. A lookup on return still corrects the offer.
  const now = new Date(Date.now()).toISOString();
  _offerLive({ state: 'paused', room: left, identity, left_at: now, now });
}

// Called from NiceGUI's ui.run_javascript() for typed chat input.
async function lkSendChat(text) {
  if (!_room || _room.state !== 'connected') return;
  await _room.localParticipant.sendText(text, { topic: 'lk.chat' });
  // Route through segment Map so typed messages wait behind any
  // non-final assistant segments, preserving chronological order.
  const syntheticId = 'CHAT_' + Date.now();
  _segments.set(syntheticId, { role: 'user', text, final: true, emitted: false });
  _flushSegments();
}

// A session left by another page (or this tab before a reload) is offered,
// never joined automatically: the Resume tap is also the gesture that lets
// the browser play the agent's audio.
const _ROOM_DEPARTURE_MS = 180 * 1000;  // routes.py _ROOM_DEPARTURE_TIMEOUT
let _live = null;            // last /session/live answer while paused or active
let _countdownTimer = null;
let _lookupGen = 0;          // bumped by each lookup and connect; stale answers are dropped
let _checked = false;        // the first /session/live answer (or failure) has been painted
const _LOOKUP_TIMEOUT_MS = 5000;
const _LOOKUP_RETRY_MS = 2000;
let _checkRetryTimer = null;

function _showChoice(primaryId) {
  for (const id of ['lk-resume', 'lk-takeover', 'lk-new']) {
    document.getElementById(id).style.display = 'none';
  }
  document.getElementById('lk-connect').style.display = primaryId ? 'none' : '';
  if (primaryId) {
    document.getElementById(primaryId).style.display = '';
    document.getElementById('lk-new').style.display = '';
  }
}

function _offerEnded() {
  lkSetStatus('Session ended');
  lkSetSessionIcon('mic_off', '--clr-muted-foreground');
}

async function _checkLive() {
  const gen = ++_lookupGen;
  let live;
  clearTimeout(_checkRetryTimer);
  _checkRetryTimer = null;
  // Bounded, so a hung lookup is retried rather than waited on forever.
  // AbortController + setTimeout: AbortSignal.timeout is missing before
  // Android WebView 124 and Safari 16.
  const abort = new AbortController();
  const hung = setTimeout(() => abort.abort(), _LOOKUP_TIMEOUT_MS);
  try {
    live = await (await fetch('/session/live', { signal: abort.signal })).json();
  } catch {
    // A failure says nothing about whether a paused session exists, so Connect
    // (which closes every session room) stays hidden until one answers.
    // /token needs the same server, so Connect could not start one anyway. A
    // failure after the first answer leaves the page as it is.
    if (!_checked && gen === _lookupGen && !_room && !_connectInFlight()) {
      lkSetStatus("Can't reach the server, retrying\u2026");
      _checkRetryTimer = setTimeout(_checkLive, _LOOKUP_RETRY_MS);
    }
    return;
  } finally {
    clearTimeout(hung);
  }
  // Answered after a newer lookup or a connect began: this page moved on.
  if (gen !== _lookupGen || _room || _connectInFlight()) return;
  _offerLive(live);
}

// Paint a /session/live answer: Resume with a countdown, Take over, or plain
// Connect.
function _offerLive(live) {
  const firstCheck = !_checked;
  _checked = true;
  clearInterval(_countdownTimer);
  _countdownTimer = null;
  const wasOffered = _live !== null;
  _live = live.state === 'none' ? null : live;
  if (!_live) {
    _showChoice(null);
    if (wasOffered) _offerEnded();
    else if (firstCheck) lkSetStatus('Disconnected');
    return;
  }
  emitEvent('lk_restore', { room: live.room, preview: true });
  if (live.state === 'active') {
    _showChoice('lk-takeover');
    lkSetStatus('Session active on another device');
    return;
  }
  _showChoice('lk-resume');
  lkSetSessionIcon('pause_circle', '--clr-accent');
  // Server clock for the deadline, local clock only for elapsed time.
  const endsAt = Date.now() + Date.parse(live.left_at) + _ROOM_DEPARTURE_MS - Date.parse(live.now);
  const tick = () => {
    const secs = Math.max(0, Math.round((endsAt - Date.now()) / 1000));
    lkSetStatus('Session paused \u00b7 ends in ' + Math.floor(secs / 60) + ':' + String(secs % 60).padStart(2, '0'));
    if (secs === 0) {
      // Ended at zero without asking the server again: LiveKit closes the
      // room a few seconds late, and Connect closes any room left anyway.
      clearInterval(_countdownTimer);
      _countdownTimer = null;
      _live = null;
      _showChoice(null);
      _offerEnded();
    }
  };
  _countdownTimer = setInterval(tick, 1000);
  tick();
}

// Refresh, close or navigate: send the leave now, or LiveKit keeps this page's
// participant until it times out and the reloaded page offers Take over
// instead of Resume. Best effort: disconnect() is async, and some browsers
// (DuckDuckGo on macOS) unload before the leave goes out. Not pagehide, which
// livekit-client's disconnectOnPageLeave also uses: that was turned off for
// disconnecting mobile pages prematurely.
window.addEventListener('beforeunload', () => {
  if (_room) _room.disconnect();
});

// A backgrounded page coming back may find its session paused. Skipped while
// connected, connecting or retrying: this page's own participant would read as
// "active on another device".
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState !== 'visible' || _room || _connectInFlight() || _rejoinTimer) return;
  _checkLive();
});

// Resume session / Take over: join the live room as the identity the server
// reports. The tap is the user gesture that unlocks audio playback.
function lkResume() {
  if (!_live) return;
  clearInterval(_countdownTimer);
  _countdownTimer = null;
  _showChoice(null);
  lkConnect(_live.room);
}

// New session: the server closes the paused or active session's room before
// creating the fresh one. Clear its preview from the transcript first.
function lkNewSession() {
  clearInterval(_countdownTimer);
  _countdownTimer = null;
  _live = null;
  _showChoice(null);
  emitEvent('lk_status', { connected: false, explicit: true });
  lkConnect();
}

// Keyboard shortcut: press 'M' to toggle mute (ignored when typing in inputs).
document.addEventListener('keydown', (e) => {
  if (e.key === 'm' && !e.ctrlKey && !e.metaKey && !e.altKey) {
    const tag = document.activeElement?.tagName;
    if (tag === 'INPUT' || tag === 'TEXTAREA' || document.activeElement?.isContentEditable) return;
    e.preventDefault();
    lkToggleMute();
  }
});

// DOMContentLoaded may already have fired when the script is injected by NiceGUI.
if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', _checkLive);
} else {
  _checkLive();
}
</script>
""".replace(
    # %%FAB_*%% placeholders are substituted once at import time from the
    # active theme's component tokens. A server restart is needed to pick
    # up theme changes. The %% delimiter avoids collision with f-strings.
    "%%FAB_ACTIVE%%",
    theme.component("fab_mic_active"),
).replace(
    "%%FAB_MUTED%%", theme.component("fab_mic_muted")
)
