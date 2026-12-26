// The workspace's own sign-in pages in the runner's Chrome, on the installed server: somebody comes from
// the site's app, signs in with a mailed code, looks after their account, adds an authenticator app and
// comes back with it, then with a passkey. At the end they say of the first mail about a change that it was not
// them. The control plane's tests read these pages' text; here a browser shows them.
//
//   hosted.mjs STATE.json DIR
//   env: DOMAIN, BROWSER_DIR (where playwright-core is), CA (the certificates of the run), SSH_KEY and MAIL_DIR
//        (drive.py reads the mails on the machine), ADMIN_EMAIL and ADMIN_PASSWORD_FILE (the owner)
// DIR gets result.json and four pictures of each page: 1440 and 390 pixels wide, light and dark. Wrong is:
// a step that does not work, an error in the browser's console (the pages allow no style of their own, and no
// script but the file for passkeys), a page without exactly one <h1>, a field without a label, or one that is
// wider than 1440, 390 or 320 pixels.
import { execFileSync } from 'node:child_process';
import { createHash, createHmac, randomBytes, X509Certificate } from 'node:crypto';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { dirname, join } from 'node:path';
import { connect } from 'node:tls';
import { fileURLToPath } from 'node:url';

const { chromium } = createRequire(join(process.env.BROWSER_DIR, 'here.js'))('playwright-core');
const drive = join(dirname(fileURLToPath(import.meta.url)), 'drive.py');
const [stateFile, dir] = process.argv.slice(2);
const state = JSON.parse(readFileSync(stateFile, 'utf8'));
for (const kind of ['', 'dark', 'narrow', 'narrow-dark']) mkdirSync(join(dir, kind), { recursive: true });

// One address for every name (site.sh).
const edge = process.env.EDGE || process.env.PUBLIC_ADDRESS || '127.0.0.1';
/** The key that signs the certificates of this run, as Chrome names one. It is checked here against the run's CA. */
const signer = await new Promise((resolve, reject) => {
	const host = new URL(state.api_host).hostname;
	const socket = connect({ host: edge, port: 443, servername: host, ca: readFileSync(process.env.CA) }, () => {
		const { publicKey } = new X509Certificate(socket.getPeerCertificate(true).issuerCertificate.raw);
		resolve(createHash('sha256').update(publicKey.export({ type: 'spki', format: 'der' })).digest('base64'));
		socket.end();
	}).on('error', reject);
});
const browser = await chromium.launch({
	channel: 'chrome',
	// Chrome does not know the run's CA. A page that it shows in spite of its certificate gets no passkeys, so it is
	// told to trust the key.
	args: [`--host-resolver-rules=MAP *.${process.env.DOMAIN} ${edge}`, `--ignore-certificate-errors-spki-list=${signer}`]
});
const context = await browser.newContext({ locale: 'en-US', reducedMotion: 'reduce' });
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

/** What only the owner can switch, on the console's API (drive.py). */
const owner = (what) => execFileSync('python3', ['-I', '-B', drive, what, stateFile], { encoding: 'utf8' }).trim();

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
const press = (name, within = page) =>
	Promise.all([page.waitForNavigation(), within.getByRole('button', { name, exact: true }).click()]);

/** The secret of their authenticator app. */
let secret;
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
	asked.at = to.href;
	await page.goto(asked.at);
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
/** The page asks for the second step: the authenticator app shows its next code, and they are back at the app. */
async function passTheStep() {
	await nextCode();
	await field('Code').fill(totp(secret));
	await Promise.all([page.waitForNavigation(), page.locator('main button').first().click()]);
	await backAtTheApp();
}
let host;
const account = () => page.goto(`${host}/account`);
async function signOut(picture) {
	await account();
	await Promise.all([page.waitForNavigation(), page.getByRole('link', { name: 'Sign out', exact: true }).click()]);
	if (picture) await look(picture);
	if (await page.locator('main button').count()) await Promise.all([page.waitForNavigation(), page.locator('main button').first().click()]);
}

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
let codes;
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
	await signOut('sign-out');
	await start();
	need(await button('Sign in').isVisible(), 'they are still signed in');
});
await step('with the password alone they are asked for the second step, and its code signs them in', async () => {
	await field('Email').fill(email);
	await field('Password').fill(password);
	await press('Sign in');
	need(new URL(page.url()).pathname === '/signin/step', `the page is ${new URL(page.url()).pathname}`);
	await look('second-step');
	await passTheStep();
});

// A passkey belongs to a name that stays: a server at its address, or at a nip.io name of that, has none.
if (process.env.DOMAIN.endsWith('.nip.io')) {
	await step('without a domain of its own the server has no passkeys to switch on', async () => {
		const said = owner('passkeys');
		need(said === 'needs_domain', `the owner hears: ${said}`);
	});
} else {
	const mine = page.locator('li', { has: page.locator('details') });
	await step('the owner switches passkeys on, and the account page has a button to add one', async () => {
		const said = owner('passkeys');
		need(said === 'on', `the owner hears: ${said}`);
		await account();
		need(await button('Add a passkey').isVisible(), 'no button to add one');
		await look('account-passkeys');
	});
	await step('they add one of this computer, and call it after it', async () => {
		// Chrome's own device in software: somebody is there, and it has looked who.
		const devtools = await context.newCDPSession(page);
		await devtools.send('WebAuthn.enable');
		await devtools.send('WebAuthn.addVirtualAuthenticator', {
			options: {
				protocol: 'ctap2',
				transport: 'internal',
				hasResidentKey: true,
				hasUserVerification: true,
				isUserVerified: true,
				automaticPresenceSimulation: true
			}
		});
		await press('Add a passkey');
		need(await page.getByRole('status').isVisible(), 'nothing says that it was added');
		need((await mine.count()) === 1, `${await mine.count()} passkeys`);
		await mine.getByText('Rename', { exact: true }).click();
		await look('account-passkey-name');
		await mine.getByLabel('Name of the passkey', { exact: true }).fill('Work computer');
		await press('Save', mine);
		need((await mine.innerText()).includes('Work computer'), 'it has another name');
		await look('account-with-passkey');
	});
	await step('they come back with it: no password, and no code of the authenticator app', async () => {
		await signOut();
		await start();
		need(await button('Sign in with a passkey').isVisible(), 'no button for passkeys');
		await look('sign-in-with-passkeys');
		await press('Sign in with a passkey');
		await backAtTheApp();
		await account();
		need((await mine.innerText()).includes('last used'), 'the account page does not say that it was used');
	});
	await step('a browser without scripts gets the page without that button', async () => {
		const plain = await browser.newContext({ javaScriptEnabled: false, locale: 'en-US' });
		const other = await plain.newPage();
		await other.goto(asked.at);
		need(await other.getByRole('button', { name: 'Sign in', exact: true }).isVisible(), 'no button to sign in');
		need(!(await other.getByText('Sign in with a passkey').isVisible()), 'a button that does nothing');
		await plain.close();
	});
	await step('they remove it, and from then on it signs nobody in', async () => {
		await account();
		await press('Remove', mine);
		need((await mine.count()) === 0, 'it is still there');
		await look('account-passkey-removed');
		await signOut();
		await start();
		await press('Sign in with a passkey');
		need(await page.getByRole('alert').isVisible(), 'nothing says so');
		need(await button('Sign in').isVisible(), 'no other way to sign in');
		await look('passkey-refused');
	});
}
await step('they are signed in once more', async () => {
	await start();
	if (!(await button('Sign in').isVisible())) return backAtTheApp();
	await field('Email').fill(email);
	await field('Password').fill(password);
	await press('Sign in');
	await passTheStep();
});
// The first mail with a button is about the password that they gave themselves.
let link;
await step('a mail about a change has a button, and the page behind it says what goes and what stays', async () => {
	// It goes to the browser and nowhere else.
	link = execFileSync('python3', ['-I', '-B', drive, 'not-me', email], { encoding: 'utf8' }).trim();
	need(link.startsWith(`${host}/not-me?`), 'no mail has one');
	await page.goto(link);
	const said = await page.locator('main').innerText();
	for (const want of ['This signs you out of every app of', 'your passwords stop working', 'An authenticator app stays'])
		need(said.includes(want), `the page does not say: ${want}`);
	await look('not-me');
});
await step('whoever presses it is signed out, and the password no longer signs in', async () => {
	await press('That was not me');
	need((await page.locator('h1').innerText()) === 'Everybody is signed out', 'the page does not say so');
	await look('not-me-done');
	await start();
	need(await button('Sign in').isVisible(), 'they are still signed in');
	await field('Email').fill(email);
	await field('Password').fill(password);
	await press('Sign in');
	need(await page.getByRole('alert').isVisible(), 'the password still signs in');
});
await step('the link counts once', async () => {
	await page.goto(link);
	await press('That was not me');
	need((await page.getByRole('alert').innerText()).includes('has been used'), 'nothing says that it is over');
	await look('not-me-over');
});
await browser.close();
writeFileSync(join(dir, 'result.json'), JSON.stringify({ steps }, null, 2));
const wrong = steps.filter((one) => !one.ok);
if (wrong.length) {
	console.log(`::error::hosted pages: ${wrong.length} of ${steps.length} steps went wrong`);
	process.exit(1);
}
console.log(`hosted pages: ${steps.length} steps, ${pictures} pages, none wrong`);
