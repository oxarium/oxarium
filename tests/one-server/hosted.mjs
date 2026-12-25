// The workspace's own sign-in pages in the runner's Chrome, on the installed server: somebody comes from
// the site's app, signs in with a mailed code, looks after their account, adds an authenticator app and
// comes back with it. The control plane's tests read these pages' text; here a browser shows them.
//
//   hosted.mjs STATE.json DIR
//   env: DOMAIN, BROWSER_DIR (where playwright-core is), SSH_KEY and MAIL_DIR (drive.py reads the mailed
//        codes on the machine)
// DIR gets result.json and four pictures of each page: 1440 and 390 pixels wide, light and dark. Wrong is:
// a step that does not work, an error in the browser's console (the pages allow no script and no style of
// their own), a page without exactly one <h1>, a field without a label, or one that is wider than 1440,
// 390 or 320 pixels.
import { execFileSync } from 'node:child_process';
import { createHash, createHmac, randomBytes } from 'node:crypto';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const { chromium } = createRequire(join(process.env.BROWSER_DIR, 'here.js'))('playwright-core');
const drive = join(dirname(fileURLToPath(import.meta.url)), 'drive.py');
const [stateFile, dir] = process.argv.slice(2);
const state = JSON.parse(readFileSync(stateFile, 'utf8'));
for (const kind of ['', 'dark', 'narrow', 'narrow-dark']) mkdirSync(join(dir, kind), { recursive: true });

const browser = await chromium.launch({
	channel: 'chrome',
	// One address for every name (site.sh).
	args: [`--host-resolver-rules=MAP *.${process.env.DOMAIN} ${process.env.EDGE || process.env.PUBLIC_ADDRESS || '127.0.0.1'}`]
});
// The certificates are checked elsewhere (real.sh): Chrome does not know their CA.
const context = await browser.newContext({ ignoreHTTPSErrors: true, locale: 'en-US', reducedMotion: 'reduce' });
const page = await context.newPage();
let errors = [];
page.on('pageerror', (error) => errors.push(`uncaught: ${error.message}`));
page.on('console', (message) => {
	if (message.type() === 'error' && !message.text().startsWith('Failed to load resource')) errors.push(message.text());
});
page.on('response', (response) => {
	if (response.status() >= 500) errors.push(`${response.request().method()} ${new URL(response.url()).pathname} ${response.status()}`);
});

/** RFC 6238: SHA-1, 6 digits, 30-second steps. */
function totp(secret) {
	const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
	let bits = '';
	for (const char of secret) bits += alphabet.indexOf(char).toString(2).padStart(5, '0');
	const counter = Buffer.alloc(8);
	counter.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30_000)));
	const mac = createHmac('sha1', Buffer.from(bits.match(/.{8}/g).map((byte) => parseInt(byte, 2)))).update(counter).digest();
	const offset = mac[mac.length - 1] & 0xf;
	return String((mac.readUInt32BE(offset) & 0x7fffffff) % 1_000_000).padStart(6, '0');
}
/** A code is taken once: wait for the next one, at the start of its 30 seconds. */
const nextCode = () => page.waitForTimeout(30_000 - (Date.now() % 30_000) + 1000);

/** The code of the mail that `ask` causes; it goes to the page and nowhere else. */
async function mailed(address, ask) {
	const since = Date.now() - 5000;
	await ask();
	for (let i = 0; i < 60; i++) {
		const code = execFileSync('python3', ['-I', '-B', drive, 'code', address, String(since)], { encoding: 'utf8' }).trim();
		if (code) return code;
		await page.waitForTimeout(1000);
	}
	throw new Error('no code was mailed within a minute');
}

/** Pictures of the page as it stands, and what is wrong with how it stands. */
let pictures = 0;
async function look(name) {
	const file = `${String(++pictures).padStart(2, '0')}-${name}.jpg`;
	const wrong = [];
	for (const [width, height, narrow] of [[1440, 900, ''], [390, 844, 'narrow'], [320, 640, null]]) {
		await page.setViewportSize({ width, height });
		const spilled = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
		if (spilled > 0) wrong.push(`${spilled} px too wide at ${width}`);
		if (narrow === null) continue;
		for (const colorScheme of ['light', 'dark']) {
			await page.emulateMedia({ colorScheme });
			const kind = [narrow, colorScheme === 'dark' && 'dark'].filter(Boolean).join('-');
			await page.screenshot({ path: join(dir, kind, file), type: 'jpeg', quality: 80, fullPage: true });
		}
		await page.emulateMedia({ colorScheme: 'light' });
	}
	await page.setViewportSize({ width: 1440, height: 900 });
	const titles = await page.locator('h1').count();
	if (titles !== 1) wrong.push(`${titles} titles`);
	const unnamed = await page.evaluate(
		() => [...document.querySelectorAll('input:not([type=hidden]), select')].filter((field) => !field.labels?.length).length
	);
	if (unnamed) wrong.push(`${unnamed} fields without a label`);
	if (wrong.length) throw new Error(`${name}: ${wrong.join(', ')}`);
}

const steps = [];
async function step(want, run) {
	let said = null;
	errors = [];
	try {
		said = (await run()) || null;
		if (errors.length) said = errors.join('; ');
	} catch (error) {
		said = [String(error.message ?? error).split('\n')[0], ...errors, `at ${page.url().split('?')[0]}`].join('; ');
		const file = `wrong-${steps.length + 1}.jpg`;
		await page.screenshot({ path: join(dir, file), type: 'jpeg', quality: 80, fullPage: true }).catch(() => {});
	}
	steps.push({ want, ok: said === null, ...(said === null ? {} : { said }) });
	console.log(`${said === null ? 'ok  ' : 'FAIL'} hosted pages: ${want}${said === null ? '' : `: ${said.slice(0, 400)}`}`);
}
const need = (right, what) => {
	if (!right) throw new Error(what);
};

const email = `hosted-${randomBytes(4).toString('hex')}@${process.env.DOMAIN}`;
const password = randomBytes(18).toString('base64url');
const callback = `${state.app}/auth/callback`;
const button = (name) => page.getByRole('button', { name, exact: true });
const field = (name) => page.getByLabel(name, { exact: true });
const press = (name) => Promise.all([page.waitForNavigation(), button(name).click()]);

/** What the app does when somebody presses its "Sign in" (its own address waits for the answer). */
let asked;
async function start() {
	asked = { state: randomBytes(12).toString('hex'), verifier: randomBytes(32).toString('base64url') };
	await page.goto(`${state.app}/plain`, { timeout: 60_000 });
	const found = await page.evaluate(
		async (url) => (await fetch(url)).json(),
		`${state.api_host}/auth/v1/.well-known/openid-configuration`
	);
	const to = new URL(found.authorization_endpoint);
	for (const [name, value] of Object.entries({
		response_type: 'code',
		client_id: state.ref,
		redirect_uri: callback,
		scope: 'openid email profile',
		state: asked.state,
		nonce: randomBytes(12).toString('hex'),
		code_challenge: createHash('sha256').update(asked.verifier).digest('base64url'),
		code_challenge_method: 'S256'
	}))
		to.searchParams.set(name, value);
	await page.goto(to.href);
}
/** The browser is back at the app, with a code for its own question. */
async function backAtTheApp() {
	if (new URL(page.url()).pathname === '/consent') {
		await look('consent');
		await Promise.all([page.waitForNavigation(), page.locator('main button').first().click()]);
	}
	await page.waitForURL((url) => url.href.startsWith(callback), { timeout: 20_000 });
	const answer = new URL(page.url()).searchParams;
	need(answer.get('code') && answer.get('state') === asked.state, `the app got ${[...answer.keys()].join(', ') || 'nothing'}`);
}
let host;
const account = () => page.goto(`${host}/account`);

await step('the app sends its visitor to the sign-in page', async () => {
	await start();
	host = new URL(page.url()).origin;
	need(new URL(host).hostname.includes('.auth.'), `the page is at ${host}`);
	need(await button('Sign in').isVisible(), 'no button to sign in');
	await look('sign-in');
});
await step('a wrong password is answered on the same page', async () => {
	await field('Email').fill(email);
	await field('Password').fill(password);
	await press('Sign in');
	need(await page.getByRole('alert').isVisible(), 'nothing says so');
	need((await field('Email').inputValue()) === email, 'the address has to be typed again');
	await look('wrong-password');
});
await step('a code is mailed without a password, and brings the visitor back to the app', async () => {
	const code = await mailed(email, () => press('Email me a code'));
	await look('code');
	await field('Code').fill(code);
	await Promise.all([page.waitForNavigation(), page.locator('main button').first().click()]);
	await backAtTheApp();
});
await step('the next sign-in asks nothing', async () => {
	await start();
	await backAtTheApp();
});
await step('the account page has the visitor, this browser and the app', async () => {
	await account();
	const said = await page.locator('main').innerText();
	for (const want of [email, 'This browser', 'Site']) need(said.includes(want), `nothing about ${want}`);
	await look('account');
});
await step('they give themselves a password', async () => {
	await field('New password').fill(password);
	await press('Save password');
	need(await page.getByRole('status').isVisible(), 'nothing says that it was saved');
	await look('account-saved');
});
let secret, codes;
await step('they add an authenticator app: its picture and key, then ten recovery codes', async () => {
	await press('Add an authenticator app');
	need(await page.locator('main svg').isVisible(), 'no picture to scan');
	secret = (await page.locator('main .key').innerText()).replace(/\s/g, '');
	await look('authenticator-app');
	if (Date.now() % 30_000 > 25_000) await nextCode();
	await field('Code').fill(totp(secret));
	await press('Verify');
	codes = (await page.locator('main .key').innerText()).trim().split(/\s+/);
	need(codes.length === 10, `${codes.length} recovery codes`);
	await look('recovery-codes');
	await account();
	need((await page.locator('main').innerText()).includes('Recovery codes left: 10'), 'the account page does not know them');
	await look('account-with-app');
});
await step('they sign out', async () => {
	await Promise.all([page.waitForNavigation(), page.getByRole('link', { name: 'Sign out', exact: true }).click()]);
	await look('sign-out');
	if (await page.locator('main button').count()) await Promise.all([page.waitForNavigation(), page.locator('main button').first().click()]);
	await start();
	need(await button('Sign in').isVisible(), 'they are still signed in');
});
await step('with the password alone they are asked for the second step, and its code signs them in', async () => {
	await field('Email').fill(email);
	await field('Password').fill(password);
	await press('Sign in');
	need(new URL(page.url()).pathname === '/signin/step', `the page is ${new URL(page.url()).pathname}`);
	await look('second-step');
	await nextCode();
	await field('Code').fill(totp(secret));
	await Promise.all([page.waitForNavigation(), page.locator('main button').first().click()]);
	await backAtTheApp();
});
await browser.close();
writeFileSync(join(dir, 'result.json'), JSON.stringify({ steps }, null, 2));
const wrong = steps.filter((one) => !one.ok);
if (wrong.length) {
	console.log(`::error::hosted pages: ${wrong.length} of ${steps.length} steps went wrong`);
	process.exit(1);
}
console.log(`hosted pages: ${steps.length} steps, ${pictures} pages, none wrong`);
