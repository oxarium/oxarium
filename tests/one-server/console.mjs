// The console in a browser, on a server that was just installed (console.sh). The dashboard's own
// browser tests run against made-up data; here every answer comes from the installed control plane.
//
//   console.mjs pages DIR   with a site running: signs in and opens every page that the console links
//                           to, from its first page on (the first hour, first-hour.mjs, turned two-step
//                           verification on and left its secret in TOTP_SECRET_FILE)
//   console.mjs first-line DIR   while the site prints its first lines (check.py): its Logs page, as somebody
//                           waits for them (LOGS_PROJECT, the site's project id): a picture
//                           and what the page says every 20 s, without a reload; one reload after two
//                           minutes without a change; until a line shows, at most 6 minutes
//
// env: DOMAIN, CONSOLE (the console's host; console.DOMAIN unless set), ADMIN_EMAIL, ADMIN_PASSWORD_FILE,
//      TOTP_SECRET_FILE, BROWSER_DIR (where playwright-core is)
// DIR gets result.json and a picture of each step or page (of a page also a dark one, in dark/).
// Wrong is: a step that does not work, an uncaught error, an error in the browser's console, an answer
// of 500 or more, a page without its heading or with an error in its place, one that this server does
// not have although a link leads to it, or one that is still loading after 15 seconds (an app's page in
// the store: 35). What stands on the page's paper instead of a card, or against a card's edge, is
// listed as `layout`.
import { createHmac } from 'node:crypto';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { join } from 'node:path';

const { chromium } = createRequire(join(process.env.BROWSER_DIR, 'here.js'))('playwright-core');
const [part, dir] = process.argv.slice(2);
const base = `https://${process.env.CONSOLE || `console.${process.env.DOMAIN}`}`;
const email = process.env.ADMIN_EMAIL;
const password = readFileSync(process.env.ADMIN_PASSWORD_FILE, 'utf8').trim();
const MOST_PAGES = 150;
mkdirSync(join(dir, 'dark'), { recursive: true });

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
/** A code is taken once: wait for the next one, at the start of its 30 seconds. */
const nextCode = () => new Promise((done) => setTimeout(done, 30_000 - (Date.now() % 30_000) + 1000));

const browser = await chromium.launch({
	channel: 'chrome',
	// One address for every name (site.sh).
	args: [`--host-resolver-rules=MAP *.${process.env.DOMAIN} ${process.env.EDGE || process.env.PUBLIC_ADDRESS || '127.0.0.1'}`]
});
const context = await browser.newContext({
	// The certificates are checked elsewhere (drive.py, real.sh): Chrome does not know their CA.
	ignoreHTTPSErrors: true,
	viewport: { width: 1440, height: 900 },
	locale: 'en-US',
	reducedMotion: 'reduce'
});
await context.addInitScript(() => localStorage.setItem('locale', 'en'));
const page = await context.newPage();

/** What went wrong on the page since the last look. */
let errors = [];
let refused = [];
page.on('pageerror', (error) => errors.push(`uncaught: ${error.message}`));
page.on('console', (message) => {
	if (message.type() === 'error' && !message.text().startsWith('Failed to load resource'))
		errors.push(`console: ${message.text()}`);
});
page.on('response', (response) => {
	if (response.status() < 400) return;
	const url = new URL(response.url());
	const what = `${response.request().method()} ${url.pathname} ${response.status()}`;
	(response.status() >= 500 ? errors : refused).push(what);
});
function look() {
	const seen = { errors: [...new Set(errors)], refused: [...new Set(refused)] };
	errors = [];
	refused = [];
	return seen;
}

const picture = (name) =>
	page.screenshot({ path: join(dir, `${name}.jpg`), type: 'jpeg', quality: 70, fullPage: true }).catch(() => {});
const heading = () => page.locator('main h1').first();

async function signIn(code) {
	await page.getByLabel('Email').fill(email);
	await page.getByLabel('Password', { exact: true }).fill(password);
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	if (code) await page.getByLabel('Code from your authenticator app').fill(code);
	await page.waitForURL((url) => !url.pathname.startsWith('/login'), { timeout: 60_000 });
	await heading().waitFor({ timeout: 60_000 });
}

/**
 * How many seconds a page may load. That of an app in the store waits for the registries of its images, which are other
 * people's servers: the console gives each one 25.
 */
const patience = () => (/\/apps\/[^/]+$/.test(new URL(page.url()).pathname) ? 35 : 15);

/** The page is there and has what it asked for; otherwise why not. */
async function settled() {
	const problems = [];
	await heading().waitFor({ timeout: 15_000 }).catch(() => problems.push('no heading after 15 s'));
	// A tab that nobody has opened keeps its skeleton: only what can be seen counts.
	const loading = () =>
		page
			.locator('main [aria-busy="true"], main [data-slot="skeleton"]')
			.evaluateAll((all) => all.filter((one) => !one.closest('[hidden]')).length);
	const most = patience();
	const end = Date.now() + most * 1000;
	do await page.waitForTimeout(400);
	while ((await loading()) > 0 && Date.now() < end);
	if ((await loading()) > 0) problems.push(`still loading after ${most} s`);
	for (const text of ['Something went wrong', "Couldn't load", 'Page not found', "isn't on this server yet"])
		if ((await page.getByText(text).count()) > 0) problems.push(`says "${text}"`);
	// The print at the page's end shows once the page has settled.
	await page
		.waitForFunction(
			() => {
				const print = document.querySelector('main .page-art');
				if (!print || getComputedStyle(print).display === 'none') return true;
				return print.classList.contains('settled') && print.querySelector('img').naturalWidth > 0;
			},
			null,
			{ timeout: 8_000 }
		)
		.catch(() => problems.push('the print at the end of the page does not show'));
	await page.waitForTimeout(450);
	return problems;
}

/** What is read on the page's paper instead of on a card, and what stands against a card's edge. */
const layout = () =>
	page.evaluate(() => {
		const main = document.querySelector('main');
		if (!main) return [];
		const found = [];
		const seen = (el) => {
			const box = el.getBoundingClientRect();
			return box.width >= 4 && box.height >= 4 && getComputedStyle(el).visibility !== 'hidden';
		};
		const say = (el) => `<${el.tagName.toLowerCase()}> "${(el.textContent ?? '').trim().replace(/\s+/g, ' ').slice(0, 60)}"`;
		// What is painted under an element: the nearest one with a colour or a picture of its own. The
		// paper is the one surface with a texture (as in the dashboard's surface test).
		const painted = (el) => {
			const { backgroundColor: color, backgroundImage: image } = getComputedStyle(el);
			return !(color === 'transparent' || /rgba\(.*,\s*0\)$/.test(color)) || image !== 'none';
		};
		const onPaper = (el) => {
			let under = el.matches('input, select, textarea') ? el.parentElement : el;
			while (under && under !== document.body && !painted(under)) under = under.parentElement;
			return !!under && getComputedStyle(under).backgroundImage.includes('url(') && !under.closest('[data-card], [data-surface]');
		};
		const read = 'table, ul, ol, dl, form, input, select, textarea, [role=status], [role=alert], .empty';
		const own = 'header, nav, [role=tablist], [role=dialog], [role=menu], .sr-only, .headline, .bar';
		for (const el of main.querySelectorAll(read)) {
			if (!seen(el) || el.closest(own) || el.querySelector('[data-card], [data-surface]')) continue;
			if (onPaper(el)) found.push(`on the paper: ${say(el)}`);
		}
		for (const card of main.querySelectorAll('[data-card]')) {
			const edge = card.getBoundingClientRect().left;
			const texts = document.createTreeWalker(card, NodeFilter.SHOW_TEXT);
			while (texts.nextNode()) {
				const text = texts.currentNode;
				const el = text.parentElement;
				if (!text.data.trim() || !seen(el) || el.closest('.sr-only, svg') || el.closest('[data-card]') !== card) continue;
				const range = document.createRange();
				range.selectNodeContents(text);
				const { left, width } = range.getBoundingClientRect();
				if (width > 0 && left < edge + 8) found.push(`against the card's edge: ${say(el)}`);
			}
		}
		return [...new Set(found)];
	});

async function pages() {
	await nextCode();
	await page.goto(base);
	await page.waitForURL(/\/login/, { timeout: 60_000 });
	const secret = readFileSync(process.env.TOTP_SECRET_FILE, 'utf8').trim();
	// A code is taken once per account: one that another part has just used is refused. Then the next.
	const refused = await signIn(totp(secret)).then(() => false, () => true);
	if (refused) {
		await nextCode();
		await page.getByLabel('Code from your authenticator app').fill(totp(secret));
		await page.waitForTimeout(3000);
		if (new URL(page.url()).pathname.startsWith('/login'))
			await page.getByRole('button', { name: 'Verify' }).click().catch(() => {});
		await page.waitForURL((url) => !url.pathname.startsWith('/login'), { timeout: 60_000 });
		await heading().waitFor({ timeout: 60_000 });
	}
	look();
	const start = new URL(page.url()).pathname;
	const known = new Set([start]);
	const queue = [start];
	const seen = [];
	while (queue.length > 0 && seen.length < MOST_PAGES) {
		const path = queue.shift();
		await page.goto(base + path).catch((error) => errors.push(error.message.split('\n')[0]));
		const problems = await settled();
		const now = look();
		const title = ((await heading().textContent({ timeout: 500 }).catch(() => '')) ?? '').trim();
		const alerts = (await page.locator('main [role="alert"]').allTextContents()).map((t) => t.trim()).filter(Boolean);
		const name = `${String(seen.length + 1).padStart(3, '0')}${path.replace(/[0-9a-f]{8}-[0-9a-f-]{27}/g, 'id').replace(/[^a-z0-9]+/gi, '-')}`;
		await picture(name.replace(/-$/, ''));
		const placed = await layout();
		await page.emulateMedia({ colorScheme: 'dark' });
		await page.waitForTimeout(150);
		await picture(`dark/${name.replace(/-$/, '')}`);
		await page.emulateMedia({ colorScheme: 'light' });
		now.errors.push(...problems);
		seen.push({ path, title, ok: now.errors.length === 0, alerts, layout: placed, ...now });
		const links = await page.locator('a[href^="/"]').evaluateAll((all) => all.map((a) => new URL(a.href).pathname));
		for (const link of links)
			if (!known.has(link) && !/^\/(v1|v2|login|_app)(\/|$)/.test(link)) {
				known.add(link);
				queue.push(link);
			}
	}
	return { ok: seen.length > 20 && seen.every((p) => p.ok), left: queue.length, pages: seen };
}

async function firstLine() {
	// check.py signs in at once with this second factor: a code of a later step, never the same one.
	await new Promise((done) => setTimeout(done, 35_000));
	await nextCode();
	await page.goto(base);
	await page.waitForURL(/\/login/, { timeout: 60_000 });
	const secret = readFileSync(process.env.TOTP_SECRET_FILE, 'utf8').trim();
	// A code is taken once per account: one that another part has just used is refused. Then the next.
	const refused = await signIn(totp(secret)).then(() => false, () => true);
	if (refused) {
		await nextCode();
		await page.getByLabel('Code from your authenticator app').fill(totp(secret));
		await page.waitForTimeout(3000);
		if (new URL(page.url()).pathname.startsWith('/login'))
			await page.getByRole('button', { name: 'Verify' }).click().catch(() => {});
		await page.waitForURL((url) => !url.pathname.startsWith('/login'), { timeout: 60_000 });
		await heading().waitFor({ timeout: 60_000 });
	}
	const ws = /^\/w\/([^/]+)/.exec(new URL(page.url()).pathname)?.[1];
	if (!ws) return { ok: false, stopped: `no workspace after sign-in: ${page.url()}` };
	const path = `/w/${ws}/p/${process.env.LOGS_PROJECT}/env/production/compute/logs`;
	await page.goto(base + path);
	await heading().waitFor({ timeout: 15_000 });
	const start = Date.now();
	const seen = [];
	let reloaded = false;
	let same = 0;
	for (let i = 0; Date.now() - start < 6 * 60_000; i++) {
		const lines = await page.locator('main [role="log"]').count();
		const said = ((await page.locator('main').innerText().catch(() => '')) ?? '')
			.split('\n')
			.map((l) => l.trim())
			.filter((l) => l && !/^(Logs|Compute|Overview|Services|Deployments|Domains|Live|Refresh)$/.test(l))
			.slice(0, 4)
			.join(' | ');
		const s = Math.round((Date.now() - start) / 1000);
		await picture(`${String(i).padStart(2, '0')}-${s}s`);
		same = seen.length && seen.at(-1).said === said ? same + 1 : 0;
		seen.push({ s, said, lines: lines > 0, reloaded });
		if (lines > 0) break;
		// Somebody who waits two minutes and sees no change reloads once.
		if (!reloaded && same >= 6) {
			await page.reload();
			await heading().waitFor({ timeout: 15_000 });
			reloaded = true;
			continue;
		}
		await page.waitForTimeout(20_000);
	}
	const first = seen.find((p) => p.lines);
	return {
		ok: Boolean(first),
		path: path.replace(/[0-9a-f]{8}-[0-9a-f-]{27}/g, 'id'),
		first_line_after_s: first?.s ?? null,
		reload_needed: Boolean(first?.reloaded),
		steps: seen.map((p) => ({ step: `${p.s} s${p.reloaded ? ' (after a reload)' : ''}`, ok: true, said: p.said, errors: [], refused: [] })),
		...look()
	};
}

let result;
try {
	result = part === 'first-line' ? await firstLine() : await pages();
} catch (error) {
	await picture('stopped');
	result = { ok: false, stopped: String(error.message).split('\n').slice(0, 6).join(' '), ...look() };
}
await browser.close();
writeFileSync(join(dir, 'result.json'), JSON.stringify(result, null, 1));
for (const row of result.steps ?? result.pages ?? []) {
	console.log(`${row.ok ? 'ok  ' : 'FAIL'} ${row.step ?? `${row.path} (${row.title})`}${row.said ? `: ${row.said}` : ''}`);
	const lines = [
		...row.errors,
		...row.refused.map((r) => `refused: ${r}`),
		...(row.alerts ?? []).map((a) => `alert: ${a}`),
		...(row.layout ?? []).map((l) => `layout: ${l}`)
	];
	for (const line of lines) console.log(`       ${line.slice(0, 400)}`);
}
if (result.stopped) console.log(`FAIL ${result.stopped}`);
if (result.left) console.log(`${result.left} more pages were linked and not opened`);
process.exit(result.ok ? 0 : 1);
