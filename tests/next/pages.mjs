// A walk through the console in Chrome, by the links that an owner sees: which calls of its API were refused, what the
// page says then, and whether a page stays empty. The owner has the session that upgrade.py keeps, and signs in anew if
// the console does not know it any more.
//
//   pages.mjs STATE.json WALK.json DIR
//
// env: DOMAIN, CONSOLE, EDGE (the address that every name of the server leads to), ADMIN_EMAIL, ADMIN_PASSWORD_FILE,
//      BROWSER_DIR (where playwright-core is)
// DIR gets a picture of each page with a fault.
import { createHmac } from 'node:crypto';
import { mkdirSync, readdirSync, readFileSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { basename, dirname, join } from 'node:path';

const { chromium } = createRequire(join(process.env.BROWSER_DIR, 'here.js'))('playwright-core');
const [statePath, out, dir] = process.argv.slice(2);
const state = JSON.parse(readFileSync(statePath, 'utf8'));
const base = `https://${process.env.CONSOLE || `console.${process.env.DOMAIN}`}`;
const PAGES = 130; // at the most
const ALIKE = 3; // pages with the same path but for an id
// Of the store's apps a walk opens every fourth, and the next walk others. Each page has the app's images looked up, and a
// person may have 90 of them looked up at once: all apps in two minutes are too many while a registry refuses.
const SHARE = 4;
const APP = /^\/w\/[^/]+\/apps\/(?!(?:compose|database)$)[^/]+$/;
const QUIET_MS = 500; // nothing is asked for this long: the page is there
const PATIENCE_MS = 9_000; // the console asks again when a call has failed
mkdirSync(dir, { recursive: true });

const browser = await chromium.launch({
	channel: 'chrome',
	args: [`--host-resolver-rules=MAP *.${process.env.DOMAIN} ${process.env.EDGE}`]
});
const context = await browser.newContext({
	ignoreHTTPSErrors: true, // upgrade.py checks the certificates
	viewport: { width: 1440, height: 900 },
	locale: 'en-US',
	reducedMotion: 'reduce'
});
await context.addCookies([{ name: '__Host-sid', value: state.console_cookie, url: base, secure: true, httpOnly: true }]);
await context.addInitScript(() => localStorage.setItem('locale', 'en'));

/** RFC 6238: SHA-1, 6 digits, 30-second steps. */
function totp(secret) {
	const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
	let bits = '';
	for (const char of secret) bits += alphabet.indexOf(char).toString(2).padStart(5, '0');
	const key = Buffer.from(bits.match(/.{8}/g).map((byte) => parseInt(byte, 2)));
	const counter = Buffer.alloc(8);
	counter.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30_000)));
	const mac = createHmac('sha1', key).update(counter).digest();
	const offset = mac[mac.length - 1] & 0xf;
	return String((mac.readUInt32BE(offset) & 0x7fffffff) % 1_000_000).padStart(6, '0');
}

const shape = (path) =>
	path
		.split('/')
		.map((part) => (/^[0-9a-f]{8}-[0-9a-f-]{27}$/.test(part) ? ':id' : part))
		.join('/');

const page = await context.newPage();
let answers, errors, open, moved;
const api = (url) => new URL(url).origin === base && new URL(url).pathname.startsWith('/v1/');
const over = (request) => {
	open.delete(request);
	moved = Date.now();
};
page.on('request', (request) => {
	if (!api(request.url())) return;
	open.add(request);
	moved = Date.now();
});
page.on('requestfinished', over);
page.on('requestfailed', over);
page.on('response', async (response) => {
	const request = response.request();
	if (!api(response.url())) return;
	// A stream of events stays open: it is no answer that somebody waits for.
	if ((response.headers()['content-type'] ?? '').startsWith('text/event-stream')) over(request);
	if (response.status() < 400) {
		if (!response.url().endsWith('/apps/check')) return;
		const { errors: found = [] } = await response.json().catch(() => ({}));
		walk.images_not_looked_up += found.filter((one) => one.key === 'image').length;
		return;
	}
	const mine = answers;
	const said = await response.json().catch(() => ({}));
	const one = { status: response.status(), method: request.method(), path: shape(new URL(response.url()).pathname), code: said.code };
	if (!mine.some((other) => other.path === one.path && other.status === one.status)) mine.push(one);
});
page.on('pageerror', (error) => errors.push(`uncaught: ${error.message}`.slice(0, 300)));

async function settled() {
	const began = Date.now();
	do {
		await page.waitForTimeout(100);
	} while (Date.now() - began < PATIENCE_MS && (open.size > 0 || Date.now() - moved < QUIET_MS));
}

/** Whether the console knows who this is; and with `sign` it is told. */
const signedIn = (sign) =>
	page.evaluate(async (sign) => {
		const post = async (path, body) => {
			const headers = { 'content-type': 'application/json' };
			return (await fetch(path, { method: 'POST', headers, body: JSON.stringify(body) })).json();
		};
		if (sign) {
			const { mfa_ticket } = await post('/v1/auth/login', { email: sign.email, password: sign.password });
			await post('/v1/auth/login/mfa', { mfa_ticket, code: sign.code });
		}
		return (await fetch('/v1/me')).ok;
	}, sign);

const walk = { when: basename(dir).replace(/^pages-/, ''), signed_in_anew: false, images_not_looked_up: 0, pages: [] };
const turn = readdirSync(dirname(out)).filter((name) => /^pages-.*\.json$/.test(name)).length; // the walks before this one
[answers, errors, open, moved] = [[], [], new Set(), Date.now()];
await page.goto(`${base}/login`, { waitUntil: 'load' });
if (!(await signedIn())) {
	walk.signed_in_anew = true;
	// A code is taken once: the next one, at the start of its 30 seconds.
	await page.waitForTimeout(30_000 - (Date.now() % 30_000) + 1000);
	const password = readFileSync(process.env.ADMIN_PASSWORD_FILE, 'utf8').trim();
	if (!(await signedIn({ email: process.env.ADMIN_EMAIL, password, code: totp(state.totp_secret) }))) throw new Error('the owner cannot sign in');
}
const queue = ['/', '/servers', '/admin/workspaces', '/account'];
const known = new Set(queue);
const alike = new Map();
let apps = 0;
while (queue.length > 0 && walk.pages.length < PAGES) {
	const path = queue.shift();
	[answers, errors, open, moved] = [[], [], new Set(), Date.now()];
	const began = Date.now();
	const seen = { path, shape: shape(path), answers, errors, empty: false, says: '' };
	try {
		await page.goto(base + path, { waitUntil: 'load', timeout: 30_000 });
		await settled();
		const at = new URL(page.url()).pathname;
		if (at !== path) seen.leads_to = at;
		if (at.startsWith('/login')) throw new Error('the session is gone: the console asks to sign in');
		const text = (await page.locator('body').innerText()).replace(/\s+/g, ' ').trim();
		const main = page.locator('main').first();
		const inside = (await main.count()) > 0 ? (await main.innerText()).replace(/\s+/g, ' ').trim() : text;
		seen.empty = inside.length < 3;
		if (answers.length > 0 || errors.length > 0 || seen.empty) seen.says = inside.slice(0, 600);
		const links = await page.$$eval('a[href]', (all) => all.map((one) => one.href));
		for (const link of links) {
			const url = new URL(link, base);
			if (url.origin !== base || known.has(url.pathname) || /^\/(v1|login|invite|setup)(\/|$)/.test(url.pathname)) continue;
			known.add(url.pathname);
			if (APP.test(url.pathname) && apps++ % SHARE !== turn % SHARE) continue;
			const like = shape(url.pathname);
			alike.set(like, (alike.get(like) ?? 0) + 1);
			if (like === url.pathname || alike.get(like) <= ALIKE) queue.push(url.pathname);
		}
	} catch (error) {
		errors.push(String(error.message).split('\n')[0].slice(0, 300));
	}
	seen.ms = Date.now() - began;
	if (answers.length > 0 || errors.length > 0 || seen.empty) {
		const name = `${String(walk.pages.length).padStart(3, '0')}${seen.shape.replace(/[^a-z0-9]+/gi, '-')}`.slice(0, 80);
		await page.screenshot({ path: join(dir, `${name}.jpg`), type: 'jpeg', quality: 60 }).catch(() => {});
	}
	walk.pages.push(seen);
}
walk.left = queue.length;
writeFileSync(out, JSON.stringify(walk, null, '\t'));
console.log(`${walk.when}: ${walk.pages.length} pages, ${walk.pages.filter((one) => one.answers.length > 0).length} with a refused call`);
await browser.close();
