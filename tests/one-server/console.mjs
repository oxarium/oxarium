// The console in a browser, on a server that was just installed (console.sh). The dashboard's own
// browser tests run against made-up data; here every answer comes from the installed control plane.
//
//   console.mjs first DIR   what the admin does first: signs in with the password typed at the
//                           install, turns two-step verification on (without it the API creates
//                           nothing), makes a project and a database and asks it something, signs out
//                           and in again. The TOTP secret goes to TOTP_SECRET_FILE, for drive.py.
//   console.mjs pages DIR   with a site running: signs in and opens every page that the console links
//                           to, from its first page on
//
// env: DOMAIN, ADMIN_EMAIL, ADMIN_PASSWORD_FILE, TOTP_SECRET_FILE, BROWSER_DIR (where playwright-core is)
// DIR gets result.json and a picture of each step or page. Wrong is: a step that does not work, an
// uncaught error, an error in the browser's console, an answer of 500 or more, a page without its
// heading or with an error in its place, or one that is still loading after 15 seconds.
import { createHmac } from 'node:crypto';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { join } from 'node:path';

const { chromium } = createRequire(join(process.env.BROWSER_DIR, 'here.js'))('playwright-core');
const [part, dir] = process.argv.slice(2);
const base = `https://console.${process.env.DOMAIN}`;
const email = process.env.ADMIN_EMAIL;
const password = readFileSync(process.env.ADMIN_PASSWORD_FILE, 'utf8').trim();
const MOST_PAGES = 150;
mkdirSync(dir, { recursive: true });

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
	args: [`--host-resolver-rules=MAP *.${process.env.DOMAIN} 127.0.0.1`]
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
	await page.waitForURL((url) => !url.pathname.startsWith('/login'), { timeout: 30_000 });
	await heading().waitFor({ timeout: 15_000 });
}

/** The page is there and has what it asked for; otherwise why not. */
async function settled() {
	const problems = [];
	await heading().waitFor({ timeout: 15_000 }).catch(() => problems.push('no heading after 15 s'));
	const loading = page.locator('main [aria-busy="true"], main [data-slot="skeleton"]');
	const end = Date.now() + 15_000;
	do await page.waitForTimeout(400);
	while ((await loading.count()) > 0 && Date.now() < end);
	if ((await loading.count()) > 0) problems.push('still loading after 15 s');
	for (const text of ['Something went wrong', "Couldn't load", 'Page not found'])
		if ((await page.getByText(text).count()) > 0) problems.push(`says "${text}"`);
	return problems;
}

async function first() {
	const steps = [];
	let secret = '';
	let project = '';
	const step = async (name, run) => {
		if (steps.some((s) => !s.ok)) return;
		const began = Date.now();
		let said = '';
		try {
			said = (await run()) ?? '';
		} catch (error) {
			errors.push(String(error.message).split('\n').slice(0, 6).join(' '));
		}
		const seen = look();
		await picture(`${String(steps.length + 1).padStart(2, '0')}-${name.replace(/[^a-z0-9]+/gi, '-').toLowerCase()}`);
		steps.push({ step: name, ok: seen.errors.length === 0, seconds: (Date.now() - began) / 1000, said, path: new URL(page.url()).pathname, ...seen });
	};
	await step('the address opens the sign-in page', async () => {
		await page.goto(base);
		await page.waitForURL(/\/login/);
		await page.getByLabel('Email').waitFor();
	});
	await step('sign in with the password of the install', () => signIn());
	await step('turn on two-step verification', async () => {
		if (!page.url().includes('/account/security')) await page.getByRole('link', { name: 'Set it up' }).first().click();
		await page.waitForURL(/\/account\/security/);
		secret = (await page.locator('main code').first().textContent()).replace(/\s/g, '');
		await page.getByLabel('6-digit code').fill(totp(secret));
		await page.getByRole('button', { name: 'Confirm' }).click();
		await page.getByRole('heading', { name: 'Recovery codes' }).waitFor();
		writeFileSync(process.env.TOTP_SECRET_FILE, secret, { mode: 0o600 });
		await page.getByRole('button', { name: 'Done' }).click();
		await page.waitForURL((url) => !url.pathname.startsWith('/account/security'));
		await heading().waitFor();
	});
	await step('create a project', async () => {
		const menu = page.getByRole('navigation', { name: 'Workspace navigation' });
		await menu.getByRole('link', { name: 'Projects' }).click();
		await page.getByRole('button', { name: 'Create project' }).first().click();
		const dialog = page.getByRole('dialog');
		await dialog.getByLabel('Name').fill('First try');
		await dialog.getByRole('button', { name: 'Create project' }).click();
		await page.waitForURL(/\/p\/[^/]+$/);
		project = new URL(page.url()).pathname;
		await page.getByRole('heading', { name: 'Nothing is deployed to production yet.' }).waitFor();
	});
	await step('create its database', async () => {
		await page.goto(`${base}${project}/env/production/database`);
		const began = Date.now();
		await page.getByRole('button', { name: 'Create database' }).click();
		await page.locator('main header').first().getByText('Ready').waitFor({ timeout: 240_000 });
		return `ready after ${Math.round((Date.now() - began) / 1000)} s`;
	});
	await step('ask it something', async () => {
		await page.goto(`${base}${project}/env/production/database/sql`);
		await page.getByLabel('SQL statement').fill('SELECT 40 + 2 AS answer');
		await page.getByRole('button', { name: 'Run', exact: true }).click();
		await page.getByRole('grid', { name: 'Results' }).getByText('42').waitFor({ timeout: 60_000 });
	});
	await step('sign out, and in again with a code', async () => {
		await page.getByRole('button', { name: 'Account menu' }).click();
		await page.getByRole('menuitem', { name: 'Sign out' }).click();
		await page.waitForURL(/\/login/);
		await nextCode();
		await signIn(totp(secret));
	});
	return { ok: steps.length === 7 && steps.every((s) => s.ok), steps };
}

async function pages() {
	await nextCode();
	await page.goto(base);
	await page.waitForURL(/\/login/);
	await signIn(totp(readFileSync(process.env.TOTP_SECRET_FILE, 'utf8').trim()));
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
		now.errors.push(...problems);
		seen.push({ path, title, ok: now.errors.length === 0, alerts, ...now });
		const links = await page.locator('a[href^="/"]').evaluateAll((all) => all.map((a) => new URL(a.href).pathname));
		for (const link of links)
			if (!known.has(link) && !/^\/(v1|v2|login|_app)(\/|$)/.test(link)) {
				known.add(link);
				queue.push(link);
			}
	}
	return { ok: seen.length > 20 && seen.every((p) => p.ok), left: queue.length, pages: seen };
}

let result;
try {
	result = part === 'first' ? await first() : await pages();
} catch (error) {
	await picture('stopped');
	result = { ok: false, stopped: String(error.message).split('\n').slice(0, 6).join(' '), ...look() };
}
await browser.close();
writeFileSync(join(dir, 'result.json'), JSON.stringify(result, null, 1));
for (const row of result.steps ?? result.pages ?? []) {
	console.log(`${row.ok ? 'ok  ' : 'FAIL'} ${row.step ?? `${row.path} (${row.title})`}${row.said ? `: ${row.said}` : ''}`);
	for (const line of [...row.errors, ...row.refused.map((r) => `refused: ${r}`), ...(row.alerts ?? []).map((a) => `alert: ${a}`)])
		console.log(`       ${line.slice(0, 400)}`);
}
if (result.stopped) console.log(`FAIL ${result.stopped}`);
if (result.left) console.log(`${result.left} more pages were linked and not opened`);
process.exit(result.ok ? 0 : 1);
