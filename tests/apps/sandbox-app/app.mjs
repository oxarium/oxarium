// The project's own code in the test of sandboxes (sandboxes.py): an app whose agent writes code for its users, and runs it as the
// SDK's guide shows it ("Run code that your users' agent wrote"). Whoever knows its address may have it run something: right for a
// server that is thrown away afterwards, and for no other.
//
//   GET  /          the names of the variables that Oxarium has given it, and the address among them
//   POST /<what>    one of those below, with the body as its argument. The answer begins at once, because loading an image takes
//                   longer than a router waits; at its end there is { "ok": … } or { "error": … } as the SDK says it, and
//                   `waits`, how often it was told to come again because there was no room
import { createHash, randomBytes } from 'node:crypto';
import { createServer } from 'node:http';
import { createSandboxes } from '@oxarium/sdk/sandboxes';

const since = (began) => Math.round(performance.now() - began) / 1000;
const pause = (seconds) => new Promise((done) => setTimeout(done, seconds * 1000));
const same = (a, b) => a.length === b.length && createHash('sha256').update(a).digest('hex') === createHash('sha256').update(b).digest('hex');

/** Asks again and again until it is so. */
async function until(what, seconds, ask) {
	for (const began = performance.now(); since(began) < seconds; await pause(0.25)) if (await ask()) return since(began);
	throw new Error(`${what}: not within ${seconds} s`);
}

/** Those of the SDK, for an app that comes again when it is told to. */
function patient(waits) {
	const sandboxes = createSandboxes();
	const again = (ask) => async (options) => {
		for (const began = performance.now(); ; waits.n++) {
			try {
				return await ask(options);
			} catch (error) {
				if (!['no_room', 'rate_limited'].includes(error.code) || since(began) > 120) throw error;
				await pause(Math.min(error.retryAfter ?? 1, 5));
			}
		}
	};
	return { ...sandboxes, run: again(sandboxes.run), create: again(sandboxes.create) };
}

/** Somebody's browser at a port's address: it brings the key once, and says it with a cookie from then on. */
async function visitor(url) {
	const first = await fetch(url, { redirect: 'manual' });
	const cookie = first.headers.getSetCookie()[0]?.split(';')[0];
	if (first.status !== 303 || !cookie) throw new Error(`the first visit: ${first.status} ${await first.text()}`);
	const { origin } = new URL(url);
	const from = { cookie, origin, 'sec-fetch-site': 'same-origin' };
	return {
		async gets(path) {
			const answer = await fetch(origin + path, { headers: { cookie } });
			return { status: answer.status, text: await answer.text() };
		},
		async posts(path, body) {
			return (await fetch(origin + path, { method: 'POST', headers: from, body })).status;
		},
		/** What the page's own script hears over its WebSocket, until it is closed. */
		async hears(path, protocols = []) {
			const socket = new WebSocket(origin.replace(/^http/, 'ws') + path, { protocols, headers: from });
			const heard = [];
			socket.onmessage = ({ data }) => heard.push(typeof data === 'string' ? data : 'bytes');
			await new Promise((opens, fails) => {
				socket.onopen = opens;
				socket.onerror = ({ message }) => fails(new Error(`${path}: ${message || 'the WebSocket does not open'}`));
			});
			return { heard, close: () => socket.close() };
		}
	};
}

const does = {
	/** One call: files in, a command, files out. */
	async run(sandboxes, options) {
		const began = performance.now();
		const { files, ...result } = await sandboxes.run(options);
		return { ...result, seconds: since(began), files: files.map(({ content, ...file }) => ({ ...file, came: content?.length ?? null })) };
	},

	/** Bytes that are no text, in and out of one call. */
	async bytes(sandboxes, { size }) {
		const sent = randomBytes(size);
		const { exitCode, files } = await sandboxes.run({
			files: { 'in.bin': sent },
			command: ['cp', 'in.bin', 'out.bin'],
			collect: ['out.bin']
		});
		return { exitCode, same: files.length === 1 && files[0].text === null && same(files[0].content, sent) };
	},

	/** A page that an agent has built: written, served, looked at, changed, and gone on with in a later request. */
	async page(sandboxes, { user, words, port }) {
		const began = performance.now();
		const box = await sandboxes.create({ timeoutS: 900, labels: { user } });
		const said = { id: box.id, created_s: since(began), pages: [] };
		await box.write('site/index.html', words[0]);
		const server = await box.start(['python', '-m', 'http.server', String(port)], { folder: '/work/site' });
		said.started = server.state;
		const later = createSandboxes().get(box.id);
		const look = async () => {
			const seen = await later.run(['curl', '-fsS', '--retry', '20', '--retry-connrefused', '--retry-delay', '1', `http://localhost:${port}/`]);
			said.pages.push(seen.stdout);
		};
		await look();
		await later.write('site/index.html', words[1]);
		await look();
		said.read = new TextDecoder().decode(await later.read('site/index.html'));
		said.nothing = await later.read('site/nothing');
		said.folder = (await later.list('site')).entries.map(({ name, kind, bytes }) => [name, kind, bytes]);
		said.found = (await sandboxes.list({ label: `user:${user}`, state: 'running' })).data.map(({ id }) => id);
		const { ends_at: before } = await later.info();
		const { ends_at: after } = await later.extend(1800);
		said.longer_s = Math.round((Date.parse(after) - Date.parse(before)) / 1000);
		// It runs on, and what it has printed is there for whoever asks.
		const now = await later.command(server.id);
		said.server = { state: now.state, printed: now.stdout + now.stderr };
		await later.stop(server.id);
		await until('the server has ended', 30, async () => (await later.command(server.id)).state === 'ended');
		await later.remove('site');
		said.removed = await later.list('site');
		await later.end();
		await until('the sandbox has ended', 30, async () => (await later.info()).state === 'ended');
		said.end = (await later.info()).end;
		// Whoever still has its id is told so.
		said.after = await later.run(['true']).catch(({ code }) => code);
		return said;
	},

	/** Something that an agent has built, for whoever has its link. It lives on until somebody ends it. */
	async address(sandboxes, { files, installs, command, port, asLocalhost, ...more }) {
		const box = await sandboxes.create({ timeoutS: 1200, ...more });
		try {
			for (const [path, content] of Object.entries(files)) await box.write(path, content);
			const began = performance.now();
			if (installs) {
				const { exitCode, problem, stderr } = await box.run(installs, { timeoutS: 300 });
				if (exitCode !== 0) throw new Error(`${installs.join(' ')}: ${problem ?? exitCode} ${stderr.slice(-300)}`);
			}
			const installs_s = since(began);
			const server = await box.start(command);
			return { id: box.id, server: server.id, url: await box.url(port, { asLocalhost }), installs_s };
		} catch (error) {
			await box.end();
			throw error;
		}
	},

	/** What has gone wrong there, with the last words of the program that the page comes from. */
	async watched(sandboxes, { with: what, id, server, ...more }) {
		try {
			return await does[what](sandboxes, { id, ...more });
		} catch (error) {
			const { state, stdout, stderr } = await sandboxes.get(id).command(server);
			throw new Error(`${error.message}; its server (${state}): ${(stdout + stderr).slice(-600)}`, { cause: error });
		}
	},

	/** Somebody has a page open on Vite's development server while the agent goes on with it: their browser hears of it. */
	async vite(sandboxes, { id, url, file, words }) {
		const page = await visitor(url);
		const said = { listens_s: await until('the page', 60, async () => (await page.gets('/')).status === 200) };
		const [, token] = /wsToken = "([^"]+)"/.exec((await page.gets('/@vite/client')).text);
		said.before = (await page.gets(`/${file}`)).text;
		const { heard, close } = await page.hears(`/?token=${token}`, ['vite-hmr']);
		const told = (...what) => () => heard.some((message) => what.includes(JSON.parse(message).type));
		await until('the browser is connected', 20, told('connected'));
		await sandboxes.get(id).write(file, words);
		said.told_s = await until('the browser is told of the change', 20, told('update', 'full-reload'));
		said.after = (await page.gets(`/${file}?t=1`)).text;
		close();
		return said;
	},

	/** The same with Next.js, which answers for `localhost` only: a form that its own server takes, and a page that changes. */
	async next(sandboxes, { id, url, field, value, file, words }) {
		const page = await visitor(url);
		const said = { listens_s: await until('the page', 120, async () => (await page.gets('/')).status === 200) };
		said.before = (await page.gets('/')).text;
		const { heard, close } = await page.hears('/_next/hmr?id=gate');
		// As a browser without JavaScript sends it: the action is a hidden field of the form.
		const form = new FormData();
		for (const [, name] of said.before.matchAll(/<input type="hidden" name="([^"]+)"/g)) form.set(name, '');
		form.set(field, value);
		said.sent = await page.posts('/', form);
		said.then = (await page.gets('/')).text;
		await sandboxes.get(id).write(file, words);
		said.changes_s = await until('the page is another one', 60, async () => {
			said.after = (await page.gets('/')).text;
			return said.after.includes('second');
		});
		said.heard = heard.length;
		close();
		return said;
	},

	/** Makes one and lets it live: a program in it writes a line a second. */
	async stays(sandboxes, { user, timeoutS }) {
		const box = await sandboxes.create({ timeoutS, memoryMb: 128, labels: { user } });
		const clock = await box.start(['sh', '-c', 'while echo tick >> clock; do sleep 1; done']);
		return { id: box.id, command: clock.id, state: clock.state };
	},

	/** What became of it: the program, its lines, and the sandbox itself. */
	async looks(sandboxes, { id, command }) {
		const box = sandboxes.get(id);
		const { state, end } = await box.info();
		if (state !== 'running') return { state, end };
		const { exitCode, stdout } = await box.run(['sh', '-c', 'wc -l < clock']);
		return { state, end, exitCode, ticks: Number(stdout), clock: (await box.command(command)).state };
	},

	async ends(sandboxes, { id }) {
		await sandboxes.get(id).end();
	},

	/** A visitor goes away in the middle: the command ends with their request, and so does the sandbox that was made for it. */
	async leaves(sandboxes, { user }) {
		const box = await sandboxes.create({ timeoutS: 300 });
		const leaving = async (ask) => {
			const visitor = new AbortController();
			const answer = ask(visitor.signal).then(() => 'answered', ({ name }) => name);
			await pause(4);
			visitor.abort();
			return answer;
		};
		const forLong = ['sh', '-c', 'touch begun; exec sleep 200'];
		const runs = async (program) => (await box.run(['pgrep', '-x', program])).exitCode === 0;
		const said = { left: [await leaving((signal) => box.run(forLong, { signal, timeoutS: 300 }))] };
		said.begun = (await box.read('begun')) !== null;
		said.command_ends_s = await until('the command has ended', 30, async () => !(await runs('sleep')));
		await box.end();
		said.left.push(await leaving((signal) => sandboxes.run({ command: forLong, labels: { user }, timeoutS: 300, signal })));
		const its = async () => (await sandboxes.list({ label: `user:${user}` })).data;
		said.sandbox_ends_s = await until('its sandbox has ended', 30, async () => (await its()).every(({ state }) => state === 'ended'));
		said.made = (await its()).length;
		return said;
	},

	/** One large file there and back. */
	async file(sandboxes, { mb }) {
		const box = await sandboxes.create({ timeoutS: 600 });
		try {
			const sent = randomBytes(mb * 1_000_000);
			const began = performance.now();
			await box.write('large.bin', sent);
			const written = performance.now();
			const came = await box.read('large.bin');
			return { up_s: Math.round(written - began) / 1000, down_s: since(written), same: same(came, sent) };
		} finally {
			await box.end();
		}
	},

	/** So many calls, some of them at the same time, each in a sandbox of its own. */
	async rows(sandboxes, { count, atOnce, memoryMb }) {
		const seconds = [];
		let next = 0;
		const row = async () => {
			for (let n = next++; n < count; n = next++) {
				const began = performance.now();
				const { stdout, problem, detail } = await sandboxes.run({ command: ['echo', `this is ${n}`], memoryMb });
				if (stdout !== `this is ${n}\n`) throw new Error(`number ${n}: ${problem} ${detail ?? stdout}`);
				seconds.push(since(began));
			}
		};
		await Promise.all(Array.from({ length: atOnce }, row));
		return seconds.sort((a, b) => a - b);
	},

	/** A shell at a terminal, as a page of the app would show it: over a WebSocket, with the same key. */
	async terminal(sandboxes) {
		const { OXARIUM_API_URL: at, OXARIUM_SECRET_KEY: key } = process.env;
		const box = await sandboxes.create({ timeoutS: 300 });
		try {
			return await new Promise((answer, fails) => {
				const socket = new WebSocket(`${at.replace(/^http/, 'ws')}/v1/sandboxes/${box.id}/terminal`, {
					protocols: ['oxarium-exec.v1'],
					headers: { authorization: `Bearer ${key}` }
				});
				const types = (text) => socket.send(new Uint8Array([0, ...new TextEncoder().encode(text)]));
				let [shown, told, asked] = ['', null, false];
				setTimeout(() => fails(new Error(`the terminal: ${JSON.stringify({ shown, told })}`)), 60_000).unref();
				socket.binaryType = 'arraybuffer';
				socket.onopen = () => socket.send(JSON.stringify({ start: { command: null, env: {}, terminal: { cols: 100, rows: 30 } } }));
				socket.onerror = ({ message }) => fails(new Error(`the terminal: ${message}`));
				socket.onclose = ({ code }) => answer({ code, shown, ...told });
				socket.onmessage = ({ data }) => {
					if (typeof data !== 'string') {
						shown += new TextDecoder().decode(new Uint8Array(data).subarray(1));
						if (asked || !shown.includes('there are 42')) return;
						asked = true;
						return types('exit 5\n');
					}
					told = JSON.parse(data);
					if (told.started) types('stty size; echo there are $((6 * 7))\n');
				};
			});
		} finally {
			await box.end();
		}
	}
};

createServer(async (request, response) => {
	const what = new URL(request.url, 'http://app').pathname.slice(1);
	if (request.method !== 'POST' || !Object.hasOwn(does, what)) {
		response.writeHead(what ? 404 : 200, { 'content-type': 'application/json' });
		const has = Object.keys(process.env).filter((name) => name.startsWith('OXARIUM_'));
		return response.end(JSON.stringify({ has, at: process.env.OXARIUM_API_URL ?? null }));
	}
	let body = '';
	for await (const piece of request.setEncoding('utf8')) body += piece;
	response.writeHead(200, { 'content-type': 'application/json' });
	response.write(' ');
	const blanks = setInterval(() => response.write(' '), 10_000);
	const waits = { n: 0 };
	let said;
	try {
		said = { ok: (await does[what](patient(waits), JSON.parse(body || '{}'))) ?? null };
	} catch (error) {
		// `could not reach …` alone tells nobody why.
		let why = error;
		while (why.cause) why = why.cause;
		const { name, code, status, errors, retryAfter } = error;
		const message = why === error ? error.message : `${error.message} (${why.message})`;
		said = { error: { name, code, message, status, errors, retryAfter } };
	}
	clearInterval(blanks);
	response.end(JSON.stringify({ ...said, waits: waits.n }));
}).listen(Number(process.env.PORT ?? 8080), '0.0.0.0');
