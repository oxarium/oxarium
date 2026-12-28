// The console in Chrome, on the installed server, as its owner has it: what store.mjs and compose.mjs share.
//
// env: DOMAIN, CONSOLE, EDGE (the address that every name of the server leads to), ADMIN_EMAIL, ADMIN_PASSWORD_FILE,
//      BROWSER_DIR (where playwright-core is)
import { createHmac } from 'node:crypto';
import { appendFileSync, mkdirSync, readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { join } from 'node:path';

const { chromium } = createRequire(join(process.env.BROWSER_DIR, 'here.js'))('playwright-core');
export const base = `https://${process.env.CONSOLE || `console.${process.env.DOMAIN}`}`;
export const seconds = (began) => Math.round((Date.now() - began) / 100) / 10;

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

/**
 * Signs in. Each step is a line of the file `out`, as those of apps.py; the folder `dir` gets a picture of each screen, and
 * `end` says at last whether the console had an error of its own.
 */
export async function owner(statePath, out, dir) {
	const state = JSON.parse(readFileSync(statePath, 'utf8'));
	mkdirSync(dir, { recursive: true });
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
		return result.ok;
	}

	await nextCode();
	await page.goto(base);
	await page.waitForURL(/\/login/, { timeout: 60_000 });
	await page.getByLabel('Email').fill(process.env.ADMIN_EMAIL);
	await page.getByLabel('Password', { exact: true }).fill(readFileSync(process.env.ADMIN_PASSWORD_FILE, 'utf8').trim());
	await page.getByRole('button', { name: 'Sign in', exact: true }).click();
	await page.getByLabel('Code from your authenticator app').fill(totp(state.totp_secret));
	await page.waitForURL((url) => !url.pathname.startsWith('/login'), { timeout: 60_000 });
	await page.locator('main h1').first().waitFor({ timeout: 60_000 });
	const workspace = (await call('GET', '/v1/workspaces')).data.find((one) => one.id === state.workspace);

	async function end() {
		await step('no error in the console, and no answer of 500 or more', async () => {
			if (errors.length > 0) throw new Error([...new Set(errors)].join('; '));
		});
		await browser.close();
		process.exit(wrong ? 1 : 0);
	}
	return { context, page, workspace, picture, call, step, end };
}
