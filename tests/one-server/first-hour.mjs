// The first hour with Oxarium, on a server that was just installed and has nothing on it (real.sh):
// somebody who has an app on their laptop and has never seen the console. The browser does only what
// the page in front of it offers; the shell (the laptop) runs exactly the lines the console shows,
// copied with the page's own copy buttons. What the console does not say is a dead end: the step
// says so and, where somebody would look elsewhere, goes on with help from outside, marked as such.
//
//   first-hour.mjs DIR
//
// env: DOMAIN, CONSOLE (the console's host), PUBLIC_ADDRESS (empty on a server with a domain),
//      ADMIN_EMAIL, ADMIN_PASSWORD_FILE, TOTP_SECRET_FILE (written, for drive.py and the pages),
//      BROWSER_DIR (where playwright-core is), APP_DIR (the app on the laptop), OXA (the CLI of the
//      run's parts: what somebody downloads when the console does not say where from), CA (the run's
//      roots, which a laptop trusts as it trusts Let's Encrypt), LAPTOP_DIR (the laptop's home and
//      folders; never uploaded)
// DIR gets result.json, steps.md and, for every step, a picture at 1440 and at 390 px (light).
// The run fails when a step cannot be done with what the console shows (help from outside included).
import { spawnSync } from 'node:child_process';
import { createHmac, randomBytes } from 'node:crypto';
import { chmodSync, copyFileSync, cpSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { join } from 'node:path';

const { chromium } = createRequire(join(process.env.BROWSER_DIR, 'here.js'))('playwright-core');
const [dir] = process.argv.slice(2);
const base = `https://${process.env.CONSOLE || `console.${process.env.DOMAIN}`}`;
const address = process.env.PUBLIC_ADDRESS || '';
const email = process.env.ADMIN_EMAIL;
const password = readFileSync(process.env.ADMIN_PASSWORD_FILE, 'utf8').trim();
mkdirSync(join(dir, 'narrow'), { recursive: true });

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
const nextCode = () => new Promise((done) => setTimeout(done, 30_000 - (Date.now() % 30_000) + 1000));

// The laptop: its own home, the app's folder, and nothing of the runner's (no token, no `oxa`).
// Outside DIR, which is uploaded: the token that `oxa login` stores is in its home.
const laptop = process.env.LAPTOP_DIR;
const home = join(laptop, 'home');
const bin = join(laptop, 'bin');
const app = join(laptop, 'app');
mkdirSync(home, { recursive: true });
mkdirSync(bin, { recursive: true });
cpSync(process.env.APP_DIR, app, { recursive: true });
const secrets = [password];
/** What somebody puts on the laptop's PATH, as the installer tells them to. */
const paths = [];
const hide = (text) => secrets.reduce((t, s) => (s ? t.split(s).join('[secret]') : t), String(text));

/** Runs one line on the laptop as pasted: what it printed (secrets hidden) and its exit status. */
function shell(line, { input, cwd = app, timeout = 1_200_000 } = {}) {
	const ran = spawnSync('bash', ['-c', line], {
		cwd,
		input,
		timeout,
		encoding: 'utf8',
		env: {
			PATH: `${[...paths, bin].join(':')}:/usr/local/bin:/usr/bin:/bin`,
			HOME: home,
			// The roots a laptop has: Let's Encrypt's, here the run's CA in its place.
			OXA_CA_FILE: process.env.CA,
			SSL_CERT_FILE: process.env.CA,
			LANG: 'C.UTF-8'
		}
	});
	const out = hide(`${ran.stdout ?? ''}${ran.stderr ?? ''}`).trim();
	return { line: hide(line), status: ran.status, out: out.split('\n').slice(-12).join('\n') };
}

const browser = await chromium.launch({
	channel: 'chrome',
	// One address for every name (site.sh).
	args: [`--host-resolver-rules=MAP *.${process.env.DOMAIN} ${process.env.EDGE || process.env.PUBLIC_ADDRESS || '127.0.0.1'}`]
});
const context = await browser.newContext({
	ignoreHTTPSErrors: true,
	viewport: { width: 1440, height: 900 },
	locale: 'en-US',
	reducedMotion: 'reduce'
});
await context.grantPermissions(['clipboard-read', 'clipboard-write'], { origin: base });
// Not on a page that the browser itself shows (an error page has no storage of its own).
await context.addInitScript(() => {
	try {
		localStorage.setItem('locale', 'en');
	} catch {}
});
const page = await context.newPage();

let errors = [];
page.on('pageerror', (error) => errors.push(`uncaught: ${error.message}`));
page.on('console', (message) => {
	if (message.type() === 'error' && !message.text().startsWith('Failed to load resource'))
		errors.push(`console: ${message.text()}`);
});
page.on('response', (response) => {
	if (response.status() >= 500) errors.push(`${response.request().method()} ${new URL(response.url()).pathname} ${response.status()}`);
});

const main = () => page.locator('main');
const heading = () => page.locator('main h1').first();
const visible = (locator) => locator.filter({ visible: true });
/**
 * The page has what it asked for: its heading, then quiet on the network and nothing loading. What
 * a card shows waits for its answer: read before that, a page seems to offer nothing.
 */
async function settled(timeout = 60_000) {
	await heading().waitFor({ timeout });
	await page.waitForLoadState('networkidle', { timeout: 10_000 }).catch(() => {});
	for (let i = 0; i < 40 && (await visible(main().locator('[aria-busy="true"]')).count()) > 0; i++)
		await page.waitForTimeout(250);
	await page.waitForTimeout(300);
}

/** What the page says, as somebody reads it: its heading, its cards, its first lines, its notices. */
const reading = () =>
	page.evaluate(() => {
		const m = document.querySelector('main');
		if (!m) return {};
		const text = (el) => (el.innerText ?? '').trim().replace(/\s+/g, ' ');
		const shown = (el) => el.getBoundingClientRect().height > 0 && getComputedStyle(el).visibility !== 'hidden';
		const all = (selector) => [...m.querySelectorAll(selector)].filter(shown).map(text).filter(Boolean);
		// What stands out: what is filled with the colour of what can be pressed.
		const filled = [...m.querySelectorAll('a, button')].filter((el) => {
			if (!shown(el)) return false;
			const [r, g, b, a = 1] = (getComputedStyle(el).backgroundColor.match(/[\d.]+/g) ?? []).map(Number);
			return a > 0.5 && Math.max(r, g, b) - Math.min(r, g, b) > 60;
		});
		return {
			heading: text(m.querySelector('h1') ?? m),
			cards: all('h2'),
			notices: all('[role="alert"], [role="status"], .notice'),
			lines: all('code, pre'),
			stands_out: filled.map(text).filter(Boolean),
			words: text(m).length,
			start: text(m).slice(0, 400)
		};
	});

/** The pages's sentences about what this server has not set up: mail, backups, a bucket. */
const unset = () =>
	page.evaluate(() =>
		(document.querySelector('main')?.innerText ?? '')
			.split(/(?<=[.!?])\s+|\n/)
			.map((s) => s.trim())
			.filter((s) => /\b(e-?mail|mail|invit|backup|bucket|storage|telegram|smtp)\w*/i.test(s) && s.length < 240)
	);

const steps = [];
let current = null;
async function picture(name) {
	await page.screenshot({ path: join(dir, `${name}.jpg`), type: 'jpeg', quality: 70, fullPage: true }).catch(() => {});
	await page.setViewportSize({ width: 390, height: 844 });
	await page.waitForTimeout(300);
	await page.screenshot({ path: join(dir, 'narrow', `${name}.jpg`), type: 'jpeg', quality: 70, fullPage: true }).catch(() => {});
	await page.setViewportSize({ width: 1440, height: 900 });
	await page.waitForTimeout(200);
}

/** One thing somebody wants; `run` does it with what the pages offer and says how it ended. */
async function step(want, run) {
	current = { want, clicks: 0, lines: [], dead_ends: [], outside: [], pages: [] };
	const began = Date.now();
	let done = false;
	try {
		done = (await run(current)) !== false;
	} catch (error) {
		current.stopped = String(error.message).split('\n').slice(0, 4).join(' ');
	}
	const name = `${String(steps.length + 1).padStart(2, '0')}-${want.replace(/[^a-z0-9]+/gi, '-').toLowerCase()}`.slice(0, 60);
	current.says = await reading().catch(() => ({}));
	current.unset = await unset().catch(() => []);
	await picture(name);
	steps.push({
		...current,
		ok: done && !current.stopped && errors.length === 0,
		done,
		errors: [...new Set(errors)],
		seconds: Math.round((Date.now() - began) / 1000),
		path: new URL(page.url()).pathname,
		picture: name
	});
	errors = [];
	return done && !current.stopped;
}

/** Presses the first visible button or link whose name matches; null when the page offers none. */
async function press(name, where = page) {
	for (const role of ['button', 'link', 'menuitem', 'tab']) {
		const found = visible(where.getByRole(role, { name }));
		if ((await found.count()) > 0) {
			await found.first().click();
			current.clicks += 1;
			return true;
		}
	}
	return false;
}
/** Somewhere in the console's navigation (its sidebar), by name. */
async function navigate(name) {
	const nav = visible(page.locator('nav, aside').getByRole('link', { name }));
	if ((await nav.count()) === 0) return false;
	const before = new URL(page.url()).pathname;
	await nav.first().click();
	current.clicks += 1;
	// The old page's heading stays until the new one is there: wait for the address first.
	await page.waitForURL((url) => url.pathname !== before, { timeout: 60_000 }).catch(() => {});
	await settled();
	current.pages.push(new URL(page.url()).pathname);
	return true;
}
const deadEnd = (what) => current.dead_ends.push(what);
/** Presses "Approve", and signs in once more where the server asks for it (with its answer). */
async function approve() {
	if (!(await press(/^Approve/))) return false;
	const dialog = page.getByRole('dialog', { name: "Confirm it's you" });
	await dialog.waitFor({ timeout: 5_000 }).catch(() => {});
	if (await dialog.isVisible()) {
		await nextCode();
		await dialog.getByLabel(/code/i).fill(totp(secret));
		await press(/^Confirm/, dialog);
		await dialog.waitFor({ state: 'detached', timeout: 30_000 });
	}
	return true;
}
const outside = (what) => current.outside.push(what);

/** What a copy button next to a line puts on the clipboard: the line exactly as the console gives it. */
async function copied(button, counted = true) {
	await page.evaluate(() => navigator.clipboard.writeText(''));
	await button.click();
	if (counted) current.clicks += 1;
	await page.waitForTimeout(300);
	return (await page.evaluate(() => navigator.clipboard.readText())).trim();
}
/** Every line of the page that has a copy button, with what the button copies. */
async function copyables() {
	const buttons = visible(main().getByRole('button', { name: /^Copy/ }));
	const found = [];
	for (let i = 0; i < (await buttons.count()); i++) {
		const button = buttons.nth(i);
		found.push({ label: (await button.getAttribute('aria-label')) ?? '', value: await copied(button, false) });
	}
	return found;
}
function laptopRuns(line, source, options) {
	const ran = shell(line, options);
	current.lines.push({ source, ...ran });
	return ran;
}

let secret = '';
let project = '';
let deployLine = '';
let appHost = '';
const addresses = [];
const noteAddresses = (where, values) => {
	for (const value of values)
		if (/https?:\/\/|docker|oxa |[a-z0-9-]+\.[a-z]{2,}|\d+\.\d+\.\d+\.\d+/i.test(value)) addresses.push({ where, value: hide(value) });
};

await step('open the address', async () => {
	await page.goto(base);
	await page.waitForURL(/\/login/);
	await page.getByLabel('Email').waitFor();
});
await step('sign in with the e-mail address and password of the install', async () => {
	await page.getByLabel('Email').fill(email);
	await page.getByLabel('Password', { exact: true }).fill(password);
	await press('Sign in');
	await page.waitForURL((url) => !url.pathname.startsWith('/login'), { timeout: 30_000 });
	await settled();
});
await step('set the second factor', async (s) => {
	if (!page.url().includes('/account/security') && !(await press(/Set it up|Turn on|two-step/i)))
		deadEnd('the first page after signing in offers no way to the second factor');
	await page.waitForURL(/\/account\/security/, { timeout: 15_000 });
	secret = (await page.locator('main code').first().textContent()).replace(/\s/g, '');
	secrets.push(secret);
	await page.getByLabel('6-digit code').fill(totp(secret));
	await press('Confirm');
	await page.getByRole('heading', { name: 'Recovery codes' }).waitFor();
	s.recovery_codes_shown = true;
	writeFileSync(process.env.TOTP_SECRET_FILE, secret, { mode: 0o600 });
	await press('Done');
	await page.waitForURL((url) => !url.pathname.startsWith('/account/security'));
	await settled();
	s.lands_on = new URL(page.url()).pathname;
});
await step('a project', async () => {
	if (!(await press(/^(Create|New) project/))) {
		if (!(await navigate('Projects'))) return deadEnd('no project to be made from here') && false;
		if (!(await press(/^(Create|New) project/))) return deadEnd('the projects page offers no new project') && false;
	}
	const dialog = page.getByRole('dialog');
	await dialog.getByLabel('Name').waitFor();
	// A server that builds asks for a repository first. This app comes from a laptop.
	const laptop = visible(dialog.getByText('Your computer', { exact: true }));
	if ((await laptop.count()) > 0) {
		await laptop.click();
		current.clicks += 1;
	}
	await dialog.getByLabel('Name').fill('My app');
	current.clicks += 1;
	await press(/^Create project/, dialog);
	await page.waitForURL(/\/p\/[^/]+$/, { timeout: 30_000 });
	project = new URL(page.url()).pathname;
	await settled();
});

/** The scopes deploying needs (the card's form ticks them; the API's token for later steps has them). */
const DEPLOY_SCOPES = ['projects:read', 'deployments:read', 'deployments:write', 'logs:read'];
/** Step 5's token, made in the console; the later steps use it, or the API's when step 5 failed. */
let stepToken = '';
let apiAddress = '';

/**
 * A permission's box on the token form, found by its scope: the box's `data-scope` (any layout),
 * or, on a console without it, the label that names the scope.
 */
function scopeBox(sheet, scope) {
	const tagged = sheet.locator(`[data-scope="${scope}"]`);
	return tagged.or(sheet.locator('label', { hasText: scope }).getByRole('checkbox')).first();
}

/**
 * A token as somebody makes it on the page the card's link opened: the form as it comes (open, or
 * opened with its own button), "Create token", the token from the sheet. The script ticks no box;
 * a box that deploying needs and the form left empty is a dead end, then ticked (once it may be)
 * and checked.
 */
async function consoleToken(s) {
	let sheet = visible(page.getByRole('dialog'));
	if ((await sheet.count()) === 0) {
		deadEnd('the link does not open the form for a token');
		if (!(await press(/^Create (a )?token/))) return deadEnd('the tokens page has no "Create token"') && '';
		await page.getByRole('dialog').waitFor({ timeout: 60_000 }).catch(() => {});
		sheet = visible(page.getByRole('dialog'));
	}
	const name = sheet.getByLabel('Name');
	if ((await name.count()) > 0 && !(await name.inputValue())) {
		deadEnd('the form names no token');
		await name.fill('oxa');
	}
	s.permissions_for = await sheet
		.getByRole('radio', { checked: true })
		.evaluateAll((all) => all.map((r) => (r.getAttribute('aria-label') ?? r.closest('label')?.innerText ?? r.innerText ?? '').trim()))
		.catch(() => []);
	for (const scope of DEPLOY_SCOPES) {
		const box = scopeBox(sheet, scope);
		if ((await box.count()) === 0) {
			deadEnd(`the form offers no \`${scope}\``);
			continue;
		}
		if ((await box.getAttribute('aria-checked')) === 'true') continue;
		deadEnd(`the form leaves \`${scope}\` empty`);
		await box.and(page.locator(':enabled')).waitFor({ timeout: 15_000 }).catch(() => {});
		await box.click();
		current.clicks += 1;
		await page.waitForTimeout(200);
		if ((await box.getAttribute('aria-checked')) !== 'true') deadEnd(`\`${scope}\` cannot be ticked`);
	}
	s.scopes = [];
	for (const box of await sheet.getByRole('checkbox', { checked: true }).all())
		s.scopes.push(
			(await box.getAttribute('data-scope')) ??
				((await box.locator('xpath=ancestor::label[1]').textContent()) ?? '').trim().split(/\s/)[0]
		);
	if (!(await press(/^Create token/, sheet))) return deadEnd('the form has no "Create token"') && '';
	const copy = visible(page.getByRole('dialog').getByRole('button', { name: /^Copy/ })).first();
	await copy.waitFor({ timeout: 60_000 }).catch(() => {});
	const token = (await copied(copy).catch(() => '')) || '';
	if (!token) return deadEnd('the sheet shows no token to copy') && '';
	secrets.push(token);
	const login = page.getByTestId('token-login');
	s.sheet_login = (await login.count()) > 0 ? hide(((await login.first().textContent()) ?? '').trim()) : null;
	if (!s.sheet_login) deadEnd('the sheet does not show the sign-in line with the token');
	await press(/^Done/, page.getByRole('dialog'));
	const api = await copied(visible(main().getByRole('button', { name: 'Copy the API address' })).first(), false).catch(() => '');
	noteAddresses('the tokens page', [api]);
	apiAddress = api;
	stepToken = token;
	return token;
}

/** A token by the API with what deploying needs: for the later steps when step 5 made none. */
async function apiToken() {
	const me = await page.request.get(`${base}/v1/me`).then((r) => r.json()).catch(() => null);
	const workspace = me?.workspaces?.[0]?.id;
	if (!workspace) return '';
	const made = await page.request.post(`${base}/v1/workspaces/${workspace}/tokens`, {
		headers: { Origin: base },
		data: { name: 'outside', scopes: DEPLOY_SCOPES, expires_in_days: 1 }
	});
	if (!made.ok()) return '';
	const token = (await made.json()).token ?? '';
	if (token) secrets.push(token);
	return token;
}
/** `oxa` on the laptop from the run's parts: what somebody downloads when nothing else works. */
function oxaFromOutside(why) {
	copyFileSync(process.env.OXA, join(bin, 'oxa'));
	chmodSync(join(bin, 'oxa'), 0o755);
	outside(why);
}
const hasOxa = () => shell('command -v oxa').status === 0;
const sent = (r) => r.status === 0 || r.status === 10; // 10: built and planned, waits for approval
let deployed = false;

await step('the app deployed, with the lines the console shows', async (s) => {
	await page.goto(base + project);
	await settled();
	const lines = await copyables();
	noteAddresses('the project page', lines.map((l) => l.value));
	s.shown = lines.map((l) => l.value);
	const install = lines.find((l) => /install\.sh/.test(l.value));
	const login = lines.find((l) => /^oxa login/.test(l.value));
	const deploy = lines.find((l) => /\boxa deploy\b/.test(l.value));
	if (!deploy) return deadEnd('the project page shows no line to deploy with') && false;
	deployLine = deploy.value;
	current.clicks += lines.length; // every line somebody copies
	// 1. The install line, as pasted; then what the installer itself says to do.
	if (install) {
		const ran = laptopRuns(install.value, 'console: the project page, line 1');
		if (ran.status !== 0) deadEnd(`the install line ends with: ${ran.out.split('\n').pop()}`);
		else if (!hasOxa()) {
			const dir = /export PATH="([^":]+):/.exec(ran.out)?.[1];
			if (dir && dir.startsWith(home)) {
				paths.unshift(dir);
				s.followed = "the installer's line that puts oxa on the PATH";
			} else deadEnd('after the install line `oxa` is not found, and the installer does not say why');
		}
	}
	if (!hasOxa()) {
		deadEnd(install ? '`oxa` is not on the laptop after the install line' : '`oxa` is not on the laptop, and the console does not say where it comes from');
		oxaFromOutside("`oxa` downloaded from the CLI's release (not named by the console)");
	}
	// 2. The sign-in line, with a token from where the card leads.
	let ran;
	if (login) {
		const tokens = visible(main().getByRole('link', { name: /token/i }));
		if ((await tokens.count()) > 0) {
			s.token_link = ((await tokens.first().textContent()) ?? '').trim();
			await tokens.first().click();
			current.clicks += 1;
			await page.waitForURL(/tokens/, { timeout: 60_000 }).catch(() => {});
			await settled();
		} else {
			deadEnd('the project page does not say where a token comes from');
			await page.goto(base);
			await settled();
			if (!(await navigate(/^Settings/)) || !(await press(/tokens/i))) return deadEnd('no tokens page') && false;
			await page.waitForURL(/tokens/, { timeout: 60_000 }).catch(() => {});
			await settled();
		}
		const token = await consoleToken(s);
		if (!token) return false;
		ran = laptopRuns(login.value, 'console: the project page, line 2', { input: `${token}\n` });
		if (ran.status !== 0) deadEnd(`\`${login.value}\` ends with: ${ran.out.split('\n').pop()}`);
	}
	// 3. The deploy line, in the app's folder.
	ran = laptopRuns(deploy.value, 'console: the project page');
	if (!login && !sent(ran) && /log ?in|token/i.test(ran.out)) {
		deadEnd('`oxa` asks for a login; the project page does not say how to get a token');
		await page.goto(base);
		await settled();
		if (!(await navigate(/^Settings/)) || !(await press(/tokens/i))) return deadEnd('no tokens page') && false;
		await page.waitForURL(/tokens/, { timeout: 60_000 }).catch(() => {});
		await settled();
		const token = await consoleToken(s);
		if (!token) return false;
		const advice = /`(oxa login[^`]*)`/.exec(ran.out)?.[1] ?? 'oxa login';
		ran = laptopRuns(advice, "oxa's own message", { input: `${token}\n` });
		if (ran.status !== 0 && /--api-url|API URL/i.test(ran.out) && apiAddress)
			ran = laptopRuns(`oxa login --api-url ${apiAddress}`, "oxa's message, with the tokens page's API address", { input: `${token}\n` });
		ran = laptopRuns(deploy.value, 'console: the project page');
	}
	// The CLI asks which project: it says how, or it does not.
	for (let hop = 0; hop < 2 && !sent(ran) && /no project selected/.test(ran.out); hop++) {
		const advice = /`(oxa [^`]+)`/.exec(ran.out)?.[1];
		if (!advice) break;
		laptopRuns(advice, "oxa's own message", { input: '1\n1\n' });
		ran = laptopRuns(deploy.value, 'console: the project page');
	}
	if (!sent(ran)) return deadEnd(`\`${deploy.value}\` ends with: ${ran.out.split('\n').pop()}`) && false;
	deployed = true;
});

/**
 * An earlier step did not deploy the app: it is deployed from outside the console, marked so,
 * so that the later steps still show their own faults.
 */
async function deployFromOutside(s) {
	if (!hasOxa()) oxaFromOutside('`oxa` from the run\'s parts, because an earlier step did not install it');
	// Step 5's token when it made one; else one by the API that can deploy, so that this step shows its own faults.
	const token = stepToken || (await apiToken());
	if (!token) return outside('no token for the deploy from outside') && false;
	if (!stepToken) outside(`a token by the API with ${DEPLOY_SCOPES.join(' ')}, because step 5 made none`);
	shell(`oxa login --api-url ${base}`, { input: `${token}\n` });
	const id = project.split('/').pop();
	const ran = shell(`oxa link ${id} && oxa deploy --env production`);
	outside(`deployed from outside the console (an earlier step did not): exit ${ran.status}`);
	s.prepared = ran.out.split('\n').pop();
	deployLine ||= 'oxa deploy --env production';
	deployed = sent(ran);
	return deployed;
}

await step('approved, and open at its address', async (s) => {
	if (!deployed) await deployFromOutside(s);
	await page.goto(base + project);
	await settled();
	const open = visible(main().getByRole('link', { name: /^Open / }));
	if ((await open.count()) > 0) deadEnd('the page offers to open the app before a release is live');
	// The deployment waits for somebody to approve it: where the console says so.
	if (!(await approve())) {
		await navigate('Approvals');
		if (!(await approve())) deadEnd('no Approve on the project page or under Approvals');
		await page.goto(base + project);
	}
	// The page goes on by itself: "Open app" comes once the release is live.
	await open.first().waitFor({ timeout: 600_000 });
	const href = await open.first().getAttribute('href');
	noteAddresses('the project page', [href]);
	appHost = new URL(href).host;
	s.app = href;
	const visit = await context.newPage();
	const answer = await visit.goto(href, { timeout: 120_000 });
	s.answer = `${answer?.status()} ${(await visit.textContent('body'))?.slice(0, 80)}`;
	await visit.close();
	return /runs/.test(s.answer);
});

await step('a database that the app uses', async (s) => {
	await page.goto(base + project);
	await settled();
	if (!(await press(/^(Create|Add) database|^Database/)) && !(await navigate('Database')))
		return deadEnd('no way to a database from the project page') && false;
	await page.waitForURL(/\/database/, { timeout: 60_000 }).catch(() => {});
	await settled();
	if (!(await press(/^Create database/))) return deadEnd('the database page offers no database') && false;
	await page.locator('main header').first().getByText('Ready').waitFor({ timeout: 300_000 });
	const ask = async () => {
		const visit = await context.newPage();
		await visit.goto(`https://${appHost}/db`, { timeout: 120_000 }).catch(() => {});
		const said = ((await visit.textContent('body').catch(() => '')) ?? '').trim();
		await visit.close();
		return said;
	};
	s.app_says = await ask();
	if (s.app_says === 'database: none') {
		// Whether the console says that the app has to start again, and how.
		s.notices = (await reading()).notices;
		deadEnd('the app does not have the database until it starts again; the page says: ' + (s.notices.join(' / ') || 'nothing'));
		laptopRuns(deployLine, 'console: the project page');
		await page.goto(base + project);
		await settled();
		await approve();
		for (let i = 0; i < 30 && (s.app_says = await ask()) !== 'database: 42'; i++) await page.waitForTimeout(10_000);
	}
	return s.app_says === 'database: 42';
});

/** Seconds until the workspace's sign-in is on (its API says `ready`), or null after ten minutes. */
async function signInOn() {
	const began = Date.now();
	const me = await page.request.get(`${base}/v1/me`).then((r) => r.json()).catch(() => null);
	const workspace = me?.workspaces?.[0]?.id;
	if (!workspace) return null;
	while (Date.now() - began < 600_000) {
		const auth = await page.request.get(`${base}/v1/workspaces/${workspace}/auth`).then((r) => r.json()).catch(() => null);
		if (auth?.enabled && auth?.state === 'ready') return Math.round((Date.now() - began) / 1000);
		await page.waitForTimeout(5_000);
	}
	return null;
}

await step("sign-in for the app's users", async (s) => {
	await page.goto(base + project);
	await settled();
	if (!(await navigate(/^(Auth|Sign-in|Users)/))) return deadEnd('no sign-in in the project') && false;
	const here = new URL(page.url()).pathname;
	if (await press(/^(Set up sign-in|Turn on sign-in)/)) {
		// "Set up sign-in" leads to the workspace's sign-in page, where it is turned on.
		await page.waitForURL((url) => url.pathname !== here, { timeout: 10_000 }).catch(() => {});
		await settled();
		if (new URL(page.url()).pathname !== here) {
			await press(/^Turn on sign-in/);
			await page.getByText(/Sign-in is off/).waitFor({ state: 'detached', timeout: 60_000 }).catch(() => {});
			await page.goto(base + here);
			await settled();
		}
		if ((await visible(page.getByRole('dialog')).count()) > 0) await press(/^(Turn on|Set up|Save)/, page.getByRole('dialog'));
	}
	// Turning on takes a while (the workspace's sign-in service starts): no link is opened before it is on.
	s.on_after_s = await signInOn();
	if (s.on_after_s === null) deadEnd('sign-in is not on after 10 minutes');
	await page.goto(base + here);
	await settled();
	// A link to follow, or one to copy.
	const link = async () => {
		const login = visible(main().getByRole('link', { name: /sign-in page|login/i }));
		if ((await login.count()) > 0) return login.first().getAttribute('href');
		return (await copyables()).find((l) => /\/signin\b/.test(l.value))?.value ?? null;
	};
	let href = await link();
	for (const end = Date.now() + 300_000; !href && Date.now() < end; href = await link()) {
		await page.waitForTimeout(10_000);
		await page.reload();
		await settled();
	}
	if (!href) return deadEnd('the sign-in page for the app never shows') && false;
	noteAddresses('the sign-in page', [href]);
	const visit = await context.newPage();
	s.answer = (await visit.goto(href, { timeout: 120_000 }).catch(() => null))?.status() ?? 'no answer';
	// What a user of the app meets there: its name, and somewhere to type the address.
	s.sign_in_page = ((await visit.locator('h1').first().textContent().catch(() => '')) ?? '').trim();
	const asks = (await visit.locator('input[type="email"]').count().catch(() => 0)) > 0;
	if (s.answer === 200 && !asks) deadEnd('the sign-in page does not ask for an e-mail address');
	await visit.screenshot({ path: join(dir, 'app-sign-in.jpg'), type: 'jpeg', quality: 70 }).catch(() => {});
	await visit.close();
	return s.answer === 200 && asks;
});

await step('a domain of its own', async (s) => {
	// A domain is for a service with an address: the app of step 5 (or 6, from outside).
	if (!deployed) return deadEnd('no service to give a domain: the app was not deployed') && false;
	await page.goto(base + project);
	await settled();
	// Domains are a tab of Compute.
	if (!(await navigate(/^Domains/)) && !((await navigate(/^Compute/)) && (await press(/^Domains/))))
		return deadEnd('no domains in the project') && false;
	await page.waitForURL(/domains/, { timeout: 60_000 }).catch(() => {});
	await settled();
	if (!/domains/.test(page.url()) && !(await navigate(/^Domains/))) await press(/^Domains/);
	// "Add domain" comes once the environment's service has its address.
	const add = visible(main().getByRole('button', { name: /^Add domain/ }));
	for (let i = 0; i < 12 && (await add.count()) === 0; i++) {
		await page.waitForTimeout(10_000);
		await page.reload();
		await settled();
	}
	if (!(await press(/^Add domain/))) return deadEnd('the domains page offers no new domain') && false;
	// A name of one's own that leads to this server: on a server at an address, a nip.io name of it.
	const own = `shop-${randomBytes(3).toString('hex')}.${address || '127.0.0.1'}.nip.io`;
	const dialog = page.getByRole('dialog');
	await (await visible(dialog).count() ? dialog : main()).getByLabel('Domain').fill(own);
	await press(/^Add( domain)?$/, (await visible(dialog).count()) ? dialog : main());
	await page.getByText(own).first().waitFor({ timeout: 30_000 });
	s.domain = own;
	// The records to be made, as the page shows them: type, name, value. (Nobody can make them for a
	// name below nip.io, so the page goes on waiting for them.)
	s.records = ((await main().innerText()).replace(/\s+/g, ' ').match(/\b(TXT|CNAME|A) \S*shop-\S+ \S+/g) ?? []);
	noteAddresses('the domains page', s.records);
	const leads = s.records.some((r) => /^(CNAME|A) /.test(r) && [address, appHost].includes(r.split(' ').pop()));
	if (!leads) deadEnd("no record shown leads to this server's address or to the app's");
	return leads;
});

// This server keeps its backups itself (nobody named a bucket): the console says so and offers a
// bucket, and nobody is asked about the recovery key, which lies on the same disk.
await step('where the backups are', async (s) => {
	const asksForTheKey = async () => (await visible(page.getByText(/recovery key/i)).count()) > 0;
	await page.goto(base + project);
	await settled();
	if (await asksForTheKey()) return deadEnd("the project's page asks about a recovery key beside its backups") && false;
	// The server's own pages are the operators' business: their way in is the account menu.
	if (!(await press(/^Account menu/))) return deadEnd('the console has no account menu') && false;
	await page.getByRole('menuitem', { name: /^Server$/ }).waitFor({ timeout: 10_000 }).catch(() => {});
	if (!(await press(/^Server$/))) return deadEnd("the account menu does not lead to the server's pages") && false;
	await page.waitForURL(/\/servers(\/|$)/, { timeout: 15_000 }).catch(() => {});
	await settled();
	if (!(await navigate(/^Installation/))) return deadEnd('the server has no page about the installation') && false;
	const says = visible(main().getByText(/^Backups stay on this server/)).first();
	await says.waitFor({ timeout: 15_000 }).catch(() => {});
	if (!(await says.isVisible().catch(() => false))) return deadEnd('the console does not say where the backups are') && false;
	s.backups = (await says.innerText()).trim();
	if (await asksForTheKey()) return deadEnd('the installation asks about a recovery key beside its backups') && false;
	if (!(await press(/^Set a bucket$/))) return deadEnd('the console offers no bucket') && false;
	await page.getByRole('dialog').waitFor({ timeout: 10_000 });
	await page.keyboard.press('Escape');
	return /3 days/.test(s.backups) && /lost together/.test(s.backups);
});

// What a server without mail promises: an invitation by mail.
await step('invite somebody (the server has no mail)', async (s) => {
	await page.goto(base);
	await settled();
	// The sidebar calls the members "Team".
	if (!(await navigate(/^(Team|Members)$/))) return deadEnd('no members page') && false;
	if (!(await press(/^Invite/))) return deadEnd('the members page offers no invitation') && false;
	s.dialog = ((await visible(page.getByRole('dialog')).first().innerText().catch(() => '')) ?? '').replace(/\s+/g, ' ').slice(0, 400);
	await page.keyboard.press('Escape');
});

await browser.close();
const result = { ok: steps.every((s) => s.ok), steps, addresses };
writeFileSync(join(dir, 'result.json'), JSON.stringify(result, null, 1));
const md = steps.map((s, i) =>
	[
		`## ${i + 1}. ${s.want}: ${s.ok ? 'done' : s.done ? 'done, with errors' : 'not done'} (${s.clicks} clicks, ${s.seconds} s)`,
		`- page: \`${s.path}\` "${s.says?.heading ?? ''}"; cards: ${(s.says?.cards ?? []).join(' · ') || 'none'}`,
		`- stands out: ${(s.says?.stands_out ?? []).join(' · ') || 'nothing'}`,
		...s.dead_ends.map((d) => `- **dead end:** ${d}`),
		...s.outside.map((o) => `- from outside the console: ${o}`),
		...s.lines.map((l) => `- laptop (${l.source}): \`${l.line}\` → ${l.status}: ${l.out.split('\n').pop()}`),
		...(s.unset ?? []).map((u) => `- says about what is not set up: "${u}"`),
		...(s.stopped ? [`- stopped: ${s.stopped}`] : []),
		...s.errors.map((e) => `- error: ${e}`)
	].join('\n')
);
writeFileSync(join(dir, 'steps.md'), `${md.join('\n\n')}\n\n## Addresses the console prints\n${addresses.map((a) => `- ${a.where}: \`${a.value}\``).join('\n')}\n`);
for (const s of steps) {
	console.log(`${s.ok ? 'ok  ' : 'FAIL'} ${s.want} (${s.clicks} clicks)`);
	for (const line of [...s.dead_ends.map((d) => `dead end: ${d}`), ...(s.stopped ? [`stopped: ${s.stopped}`] : []), ...s.errors]) console.log(`       ${line.slice(0, 400)}`);
}
process.exit(result.ok ? 0 : 1);
