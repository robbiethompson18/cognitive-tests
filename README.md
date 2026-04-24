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

Open <http://localhost:8765/cognitive-tests.html>. Both tests live on one page; a tab selector at the bottom of the setup form switches between them. The last-used tab is remembered via `localStorage`.

If the page says "Local server not running," the LaunchAgent isn't up — run the `kickstart` command above.

### Reaction time
Click Start, wait for green, press Enter (or click) as fast as you can. Default 25 trials, foreperiod = shifted-exponential (minWait=250 ms, EV=800 ms) → memoryless → no anticipation cue. False starts are flagged and retried. Saved to `results/rt_<timestamp>.json`.

Each file contains:
- `kind: "rt"`, `notes`, `startedAt`, `endedAt`, `userAgent`, `timeZone`
- `config`: `numTrials`, `minWait`, `expectedWait`, `distribution`
- `trials[]`: per-trial `rtMs` (sub-ms precision via `performance.now()`), `falseStart`, `waitedMs`, `plannedWaitMs`, `at`
- `summary`: mean, median, min, max, SD, false starts, valid trial count

### N-back
Letter stream — press Enter when the current letter matches the one N steps back. Defaults: 2-back, 24 trials, 30% target rate, 500 ms stimulus + 2000 ms ISI (= 2.5 s SOA). Stimulus set is 8 consonants (no vowels → no accidental words). Saved to `results/nback_<timestamp>.json`.

Scored with signal-detection stats: hits, misses, false alarms, correct rejections, hit rate, FA rate, **d′** (sensitivity, Hautus 1995 log-linear correction at floor/ceiling), criterion, and mean RT on hits. First N trials are shown but excluded from scoring (no valid N-back exists yet).
