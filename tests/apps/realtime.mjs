// The pages of an app in the test of Realtime (realtime.py), each in a browser of its own, with supabase-js as a web app
// uses it. They are on another address than the project's API, so the browser decides what may be called. And a crowd:
// plain sockets in one channel, as those have it who look at a page and do nothing.
//
//   realtime.mjs      reads {"who", "what", "with"} from its input, one to a line, and answers each with {"is"} or {"error"}
//   env: DOMAIN, EDGE and CA (drive.py), BROWSER_DIR (where playwright-core and supabase-js are)
import { randomBytes } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { Agent, request } from 'node:https';
import { createRequire } from 'node:module';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { connect } from 'node:tls';

const { BROWSER_DIR, CA, DOMAIN, EDGE } = process.env;
const { chromium } = createRequire(join(BROWSER_DIR, 'here.js'))('playwright-core');
const library = join(BROWSER_DIR, 'node_modules/@supabase/supabase-js/dist/umd/supabase.js');
const ca = readFileSync(CA);
const APP = 'https://app.example.test/';
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// One address for every name of the server (card.sh).
const browser = await chromium.launch({ channel: 'chrome', args: [`--host-resolver-rules=MAP *.${DOMAIN} ${EDGE}`] });
const pages = new Map();
const refused = [];

/** What a page does. Each runs in the page. */
const acts = {
	begin: ([url, key]) => {
		const heard = [];
		const hears = (kind, more) => heard.push({ at: Date.now(), kind, ...more });
		window.app = { client: window.supabase.createClient(url, key), channels: {}, heard, hears };
	},
	heard: ([from]) => window.app.heard.slice(from),
	auth: async ([name, ...given]) => {
		const { data, error } = await window.app.client.auth[name](...given);
		return { id: data?.user?.id, session: Boolean(data?.session), error: error && `${error.code}: ${error.message}` };
	},
	token: async () => (await window.app.client.auth.getSession()).data.session.access_token,
	/** The guide's first example, as it stands there, with what it leaves to the app. */
	example: ([code, name]) => {
		const { client, hears } = window.app;
		const given = {
			oxarium: client,
			name,
			add: (row) => hears('row', { row }),
			typing: (who) => hears('typing', { who }),
			online: (state) => hears('online', { who: Object.values(state).flatMap((all) => all.map((one) => one.name)).sort() })
		};
		new Function(...Object.keys(given), code)(...Object.values(given));
	},
	/** `code` is an example that makes `room`; without it the channel is made here. Its first status is the answer. */
	join: ([topic, { code, closed = false, changes }]) => {
		const { client, channels, hears } = window.app;
		const channel = code
			? new Function('oxarium', `${code}\nreturn room`)(client)
			: client.channel(topic, { config: { private: closed } });
		channels[topic] = channel;
		channel.on('broadcast', { event: '*' }, ({ event, payload }) => hears('message', { topic, event, payload }));
		channel.on('system', {}, ({ status, message }) => hears('system', { topic, status, message }));
		if (changes) {
			channel.on('postgres_changes', changes, (told) =>
				hears('change', { topic, event: told.eventType, row: told.new, old: told.old, errors: told.errors })
			);
		}
		return new Promise((resolve) => {
			channel.subscribe((status, error) => {
				hears('status', { topic, status, message: error?.message });
				resolve({ status, message: error?.message ?? null });
			});
		});
	},
	say: ([topic, event, payload]) => window.app.channels[topic].send({ type: 'broadcast', event, payload }),
	leave: async () => {
		window.app.channels = {};
		await window.app.client.removeAllChannels();
	},
	/** A call of the Data API as an app writes it. */
	data: async ([build]) => {
		const began = Date.now();
		const { data, error } = await new Function('client', `return (${build})(client)`)(window.app.client);
		return { began, answered: Date.now(), data, error: error && `${error.code}: ${error.message}` };
	}
};

/** The app's page in the browser of `who`. It is opened anew by `begin`, and whoever was signed in still is. */
async function pageOf(who, anew) {
	if (!pages.has(who)) {
		// The certificates are checked elsewhere (real.sh): Chrome does not know their CA.
		const context = await browser.newContext({ ignoreHTTPSErrors: true });
		// The server of this test is in the runner's own network. Chrome asks somebody before a page may call such an address.
		await context.grantPermissions(['local-network-access'], { origin: APP });
		const page = await context.newPage();
		await page.route(`${APP}**`, (route) => route.fulfill({ contentType: 'text/html', body: '<!doctype html><title>App</title>' }));
		page.on('console', (message) => {
			if (/CORS policy/.test(message.text())) refused.push(message.text());
			if (message.type() === 'error') console.error(`the page of ${who}: ${message.text()}`);
		});
		pages.set(who, page);
	}
	const page = pages.get(who);
	if (anew) {
		await page.goto(APP);
		await page.addScriptTag({ path: library });
	}
	return page;
}

const masked = (message) => {
	const [bytes, mask] = [Buffer.from(JSON.stringify(message)), randomBytes(4)];
	const length = bytes.length < 126 ? [0x80 | bytes.length] : [0xfe, bytes.length >> 8, bytes.length & 255];
	return Buffer.concat([Buffer.from([0x81, ...length]), mask, bytes.map((byte, at) => byte ^ mask[at % 4])]);
};
const middle = (sorted, part) => sorted[Math.min(sorted.length - 1, Math.floor(sorted.length * part))];
const rounded = (ms) => Math.round(ms * 10) / 10;
const words = new Set(); // what the crowd listens for
let sockets = [];
let beats;

const crowd = {
	refused: () => [...new Set(refused)],
	/** So many sockets in the channel `hall`, all as the person of `token`, each hearing of the changes too. */
	async gather(count, { host, key, token, changes }) {
		const open = () =>
			new Promise((resolve, reject) => {
				const socket = connect({ host: EDGE, port: 443, servername: host, ca });
				socket.on('error', reject);
				socket.once('data', (first) => {
					const [status] = first.toString('latin1').split('\r\n');
					if (!status.startsWith('HTTP/1.1 101')) return reject(new Error(`a socket is answered with ${status}`));
					Object.assign(socket, { tail: '', seen: new Map() });
					socket.on('data', (more) => {
						const text = socket.tail + more.toString('latin1');
						for (const word of words) if (!socket.seen.has(word) && text.includes(word)) socket.seen.set(word, Date.now());
						socket.tail = text.slice(-200);
					});
					socket.write(masked(['1', '1', 'realtime:hall', 'phx_join', { config: { postgres_changes: [changes] }, access_token: token }]));
					resolve(socket);
				});
				socket.write(
					`GET /realtime/v1/websocket?apikey=${key}&vsn=2.0.0 HTTP/1.1\r\nHost: ${host}\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n` +
						`Sec-WebSocket-Version: 13\r\nSec-WebSocket-Key: ${randomBytes(16).toString('base64')}\r\n\r\n`
				);
			});
		const began = Date.now();
		words.add('Subscribed to PostgreSQL');
		while (sockets.length < count) {
			sockets.push(...(await Promise.all(Array.from({ length: Math.min(20, count - sockets.length) }, open))));
		}
		beats = setInterval(() => sockets.forEach((socket) => socket.write(masked([null, '2', 'phoenix', 'heartbeat', {}]))), 25_000);
		return crowd.hears('Subscribed to PostgreSQL', began);
	},
	/** The first one says a word; how long until the others have it. */
	async tells(word) {
		words.add(word);
		const began = Date.now();
		sockets[0].write(masked(['1', '3', 'realtime:hall', 'broadcast', { type: 'broadcast', event: 'word', payload: { word } }]));
		return crowd.hears(word, began, sockets.slice(1));
	},
	listens: (word) => void words.add(word),
	async hears(word, began, those = sockets) {
		for (const until = Date.now() + 20_000; Date.now() < until && !those.every((socket) => socket.seen.has(word)); ) await sleep(5);
		const took = those.filter((socket) => socket.seen.has(word)).map((socket) => socket.seen.get(word) - began);
		took.sort((a, b) => a - b);
		return { of: those.length, heard: took.length, median_ms: middle(took, 0.5) ?? null, last_ms: took.at(-1) ?? null };
	},
	/** How many of them are still open. */
	open: () => sockets.filter((socket) => !socket.destroyed && socket.readable).length,
	leave() {
		clearInterval(beats);
		sockets.forEach((socket) => socket.destroy());
		sockets = [];
		words.clear();
	},
	/** One call after the other, on a connection that stays. */
	async calls(count, { host, path, headers }) {
		const agent = new Agent({ keepAlive: true, maxSockets: 1 });
		const took = [];
		for (let n = 0; n < count; n++) {
			const began = performance.now();
			await new Promise((resolve, reject) => {
				const answered = (answer) => {
					answer.resume();
					answer.on('end', () => (answer.statusCode === 200 ? resolve() : reject(new Error(`${path}: ${answer.statusCode}`))));
				};
				request({ host: EDGE, servername: host, ca, agent, path, headers: { host, ...headers } }, answered).on('error', reject).end();
			});
			took.push(performance.now() - began);
		}
		agent.destroy();
		took.sort((a, b) => a - b);
		return { p50_ms: rounded(middle(took, 0.5)), p95_ms: rounded(middle(took, 0.95)) };
	}
};

for await (const line of createInterface({ input: process.stdin })) {
	const { who, what, with: given } = JSON.parse(line);
	let answer;
	try {
		const is = who ? await (await pageOf(who, what === 'begin')).evaluate(acts[what], given) : await crowd[what](...given);
		answer = { is: is ?? null };
	} catch (error) {
		answer = { error: String(error.message ?? error).split('\n')[0] };
	}
	console.log(JSON.stringify(answer));
}
await browser.close();
process.exit(0);
