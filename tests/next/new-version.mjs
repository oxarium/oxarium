// An operator hears of a newer release in a project and installs it with one click (new-version.sh). The page waits where
// it is, and shows the new release by itself; or it says that this did not work, and why.
//
//   new-version.mjs STATE.json OUT.json DIR NEWEST works|fails RUNNING
//
// env: DOMAIN, CONSOLE, EDGE (the address that every name of the server leads to), BROWSER_DIR (where playwright-core is)
// OUT.json gets what was seen, DIR a picture of each moment. Exit 1 when something was not as it should be.
import { createHmac } from 'node:crypto';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { join } from 'node:path';

const { chromium } = createRequire(join(process.env.BROWSER_DIR, 'here.js'))('playwright-core');
const [statePath, out, dir, newest, ending, running] = process.argv.slice(2);
const works = ending === 'works';
const state = JSON.parse(readFileSync(statePath, 'utf8'));
const base = `https://${process.env.CONSOLE || `console.${process.env.DOMAIN}`}`;
// The console looks 40 seconds after its start whether it is time to ask, and then every five minutes.
const HEARD_MS = 6 * 60_000;
// The installer waits two minutes for a release that does not answer, and then for the one before it.
const ENDS_MS = 8 * 60_000;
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
const page = await context.newPage();
const errors = [];
let loads = 0;
page.on('pageerror', (error) => errors.push(`uncaught: ${error.message}`.slice(0, 300)));
page.on('load', () => loads++);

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

const seen = { release: newest, over: running };
let pictures = 0;
const picture = (name) =>
	page.screenshot({ path: join(dir, `${++pictures}-${name}.jpg`), type: 'jpeg', quality: 80 }).catch(() => {});
const need = (right, what) => {
	if (!right) throw new Error(what);
};
const text = async (what) => (await what.innerText({ timeout: 5000 })).replace(/\s+/g, ' ').trim();
const seconds = (since) => Math.round((Date.now() - since) / 1000);

const card = page.getByTestId('release');
const news = page.getByTestId('release-news');

/** In the project, where the owner looks anyway; it leads to the page of the installation. */
async function hears() {
	await page.goto(base);
	await page.waitForURL(/\/w\/[^/]+/, { timeout: 60_000 });
	const workspace = /^\/w\/([^/]+)/.exec(new URL(page.url()).pathname)[1];
	const line = page.getByTestId('today-release');
	const began = Date.now();
	for (;;) {
		await page.goto(`${base}/w/${workspace}/p/${state.project}`);
		if (await line.waitFor({ timeout: 8000 }).then(() => true, () => false)) break;
		need(Date.now() - began < HEARD_MS, `after ${seconds(began)} s no word of a newer release in the project`);
	}
	seen.line = await text(line);
	need(seen.line.includes(`Oxarium ${newest} is out`), `the line says: ${seen.line}`);
	await picture('project');
	await line.getByRole('link').first().click();
	await page.waitForURL(/\/servers\/installation$/, { timeout: 20_000 });
	await news.waitFor({ timeout: 20_000 });
	need((await text(card)).startsWith(running), `the card says: ${await text(card)}`);
	need((await text(news)).includes(`${newest} is out`), `the news say: ${await text(news)}`);
	const notes = await news.getByRole('link').first().getAttribute('href');
	need(notes?.endsWith(`/releases/tag/v${newest}`), `what is new stands at ${notes}`);
	await picture('newer');
}

/** The click. A sign-in of more than ten minutes ago is asked for once more. */
async function clicks() {
	const said = news.getByText(`Upgrading to ${newest}…`);
	const dialog = page.getByRole('dialog', { name: "Confirm it's you" });
	await news.getByRole('button', { name: 'Upgrade', exact: true }).click();
	await said.or(dialog).first().waitFor({ timeout: 15_000 });
	seen.asked_again = await dialog.isVisible();
	if (seen.asked_again) {
		await picture('confirm');
		// A code is taken once: the next one, at the start of its 30 seconds.
		await page.waitForTimeout(30_000 - (Date.now() % 30_000) + 1000);
		await dialog.getByLabel('Authenticator code or recovery code').fill(totp(state.totp_secret));
		await dialog.getByRole('button', { name: 'Confirm', exact: true }).click();
		await said.waitFor({ timeout: 15_000 });
	}
	need((await news.getByRole('button').count()) === 0, 'there is a button while it runs');
	await picture('running');
	return Date.now();
}

/** What the page says until it is over, each thing once. Nobody touches it. */
async function waits(since, over) {
	const words = [];
	let looked = 0;
	while (!(await over())) {
		need(Date.now() - since < ENDS_MS, `after ${seconds(since)} s it still says: ${words.at(-1)}`);
		// While the page loads itself again there is nothing to read.
		const now = await news.innerText({ timeout: 1000 }).then((t) => t.replace(/\s+/g, ' ').trim(), () => '');
		if (now && words.at(-1) !== now) words.push(now);
		if (++looked === 60) await picture('still-running');
		await page.waitForTimeout(500);
	}
	seen.said_meanwhile = words;
	const other = words.filter((w) => !w.includes(`Upgrading to ${newest}…`) && !(!works && w.includes('did not work')));
	need(other.length === 0, `meanwhile it says: ${other.join(' / ')}`);
}

/** The backup before each upgrade is a file on the server and in no bucket: a good one all the same. */
async function backups() {
	const rows = page.getByTestId('backup-attempt');
	await rows.first().waitFor({ timeout: 20_000 });
	const said = (await rows.allInnerTexts()).map((row) => row.replace(/\s+/g, ' ').trim());
	seen.backups = said.length;
	const failed = said.filter((row) => row.includes('Failed'));
	need(failed.length === 0, `${failed.length} of ${said.length} backups are said to have failed: ${failed.join(' / ')}`);
}

try {
	await hears();
	const before = loads;
	const since = await clicks();
	if (works) {
		await waits(since, async () => loads > before && (await card.count()) > 0);
		seen.back_after_s = seconds(since);
		await card.getByText('Up to date').waitFor({ timeout: 20_000 });
		need((await text(card)).startsWith(newest), `the card says: ${await text(card)}`);
		need((await news.count()) === 0, 'there are news all the same');
	} else {
		const wrong = news.getByText(`The upgrade to ${newest} did not work`);
		await waits(since, () => wrong.isVisible());
		seen.told_after_s = seconds(since);
		seen.why = await text(news.locator('code'));
		need(seen.why.includes(`upgrade to ${newest} failed; ${running} runs again`), `the reason it gives: ${seen.why}`);
		need((await text(card)).startsWith(running), `the card says: ${await text(card)}`);
		need(await news.getByRole('button', { name: 'Try again', exact: true }).isVisible(), 'nothing to try again with');
	}
	await backups();
	seen.loaded_itself = loads - before;
	need(seen.loaded_itself === (works ? 1 : 0), `the page loaded itself ${seen.loaded_itself} times`);
	need(errors.length === 0, errors.join('; '));
} catch (error) {
	seen.wrong = [String(error.message ?? error).split('\n')[0], ...errors].join('; ').slice(0, 900);
	process.exitCode = 1;
}
await picture(seen.wrong ? 'wrong' : works ? 'new' : 'failed');
writeFileSync(out, JSON.stringify(seen, null, '\t'));
console.log(JSON.stringify(seen));
await browser.close();
