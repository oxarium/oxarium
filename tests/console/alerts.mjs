// Alert channels with an address, in Chrome against a real control plane (README.md): what is added, tested, repaired
// and turned off in the console arrives, or does not, at a receiver on this machine.
//
//   alerts.mjs DIR      env: CONSOLE_URL, SETUP_TOKEN, RECEIVER (host:port that the control plane may call), LOG (what
//                       the control plane writes), BROWSER_DIR (where playwright-core is)
import { createHmac } from 'node:crypto';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { createRequire } from 'node:module';
import { join } from 'node:path';

const { chromium } = createRequire(join(process.env.BROWSER_DIR, 'here.js'))('playwright-core');
const dir = process.argv[2];
const base = process.env.CONSOLE_URL;
const receiver = process.env.RECEIVER;
mkdirSync(dir, { recursive: true });

// ---------------------------------------------------------------- the receiver

/** Status by path, 204 unless said otherwise, and everything that came. */
const answers = new Map();
const arrived = [];
createServer((request, response) => {
	let body = '';
	request.on('data', (part) => (body += part));
	request.on('end', () => {
		arrived.push({ at: Date.now(), path: request.url, headers: request.headers, body });
		response.writeHead(answers.get(request.url) ?? 204).end();
	});
}).listen(Number(receiver.split(':')[1]), receiver.split(':')[0]);

const pause = (ms) => new Promise((done) => setTimeout(done, ms));
/** The next message for `path` that nobody has looked at, waiting for it. */
async function next(path, seconds = 15) {
	for (const end = Date.now() + seconds * 1000; Date.now() < end; await pause(100)) {
		const at = arrived.findIndex((message) => message.path === path);
		if (at >= 0) {
			const [message] = arrived.splice(at, 1);
			return { ...message, json: JSON.parse(message.body) };
		}
	}
	return undefined;
}
/** As a receiver checks it (Standard Webhooks). */
function signed(message, key) {
	const id = message.headers['webhook-id'];
	const at = message.headers['webhook-timestamp'];
	const secret = Buffer.from(key.replace(/^whsec_/, ''), 'base64');
	const mac = createHmac('sha256', secret).update(`${id}.${at}.${message.body}`).digest('base64');
	return message.headers['webhook-signature'] === `v1,${mac}` && Math.abs(Date.now() / 1000 - Number(at)) < 60;
}

// ---------------------------------------------------------------- what is right and what is not

const results = [];
function check(what, ok, got) {
	results.push({ what, ok: Boolean(ok), ...(ok ? {} : { got }) });
	console.log(`${ok ? 'ok   ' : 'WRONG'} ${what}${ok ? '' : `: ${JSON.stringify(got)?.slice(0, 600)}`}`);
}

// ---------------------------------------------------------------- the browser

const browser = await chromium.launch({ channel: 'chrome' });
const context = await browser.newContext({
	viewport: { width: 1440, height: 900 },
	locale: 'en-US',
	reducedMotion: 'reduce'
});
await context.addInitScript(() => localStorage.setItem('locale', 'en'));
const page = await context.newPage();
page.setDefaultTimeout(15_000);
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
async function picture(name) {
	for (const [suffix, width, colorScheme] of [
		['', 1440, 'light'],
		['-dark', 1440, 'dark'],
		['-narrow', 390, 'light']
	]) {
		await page.setViewportSize({ width, height: 900 });
		await page.emulateMedia({ colorScheme });
		await page.waitForTimeout(250);
		await page.screenshot({ path: join(dir, `${name}${suffix}.jpg`), type: 'jpeg', quality: 75 }).catch(() => {});
	}
	await page.setViewportSize({ width: 1440, height: 900 });
	await page.emulateMedia({ colorScheme: 'light' });
}

/** A call of the API as the person who is signed in, or as a token. */
async function call(method, path, data, token) {
	const headers = token ? { authorization: `Bearer ${token}` } : { origin: base };
	const from = token ? agent : context.request;
	const response = await from.fetch(`${base}${path}`, { method, headers, ...(data ? { data } : {}) });
	const text = await response.text();
	return { status: response.status(), body: text ? JSON.parse(text) : undefined };
}
/** Without the person's cookies. */
const agent = (await browser.newContext()).request;

// An address of the receiver as somebody types it, and as the control plane may call it (README.md).
const TYPED = [
	['https://receiver.test/', `http://${receiver}/`],
	['https://discord.com/api/webhooks/', `http://${receiver}/api/webhooks/`]
];
await page.route(/\/v1\/(workspaces\/[^/]+\/alert-channels|alert-channels\/[^/]+)$/, async (route) => {
	const request = route.request();
	const sent = ['POST', 'PATCH'].includes(request.method()) ? request.postDataJSON() : undefined;
	if (!sent?.url) return route.continue();
	for (const [typed, called] of TYPED) if (sent.url.startsWith(typed)) sent.url = sent.url.replace(typed, called);
	return route.continue({ postData: JSON.stringify(sent) });
});

const dialog = page.getByRole('dialog', { name: 'Add channel' });
const details = page.getByRole('complementary', { name: 'Details' });
const rows = page.getByTestId('alert-channels').getByRole('listitem');
const shows = (locator) =>
	locator
		.first()
		.waitFor({ state: 'visible' })
		.then(
			() => true,
			() => false
		);
async function fill(type, name, url) {
	// While the list is empty, its own button stands under the one of the page.
	await page.getByRole('button', { name: 'Add channel' }).first().click();
	await dialog.locator('label').filter({ hasText: type }).click();
	if (name) await dialog.getByLabel('Name').fill(name);
	await dialog.getByLabel('Webhook URL').fill(url);
	await dialog.getByRole('button', { name: 'Add channel' }).click();
}
async function test() {
	await details.getByRole('button', { name: 'Send test' }).click();
}
async function close() {
	await page.keyboard.press('Escape');
	await details.waitFor({ state: 'detached' });
}

async function run() {
	const setup = await call('POST', '/v1/auth/setup', {
		setup_token: process.env.SETUP_TOKEN,
		email: 'owner@example.com',
		name: 'Olivia Owner',
		password: 'correct horse battery staple',
		workspace_name: 'Acme'
	});
	check('the first account is made', setup.status === 201, setup);
	const { data: workspaces } = (await call('GET', '/v1/workspaces')).body;
	const workspace = workspaces[0];
	const project = await call('POST', `/v1/workspaces/${workspace.id}/projects`, { name: 'Shop' });
	const { data: environments } = (await call('GET', `/v1/projects/${project.body.id}/environments`)).body;
	const production = environments.find((environment) => environment.kind === 'production');

	await page.goto(`${base}/w/${workspace.slug}/alerts/channels`);
	check('the page of the channels is there', await shows(page.getByRole('heading', { name: 'Alerts', level: 1 })));
	const before = await rows.count();

	// A webhook: its key is shown once, and signs what the receiver gets.
	await fill('Webhook', 'Status page', 'https://receiver.test/status?key=0123456789abcdef');
	const once = page.getByRole('dialog', { name: 'Signing key' });
	const first = ((await once.getByLabel('Signing key').textContent()) ?? '').trim();
	check('a webhook gets a key', /^whsec_[A-Za-z0-9+/]{43}=$/.test(first), first.length);
	await picture('01-key');
	await once.getByRole('button', { name: 'Done' }).click();
	check('its panel is open', await shows(details.getByRole('heading', { name: 'Status page' })));
	check('only the end of its address is shown', await shows(details.getByText(`${receiver}/…cdef`)), await details.textContent());
	await test();
	check('the console says that the test was sent', await shows(page.getByText('Test message sent.')));
	const hello = await next('/status?key=0123456789abcdef');
	check('a test arrives', hello?.json.type === 'test' && hello.json.workspace.slug === workspace.slug, hello?.body);
	check('it is signed with that key', hello && signed(hello, first), hello?.headers);
	check('it leads to the console', hello?.json.url?.startsWith(`${base}/w/${workspace.slug}`), hello?.json.url);

	await details.getByRole('button', { name: 'New key' }).click();
	await page
		.getByRole('alertdialog', { name: 'Make a new signing key?' })
		.getByRole('button', { name: 'New key' })
		.click();
	const second = ((await details.getByLabel('Signing key').textContent()) ?? '').trim();
	check('a new key is another one', /^whsec_/.test(second) && second !== first);
	await test();
	const again = await next('/status?key=0123456789abcdef');
	check('the new key signs from now on', again && signed(again, second) && !signed(again, first), again?.headers);

	// News: somebody waits for a yes.
	const waiting = details.getByRole('checkbox', { name: 'An approval is waiting' });
	await waiting.click();
	await page.waitForTimeout(500);
	check('it wants to know about approvals', (await waiting.getAttribute('aria-checked')) === 'true');
	const token = await call('POST', `/v1/workspaces/${workspace.id}/tokens`, {
		name: 'claude',
		scopes: ['projects:read', 'variables:write']
	});
	const ask = (key) =>
		call('PUT', `/v1/environments/${production.id}/variables/${key}`, { value: 'hidden-value' }, token.body.token);
	const asked = await ask('API_KEY');
	check('an agent has to ask for a variable of production', asked.status === 202, asked);
	const begun = Date.now();
	const news = await next('/status?key=0123456789abcdef', 20);
	check('the receiver hears of it within 10 seconds', news?.json.type === 'approval.waiting' && news.at - begun < 10_000, {
		body: news?.body,
		ms: news && news.at - begun
	});
	check('it is signed, and says no value', news && signed(news, second) && !news.body.includes('hidden-value'));
	await picture('02-webhook');
	await close();
	if (news) {
		await page.goto(news.json.url);
		check('its link leads to the approvals', await shows(page.getByRole('heading', { name: 'Approvals', level: 1 })), news.json.url);
		check('the request stands there', await shows(page.locator('main').getByText('API_KEY')));
		await page.goto(`${base}/w/${workspace.slug}/alerts/channels`);
	}

	// Discord, until somebody deletes the webhook over there.
	await fill('Discord', '#deploys', 'https://discord.com/api/webhooks/123456/Token_abcdefgh');
	check('a Discord channel is added', await shows(details.getByRole('heading', { name: '#deploys' })));
	await test();
	const embed = await next('/api/webhooks/123456/Token_abcdefgh');
	check(
		'Discord gets one embed that mentions nobody',
		embed?.json.embeds?.length === 1 && embed.json.allowed_mentions?.parse?.length === 0,
		embed?.body
	);
	answers.set('/api/webhooks/123456/Token_abcdefgh', 404);
	await test();
	check('the panel says that the address is gone', await shows(details.getByText('This address no longer exists.')));
	check('the channel is failing', await shows(details.getByText('Failing', { exact: true })));
	await picture('03-gone');
	await details.getByLabel('Webhook URL').fill('https://discord.com/api/webhooks/123456/Token_ijklmnop');
	await details.getByRole('button', { name: 'Save' }).click();
	check('another address is taken', await shows(page.getByText('Address saved.')));
	check('and the error is gone', await details.getByText('This address no longer exists.').waitFor({ state: 'detached' }).then(() => true, () => false));
	await test();
	check('the next one arrives there', await next('/api/webhooks/123456/Token_ijklmnop'));
	check('the channel is active', await shows(details.getByText('Active', { exact: true })));
	await close();

	await fill('Slack', '', 'https://receiver.test/services/T0/B0/abcdefgh');
	check('a Slack channel without a name has one', await shows(details.getByRole('heading', { name: 'Slack' })));
	await test();
	const slack = await next('/services/T0/B0/abcdefgh');
	check('Slack gets a text', typeof slack?.json.text === 'string' && slack.json.text.includes('Acme'), slack?.body);

	// What must not be called is said where it was typed.
	await close();
	await fill('Webhook', '', 'https://10.0.0.1/hook');
	const field = dialog.getByLabel('Webhook URL');
	await page.waitForTimeout(1500);
	check('a private address is refused beside the field', (await field.getAttribute('aria-invalid')) === 'true', await dialog.textContent());
	await picture('04-private');
	await dialog.getByRole('button', { name: 'Cancel' }).click();
	check('three channels came', (await rows.count()) === before + 3, await rows.allTextContents());
	await picture('05-channels');

	// Turned off, it hears nothing. Removed, it is gone.
	await rows.filter({ hasText: 'Status page' }).getByRole('link').click();
	await details.getByRole('switch', { name: 'Send alerts here' }).click();
	await page.waitForTimeout(500);
	const more = await ask('OTHER_KEY');
	check('the agent asks again', more.status === 202, more);
	check('a channel that is turned off hears nothing', !(await next('/status?key=0123456789abcdef', 8)));
	await details.getByRole('button', { name: 'Remove' }).click();
	await page.getByRole('alertdialog').getByRole('button', { name: 'Remove' }).click();
	check('it is removed', await shows(page.getByText('Channel removed.')));
	await page.waitForTimeout(500);
	check('two are left', (await rows.count()) === before + 2, await rows.allTextContents());

	// The rule about the server's disk, for the person who runs the server.
	await page.goto(`${base}/w/${workspace.slug}/alerts/rules`);
	const disk = page.getByLabel('Used disk, in percent');
	check('the rule about the disk is there', await shows(disk));
	check('it begins at 85 %', (await disk.inputValue()) === '85', await disk.inputValue());
	await disk.fill('90');
	await page.getByRole('button', { name: 'Save' }).click();
	check('another number is saved', await shows(page.getByText('Rule saved.')));
	await page.reload();
	await disk.waitFor();
	check('and stays', (await disk.inputValue()) === '90', await disk.inputValue());
	await picture('06-rules');

	// Nobody can read an address or a key anywhere but where it was typed or shown.
	const said = readFileSync(process.env.LOG, 'utf8') + JSON.stringify((await call('GET', `/v1/workspaces/${workspace.id}/alert-channels`)).body);
	const audit = JSON.stringify((await call('GET', `/v1/workspaces/${workspace.id}/audit`)).body ?? {});
	for (const hidden of ['0123456789abcdef', 'Token_abcdefgh', 'Token_ijklmnop', first.slice(6), second.slice(6)])
		check(`"${hidden.slice(0, 4)}…" stands in no log, no answer and no audit event`, !said.includes(hidden) && !audit.includes(hidden));
}

try {
	await run();
} catch (error) {
	check('every step can be done', false, String(error.message).split('\n').slice(0, 6).join(' '));
	await picture('99-stopped');
}
check('no error in the browser and no 5xx', errors.length === 0, [...new Set(errors)]);
writeFileSync(join(dir, 'result.json'), JSON.stringify({ ok: results.every((r) => r.ok), results }, null, 2));
await browser.close();
const wrong = results.filter((r) => !r.ok).length;
console.log(`${results.length - wrong} of ${results.length} as they should be`);
process.exit(wrong ? 1 : 0);
