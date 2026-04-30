local TypingSpeedLogger = {}

TypingSpeedLogger.dataDir = "/Users/robbie/repos/cognitive-tests/typing-logs"
TypingSpeedLogger.flushIntervalSeconds = 5
TypingSpeedLogger.maxBufferedEvents = 500
TypingSpeedLogger.schemaVersion = 1

TypingSpeedLogger.excludedBundleIDs = {
  ["com.1password.1password"] = true,
  ["com.1password.1password7"] = true,
  ["com.agilebits.onepassword7"] = true,
  ["com.apple.keychainaccess"] = true,
}

local keyDown = hs.eventtap.event.types.keyDown
local keycodeProperty = hs.eventtap.event.properties.keyboardEventKeycode
local autorepeatProperty = hs.eventtap.event.properties.keyboardEventAutorepeat

local tap = nil
local flushTimer = nil
local appWatcher = nil
local buffer = {}
local currentAppBundleID = nil
local eventsSeen = 0
local eventsWritten = 0
local eventsDropped = 0
local flushErrors = 0

local alphaKeys = {
  [0] = true, [1] = true, [2] = true, [3] = true, [4] = true, [5] = true,
  [6] = true, [7] = true, [8] = true, [9] = true, [11] = true, [12] = true,
  [13] = true, [14] = true, [15] = true, [16] = true, [17] = true, [31] = true,
  [32] = true, [34] = true, [35] = true, [37] = true, [38] = true, [40] = true,
  [45] = true, [46] = true,
}

local digitKeys = {
  [18] = true, [19] = true, [20] = true, [21] = true, [22] = true,
  [23] = true, [25] = true, [26] = true, [28] = true, [29] = true,
}

local punctuationKeys = {
  [24] = true, [27] = true, [30] = true, [33] = true, [39] = true,
  [41] = true, [42] = true, [43] = true, [44] = true, [47] = true,
  [50] = true,
}

local navigationKeys = {
  [115] = true, [116] = true, [119] = true, [121] = true, [123] = true,
  [124] = true, [125] = true, [126] = true,
}

local function currentApp()
  local app = hs.application.frontmostApplication()
  if app then
    return app:bundleID()
  end
  return nil
end

local function updateCurrentApp()
  currentAppBundleID = currentApp()
end

local function keyCategory(keycode)
  if alphaKeys[keycode] then return "alpha" end
  if digitKeys[keycode] then return "digit" end
  if punctuationKeys[keycode] then return "punctuation" end
  if navigationKeys[keycode] then return "navigation" end
  if keycode == 36 then return "return" end
  if keycode == 48 then return "tab" end
  if keycode == 49 then return "space" end
  if keycode == 51 then return "backspace" end
  if keycode == 53 then return "escape" end
  if keycode == 117 then return "delete" end
  return "other"
end

local function modifierString(flags)
  local mods = {}
  if flags.cmd then table.insert(mods, "cmd") end
  if flags.alt then table.insert(mods, "alt") end
  if flags.ctrl then table.insert(mods, "ctrl") end
  if flags.shift then table.insert(mods, "shift") end
  if flags.fn then table.insert(mods, "fn") end

  if #mods == 0 then
    return "none"
  end

  return table.concat(mods, "+")
end

local function logPath()
  return string.format("%s/events-%s.jsonl", TypingSpeedLogger.dataDir, os.date("%Y-%m-%d"))
end

local function ensureDataDir()
  if not hs.fs.attributes(TypingSpeedLogger.dataDir) then
    local ok, err = hs.fs.mkdir(TypingSpeedLogger.dataDir)
    if not ok then
      return nil, err
    end
  end

  return true
end

local function appendLine(path, line)
  local file, err = io.open(path, "a")
  if not file then
    return nil, err
  end

  file:write(line)
  file:write("\n")
  file:close()
  return true
end

function TypingSpeedLogger.flush()
  if #buffer == 0 then
    return true
  end

  local ok, err = ensureDataDir()
  if not ok then
    flushErrors = flushErrors + 1
    hs.printf("TypingSpeedLogger: failed to create data dir: %s", tostring(err))
    return nil, err
  end

  local path = logPath()
  local pending = buffer
  buffer = {}

  for _, event in ipairs(pending) do
    local wrote, writeErr = appendLine(path, hs.json.encode(event))
    if not wrote then
      flushErrors = flushErrors + 1
      table.insert(buffer, event)
      hs.printf("TypingSpeedLogger: failed to write event: %s", tostring(writeErr))
      return nil, writeErr
    end
    eventsWritten = eventsWritten + 1
  end

  return true
end

local function captureEvent(event)
  local appBundleID = currentAppBundleID or currentApp()
  if TypingSpeedLogger.excludedBundleIDs[appBundleID] then
    return false
  end

  local keycode = event:getProperty(keycodeProperty)
  local eventRecord = {
    schema_version = TypingSpeedLogger.schemaVersion,
    wall_ms = math.floor(hs.timer.secondsSinceEpoch() * 1000),
    event_ns = event:timestamp(),
    kind = keyCategory(keycode),
    modifiers = modifierString(event:getFlags()),
    app_bundle_id = appBundleID,
    is_repeat = (event:getProperty(autorepeatProperty) or 0) ~= 0,
  }

  table.insert(buffer, eventRecord)
  eventsSeen = eventsSeen + 1

  if #buffer > TypingSpeedLogger.maxBufferedEvents then
    table.remove(buffer, 1)
    eventsDropped = eventsDropped + 1
  end

  return false
end

function TypingSpeedLogger.start()
  if tap and tap:isEnabled() then
    return true
  end

  updateCurrentApp()

  appWatcher = appWatcher or hs.application.watcher.new(function(_, eventType, app)
    if eventType == hs.application.watcher.activated and app then
      currentAppBundleID = app:bundleID()
    end
  end)
  appWatcher:start()

  tap = tap or hs.eventtap.new({ keyDown }, captureEvent)
  tap:start()

  flushTimer = flushTimer or hs.timer.doEvery(TypingSpeedLogger.flushIntervalSeconds, TypingSpeedLogger.flush)
  flushTimer:start()

  return true
end

function TypingSpeedLogger.stop()
  if tap then tap:stop() end
  if flushTimer then flushTimer:stop() end
  if appWatcher then appWatcher:stop() end
  TypingSpeedLogger.flush()
end

function TypingSpeedLogger.status()
  return {
    running = tap ~= nil and tap:isEnabled(),
    secure_input_enabled = hs.eventtap.isSecureInputEnabled(),
    current_app_bundle_id = currentAppBundleID or currentApp(),
    buffered_events = #buffer,
    events_seen = eventsSeen,
    events_written = eventsWritten,
    events_dropped = eventsDropped,
    flush_errors = flushErrors,
    log_path = logPath(),
  }
end

return TypingSpeedLogger
