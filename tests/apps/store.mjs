// The app store in Chrome, on the installed server (apps.sh): an app of the catalogue with one click, and a
// docker-compose.yml that is pasted, installed and changed where it runs. The console's own browser tests do the same
// with made-up data; here the images come from their registries, and the pages from the apps.
//
//   store.mjs STATE.json OUT.jsonl DIR
//
// env: DOMAIN, CONSOLE, EDGE (the address that every name of the server leads to), ADMIN_EMAIL, ADMIN_PASSWORD_FILE,
//      BROWSER_DIR (where playwright-core is)
// Each step is a line of OUT.jsonl, as those of apps.py. DIR gets a picture of each screen.
import { createHmac } from 'node:crypto';
import { appendFileSync, mkdirSync, readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { join } from 'node:path';

const { chromium } = createRequire(join(process.env.BROWSER_DIR, 'here.js'))('playwright-core');
const [statePath, out, dir] = process.argv.slice(2);
const state = JSON.parse(readFileSync(statePath, 'utf8'));
const base = `https://${process.env.CONSOLE || `console.${process.env.DOMAIN}`}`;
const WORDPRESS_S = 90; // from the click to the page, on 2 GB, nothing typed
mkdirSync(dir, { recursive: true });

// Two services as people have them, and the answer says which version of the file runs.
const FILE = `services:
  web:
    image: traefik/whoami:v1.11
    command: ["--name=first"]
    ports: ["8080:80"]
    depends_on: [cache]
  cache:
    image: redis:8-alpine
    volumes: ["cache:/data"]
volumes:
  cache:
`;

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
	args: [`--host-resolver-rules=MAP *.${process.env.DOMAIN} ${process.env.EDGE}`]
});
const context = await browser.newContext({
	// The certificates are checked by apps.py: Chrome does not know their CA.
	ignoreHTTPSErrors: true,
	viewport: { width: 1440, height: 900 },
	locale: 'en-US',
	reducedMotion: 'reduce'
});
await context.addInitScript(() => localStorage.setItem('locale', 'en'));
const page = await context.newPage();
page.setDefaultTimeout(20_000);
const errors = [];
page.on('pageerror', (error) => errors.push(`uncaught: ${error.message}`));
page.on('console', (message) => {
	if (message.type() === 'error' && !message.text().startsWith('Failed to load resource'))
		errors.push(`console: ${message.text()}`);
});
page.on('response', (response) => {
	if (response.status() >= 500)
		errors.push(`${response.request().method()} ${new URL(response.url()).pathname} ${response.status()}`);
});
const picture = (name) =>
	page.screenshot({ path: join(dir, `${name}.jpg`), type: 'jpeg', quality: 75, fullPage: true }).catch(() => {});
const seconds = (began) => Math.round((Date.now() - began) / 100) / 10;

/** A call of the API from the page itself, with its session. */
const call = (method, path, body) =>
	page.evaluate(
		async ([method, path, body]) => {
			const response = await fetch(path, {
				method,
				headers: body ? { 'content-type': 'application/json' } : {},
				...(body ? { body: JSON.stringify(body) } : {})
			});
			const text = await response.text();
			if (!response.ok) throw new Error(`${method} ${path} ${response.status} ${text.slice(0, 300)}`);
			return text ? JSON.parse(text) : undefined;
		},
		[method, path, body]
	);

let wrong = 0;
async function step(what, does) {
	const began = Date.now();
	const result = { test: what, ok: false };
	try {
		Object.assign(result, await does());
		result.ok = true;
	} catch (error) {
		wrong += 1;
		result.error = String(error.message).split('\n').slice(0, 5).join(' ').slice(0, 1500);
		await picture(`wrong-${wrong}`);
	}
	result.seconds = seconds(began);
	appendFileSync(out, `${JSON.stringify(result)}\n`);
	console.log(`${result.ok ? 'ok  ' : 'FAIL'} ${what} (${result.seconds} s)${result.error ? `: ${result.error}` : ''}`);
}

/** Presses the button and waits for the app: the seconds from the click until it runs and until its page is there. */
async function install(shows) {
	const began = Date.now();
	await page.getByRole('button', { name: 'Install', exact: true }).click();
	await page.waitForURL(/\/p\/[0-9a-f-]{36}$/, { timeout: 60_000 });
	made.push(page.url().slice(-36));
	const link = page.getByRole('link', { name: 'Open app' });
	const failed = page.getByRole('heading', { name: 'The install failed' });
	await link.or(failed).first().waitFor({ timeout: 900_000 });
	if (await failed.isVisible()) throw new Error(`the install failed: ${await page.locator('main').innerText()}`);
	const ready = seconds(began);
	const [tab] = await Promise.all([context.waitForEvent('page'), link.click()]);
	await shows(tab);
	return { ready_s: ready, open_s: seconds(began), tab };
}
/** The projects that came, to be deleted at the end. */
const made = [];

let workspace;
await nextCode();
await page.goto(base);
await page.waitForURL(/\/login/, { timeout: 60_000 });
await page.getByLabel('Email').fill(process.env.ADMIN_EMAIL);
await page.getByLabel('Password', { exact: true }).fill(readFileSync(process.env.ADMIN_PASSWORD_FILE, 'utf8').trim());
await page.getByRole('button', { name: 'Sign in', exact: true }).click();
await page.getByLabel('Code from your authenticator app').fill(totp(state.totp_secret));
await page.waitForURL((url) => !url.pathname.startsWith('/login'), { timeout: 60_000 });
await page.locator('main h1').first().waitFor({ timeout: 60_000 });

const list = page.getByTestId('apps');
await step('the store shows every app of the catalogue, with its logo', async () => {
	workspace = (await call('GET', '/v1/workspaces')).data.find((one) => one.id === state.workspace);
	const { data: apps } = await call('GET', '/v1/apps');
	// A new entry of the menu carries a word that says so.
	await page.getByRole('link', { name: /^Apps\b/ }).first().click();
	await page.waitForURL(/\/apps$/);
	await list.getByRole('listitem').first().waitFor();
	await page.waitForLoadState('networkidle');
	await picture('01-store');
	// The popular ones stand at the top and once more among their kind: what counts are the apps, not the places.
	const places = await list.getByRole('listitem').getByRole('link').evaluateAll((all) => all.map((one) => one.getAttribute('href').split('/').pop()));
	const shown = new Set(places);
	const missing = apps.filter((one) => !shown.has(one.slug)).map((one) => one.slug);
	// A logo is loaded when its app comes onto the screen. One that does not load leaves a letter in its place, and no image.
	for (const one of await list.getByRole('listitem').all()) await one.scrollIntoViewIfNeeded();
	const without = await list.getByRole('listitem').evaluateAll(async (all) => {
		const bare = () => all.filter((one) => !(one.querySelector('img')?.complete && one.querySelector('img').naturalWidth > 0));
		const end = Date.now() + 30_000;
		while (bare().length > 0 && Date.now() < end) await new Promise((done) => setTimeout(done, 250));
		return bare().map((one) => one.querySelector('a').innerText.trim());
	});
	await picture('01-store-end');
	// All that is wrong at once: the first fault may not hide the second.
	const faults = [];
	if (missing.length > 0 || shown.size !== apps.length)
		faults.push(`${shown.size} of ${apps.length} apps; not there: ${missing.join(', ') || 'none'}`);
	if (without.length > 0) faults.push(`without a logo: ${[...new Set(without)].join(', ')}`);
	if (faults.length > 0) throw new Error(faults.join('; '));
	return { apps: shown.size, places: places.length };
});

await step(`WordPress within ${WORDPRESS_S} s of the click in the console, nothing typed`, async () => {
	await page.goto(`${base}/w/${workspace.slug}/apps`);
	await page.getByRole('searchbox', { name: 'Search apps' }).fill('wordpress');
	await list.getByRole('link', { name: 'WordPress', exact: true }).click();
	await page.getByRole('heading', { level: 1, name: 'WordPress' }).waitFor();
	await page.getByTestId('app-plan').getByText('mariadb').first().waitFor();
	await picture('02-wordpress');
	// The first look at an app that is being installed.
	setTimeout(() => void picture('03-installing'), 6_000);
	const { tab, ...took } = await install((tab) => tab.waitForFunction(() => document.title.includes('WordPress')));
	await tab.screenshot({ path: join(dir, '04-its-page.jpg'), type: 'jpeg', quality: 75 });
	await tab.close();
	await page.getByTestId('app-card').waitFor();
	await picture('05-project');
	if (took.open_s > WORDPRESS_S) throw new Error(`its page came ${took.open_s} s after the click`);
	return took;
});

await step('a docker-compose.yml is pasted, installed, and changed where it runs', async () => {
	await page.goto(`${base}/w/${workspace.slug}/apps`);
	await page.getByRole('link', { name: 'Your own docker-compose' }).click();
	const editor = page.getByRole('textbox', { name: 'docker-compose.yml' });
	await editor.fill(FILE);
	await page.getByTestId('app-plan').getByText('redis:8-alpine').waitFor();
	await page.getByLabel('Name').fill('Hello');
	await picture('06-own-file');
	const says = (name) => (tab) =>
		tab.waitForFunction((name) => document.body.innerText.includes(`Name: ${name}\n`), name, { timeout: 60_000 });
	const { tab, ...took } = await install(says('first'));

	await page.getByRole('link', { name: 'Change the file' }).click();
	await page.waitForFunction(() => document.querySelector('textarea')?.value.includes('--name=first'));
	await editor.fill(FILE.replace('first', 'second'));
	await page.getByTestId('app-plan').getByText('redis:8-alpine').waitFor();
	await page.getByRole('button', { name: 'Update', exact: true }).click();
	const changed = Date.now();
	await page.waitForURL(/\/p\/[0-9a-f-]{36}$/, { timeout: 60_000 });
	// Whoever looks at the app meanwhile gets the old one or the new one, never an error.
	const between = new Set();
	for (;;) {
		const answer = await tab.reload();
		const text = await tab.locator('body').innerText();
		if (text.includes('Name: second\n')) break;
		if (!answer?.ok()) between.add(answer?.status());
		if (Date.now() - changed > 180_000) throw new Error(`still the old file after ${seconds(changed)} s: ${text.slice(0, 200)}`);
		await tab.waitForTimeout(500);
	}
	await tab.close();
	await picture('07-changed');
	return { ...took, change_s: seconds(changed), meanwhile: [...between] };
});

await step('both are deleted, with what they kept', async () => {
	for (const id of made) {
		const project = await call('GET', `/v1/projects/${id}`);
		await call('DELETE', `/v1/projects/${id}`, { confirm_name: project.name });
	}
	await page.goto(`${base}/w/${workspace.slug}/projects`);
	await page.locator('main h1').first().waitFor();
	const { data: left } = await call('GET', `/v1/workspaces/${workspace.id}/projects`);
	const still = left.filter((project) => made.includes(project.id));
	if (still.length > 0) throw new Error(`still there: ${still.map((project) => project.name).join(', ')}`);
	return { deleted: made.length };
});

await step('no error in the console, and no answer of 500 or more', async () => {
	if (errors.length > 0) throw new Error([...new Set(errors)].join('; '));
});
await browser.close();
process.exit(wrong ? 1 : 0);
