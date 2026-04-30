#!/usr/bin/env python3
import http.server
import json
import re
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

PORT = 8765
REPO_DIR = Path(__file__).resolve().parent
RESULTS_DIR = REPO_DIR / "results"
ACTIVITIES_FILE = RESULTS_DIR / "activities.jsonl"
TYPING_LOGS_DIR = REPO_DIR / "typing-logs"
TYPING_SUMMARY_APPS = ["com.googlecode.iterm2", "com.google.Chrome"]

SAFE_TS_RE = re.compile(r"[^a-zA-Z0-9\-]")

# Activity parsing: regex-driven best-effort extraction of (a) the time the
# event happened, relative to the entry's logged-at time, and (b) a category.
# Applied on read so regex updates immediately affect existing entries.
# Anchoring on logged-at (not wall-clock now) means "today"/"yest"/"now" stay
# correct as entries age — otherwise they'd slide forward each day on read.

# 12h time. Colon is optional so "11am", "11:30am", and compressed "810pm" /
# "1030pm" all match. With `\d{1,2}` greedy + optional `(\d{2})` group the
# regex engine backtracks correctly: "810pm" → h=8, m=10.
TIME_12H_RE = re.compile(r"\b(\d{1,2})(?::?(\d{2}))?\s*(am|pm)\b", re.IGNORECASE)
TIME_24H_RE = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")

DAY_OFFSETS = [
    ("last night", -1),
    ("yesterday", -1),
    ("yest", -1),
    ("yday", -1),
    ("y'day", -1),
    ("y", -1),
    ("today", 0),
    ("this morning", 0),
    ("this afternoon", 0),
    ("tonight", 0),
]

CATEGORIES = [
    ("run",        "🏃",  r"\b(jog|jogging|jogged|run|running|ran)\b"),
    ("walk",       "🚶",  r"\b(walk|walking|walked)\b"),
    ("bike",       "🚴",  r"\b(bike|biking|biked|cycle|cycling|cycled)\b"),
    ("yoga",       "🧘",  r"\byoga\b"),
    ("lift",       "🏋️",  r"\b(lift|lifting|lifted|weights?|workout|worked\s*out|gym)\b"),
    ("sports",     "⚽",  r"\b(basketball|tennis|spikeball)\b"),
    ("spa",        "🧖",  r"\b(sauna|massage)\b"),
    ("meal",       "🍽️",  r"\b(breakfast|bfast|brunch|lunch|dinner|supper|snack|meal)\b"),
    ("stim",       "☕",  r"\b(tea|coffee|espresso|latte|mate|yerba|caffeine)\b"),
    ("supplement", "💊",  r"\b(magnesium|beta[-\s]?alanine|b[-\s]?a|citicoline|creatine|collagen)\b"),
    ("cannabis",   "🌿",  r"\b(weed|dope|marijuana|cannabis|thc|joint|blunt)\b"),
]


def _parse_time_of_day(text):
    m = TIME_12H_RE.search(text)
    if m:
        h, mm, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3).lower()
        if not (1 <= h <= 12 and 0 <= mm <= 59):
            return None
        if ap == "pm" and h != 12:
            h += 12
        if ap == "am" and h == 12:
            h = 0
        return (h, mm)
    m = TIME_24H_RE.search(text)
    if m:
        return (int(m.group(1)), int(m.group(2)))
    return None


def _parse_day_offset(text):
    lowered = text.lower()
    for kw, off in DAY_OFFSETS:
        if re.search(r"\b" + re.escape(kw) + r"\b", lowered):
            return off
    return None


# Case-sensitive supplement aliases — "Mg" is the atomic symbol for magnesium.
# Keeping this caps-only avoids false positives on words like "mug" or "mg" (as
# in "500mg"), where lowercase is common.
SUPPLEMENT_CASE_SENSITIVE_RE = re.compile(r"\bMg\b")


def _parse_category(text):
    if SUPPLEMENT_CASE_SENSITIVE_RE.search(text):
        return "supplement", "💊"
    for name, emoji, pattern in CATEGORIES:
        if re.search(pattern, text, re.IGNORECASE):
            return name, emoji
    return None, None


def enrich_activity(entry):
    """Add 'when' (ISO UTC or None), 'category', 'emoji' to an entry dict.

    Relative dates ('today', 'yest', 'now') resolve against the entry's
    logged-at time, not wall-clock read time.
    """
    text = entry.get("text", "")
    at_iso = entry.get("at")
    if at_iso:
        at_local = datetime.fromisoformat(at_iso.replace("Z", "+00:00")).astimezone()
    else:
        at_local = datetime.now().astimezone()

    when = None
    if re.search(r"\bnow\b", text, re.IGNORECASE):
        when = at_local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    else:
        tod = _parse_time_of_day(text)
        day_off = _parse_day_offset(text)
        if tod is not None:
            base = at_local.date()
            if day_off is not None:
                base = base + timedelta(days=day_off)
            dt = datetime(base.year, base.month, base.day, tod[0], tod[1], tzinfo=at_local.tzinfo)
            # With no explicit day qualifier, "11am" logged at 10:55am should
            # mean today's 11am (5 min in the future, likely clock jitter or
            # "about to"). More than 10 minutes in the future → assume yesterday.
            if day_off is None and dt > at_local + timedelta(minutes=10):
                dt -= timedelta(days=1)
            when = dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    cat, emoji = _parse_category(text)
    negated = bool(cat and re.search(r"\bno\b", text, re.IGNORECASE))
    if negated and emoji:
        emoji = "❌" + emoji
    return {**entry, "when": when, "category": cat, "emoji": emoji, "negated": negated}


def effective_time(enriched):
    """Time used for filtering/sorting: parsed event time if present, else logged."""
    iso = enriched.get("when") or enriched.get("at")
    if not iso:
        return None
    return datetime.fromisoformat(iso.replace("Z", "+00:00"))


# Fire-and-forget git sync: after every save, commit results/ and push. Runs
# in a background thread so request handlers never block on the network.
# Failures go to stderr (visible via launchctl's log path); the save itself
# always succeeds regardless.
_GIT_LOCK = threading.Lock()


def git_sync(message: str):
    def _run():
        with _GIT_LOCK:
            try:
                subprocess.run(["git", "add", "results/"],
                               cwd=REPO_DIR, check=True, capture_output=True, timeout=10)
                # Skip the commit if nothing is staged (e.g. a re-save of identical JSON).
                diff = subprocess.run(["git", "diff", "--cached", "--quiet"],
                                      cwd=REPO_DIR, capture_output=True, timeout=10)
                if diff.returncode == 0:
                    return
                subprocess.run(["git", "commit", "-m", message],
                               cwd=REPO_DIR, check=True, capture_output=True, timeout=10)
                subprocess.run(["git", "push"],
                               cwd=REPO_DIR, check=True, capture_output=True, timeout=30)
            except subprocess.CalledProcessError as e:
                stderr = (e.stderr or b"").decode("utf-8", errors="replace").strip()
                sys.stderr.write(f"git_sync: {' '.join(e.cmd)} failed ({e.returncode}): {stderr}\n")
            except Exception as e:
                sys.stderr.write(f"git_sync: {type(e).__name__}: {e}\n")
    threading.Thread(target=_run, daemon=True).start()


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(REPO_DIR), **kwargs)

    def do_GET(self):
        if self.path == "/health":
            return self._json(200, {"ok": True})
        if self.path.split("?", 1)[0] == "/activities":
            return self._get_activities()
        if self.path.split("?", 1)[0] == "/sessions":
            return self._get_sessions()
        if self.path.split("?", 1)[0] == "/typing-summary":
            return self._get_typing_summary()
        return super().do_GET()

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length).decode("utf-8") if length else ""
        try:
            body = json.loads(raw) if raw else {}
        except Exception as e:
            return self._json(400, {"error": f"invalid json: {e}"})
        if self.path == "/save":
            return self._save_session(body)
        if self.path == "/activity":
            return self._add_activity(body)
        if self.path == "/activity/delete":
            return self._delete_activity(body)
        return self._json(404, {"error": "not found"})

    def _save_session(self, body):
        # `kind` prefixes the filename (rt_, nback_, …). Whitelist [a-z]+ so a
        # crafted payload can't traverse out of results/. Default to 'rt' so
        # older clients that don't send `kind` keep working.
        kind = str(body.get("kind") or "rt")
        if not re.fullmatch(r"[a-z]+", kind):
            kind = "rt"
        started = SAFE_TS_RE.sub("-", body.get("startedAt") or "unknown")
        name = f"{kind}_{started}.json"
        RESULTS_DIR.mkdir(exist_ok=True)
        path = RESULTS_DIR / name
        path.write_text(json.dumps(body, indent=2))
        git_sync(f"{kind}: save {name}")
        return self._json(200, {"ok": True, "path": str(path.relative_to(REPO_DIR))})

    def _add_activity(self, body):
        text = (body.get("text") or "").strip()
        if not text:
            return self._json(400, {"error": "empty text"})
        now = datetime.now(timezone.utc)
        entry = {
            "at": now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z",
            "text": text,
        }
        RESULTS_DIR.mkdir(exist_ok=True)
        with ACTIVITIES_FILE.open("a") as f:
            f.write(json.dumps(entry) + "\n")
        enriched = enrich_activity(entry)
        git_sync(f"activity: {text[:72]}")
        return self._json(200, {"ok": True, "activity": enriched})

    def _delete_activity(self, body):
        at = body.get("at")
        if not at:
            return self._json(400, {"error": "missing 'at'"})
        if not ACTIVITIES_FILE.exists():
            return self._json(404, {"error": "no activities file"})
        kept = []
        removed = 0
        for line in ACTIVITIES_FILE.read_text().splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except Exception:
                kept.append(line)
                continue
            if entry.get("at") == at:
                removed += 1
            else:
                kept.append(json.dumps(entry))
        if removed == 0:
            return self._json(404, {"error": "no matching entry"})
        ACTIVITIES_FILE.write_text("\n".join(kept) + ("\n" if kept else ""))
        git_sync("activity: delete")
        return self._json(200, {"ok": True, "removed": removed})

    def _get_activities(self):
        # Return entries from the last 24h, ordered oldest→newest by effective
        # time (parsed event time when available, else logged-at). All times are
        # computed in the server's local timezone — which matches the user's,
        # since the server runs on their laptop.
        now_local = datetime.now().astimezone()
        cutoff = now_local - timedelta(hours=24)
        out = []
        if ACTIVITIES_FILE.exists():
            for line in ACTIVITIES_FILE.read_text().splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except Exception:
                    continue
                enriched = enrich_activity(entry)
                eff = effective_time(enriched)
                if eff is None or eff < cutoff:
                    continue
                out.append(enriched)
        out.sort(key=lambda e: effective_time(e))
        return self._json(200, {"activities": out})

    def _get_sessions(self):
        # Scan results/*.json for sessions started in the last 24h. Emit one
        # summary row per session with a compact score + params string so the
        # UI can render a table without re-implementing per-kind scoring.
        now_local = datetime.now().astimezone()
        cutoff = now_local - timedelta(hours=24)
        out = []
        if RESULTS_DIR.exists():
            for path in RESULTS_DIR.glob("*.json"):
                try:
                    data = json.loads(path.read_text())
                except Exception:
                    continue
                started = data.get("startedAt")
                if not started:
                    continue
                try:
                    started_dt = datetime.fromisoformat(started.replace("Z", "+00:00"))
                except Exception:
                    continue
                if started_dt < cutoff:
                    continue
                # Prefer explicit kind, else parse from filename prefix ("rt_...json").
                kind = data.get("kind") or path.name.split("_", 1)[0]
                if not re.fullmatch(r"[a-z]+", kind or ""):
                    kind = "rt"
                summary = data.get("summary") or {}
                config = data.get("config") or {}
                score = None
                score_label = "—"
                params = ""
                if kind == "rt":
                    score = summary.get("median")
                    score_label = f"{round(score)} ms" if isinstance(score, (int, float)) else "—"
                    ev = config.get("expectedWait", config.get("maxWait", "?"))
                    params = f"{config.get('numTrials', '?')} tr · {config.get('minWait', '?')}/{ev} ms"
                elif kind == "nback":
                    score = summary.get("dPrime")
                    score_label = f"{score:.2f}" if isinstance(score, (int, float)) else "—"
                    params = f"{config.get('n', '?')}-back · {config.get('numTrials', '?')} tr"
                out.append({
                    "startedAt": started,
                    "kind": kind,
                    "score": score,
                    "scoreLabel": score_label,
                    "paramsSummary": params,
                    "notes": data.get("notes") or "",
                    "path": str(path.relative_to(REPO_DIR)),
                })
        out.sort(key=lambda s: s["startedAt"])
        return self._json(200, {"sessions": out})

    def _get_typing_summary(self):
        # Approximate active typing time from inter-key gaps. This treats pauses
        # longer than 10s as not-typing, which keeps "time" closer to typing
        # bursts than foreground-app dwell time.
        active_gap_ms = 10_000
        text_kinds = {"alpha", "digit", "punctuation", "space"}
        shortcut_mods = ("cmd", "ctrl", "alt")
        buckets = {}
        day_events = {}

        if TYPING_LOGS_DIR.exists():
            for path in sorted(TYPING_LOGS_DIR.glob("events-*.jsonl")):
                for line in path.read_text().splitlines():
                    try:
                        event = json.loads(line)
                    except Exception:
                        continue
                    app = event.get("app_bundle_id") or "unknown"
                    wall_ms = event.get("wall_ms")
                    if not isinstance(wall_ms, int):
                        continue
                    dt = datetime.fromtimestamp(wall_ms / 1000, tz=timezone.utc).astimezone()
                    day = dt.strftime("%Y-%m-%d")
                    day_events[day] = day_events.get(day, 0) + 1
                    if app not in TYPING_SUMMARY_APPS:
                        continue
                    key = (day, app)
                    bucket = buckets.setdefault(key, {
                        "day": day,
                        "app": app,
                        "events": 0,
                        "textKeys": 0,
                        "activeMs": 0,
                        "lastMs": None,
                    })

                    last_ms = bucket["lastMs"]
                    if last_ms is not None:
                        gap = wall_ms - last_ms
                        if 0 < gap <= active_gap_ms:
                            bucket["activeMs"] += gap
                    bucket["lastMs"] = wall_ms
                    bucket["events"] += 1

                    mods = event.get("modifiers") or ""
                    is_shortcut = any(mod in mods.split("+") for mod in shortcut_mods)
                    if event.get("kind") in text_kinds and not event.get("is_repeat") and not is_shortcut:
                        bucket["textKeys"] += 1

        days = sorted(day_events)
        previous_wpm = {app: None for app in TYPING_SUMMARY_APPS}
        rows = []
        for day in days:
            cells = {}
            for app in TYPING_SUMMARY_APPS:
                bucket = buckets.get((day, app))
                if not bucket:
                    cells[app] = None
                    continue
                minutes = bucket["activeMs"] / 60000
                wpm = (bucket["textKeys"] / 5) / minutes if minutes > 0 else None
                rounded_wpm = round(wpm, 1) if wpm is not None else None
                prev = previous_wpm[app]
                cells[app] = {
                    "activeMinutes": round(minutes),
                    "wpm": rounded_wpm,
                    "wpmDelta": round(rounded_wpm - prev, 1) if rounded_wpm is not None and prev is not None else None,
                    "textKeys": bucket["textKeys"],
                    "events": bucket["events"],
                }
                if rounded_wpm is not None:
                    previous_wpm[app] = rounded_wpm
            rows.append({"day": day, "apps": cells, "totalEvents": day_events[day]})
        rows.reverse()

        return self._json(200, {
            "apps": TYPING_SUMMARY_APPS,
            "rows": rows,
            "activeGapSeconds": active_gap_ms // 1000,
        })

    def _json(self, code, obj):
        payload = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, fmt, *args):
        sys.stderr.write(f"{self.address_string()} - {fmt % args}\n")


def main():
    addr = ("127.0.0.1", PORT)
    with http.server.ThreadingHTTPServer(addr, Handler) as httpd:
        print(f"cognitive-tests server on http://{addr[0]}:{addr[1]}", flush=True)
        httpd.serve_forever()


if __name__ == "__main__":
    main()
