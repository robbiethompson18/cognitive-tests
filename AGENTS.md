# cognitive-tests

@~/.claude/personal-repo-rules.md

Robbie's long-term cognition journal. Files in `results/` are the journal — never delete.

Agents underuse `CODE_SMELL.md`; when you notice or leave debt, add a dated note there instead of relying on memory.

Server runs as macOS LaunchAgent `com.robbie.cognitive-tests` on `127.0.0.1:8765`. Serves pages + `POST /save`.

After editing `server.py`, reload it:
`launchctl kickstart -k gui/$(id -u)/com.robbie.cognitive-tests`

Tests must be opened via `http://localhost:8765/`, not `file://`.

## Testing protocol

All reaction-time sessions use:
- **Display:** laptop built-in screen only. No external monitors — they add ~10–30 ms of latency that overlaps with effect sizes of interest (caffeine, sleep ≈ 10–30 ms).
- **Input:** Enter key on the laptop's built-in keyboard. Not trackpad, not external keyboard.

Sessions before 2026-04-22, or those flagged with a `hardware` field indicating external monitor / keyboard, violate this protocol — treat them as confounded when comparing.

## Test design

- Foreperiod distribution = **shifted exponential** (memoryless → constant hazard → no anticipation cue). Not uniform.
- Parameterized by `minWait` (floor, default 250 ms) and `expectedWait` (E[X], default 800 ms). Not min/max.
- Config stores `distribution: 'exponential'` so analysis can distinguish from old uniform sessions.
- 3-2-1 countdown precedes the first trial of each session.
- Give real/rigorous stats parameterizations (λ, EV, half-life) in any UI — Robbie is a nerd and doesn't want things dumbed down.

## Analysis notes

- Watch for practice effects when sessions are back-to-back — the later session is biased faster.
- Single-session p-values are suggestive, not definitive. Cross-day replication beats one big n.

## Local instructions

Machine-local, uncommitted instructions go in `AGENTS.local.md` beside this file (gitignored).
Claude Code loads it through the import on the last line. Codex and other agents don't expand
imports: read that file yourself if it exists.

@AGENTS.local.md
