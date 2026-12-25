-- For wrk (speed.py): the request's headers come from the file WRK_HEADERS, so that no token is on a
-- command line, and one line `RESULT {...}` says what was measured. Latencies in microseconds.
-- WRK_BODIES: a file with bodies of a POST, one a line, which the requests take in turns. WRK_PATHS: a file
-- with what follows the URL in each request, in turns too; with both, a line of one belongs to the same line of
-- the other. WRK_METHOD: a method that is neither GET (without bodies) nor POST. WRK_TOKENS: a file with refresh
-- tokens, one a line and more than there are connections: each request takes one, and its answer brings the next.
for line in io.lines(os.getenv("WRK_HEADERS")) do
  local name, value = line:match("^([^:]+): (.*)$")
  wrk.headers[name] = value
end

local bodies, paths, tokens = os.getenv("WRK_BODIES"), os.getenv("WRK_PATHS"), os.getenv("WRK_TOKENS")

-- This thread's share of a file's lines (wrk has at most two threads).
local function share(file, keep)
  local at = 0
  for line in io.lines(file) do
    if at % 2 == number then keep(line) end
    at = at + 1
  end
end

local threads = {}
function setup(thread)
  thread:set("number", #threads)
  table.insert(threads, thread)
end

-- The first refusal of each thread, for the log. Only where WRK_SAY is set: wrk then hands every
-- answer to Lua, which costs it a few microseconds each.
local function note(status, headers, answer)
  if status >= 400 and not refusal then
    refusal = status .. " " .. (headers["Server"] or "-") .. " " .. answer:sub(1, 300):gsub("%s+", " ")
  end
end
if os.getenv("WRK_SAY") then response = note end

if bodies or paths then
  local mine, at = {}, 0

  -- Every request is made before the first one leaves.
  function init()
    -- An address without a path has "/", and "//" is another path.
    local body, path, base = {}, {}, wrk.path:gsub("/$", "")
    if bodies then share(bodies, function(line) body[#body + 1] = line end) end
    if paths then share(paths, function(line) path[#path + 1] = base .. line end) end
    local method = os.getenv("WRK_METHOD") or (bodies and "POST" or "GET")
    for i = 1, math.max(#body, #path) do mine[i] = wrk.format(method, path[i], nil, body[i]) end
  end

  function request()
    at = at % #mine + 1
    return mine[at]
  end
end

if tokens then
  local mine, first, last = {}, 1, 0
  local function keep(token)
    last = last + 1
    mine[last] = token
  end

  function init()
    share(tokens, keep)
  end

  function request()
    if first > last then return wrk.format("GET", "/none-left") end  -- counted as refused
    local token = mine[first]
    mine[first] = nil
    first = first + 1
    return wrk.format("POST", nil, nil, '{"refresh_token":"' .. token .. '"}')
  end

  function response(status, headers, answer)
    note(status, headers, answer)
    local token = status == 200 and answer:match('"refresh_token"%s*:%s*"([^"]+)"')
    if token then keep(token) end
  end
end

function done(summary, latency)
  local e = summary.errors
  io.write(string.format(
    'RESULT {"requests": %d, "seconds": %.3f, "refused": %d, "broken": %d, "p50": %d, "p95": %d, "p99": %d, "max": %d}\n',
    summary.requests, summary.duration / 1e6, e.status, e.connect + e.read + e.write + e.timeout,
    latency:percentile(50), latency:percentile(95), latency:percentile(99), latency.max))
  for _, thread in ipairs(threads) do
    local said = thread:get("refusal")
    if said then io.write("REFUSED ", said, "\n") end
  end
end
