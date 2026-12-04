#!/usr/bin/env bash
# Install optional dependencies for the meeting transcription feature.
# Run on your Mac, from the repo root:  ./install-meetings.sh
#
# This installs the Python libraries into the project's venv (the same one the
# `clipboardcop` command uses) and guides you through installing AudioTee (a
# native binary that captures far-end/system audio). The core app is unaffected.

set -e

echo "=== ClipboardCop — meeting transcription setup ==="
echo

# macOS only (Core Audio taps + Apple-Silicon Whisper backends).
if [[ "$OSTYPE" != "darwin"* ]]; then
  echo "✗ This feature is macOS-only."
  exit 1
fi

# Use the project venv if present, so libs land where `clipboardcop` can see them.
if [ -d "venv" ]; then
  # shellcheck disable=SC1091
  source venv/bin/activate
  echo "✓ Using project virtualenv (venv/)"
else
  echo "⚠  No venv/ found — installing into the current Python environment."
  echo "   If you installed ClipboardCop in a venv, activate it first, then re-run."
fi

echo "  Python: $(python3 --version 2>&1)  ($(command -v python3))"
echo

# 1) Microphone capture + audio conversion.
echo "→ Installing sounddevice + numpy (microphone capture, audio conversion)..."
python3 -m pip install --upgrade sounddevice numpy

# 2) An offline Whisper backend, chosen by CPU architecture.
ARCH="$(uname -m)"
echo
echo "→ Installing an offline Whisper backend for $ARCH..."
if [ "$ARCH" = "arm64" ]; then
  # Apple Silicon: mlx-whisper uses the GPU/ANE via Metal (fastest). Fall back
  # to faster-whisper (CPU) if the mlx install fails.
  python3 -m pip install --upgrade mlx-whisper || {
    echo "  mlx-whisper unavailable; falling back to faster-whisper (CPU)."
    python3 -m pip install --upgrade faster-whisper
  }
else
  python3 -m pip install --upgrade faster-whisper
fi

# 3) AudioTee — native binary for far-end/system audio (NOT a pip package).
#    There is no Homebrew formula, so we build it from source with Swift and
#    install it to a directory that's on PATH.
echo
if command -v audiotee >/dev/null 2>&1; then
  echo "✓ AudioTee found: $(command -v audiotee)"
else
  echo "⚠  AudioTee is not installed. It captures the OTHER participants' audio via"
  echo "   Core Audio taps (macOS 14.2+), no virtual driver. Building it from source..."
  if ! command -v swift >/dev/null 2>&1; then
    echo "   ✗ Swift toolchain not found. Install Xcode Command Line Tools, then re-run:"
    echo "       xcode-select --install"
  else
    BUILD_DIR="$HOME/.clipboardcop/audiotee-src"
    if [ -d "$BUILD_DIR/.git" ]; then
      git -C "$BUILD_DIR" pull --ff-only 2>/dev/null || true
    else
      rm -rf "$BUILD_DIR"
      git clone --depth 1 https://github.com/makeusabrew/audiotee.git "$BUILD_DIR" || true
    fi
    if [ -d "$BUILD_DIR" ] && ( cd "$BUILD_DIR" && swift build -c release ); then
      BIN="$BUILD_DIR/.build/release/audiotee"
      if [ -x "$BIN" ]; then
        if cp "$BIN" /usr/local/bin/audiotee 2>/dev/null; then
          echo "   ✓ Installed to /usr/local/bin/audiotee"
        elif sudo cp "$BIN" /usr/local/bin/audiotee 2>/dev/null; then
          echo "   ✓ Installed to /usr/local/bin/audiotee (via sudo)"
        else
          mkdir -p "$HOME/.local/bin"; cp "$BIN" "$HOME/.local/bin/audiotee"
          echo "   ✓ Installed to ~/.local/bin/audiotee"
          echo "     Add to PATH:  echo 'export PATH=\"\$HOME/.local/bin:\$PATH\"' >> ~/.zshrc && source ~/.zshrc"
        fi
        echo "   ▶ Run it once to grant Screen Recording permission:  audiotee   (Ctrl+C to stop)"
      fi
    else
      echo "   ✗ Build failed. Build manually:"
      echo "       git clone https://github.com/makeusabrew/audiotee.git"
      echo "       cd audiotee && swift build -c release"
      echo "       sudo cp .build/release/audiotee /usr/local/bin/"
    fi
  fi
  echo "   (Without AudioTee you can still transcribe YOUR side via the microphone.)"
fi

# 4) Verify + next steps.
echo
echo "=== Verifying ==="
clipboardcop meetings doctor 2>/dev/null || python3 -m clipboardcop.cli meetings doctor || true

echo
echo "=== Next steps ==="
echo "  clipboardcop meetings engine whisper   # transcribe (default is 'none' = detect only)"
echo "  clipboardcop meetings enable           # opt in"
echo "  clipboardcop start                     # (re)start the daemon"
echo
echo "Or do all of it from the web UI's Meetings tab:  clipboardcop web"
