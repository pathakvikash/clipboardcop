# ClipboardCop - New Features Guide

## Overview of New Enhancements

This document describes the new features added to ClipboardCop:

1. **Delete from Database** - CLI and Web UI
2. **Web Dashboard** - Full-featured web interface
3. **AI-Powered Summaries** - Daily/Weekly analysis using Ollama
4. **Advanced Management** - Batch operations and analytics

---

## Feature 1: Delete from Database

### CLI Commands

Delete entries through the command line:

```bash
# Delete specific entry by ID
clipboardcop delete --id 5

# Delete all text entries
clipboardcop delete --type text

# Delete all image entries
clipboardcop delete --type image

# Delete all entries
clipboardcop delete --all
```

All delete operations require confirmation before proceeding.

**Database Functions:**

- `delete_by_id(entry_id)` - Delete single entry
- `delete_by_type(content_type)` - Delete all of type
- `delete_all()` - Clear everything
- `delete_before_date(datetime)` - Delete entries before date
- `get_entries_for_date(date_str)` - Retrieve entries by date

---

## Feature 2: Web Dashboard

### Starting the Web UI

```bash
# Start with default settings
clipboardcop web

# Start on custom host/port
clipboardcop web --host 0.0.0.0 --port 8000

# With custom Ollama endpoint
clipboardcop web --ollama-url http://192.168.1.10:11434
```

Open your browser to: **http://localhost:5000**

### Web Dashboard Tabs

#### Dashboard Tab

- **Daemon Status**: View daemon health and PID
- **Statistics**: Real-time counts and sizes
- **Quick Actions**:
  - Analyze Last Entries
  - Today's Summary
  - Weekly Summary

#### Entries Tab

- **Browse Entries**: Filter by type, set limit
- **View Details**: Click to expand entry content
- **Delete Operations**:
  - Delete individual entries
  - Delete all text entries
  - Delete all image entries
  - Clear entire database

#### Summaries Tab

- **Daily Summary**: See what you copied today
- **Weekly Summary**: Understand weekly patterns
- **Custom Analysis**: Analyze any number of recent entries
- **AI Integration**: Powered by Ollama (optional)

#### Settings Tab

- **Ollama Configuration**: Set custom endpoints and models
- **Database Info**: View database location and stats

### Web API Endpoints

All API endpoints return JSON:

#### Daemon Control

- `GET /api/daemon/status` - Check daemon status
- `POST /api/daemon/start` - Start daemon
- `POST /api/daemon/stop` - Stop daemon

#### Entries Management

- `GET /api/entries` - List entries (params: limit, type)
- `DELETE /api/entries/<id>` - Delete entry by ID
- `DELETE /api/entries/by-type/<type>` - Delete all of type
- `DELETE /api/entries/clear-all` - Clear database

#### Statistics

- `GET /api/stats` - Get statistics

#### AI Summaries (requires Ollama)

- `GET /api/ollama/status` - Check Ollama availability
- `GET /api/summary/daily/<date>` - Daily analysis
- `GET /api/summary/weekly/<date>?days=7` - Weekly analysis
- `POST /api/summary/analyze` - Analyze entries
- `POST /api/summary/explain` - Explain clipboard content

---

## Feature 3: AI-Powered Summaries with Ollama

### What is Ollama?

Ollama is a local LLM framework that runs AI models on your machine without sending data to the cloud. It's:

- **Private**: All data stays on your computer
- **Offline**: Works without internet
- **Free**: Open-source and cost-free
- **Fast**: Local models are responsive

### Setup Ollama

1. **Install Ollama**

   ```bash
   # macOS - Download from https://ollama.ai
   # Or use Homebrew:
   brew install ollama
   ```

2. **Pull a Model** (choose one)

   ```bash
   ollama pull llama2         # Good general purpose (7B)
   ollama pull mistral        # Smaller, faster (7B)
   ollama pull neural-chat    # Optimized for chat (7B)
   ```

3. **Start Ollama**

   ```bash
   ollama serve
   # Runs on http://localhost:11434
   ```

4. **Test It Works**
   ```bash
   curl http://localhost:11434/api/tags
   ```

### Using AI Summaries

#### From Web Dashboard

1. Go to "Summaries" tab
2. Check "Ollama Status" - should show ✓ Available
3. Select dates or limit
4. Click "Get Daily Summary", "Get Weekly Summary", or "Analyze"

#### What You Get

- **Daily Summary**: What you were doing that day based on clipboard content
- **Weekly Summary**: Major themes and activities from the week
- **Content Explanation**: Understanding of specific clipboard items
- **Pattern Analysis**: Insights into your workflow

#### Example Summaries

**Daily Summary Example:**

```
Today's Summary - 2026-06-04
Entries: 15 | Text: 14 | Images: 1

AI Analysis:
Based on your clipboard activity, you were working on documentation and configuration
tasks. You copied multiple code snippets related to Python package management and
worked with various file paths and command-line examples. There was also some focus
on web development frameworks and authentication systems.
```

**Weekly Summary Example:**

```
Weekly Summary - 2026-05-29 to 2026-06-04
Total Entries: 89

AI Analysis:
This week's activity shows a focus on backend development and system administration.
You were working with Python packages, configuration files, and various command-line
tools. The frequency of database queries and API endpoints suggests work on API
development. Late week shows increased focus on documentation and code organization.
```

---

## Module Architecture

### New Files Added

```
clipboardcop/
├── ai.py                     # Ollama integration & AI analysis
├── cli.py                    # Updated with delete & web commands
├── daemon.py                 # Updated with delete handler
├── db/database.py           # Updated with delete methods
└── web/
    ├── __init__.py
    ├── app.py               # Flask web application
    ├── templates/
    │   └── index.html       # Web UI template
    └── static/
        ├── style.css        # Styling
        └── script.js        # Frontend logic
```

### Key Classes

**OllamaAnalyzer**

```python
analyzer = OllamaAnalyzer("http://localhost:11434", model="llama2")
analyzer.is_available()           # Check if service is running
analyzer.summarize_entries(entries)     # Summarize clipboard
analyzer.analyze_daily_activity(entries)  # Daily analysis
analyzer.analyze_weekly_activity(entries) # Weekly analysis
analyzer.explain_content(text)    # Explain specific content
```

**ClipboardCopWeb**

```python
web = ClipboardCopWeb(host="127.0.0.1", port=5000)
web.run()  # Start Flask server
```

---

## Configuration

### Environment Variables

```bash
OLLAMA_URL="http://localhost:11434"    # Ollama endpoint
OLLAMA_MODEL="llama2"                   # Model name
WEB_HOST="127.0.0.1"                   # Web server host
WEB_PORT="5000"                         # Web server port
```

### Web UI Settings

- Accessible via Settings tab
- Configurable per session
- Saved in browser localStorage

---

## Security Considerations

### Data Privacy

- **Web UI**: Only accessible on local network by default
- **Ollama**: Models run locally, no cloud data transmission
- **Database**: SQLite on local disk with restricted permissions (0600)

### Recommendations

- Keep Ollama updated for security patches
- Run web UI only on trusted networks
- Use strong filesystem permissions on ~/.clipboardcop/

### For Production

- Use HTTPS if exposing web UI to network
- Add authentication layer
- Implement rate limiting
- Monitor access logs

---

## Usage Examples

### Scenario 1: Daily Standup

```bash
# Get today's summary for standup preparation
clipboardcop web --port 5000

# Open browser, go to Summaries tab
# Click "Today's Summary"
# Get AI-generated overview of your work
```

### Scenario 2: Weekly Review

```bash
# Log weekly activity patterns
# Click "Weekly Summary" in web dashboard
# Identify projects worked on
# Track time distribution across work areas
```

### Scenario 3: Clean Database

```bash
# Delete old entries
clipboardcop delete --type text  # Remove all text
clipboardcop delete --type image # Remove all images

# Or through web UI:
# Go to Entries tab → Delete All Text/Images
```

### Scenario 4: Archive Analysis

```bash
# Get summary for specific past date
# Web UI → Summaries tab
# Enter date → Get Daily Summary
# AI explains what you were working on
```

---

## Troubleshooting

### Web UI Not Loading

```bash
# Check if Flask is installed
pip list | grep Flask

# Check if port 5000 is available
lsof -i :5000

# Try different port
clipboardcop web --port 8000
```

### Ollama Not Available

```bash
# Check if Ollama service is running
curl http://localhost:11434/api/tags

# Start Ollama
ollama serve

# Check Ollama logs
cat ~/.ollama/logs
```

### Delete Command Not Working

```bash
# Ensure daemon is running
clipboardcop status

# Start daemon if needed
clipboardcop start

# Check logs for errors
clipboardcop logs | grep -i error
```

---

## Performance Tips

### For Large Databases

- Use `--limit` parameter to load fewer entries
- Clean old entries: `clipboardcop delete --before 2026-05-01`
- Archive to external storage if needed

### For AI Summaries

- Smaller models (7B) are faster than larger ones (13B+)
- Summaries take 5-30 seconds depending on model
- Run during off-hours for batch processing

### Web UI Optimization

- Close browser tabs when not using
- Clear browser cache periodically
- Use production Flask for better performance

---

## Advanced Usage

### Custom Ollama Models

```bash
# Use different models
ollama pull openchat    # Fast model
ollama pull dolphin     # Instruction tuned

# Configure in web UI Settings
# Or via CLI: --ollama-model dolphin
```

### API Integration

```bash
# Use ClipboardCop as API backend
curl http://localhost:5000/api/entries?limit=10
curl -X POST http://localhost:5000/api/summary/analyze

# Build custom integrations
```

### Scripting Examples

```bash
# Automated daily summaries
#!/bin/bash
date=$(date +%Y-%m-%d)
curl "http://localhost:5000/api/summary/daily/$date" | jq .ai_summary

# Export summaries to file
for date in $(seq 0 7); do
  d=$(date -v-${date}d +%Y-%m-%d)
  curl "http://localhost:5000/api/summary/daily/$d" >> weekly_report.json
done
```

---

## Future Enhancements

Potential features for future versions:

- Export summaries to PDF/Markdown
- Integration with note-taking apps
- Scheduled summaries (daily emails)
- Multi-user support
- Mobile app
- Cloud backup integration
- Advanced filtering and search
- Custom analysis templates

---

## Support & Feedback

For issues or feature requests:

1. Check ClipboardCop logs: `clipboardcop logs`
2. Review troubleshooting section
3. Test with minimal setup
4. Check Ollama status if using AI features

---

**ClipboardCop** - Making clipboard history intelligent and accessible! 📋✨
