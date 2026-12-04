# Clipboard Cop — Automatic Meeting Transcription

**Feasibility analysis and architecture design**
Date: 2026-07-15 · Target OS: macOS 26 (Tahoe), with a defined fallback path for macOS 14.4–15
Author role: senior macOS systems engineer / architect
Status: design only — no code yet

---

## 0. TL;DR verdict

Most of what you want is buildable natively today, with **no BlackHole, no Loopback, no browser extensions**. The enabling API is **Core Audio process taps** (macOS 14.2+), which capture another process's *output* audio without a virtual driver. Combined with normal microphone capture and on-device transcription (Apple's **SpeechAnalyzer** on macOS 26, **WhisperKit** as fallback), you can build a login-launched background agent that auto-detects calls and writes `.txt` transcripts.

There is exactly **one part of your spec that is not possible natively**, and it is important: the app **cannot be a "gatekeeper" that sits in the signal path between the microphone and the meeting app, or between the meeting app and the speakers.** macOS does not allow one app to intercept or proxy another app's audio stream. The only way to do that is to install a virtual audio device (a DriverKit/HAL plug-in) — which is precisely what BlackHole and Loopback are, and you've ruled them out.

The good news: you don't need the gatekeeper model to hit your actual goal. You capture the two sides *separately* (your mic + the meeting app's output tap) and mix them yourself. This is more reliable than a gatekeeper anyway, and it gives you clean speaker separation of "me vs. everyone else" for free.

---

## 1. Feasibility analysis

| Requirement | Native feasibility | How |
|---|---|---|
| Background service, launches at login | **Yes** | `SMAppService` login-item agent, menu-bar app |
| Auto-detect meeting start/stop | **Yes (reliable)** | Per-process Core Audio I/O state + running-app allowlist |
| Capture *my* voice | **Yes** | `AVAudioEngine` on the default input device |
| Capture *other participants'* voices | **Yes** | Core Audio process tap on the meeting app's output |
| Combined stream for ASR | **Yes** | Mix the two captures with `AVAudioConverter` |
| Works with any mic/speaker/AirPods/BT | **Yes**, with one hardware caveat | Taps capture the process stream before the physical device; caveat is Bluetooth HFP mic quality |
| Offline, fast, accurate transcription | **Yes** | SpeechAnalyzer (macOS 26) or WhisperKit (Apple Silicon) |
| Streaming transcription | **Yes** | Both engines support incremental results |
| Speaker separation | **Partial** | "Me vs. others" is free (two channels); true multi-person diarization is best-effort via SpeakerKit/pyannote |
| Auto-name the meeting ("Engineering Standup") | **Best-effort only** | Scraped from window/tab title via Accessibility; no API guarantees a real name |
| Open transcript in-app + save `.txt` | **Yes** | Local file write + in-app viewer |
| "Gatekeeper" between mic and speakers | **No — not without a virtual driver** | See §2 and §9 |

Bottom line: **8 of your 9 hard requirements are fully native.** The gatekeeper mechanism is the only true blocker, and it's replaceable by a better design.

---

## 2. macOS limitations you must design around

**You cannot intercept another app's audio path.** Apps open the microphone and the output device directly through Core Audio. macOS gives you no supported way to insert yourself between Zoom and the mic, or between Zoom and the speakers. Routing audio *through* your app requires a virtual audio device at the HAL/driver layer. That is what BlackHole/Loopback provide. Ruling those out means the gatekeeper model is off the table. (See §9 for the full reasoning.)

**Core Audio taps capture output, not another app's input.** A process tap gives you what a process *plays* (the far-end participants, who arrive as decoded audio the meeting app renders to the output device). It does **not** give you what another app *records* from the mic. Your own voice must be captured separately via the input device. This is fine — you want both anyway — but it shapes the pipeline.

**Bluetooth is a hardware limitation, not a software one.** When you actively capture the microphone on AirPods or a BT headset, the link drops into hands-free (HFP) mode: the mic path becomes narrowband and low quality, and the OS may down-sample the whole route. No app can fix this — it's the Bluetooth profile. Mitigation: the *output tap* stays high quality regardless, so far-end audio is unaffected; only your own captured voice degrades on BT mics.

**Permissions cannot be pre-checked for system-audio capture.** There is no public API to query or request the system-audio-recording permission ahead of time. The TCC prompt appears the first time you create a tap. You must design the UX around "trigger the prompt, then handle grant/deny after the fact."

**macOS 26.1 hides non-bundled executables from the permissions UI.** A plain command-line binary that requests recording access no longer appears in *System Settings → Privacy & Security → Screen & System Audio Recording*, even though it still works. Practical consequence: ship a **properly signed `.app` bundle**, not a bare executable, or users can't see or manage the grant.

**Meeting names are not exposed by any API.** No system service tells you a call is called "Engineering Standup." You can only read it from a window title or browser tab title, which requires Accessibility permission and varies wildly by platform (see §6). Treat accurate naming as best-effort.

**Sandbox / App Store is effectively out.** Core Audio taps plus Accessibility plus a login-item helper are incompatible with the Mac App Store sandbox. Plan on **Developer ID + notarization + hardened runtime**, distributed outside the App Store.

**A root LaunchDaemon is the wrong tool.** TCC permissions (mic, system audio, accessibility) are granted **per user, in a user session.** A root daemon has no user session and cannot cleanly hold these grants. Your "daemon" must be a **LaunchAgent running as the user** (see §3).

---

## 3. Recommended architecture

### 3.1 Process model

Run everything as **one signed `.app` bundle** that behaves as a background agent:

- Menu-bar app (`LSUIElement = true`), no Dock icon.
- Registered for launch-at-login via **`SMAppService`** (macOS 13+). Prefer registering the main app as a login item over a separate `launchd` helper — simpler, and it keeps TCC grants attached to one bundle identity.
- All audio/detection/transcription runs in-process inside this agent. **Do not** start with a separate XPC helper or a root daemon; add an XPC audio helper later only if you need fault isolation (see §8).

Why not a "real daemon": as above, TCC is per-user-session. A menu-bar agent *is* the correct macOS equivalent of the background service you're describing.

### 3.2 Swift concurrency model

Swift 6, strict concurrency. Model each subsystem as an **actor**, and connect them with `AsyncStream`s:

- `MeetingDetector` (actor): owns Core Audio property listeners, emits `MeetingEvent.started(app:)` / `.ended`.
- `AudioCaptureEngine` (actor): owns the mic engine + the process tap, produces a merged `AsyncStream<AVAudioPCMBuffer>` at 16 kHz mono.
- `Transcriber` (actor): consumes buffers, emits `AsyncStream<TranscriptSegment>`.
- `SessionCoordinator` (actor): the supervisor. Reacts to detector events, starts/stops capture + transcription, owns the transcript file writer, drives the UI.

**Critical real-time nuance:** the Core Audio IOProc callback runs on a high-priority real-time thread. It is **not** async/await-safe — you must never allocate, lock, or hop to an actor inside it. Bridge it to Swift concurrency with a **lock-free ring buffer**: the IOProc writes PCM into the ring buffer; a separate consumer `Task` drains it and yields into the `AsyncStream`. This is the single most important correctness detail in the audio layer.

Use bounded buffers everywhere so a slow transcriber applies backpressure instead of leaking memory.

### 3.3 Audio pipeline

```
                 ┌─────────────────────────────┐
  Mic device ───▶│ AVAudioEngine input tap      │──┐   (my voice, ch. L)
                 └─────────────────────────────┘  │
                                                   ├─▶ mixer / converter ─▶ 16 kHz mono (or 2-ch)
  Meeting app ──▶│ Core Audio process tap       │──┘   (far end, ch. R)
   output        │ (CATapDescription +          │
                 │  aggregate device + IOProc)  │
                 └─────────────────────────────┘
                                                   │
                                                   ▼
                                        lock-free ring buffer
                                                   │
                                                   ▼
                                        AsyncStream<PCMBuffer> ─▶ Transcriber
```

- **Mic:** `AVAudioEngine`, install a tap on the input node.
- **Far end:** build a `CATapDescription` targeting the meeting app's audio process object, call `AudioHardwareCreateProcessTap`, wrap it in a **private aggregate device**, and read via `AudioDeviceCreateIOProcIDWithBlock`. To capture *everything* playing (multi-app calls, browser tabs), tap the default output with an empty process list + exclusive flag; to capture just the meeting app, tap that process object.
- **Rate matching:** mic and tap can run at different sample rates. Resample both to a common **16 kHz mono** with `AVAudioConverter` before mixing — 16 kHz is what both ASR engines want and it slashes compute.
- **Keep two channels if you can:** feed mic → left, tap → right into the transcriber (or run two transcriber instances). This gives reliable "me vs. others" labeling without any diarization model.

### 3.4 Meeting detector (the recommended detection strategy)

Use a **layered signal**, primary + confirmation + naming:

1. **Primary signal — per-process audio I/O state (most reliable).** macOS 14.4+ exposes the audio process list (`kAudioHardwarePropertyProcessObjectList`) and per-process running flags `kAudioProcessPropertyIsRunningInput` / `kAudioProcessPropertyIsRunningOutput`. Register property listeners. A process that is **simultaneously running input *and* output** is almost certainly in a call. This is the strongest native heuristic and it's event-driven (no polling).
2. **Confirmation — known-app allowlist.** Map the audio process → app via `NSWorkspace.runningApplications` / bundle ID. Maintain an allowlist (`us.zoom.xos`, `com.tinyspeck.slackmacgap`, Teams, Discord, and the browsers for Meet). This filters out music players and one-way audio.
3. **Naming — window/tab title (best-effort, optional permission).** Once a call is detected, read the frontmost meeting window's title via the Accessibility API (`AXUIElement` → `AXTitle`) or `SCShareableContent` window titles to name the file. Falls back to `"<App> Meeting"` when no title is available.

Avoid mic-usage-only detection: a mic being live doesn't distinguish a call from voice memos, and it misses the far-end. The input-**and**-output-running signal is what makes this robust.

To avoid clipping the first seconds while heuristics settle, keep a **rolling pre-buffer** (e.g., last 10 s) and flush it into the transcript once a call is confirmed.

### 3.5 Transcription pipeline

- Primary engine on macOS 26: **SpeechAnalyzer + SpeechTranscriber** (see §7). Feed the merged buffer stream, consume incremental results, append finalized segments to the transcript.
- Add **voice-activity gating** (`SpeechDetector`, or a small VAD) so you don't run inference on silence — big battery/CPU win on long calls.
- Write results incrementally so a crash never loses more than the last segment (see §8).

### 3.6 File storage

Dead simple, as you asked. On meeting end (and incrementally during), write:

```
YYYY-MM-DD HH-MM Meeting Name.txt
2026-07-15 09-30 Engineering Standup.txt
```

- Write to a user-chosen folder captured once via an open-panel and persisted as a **security-scoped bookmark** (so the agent keeps access across launches).
- Atomic writes (write to temp, rename) to avoid partial files.
- No database initially. If you later want search/tagging, add SQLite — but not now.

### 3.7 UI communication

Single process → no IPC needed. The `SessionCoordinator` publishes state via an `AsyncStream` / `@Observable` model; SwiftUI menu-bar UI and the transcript window subscribe. When a meeting ends, the coordinator opens the transcript window with the finished file. (If you later split out an XPC audio helper, switch that one boundary to XPC; everything else stays in-process.)

### 3.8 Failure recovery

- **Supervised tasks:** the coordinator owns child tasks; on failure it tears down and rebuilds the capture graph.
- **Route-change handling:** subscribe to Core Audio default-device-change and `AVAudioEngineConfigurationChange`. On unplugging headphones / switching to AirPods mid-call, rebuild the tap + aggregate device instead of dying.
- **Incremental persistence:** append each finalized segment to disk immediately; on relaunch after a crash, recover the partial transcript.
- **TCC watchdog:** re-check permissions on each session start; if system-audio was revoked, transcribe mic-only and flag the transcript ("far-end audio unavailable — permission missing").
- **Detector debounce:** require the call signal to persist a few seconds before starting, and to disappear for a few seconds before stopping, to avoid flapping on brief audio blips.

### 3.9 Performance optimization

- 16 kHz mono end-to-end; never run ASR at 48 kHz.
- VAD to skip silence.
- Chunked/streaming inference on the ANE (SpeechAnalyzer and WhisperKit both use it on Apple Silicon).
- Bounded buffers for backpressure; stream to disk, never hold a whole meeting in RAM.
- Lazy-load the model on first detected call, unload after idle to free memory.

---

## 4. Required permissions

| Permission | Info.plist / mechanism | Needed for | Notes |
|---|---|---|---|
| **Microphone** | `NSMicrophoneUsageDescription` | Capturing your voice | Standard prompt; lights the orange mic indicator |
| **System Audio Recording** | `NSAudioCaptureUsageDescription` | Core Audio process tap (far-end voices) | **Its own TCC category, separate from microphone.** No API to pre-check; prompt fires on first tap. Requires signed binary, deployment target ≥ 14.4 |
| **Speech Recognition** | `NSSpeechRecognitionUsageDescription` | Apple SpeechAnalyzer / Speech framework | Required even for on-device Apple ASR. **Not** needed if you use WhisperKit/whisper.cpp (they take raw audio + a local model, no TCC) |
| **Accessibility** | `AXIsProcessTrusted()` (no plist key; user enables in Settings) | Reading window titles to name meetings | Optional, best-effort, heavy consent. App works without it (generic names) |
| **Login item** | `SMAppService` | Launch at login | No TCC; user manages in Settings → General → Login Items |

**You do not need full Screen Recording** if you use Core Audio taps for audio. That's a deliberate advantage of the tap route over `ScreenCaptureKit` audio capture, which historically rides the broader screen-recording grant. (macOS 26 groups both under one *"Screen & System Audio Recording"* settings pane, but they are distinct TCC services — the tap uses the audio-capture service.)

---

## 5. Security and privacy implications

**This app records private conversations. Treat that as the central design constraint, not an afterthought.**

- **Consent / wiretapping law.** Many jurisdictions require all-party consent to record a call (e.g., several US states, much of the EU). This is not legal advice and I'm not a lawyer — but the product must make it easy to do the right thing: a clearly visible "recording" state, and ideally a first-run explainer that recording without consent may be illegal where the user is.
- **Weak system indicator for output capture.** The mic capture lights the orange mic dot. The **output tap does not surface a prominent, always-on system indicator** the way screen recording does. That raises *your* ethical bar: show your own unmistakable menu-bar indicator whenever capture is active, and never capture silently.
- **On-device by default.** Both recommended engines run fully offline. No audio or transcript should leave the machine. Make "nothing is uploaded" an explicit, true product promise.
- **At-rest protection.** Transcripts are sensitive. Store in a user-chosen folder; consider a setting for an app-private, file-protected container. Don't write transcripts to a world-readable temp path.
- **Distribution trust.** Developer ID + notarization + hardened runtime. Request the minimum entitlements; document each one.
- **Retention.** Give the user easy delete / auto-purge. Don't hoard recordings.

---

## 6. Risks and edge cases

- **Meeting-name detection is the weakest link.** Zoom's native window is often just "Zoom Meeting"; Google Meet's *tab* title usually holds the real name but requires reading the browser via Accessibility; Slack huddles frequently don't expose a name at all. Design: use the title when it's meaningful, else `"<App> Meeting"`, and let the user rename in-app.
- **False positives / negatives.** Music + a call, or a YouTube video, can look like output activity; the input-AND-output heuristic plus the app allowlist handles most, but tune the debounce.
- **Bluetooth mic degradation** (HFP) as in §2 — expect lower-quality *self* audio on AirPods; far-end unaffected.
- **Mid-call device changes** must rebuild the tap/aggregate device (§3.8).
- **Sample-rate mismatch** between mic and tap — always resample to a common rate before mixing.
- **Long meetings** — memory and battery; rely on VAD + streaming + disk.
- **macOS / app updates resetting TCC**, or the 26.1 non-bundled-executable UI change — ship a signed `.app`, re-check permissions each session.
- **Detection latency** clipping the intro — rolling pre-buffer.
- **Diarization limits** — SpeechAnalyzer has **no built-in speaker diarization**. "Me vs. others" is solved by the two-channel capture; naming individual far-end speakers is best-effort via SpeakerKit/pyannote and will make mistakes.
- **Privacy indicator expectations** — some users will be alarmed the app *can* hear their calls; over-communicate.

---

## 7. Recommended technology stack (with the engine comparison)

### Transcription engine comparison

| Engine | Offline | Speed (Apple Silicon) | Accuracy | Streaming | Diarization | TCC needed | Min OS |
|---|---|---|---|---|---|---|---|
| **SpeechAnalyzer / SpeechTranscriber** | Yes | Fastest — reportedly ~2× Whisper Large-v3-Turbo; tuned for long-form | Very good, strong on long meetings | Yes | **No** | Speech Recognition | **macOS 26** |
| **WhisperKit** (argmax-oss-swift) | Yes | Fast, ANE-optimized | Very good (Whisper models) | Yes | **Yes — via bundled SpeakerKit / pyannote** | None | macOS 14+, **Apple Silicon** |
| **whisper.cpp** | Yes | Good; runs on Intel too (CPU, slower) | Very good | Yes (`--stream`) | External integration only | None | Broad, incl. Intel |
| Legacy **SFSpeechRecognizer** | On-device varies | OK | Weaker on long-form | Limited | No | Speech Recognition | Old, but superseded |

### Recommendation

- **Primary: SpeechAnalyzer + SpeechTranscriber** on macOS 26. It's the fastest, is purpose-built for long-form meeting audio, is fully on-device, and it's first-party (no model to ship, auto language handling). This matches your "offline, fast, accurate, streaming" priorities best. Its gap is diarization.
- **For speaker separation:** don't rely on a diarization model for the main split. Keep **mic = "Me", tap = "Others"** as two channels — that's the separation you actually care about, and it's exact. If you want to distinguish individual far-end speakers, layer **WhisperKit + SpeakerKit** as an optional pass.
- **Fallback: WhisperKit** for machines on macOS 14.4–15 (pre-SpeechAnalyzer) and when you want diarization. Apple Silicon only.
- **whisper.cpp** only if you must support Intel Macs. Otherwise WhisperKit is the better Apple-hardware choice.

### Full stack

- **Language:** Swift 6, strict concurrency; actors + `AsyncStream`.
- **Audio:** Core Audio process taps (`CATapDescription`, `AudioHardwareCreateProcessTap`, aggregate device, `AudioDeviceCreateIOProcIDWithBlock`) + `AVAudioEngine` (mic) + `AVAudioConverter`.
- **Detection:** Core Audio process-object property listeners + `NSWorkspace` + optional Accessibility for titles.
- **ASR:** SpeechAnalyzer (primary) / WhisperKit (fallback + diarization).
- **Background:** `SMAppService` login-item agent, `LSUIElement` menu-bar app (SwiftUI).
- **Storage:** `FileManager` atomic `.txt` writes + security-scoped bookmark.
- **Distribution:** Developer ID, notarized, hardened runtime, outside the App Store.

---

## 8. Step-by-step implementation roadmap

**Phase 0 — Foundations (de-risk first).**
Set up the signed `.app` bundle, hardened runtime, `LSUIElement` menu bar, and `SMAppService` login item. Add the three Info.plist usage strings. Prove you can trigger and detect the mic + system-audio prompts. *Exit test:* both permissions granted and observable.

**Phase 1 — Audio capture (the hardest part; prove it early).**
Implement the mic tap via `AVAudioEngine`. Separately implement the Core Audio process tap → aggregate device → IOProc → lock-free ring buffer → `AsyncStream`. Then mix + resample to 16 kHz. *Exit test:* record a Zoom call to a `.wav` with your voice on one channel and the far end on the other, on both AirPods and built-in speakers.

**Phase 2 — Transcription.**
Wire the merged stream into SpeechAnalyzer; append finalized segments to an in-memory transcript. Add VAD gating. *Exit test:* live transcript of a real call within a second or two of speech, both sides captured.

**Phase 3 — Meeting detection.**
Add the process I/O-state listeners + app allowlist + debounce + rolling pre-buffer. Auto-start/stop the Phase 1–2 pipeline from detector events. *Exit test:* join and leave calls in Zoom, Meet, Slack, Teams with no manual action; correct start/stop each time.

**Phase 4 — Storage + UI.**
Atomic `.txt` writes with the timestamped filename; best-effort meeting-name from window/tab title with fallback; open the transcript window on meeting end; menu-bar recording indicator + consent UX. *Exit test:* end-to-end, a call produces `2026-07-15 09-30 <name>.txt` and opens in-app.

**Phase 5 — Hardening.**
Route-change rebuilds, crash-safe incremental writes, TCC-revoked degradation, WhisperKit fallback for older OS / diarization, retention + delete controls, notarization. Consider moving the audio engine into an **XPC helper** now if you want a capture crash to not take down the UI. *Exit test:* survives unplugging headphones mid-call, revoking permission, and a forced audio-engine crash.

**Phase 6 — Polish.**
Optional per-speaker diarization pass, transcript search, export formats.

---

## 9. Features that are impossible under current macOS restrictions (and why)

1. **A true "gatekeeper" between microphone and speakers.** macOS has no supported mechanism for one app to sit in the live signal path of another app's audio — neither on the input side (intercepting what Zoom records) nor on the output side (proxying what Zoom plays). Apps bind to Core Audio devices directly. The *only* way to route audio through your process is to publish a **virtual audio device** (a DriverKit/HAL plug-in) and have the user select it — which is exactly what BlackHole and Loopback do, and you've excluded them. **Closest native alternative:** capture the two sides independently (mic + output tap) and mix them yourself. You reach the same goal — full two-sided transcription — without ever being in the signal path. This is what the design uses.

2. **Capturing another app's microphone *input* stream specifically.** Taps expose a process's *output*, not the audio another app pulls from the mic. You capture the mic yourself instead. Net effect is identical for transcription, but it's a different mechanism than "spy on Zoom's mic feed," which isn't possible.

3. **Guaranteed accurate meeting titles for every platform.** No API reports a meeting's name. You can only scrape window/tab titles (Accessibility), which are inconsistent and sometimes empty. Automatic naming is best-effort by definition.

4. **Reliable per-participant identity ("Vikash said…", "Priya said…").** Audio alone can't map voices to real names. That needs the meeting platform's own API/SDK (Zoom, Meet, Teams), which you've said you don't want to integrate. Diarization can say "Speaker 1/2/3" but can't name them.

5. **Completely silent, permission-free, indicator-free recording.** macOS requires TCC grants for mic and system audio, and shows a mic indicator during capture. This is by design and cannot (and ethically should not) be bypassed.

Everything else in your spec is achievable natively on macOS 26 with the architecture above.
