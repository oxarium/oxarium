-- For wrk (speed.py): the request's headers come from the file WRK_HEADERS, so that no token is on a
-- command line, and one line `RESULT {...}` says what was measured. Latencies in microseconds.
-- WRK_BODY: a file with the body of a POST. WRK_TOKENS: a file with refresh tokens, one a line and more
-- than there are connections: each request takes one, and its answer brings the next.
for line in io.lines(os.getenv("WRK_HEADERS")) do
  local name, value = line:match("^([^:]+): (.*)$")
  wrk.headers[name] = value
end

local body, tokens = os.getenv("WRK_BODY"), os.getenv("WRK_TOKENS")
if body then
  wrk.method, wrk.body = "POST", io.open(body):read("*a")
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

if tokens then
  local mine, first, last = {}, 1, 0
  local function keep(token)
    last = last + 1
    mine[last] = token
  end

  function init()
    local at = 0
    for token in io.lines(tokens) do
      if at % 2 == number then keep(token) end  -- wrk has two threads
      at = at + 1
    end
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
