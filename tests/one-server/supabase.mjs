// supabase-js in a page of the app, as a web app uses it: the page is on the app's address and the
// project's API on another, so the browser decides what may be called and which answers may be read.
// Everything else here calls the API without a browser, and no server knows what a browser refuses.
//
//   supabase.mjs STATE.json DIR
//   env: DOMAIN, BROWSER_DIR (where playwright-core and supabase-js are), SSH_KEY and MAIL_DIR (drive.py
//        reads the mailed codes on the machine)
// DIR gets result.json. Wrong is: a call that does not end as it should, or anything that the browser
// refused on the way (CORS).
import { execFileSync } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const { chromium } = createRequire(join(process.env.BROWSER_DIR, 'here.js'))('playwright-core');
const library = join(process.env.BROWSER_DIR, 'node_modules/@supabase/supabase-js/dist/umd/supabase.js');
const drive = join(dirname(fileURLToPath(import.meta.url)), 'drive.py');
const [stateFile, dir] = process.argv.slice(2);
const state = JSON.parse(readFileSync(stateFile, 'utf8'));
mkdirSync(dir, { recursive: true });

const browser = await chromium.launch({
	channel: 'chrome',
	args: [`--host-resolver-rules=MAP *.${process.env.DOMAIN} 127.0.0.1`]
});
// The certificates are checked elsewhere (real.sh): Chrome does not know their CA.
const page = await (await browser.newContext({ ignoreHTTPSErrors: true })).newPage();
const blocked = [];
page.on('console', (message) => {
	if (/CORS policy/.test(message.text())) blocked.push(message.text());
});

/** The app's page with supabase-js on it; a header of the app's own goes with every call. */
async function open() {
	await page.goto(`${state.app}/plain`, { timeout: 60_000 });
	await page.addScriptTag({ path: library });
	await page.evaluate(
		([url, key]) => {
			window.client = window.supabase.createClient(url, key, { global: { headers: { 'x-my-app': 'shop' } } });
		},
		[state.api_host, state.ref]
	);
}

/** `client.auth.<name>(...args)`: whether it left a session, the user it answered, or its error. */
const auth = (name, ...args) =>
	page.evaluate(
		async ([name, args]) => {
			const { data, error } = await window.client.auth[name](...args);
			return {
				session: Boolean(data?.session),
				user: data?.user && { email: data.user.email, said: data.user.user_metadata },
				identities: data?.identities?.length,
				error: error && { name: error.name, code: error.code ?? null, status: error.status ?? null, message: error.message }
			};
		},
		[name, args]
	);

/** The code of the mail that `ask` causes; it goes to the page and nowhere else. */
async function mailed(address, ask) {
	const since = Date.now() - 5000;
	const answer = await ask();
	if (answer.error) return { answer };
	for (let i = 0; i < 60; i++) {
		const code = execFileSync('python3', ['-I', '-B', drive, 'code', address, String(since)], { encoding: 'utf8' }).trim();
		if (code) return { answer, code };
		await page.waitForTimeout(1000);
	}
	throw new Error('no code was mailed within a minute');
}

const steps = [];
async function step(want, run, right) {
	let answer, ok;
	try {
		answer = await run();
		ok = Boolean(right(answer));
	} catch (error) {
		answer = String(error.message ?? error).split('\n')[0];
		ok = false;
	}
	steps.push({ want, ok, ...(ok ? {} : { answer }) });
	console.log(`${ok ? 'ok  ' : 'FAIL'} supabase-js in a page: ${want}${ok ? '' : `: ${JSON.stringify(answer).slice(0, 400)}`}`);
}

const run = randomBytes(4).toString('hex');
const [email, other] = [`browser-${run}@${process.env.DOMAIN}`, `code-${run}@${process.env.DOMAIN}`];
const [first, second] = [randomBytes(18).toString('base64url'), randomBytes(18).toString('base64url')];
const signedIn = (answer) => !answer.error && answer.session;

await open();
await step(
	'signUp, and the code of its mail confirms it',
	async () => {
		const { answer, code } = await mailed(email, () =>
			auth('signUp', { email, password: first, options: { data: { name: 'Ada' } } })
		);
		return code ? auth('verifyOtp', { email, token: code, type: 'signup' }) : answer;
	},
	signedIn
);
await step('getUser', () => auth('getUser'), (a) => a.user?.email === email && a.user.said.name === 'Ada');
await step(
	'updateUser changes what the app keeps about the person',
	() => auth('updateUser', { data: { plan: 'pro' } }),
	(a) => a.user?.said.plan === 'pro' && a.user.said.name === 'Ada'
);
await step('updateUser changes the password', () => auth('updateUser', { password: second }), (a) => a.user?.email === email);
await open();
await step('the page opened again is still signed in', () => auth('getUser'), (a) => a.user?.said.plan === 'pro');
await step('refreshSession', () => auth('refreshSession'), signedIn);
await step('getUserIdentities', () => auth('getUserIdentities'), (a) => a.identities === 1);
await step(
	'unlinkIdentity is refused by the server, in words (the only way in stays), and not by the browser',
	() =>
		page.evaluate(async () => {
			const { data } = await window.client.auth.getUserIdentities();
			const { error } = await window.client.auth.unlinkIdentity(data.identities[0]);
			return { error: error && { name: error.name, code: error.code ?? null, status: error.status ?? null } };
		}),
	(a) => a.error?.code && a.error.status >= 400 && a.error.status < 500
);
await step('signOut', () => auth('signOut'), (a) => !a.error);
await step('nobody is signed in afterwards', () => auth('getUser'), (a) => a.error?.name === 'AuthSessionMissingError');
await step(
	'signInWithPassword with the old password: the page reads why not',
	() => auth('signInWithPassword', { email, password: first }),
	(a) => a.error?.code === 'invalid_credentials' && a.error.status === 400
);
await step('signInWithPassword with the new one', () => auth('signInWithPassword', { email, password: second }), signedIn);
await step("signOut({ scope: 'global' })", () => auth('signOut', { scope: 'global' }), (a) => !a.error);
await step(
	'signInWithOtp, and the mailed code signs a new person in',
	async () => {
		const { answer, code } = await mailed(other, () => auth('signInWithOtp', { email: other }));
		return code ? auth('verifyOtp', { email: other, token: code, type: 'email' }) : answer;
	},
	(a) => signedIn(a) && a.user?.email === other
);
await step('the browser refused nothing', async () => [...new Set(blocked)], (a) => a.length === 0);

await browser.close();
writeFileSync(join(dir, 'result.json'), JSON.stringify({ ok: steps.every((s) => s.ok), steps }, null, '\t'));
process.exit(steps.every((s) => s.ok) ? 0 : 1);
