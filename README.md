# Robbie Cognition Test Jounral
Robbie tests his own cognition. First gets a baseline, then tests various drugs, etc.

## Setup

A tiny local Python server serves the test pages and auto-saves each session into `results/`. It's installed as a macOS LaunchAgent so it runs on login and restarts on crash.

Install (one-time):
```
cp com.robbie.cognitive-tests.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.robbie.cognitive-tests.plist
```

Check status / restart after editing `server.py`:
```
launchctl list | grep cognitive-tests
launchctl kickstart -k gui/$(id -u)/com.robbie.cognitive-tests
```

Uninstall:
```
launchctl bootout gui/$(id -u) ~/Library/LaunchAgents/com.robbie.cognitive-tests.plist
rm ~/Library/LaunchAgents/com.robbie.cognitive-tests.plist
```

Server logs: `~/Library/Logs/cognitive-tests.log`. Port: `8765` (localhost-only).

## Tests

### Reaction time
Open <http://localhost:8765/reaction-time.html>. Fill in condition + notes, click Start, wait for green, click as fast as you can. 10 trials by default, auto-advancing. False starts are flagged and retried. On finish, the session JSON is auto-saved to `results/rt_<timestamp>_<condition>.json`.

If the page says "Local server not running," the LaunchAgent isn't up — run the `kickstart` command above.

Each result file contains:
- `condition`, `notes`, `startedAt`, `endedAt`, `userAgent`
- `config` (trial count, min/max wait)
- `trials[]`: per-trial `rtMs` (sub-ms precision via `performance.now()`), `falseStart`, `waitedMs`, `plannedWaitMs`, `at`
- `summary`: mean, median, min, max, SD, false starts, valid trial count
