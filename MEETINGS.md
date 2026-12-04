# Meeting transcription (opt-in)

Auto-detects calls/huddles (Zoom, Slack, Meet, Teams, Discord, Webex, FaceTime)
and writes a plain-text transcript per meeting to `~/.clipboardcop/meetings/`,
named:

```
2026-07-15 09-30 Engineering Standup.txt
```

It captures **both sides** without any virtual audio driver (no BlackHole /
Loopback): your voice from the microphone, and the other participants from the
system output using Apple's Core Audio process taps (via the AudioTee binary).
Transcription is offline.

The feature is **off by default** and adds no dependencies to the core app. When
disabled, the daemon behaves exactly as before.

---

## How it fits the app

* `meetings.py` — detection + session state machine + `.txt` storage. Pure logic
  is unit-tested; macOS signals (running apps, mic-active) use PyObjC lazily.
* `meeting_engine.py` — records each side to a 16 kHz mono WAV during the call,
  then transcribes both at meeting end and merges by time, labelling `Me` /
  `Others`.
* Wired into the daemon as one extra, crash-isolated thread that only does work
  when you opt in — so it launches with your existing `clipboardcop start`.

Capture engine (far end): [AudioTee](https://github.com/makeusabrew/audiotee).
Transcription: [mlx-whisper](https://pypi.org/project/mlx-whisper/) (Apple
Silicon, recommended), or `faster-whisper` / `pywhispercpp`.

---

## Setup

**Easy path — one command** (installs the Python libs into your venv and guides
AudioTee):

```bash
./install-meetings.sh
```

**Or manually:**

1. **Python deps** (optional extras — core install is untouched):

   ```bash
   source venv/bin/activate
   pip install -e ".[meetings]"          # sounddevice + numpy
   pip install mlx-whisper               # Apple Silicon  (or: pip install faster-whisper)
   ```

2. **AudioTee** (native binary for far-end/system audio; macOS 14.2+). No pip
   package and no Homebrew formula — build it from source with Swift (needs
   Xcode Command Line Tools: `xcode-select --install`):

   ```bash
   git clone https://github.com/makeusabrew/audiotee.git
   cd audiotee && swift build -c release
   sudo cp .build/release/audiotee /usr/local/bin/    # a dir already on PATH
   audiotee                                           # run once to grant Screen Recording; Ctrl+C
   ```

   `./install-meetings.sh` does this build step for you automatically.

3. **Check everything is ready:**

   ```bash
   clipboardcop meetings doctor
   ```

   The Meetings tab in the web UI shows the same ✓/✗ readiness list.

4. **Grant permissions** (first run triggers the prompts):
   * **Microphone** — for your voice.
   * **Screen Recording** — this is the macOS permission bucket that authorises
     system-audio capture via Core Audio taps. Grant it to AudioTee (run
     `audiotee` once in a terminal to trigger the prompt), and to the process
     that launches the daemon.

---

## Turn it on

```bash
clipboardcop meetings engine whisper     # transcribe (default 'none' = detect only)
clipboardcop meetings enable             # opt in
clipboardcop start                       # (re)start the daemon; it picks these up live
```

Both settings persist across restarts (stored under `~/.clipboardcop/run/`), so a
plain `clipboardcop start` keeps the feature on. You can do all of this from the
web UI instead — the **Meetings** tab has Start daemon, Enable/Disable, and an
Engine dropdown.

Prefer env vars (e.g. to bake into a `start` alias)? These override the saved
settings:

```bash
export CLIPBOARDCOP_MEETINGS=1
export CLIPBOARDCOP_MEETING_ENGINE=whisper
```

Check state and results:

```bash
clipboardcop meetings status
clipboardcop meetings list
```

Turn off anytime: `clipboardcop meetings disable`.

---

## Test plan (on your Mac)

1. `clipboardcop meetings doctor` → all green.
2. `clipboardcop meetings enable` then start the daemon with the engine env var.
3. Join a real Zoom/Meet call, talk for >20s, have the other side talk, leave.
4. `clipboardcop logs` should show `Meeting recording started` then
   `Meeting transcript saved`.
5. `clipboardcop meetings list` → a file named `YYYY-MM-DD HH-MM <app>.txt`;
   open it and confirm `Me:` and `Others:` lines.
6. Repeat once on **built-in speakers** and once on **AirPods/headphones** to
   confirm capture is device-independent.

### If the `Others` (far-end) track is silent

This is the most common problem, and it's almost always a **permission**, not a
format issue. AudioTee captures system audio with Core Audio taps, and macOS
grants that permission to the *responsible process* — the terminal (or launchd)
that started the daemon. If that process wasn't granted it, the tap returns
**pure silence** (no error), and Whisper then hallucinates on the silence
(`Others: you`, repeated words, etc.).

Confirm it directly — play some audio, then:

```bash
clipboardcop meetings probe        # samples system audio and reports peak level
```

If it reports silence while audio is playing, grant the permission:

* Run the daemon from the **built-in Terminal.app** once (it prompts), **or**
* **System Settings → Privacy & Security → Screen Recording** → enable your
  terminal app (iTerm/Terminal) or whatever launches the daemon, then **fully
  quit and reopen it** and start the daemon again.

AudioTee's own logs now go to `~/.clipboardcop/logs/audiotee.log` for inspection.

### If the `Others` track is *garbled* (not silent)

That's a format mismatch — tune without code changes:

```bash
export CLIPBOARDCOP_AUDIOTEE_RATE=48000            # match AudioTee's reported rate
export CLIPBOARDCOP_AUDIOTEE_ARGS="--stereo"       # if you want stereo capture
```

AudioTee outputs **mono 16-bit @ your `--sample-rate`** by default (the engine
now matches that); pass `--stereo` only if you specifically want two channels.

---

## Known limitations / tradeoffs

* **Speakers cause echo/duplication.** On built-in speakers the mic also hears
  the far end, so some lines can appear under both `Me` and `Others`. Use
  headphones for clean separation. (Acoustic echo cancellation is future work.)
* **Transcription runs at meeting end and is synchronous.** Stopping the daemon
  *during* a long meeting will block shutdown while it transcribes. Normal case
  (meeting ends first) is fine. Future improvement: persist the audio and
  transcribe on next start.
* **First run downloads the Whisper model once**, then caches it at
  `~/.cache/huggingface` and runs fully offline afterwards. The default is a
  small, fast model (`mlx-community/whisper-small`, a few hundred MB). Override
  it for more accuracy (bigger download) or more speed (smaller):

  ```bash
  export CLIPBOARDCOP_WHISPER_MODEL=mlx-community/whisper-large-v3-turbo   # best accuracy
  export CLIPBOARDCOP_WHISPER_MODEL=mlx-community/whisper-base             # fastest / smallest
  ```

  Only the model weights come from the network, and only once — the audio
  capture itself is 100% on-device.
* **Graceful degradation.** If AudioTee is missing you still get your side; if
  the mic is unavailable you still get the far end; if no Whisper backend is
  installed the meeting is detected and a session file is written, but no speech
  is transcribed.
* **Speaker labels are `Me` vs `Others`, not individual names.** Naming each
  remote participant needs the meeting platform's API and isn't attempted.

---

## Diagnosing a bad transcript

If a transcript is nonsense — e.g. `Others: you` on silence, or a line that
loops one word (`window window window …`) — that's almost always a Whisper
*hallucination*, and the real question is **whether the audio we fed it was any
good**. Diagnostic mode answers that by keeping, per meeting, both the audio we
captured and the model's raw output:

```bash
clipboardcop meetings debug on      # then record a meeting as usual
clipboardcop meetings debug off     # turn it back off when done
```

(Also available as `CLIPBOARDCOP_MEETING_DEBUG=1`, a **Diagnostic mode**
checkbox in the web Meetings tab, and shown in `clipboardcop meetings status`.)

Each recorded meeting then also writes a folder under
`~/.clipboardcop/meetings/debug/<meeting>/`:

| File | What it is |
| --- | --- |
| `mic.captured.wav` / `system.captured.wav` | exactly what the device gave us (native rate) — **open these and listen** (`mic` = you, `system` = far end) |
| `mic.model-input.wav` / `system.model-input.wav` | exactly what Whisper received (16 kHz mono) |
| `raw-transcript.txt` | every segment the model returned, before merge |
| `README.txt` | how to read the above |

Then:

* **`captured.wav` is silent/garbled** → capture problem. For the far end this
  is usually the AudioTee sample-rate mismatch — tune `CLIPBOARDCOP_AUDIOTEE_RATE`
  / `CLIPBOARDCOP_AUDIOTEE_ARGS` (see the test-plan section above).
* **`captured.wav` clear but `model-input.wav` garbled** → the resample/downmix.
* **Both clear but the transcript is wrong** → the model; try a larger one
  (`CLIPBOARDCOP_WHISPER_MODEL=mlx-community/whisper-large-v3-turbo`).

Diagnostic bundles are kept even for too-short (discarded) meetings, so a quick
15-second test recording is enough to check capture.

---

## Rollback

```bash
clipboardcop meetings disable     # stop detecting/recording
```

Nothing else changes. The core clipboard/command daemon is unaffected whether
or not the meeting feature is installed or enabled.
