# Alerts

**Alerts** in the console says when something of yours needs you: once when it begins and once when it is over.

| Alert | When |
|---|---|
| Deploy failed | The newest deployment of production failed |
| Error spike | 5 % of a service's requests end in a 5xx, and at least 20 in 5 minutes. Both numbers can be changed |
| Crash loop | A service restarts 5 times in 10 minutes |
| Cron job failed | Its last run failed, ran out of time or did not start |
| Database failed | It failed, or has no backup of the last 26 hours |
| Sign-in not working | Nobody could sign in to your apps for 5 minutes, because the database that has their users does not answer |
| App without a backup for two nights | There was none, or none that is good |
| App backup damaged | The monthly check could not read an app's backups |
| Server disk almost full | 85 % is used; the number can be changed. For whoever runs the server |
| Webhook failing | An endpoint of your app was turned off, or its last 10 deliveries failed |
| Payment provider error | A connection to a payment provider reports an error |
| Certificate expiring | A domain's certificate has fewer than 10 days left |
| Ledger does not add up | A check found a difference. This one cannot be turned off |

Each of them can be turned off under **Rules**. Preview environments alert nobody.

## Where they go

The console always shows them. Under **Channels** you add the places that get a message, and choose for each one which alerts and which projects it hears of.

| Channel | What it needs |
|---|---|
| Email | Nothing: it goes to the owners and admins. Or addresses, each of which confirms once |
| Telegram | The server's bot (`oxa settings telegram`). Then open the link that the channel shows |
| Discord | A webhook's address: in Discord, **Edit channel**, **Integrations**, **Webhooks**, **New webhook**, **Copy webhook URL** |
| Slack | The address of an [incoming webhook](https://api.slack.com/messaging/webhooks). Those of Mattermost and Rocket.Chat work too |
| Webhook | Any `https://` address of your own |

**Send test** shows at once whether it works. Whoever has such an address can write there, so the console keeps it encrypted and shows only its end.

Two more things can go to a channel, both off at first: a deployment went live, and somebody waits for an approval. The second one is useful
with AI agents: when one asks for something that needs a person, your phone says so.

## When a message does not arrive

It is sent up to three times. After three lost messages in a row the channel is **Failing** and says why, or at once when the address no longer exists.
The next message that arrives makes it active again, and says how many are missing. More than five alerts at the same moment are one message.

A message never holds up another channel, and none is lost when the server restarts.

## From a terminal, and for agents

`oxa alerts list` shows them, those that are firing first; `--status firing` only those. An agent that is connected through MCP asks with the tool
`alerts_list`, for example after a deployment. Its token needs the scope `metrics:read`. Rules and channels are set by a person, in the console.

## Your own webhook

A `POST` with JSON, one for each alert:

```json
{
  "id": "0193f1c2-8f0e-7c51-9d0a-2b6c1f3e4a5d",
  "type": "alert.firing",
  "created_at": "2027-01-04T07:31:12.114Z",
  "text": "Deployment #42 of Shop failed",
  "url": "https://console.example.com/w/acme/alerts",
  "workspace": { "id": "…", "slug": "acme", "name": "Acme" },
  "project": { "id": "…", "name": "Shop" },
  "environment": { "id": "…", "name": "production" },
  "alert": {
    "id": "…",
    "rule": "deploy_failed",
    "target": { "type": "deployment", "id": "…", "name": "Shop #42" },
    "started_at": "2027-01-04T07:31:10Z",
    "resolved_at": null
  },
  "deployment": null,
  "approval": null,
  "missed": 0
}
```

`type` is `alert.firing`, `alert.resolved`, `deployment.live`, `approval.waiting` or `test`. Fields may be added later. Any `2xx` counts as received; redirects are
not followed, and an answer has to come within 10 seconds. A message that is sent again has the same `id`, so keep the last ones and pass over what you have seen.

The key that the console shows once when you add the webhook signs every message, as in [Standard Webhooks](https://www.standardwebhooks.com). Check it before you believe a message:

```js
import { createHmac, timingSafeEqual } from 'node:crypto';

/** `body` is the text as it came, before JSON.parse. */
export function isFromOxarium(headers, body, key) {
  const id = headers['webhook-id'];
  const at = headers['webhook-timestamp'];
  if (!(Math.abs(Date.now() / 1000 - at) < 300)) return false;
  const secret = Buffer.from(key.replace('whsec_', ''), 'base64');
  const mac = createHmac('sha256', secret).update(`${id}.${at}.${body}`).digest('base64');
  const given = Buffer.from(headers['webhook-signature'] ?? '');
  const right = Buffer.from(`v1,${mac}`);
  return given.length === right.length && timingSafeEqual(given, right);
}
```

```python
import base64, hashlib, hmac, time

def is_from_oxarium(headers, body: bytes, key: str) -> bool:
    """`body` is the bytes as they came, before json.loads."""
    message_id, at = headers["webhook-id"], headers["webhook-timestamp"]
    if abs(time.time() - int(at)) > 300:
        return False
    secret = base64.b64decode(key.removeprefix("whsec_"))
    mac = hmac.new(secret, f"{message_id}.{at}.".encode() + body, hashlib.sha256).digest()
    return hmac.compare_digest(headers["webhook-signature"], "v1," + base64.b64encode(mac).decode())
```
