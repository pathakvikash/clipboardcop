# Quick Start Guide

## Installation (5 minutes)

```bash
# 1. Clone/download the repository
cd /path/to/clipboardcop

# 2. Install
./install.sh
# or
pip install -e .
```

## Basic Usage (2 minutes)

```bash
# Start the daemon
clipboardcop start

# Verify it's running
clipboardcop status

# See recent clipboard entries
clipboardcop list

# View statistics
clipboardcop stats

# Stop when done
clipboardcop stop
```

## Auto-Start at Login (5 minutes)

```bash
# Get setup instructions
clipboardcop setup-launchd

# Follow the printed instructions to:
# 1. Copy and edit the plist template
# 2. Update Python path
# 3. Load with launchctl
```

## Common Commands

```bash
# Show last 20 entries
clipboardcop list --limit 20

# Show only text entries
clipboardcop list --type text

# Show only images
clipboardcop list --type image

# View daemon logs
clipboardcop logs

# View statistics
clipboardcop stats
```

## File Locations

```
Database:  ~/.clipboardcop/db/clipboard.db
Images:    ~/.clipboardcop/images/
Logs:      ~/.clipboardcop/logs/
PID file:  ~/.clipboardcop/run/daemon.pid
Socket:    ~/.clipboardcop/run/daemon.sock
```

## Troubleshooting

**Daemon won't start?**
```bash
# Check logs
clipboardcop logs

# Try manually
python3 -m clipboardcop.daemon
```

**Not capturing content?**
```bash
# Verify daemon is running
clipboardcop status

# Check permissions
ls -la ~/.clipboardcop/

# Try restarting
clipboardcop stop
clipboardcop start
```

**Check launchd logs?**
```bash
tail -f ~/.clipboardcop/logs/launchd-*.log
```

## Configuration

Edit `clipboardcop/config.py` to customize:
- Polling interval (default: 1 second)
- Database retention (default: 10,000 entries)
- Image size limit (default: 50 MB)
- And more...

## More Information

- See [README.md](README.md) for full documentation
- See [ARCHITECTURE.md](ARCHITECTURE.md) for design details
- View logs: `clipboardcop logs`
- Check status: `clipboardcop status`
