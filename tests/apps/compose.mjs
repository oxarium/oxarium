// Docker's voting app in Chrome, on the installed server (apps.sh): the address of its repository is typed in, everything in
// its docker-compose.yml is built and started with one press, and a vote on one of its pages comes to the other one. That
// goes through its three programs, in Python, .NET and Node.js, its Redis and its database. The repository knows nothing of
// Oxarium, and nothing of it is changed.
//
//   compose.mjs STATE.json OUT.jsonl DIR
//
// env: as chrome.mjs. Each step is a line of OUT.jsonl, as those of apps.py. DIR gets a picture of each screen.
import { join } from 'node:path';
import { base, owner, seconds } from './chrome.mjs';

const [statePath, out, dir] = process.argv.slice(2);
const ADDRESS = 'https://github.com/dockersamples/example-voting-app';
const ALL = 'vote, result, worker, redis, db';
const LIVE_S = 900; // from the press to both pages, the images of its Dockerfiles loaded

const { context, page, workspace, picture, call, step, end } = await owner(statePath, out, dir);
const build = (number) => page.getByRole('region', { name: new RegExp(`^Deployment #${number}\\b`) });
let project;

/** What became of its newest deployment, for whoever reads a red line. */
async function newest() {
	const { data } = await call('GET', `/v1/projects/${project}/environments`);
	const environment = data.find((one) => one.kind === 'production').id;
	const [deployment] = (await call('GET', `/v1/environments/${environment}/deployments?limit=1`)).data;
	return deployment;
}

let ok = await step('the voting app: its address, and what there is to run', async () => {
	await page.goto(`${base}/w/${workspace.slug}/projects`);
	await page.getByRole('button', { name: 'Create project' }).first().click();
	const dialog = page.getByRole('dialog', { name: 'Create project' });
	await dialog.getByLabel('Repository address').fill(ADDRESS);
	await dialog.getByRole('button', { name: 'Deploy', exact: true }).click();
	const began = Date.now();
	await page.waitForURL(/\/p\/[0-9a-f-]{36}$/, { timeout: 60_000 });
	project = page.url().slice(-36);
	const question = build(1).getByRole('group', { name: 'What should run?' });
	const everything = question.getByRole('radio', { name: /^Everything in docker-compose\.yml/ });
	// The first build on a server loads the builder itself.
	await everything.waitFor({ timeout: 300_000 }).catch(async () => {
		const { status, status_message, status_detail } = await newest();
		throw new Error(`nobody is asked what should run: ${status} ${status_message} ${status_detail}`);
	});
	const asked = seconds(began);
	await picture('01-what-should-run');
	const said = await question.innerText();
	if (!(await everything.isChecked()) || !said.includes(ALL)) throw new Error(`there is to choose from: ${said}`);
	const questions = build(1).getByTestId('file-questions');
	await questions.waitFor();
	if (await questions.getByRole('textbox').count()) throw new Error(`it asks for something: ${await questions.innerText()}`);
	return { asked_s: asked };
});

ok = ok && (await step('one press, and a vote on one of its pages is on the other', async () => {
	await build(1).getByRole('button', { name: 'Deploy', exact: true }).click();
	const pressed = Date.now();
	setTimeout(() => void picture('02-building'), 45_000);
	const card = page.getByTestId('app-card');
	const failed = page.getByRole('heading', { name: 'The install failed' }).or(build(2).getByRole('alert'));
	await card.or(failed).first().waitFor({ timeout: LIVE_S * 1000 });
	await picture('03-live');
	const { status, status_message, status_detail } = await newest();
	if (status !== 'ready') throw new Error(`it is ${status}: ${status_message} ${status_detail}`);
	const live = seconds(pressed);

	const app = await call('GET', `/v1/projects/${project}/app`);
	const at = Object.fromEntries(app.web.map((one) => [one.service_name, one.url]));
	const [vote, result] = [await context.newPage(), await context.newPage()];
	await result.goto(at.result);
	await result.getByText('No votes yet').waitFor({ timeout: 60_000 });
	await vote.goto(at.vote);
	await vote.getByRole('button', { name: 'Cats' }).click();
	const voted = Date.now();
	await result.getByText('1 vote', { exact: true }).waitFor({ timeout: 60_000 });
	await result.getByText('100.0%').waitFor();
	const counted = seconds(voted);
	const both = seconds(pressed);
	await vote.screenshot({ path: join(dir, '04-vote.jpg'), type: 'jpeg', quality: 75 });
	await result.screenshot({ path: join(dir, '05-result.jpg'), type: 'jpeg', quality: 75 });
	await Promise.all([vote.close(), result.close()]);
	return { live_s: live, vote_s: counted, open_s: both, file: app.file, pages: Object.keys(at) };
}));

if (project)
	await step('it is deleted, with what it kept', async () => {
		const { name } = await call('GET', `/v1/projects/${project}`);
		await call('DELETE', `/v1/projects/${project}`, { confirm_name: name });
	});

await end();
