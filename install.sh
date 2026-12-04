#!/usr/bin/env bash
# Install script for ClipboardCop
# Usage: ./install.sh

set -e

echo "=== ClipboardCop Installation ==="
echo ""

# Check Python version
python3_version=$(python3 --version 2>&1 | awk '{print $2}')
echo "✓ Found Python ${python3_version}"

# Check if running on macOS
if [[ "$OSTYPE" != "darwin"* ]]; then
    echo "✗ This application only supports macOS"
    exit 1
fi

echo "✓ Running on macOS"
echo ""

# Create and activate virtual environment
echo "Setting up Python virtual environment..."
python3 -m venv venv
source venv/bin/activate
echo "✓ Virtual environment created and activated"
echo ""

# Install dependencies
echo "Installing dependencies..."
pip install -r requirements.txt
echo "✓ Dependencies installed"
echo ""

# Install package
echo "Installing ClipboardCop..."
pip install -e .
echo "✓ ClipboardCop installed"
echo ""

# Verify installation
echo "Verifying installation..."
which clipboardcop > /dev/null && echo "✓ clipboardcop command available"

# Create directories
python3 -c "from clipboardcop.config import Config; Config.ensure_directories(); print('✓ Directories created')"

echo ""
echo "=== Installation Complete ==="
echo ""
echo "To use ClipboardCop, activate the virtual environment:"
echo "  source venv/bin/activate"
echo ""
echo "Then try:"
echo "  clipboardcop start"
echo "  clipboardcop status"
echo "  clipboardcop list"

echo ""
echo "=== Installation Complete ==="
echo ""
echo "Next steps:"
echo "  1. Start the daemon:    clipboardcop start"
echo "  2. Check status:        clipboardcop status"
echo "  3. View statistics:     clipboardcop stats"
echo "  4. List entries:        clipboardcop list"
echo ""
echo "For automatic startup at login:"
echo "  clipboardcop setup-launchd"
echo ""
