# From a Git repository

Paste the address of a repository: your server builds it, starts it and gives it an address with HTTPS. It takes GitLab, Gitea, Forgejo,
Bitbucket, GitHub and a Git server of your own. You connect no account and need no Docker.

## The first deployment

**Create project**, **Git repository**, paste the address, **Deploy**. The project's page shows the build line by line, and then the app's address.

| Access | When |
| --- | --- |
| **Public** | Everybody can read the repository. |
| **Deploy key** | It is private. **Continue** shows a key made for it. Add that to the repository as a deploy key, reading is enough, and press **Deploy**. |
| **Token** | It is private, and its host has no deploy keys or no SSH. Any token that may read the repository. |

Variables can be pasted with it, as they stand in a `.env` file.

A project that is there already gets its repository in its **Settings**, under **Deploys**: **Connect a repository**.

## Deploy on push

In the project's **Settings**, under **Deploys**, press **Set up** next to **Deploy on push**. You get an address and a secret. Add a webhook for pushes
with these two to the repository:

| Host | Where | The secret goes into |
| --- | --- | --- |
| GitHub | Settings, Webhooks | Secret. Content type: `application/json` |
| GitLab | Settings, Webhooks | Secret token |
| Gitea, Forgejo | Settings, Webhooks, Add webhook | Secret |
| Bitbucket | Repository settings, Webhooks | Secret |

The production branch deploys production. The other branches get an environment of their own each if **Previews** is on.

Anything else that can send a request can do it too, a cron job for example:

```sh
curl -X POST -H "Authorization: Bearer $SECRET" "$ADDRESS"                        # the production branch
curl -X POST -H "Authorization: Bearer $SECRET" -d '{"ref":"staging"}' "$ADDRESS" # another one
```

The code always comes from the repository. Whoever gets hold of the secret can have a branch deployed again, and nothing else.

## What your server makes of it

No file of ours is needed in the repository. A `Dockerfile` is taken as it is, and the port is the one it `EXPOSE`s. One that lies beside an app and
copies from the top of the repository is built from there. Without one the files say what it is:

| | |
| --- | --- |
| Next.js, Nuxt, SvelteKit, Astro, React Router, TanStack Start, SolidStart, Angular | as a server, or as files where the project is set up for that |
| NestJS, AdonisJS, Strapi, Express, Fastify, Hono, Elysia | whatever `package.json` starts, with npm, pnpm, Yarn or Bun, also out of a workspace |
| React, Vue and Svelte with Vite, Create React App, Docusaurus, VitePress, Eleventy | built, then served as files |
| Laravel, Symfony, CakePHP, Yii, Slim, pages in PHP | Apache with PHP, the version and the extensions that `composer.json` asks for |
| Django, FastAPI, Flask, Streamlit, Gradio | with pip, uv, Poetry or Pipenv |
| Go, Rust | the program, also one of several |
| `index.html` | files |

What your project says itself comes first: a `start` script, a `Procfile`, or an [`oxarium.toml`](oxarium-toml.md) for other commands, another folder
or several services.

A project that is set up for Vercel, Netlify or Cloudflare (SvelteKit, Astro, React Router) is built as a server of its own here, without a change
in the repository. Code that uses what only Cloudflare has, KV or Durable Objects for example, stays there, and the build says so.

### Several apps in one repository

Your server looks one folder below the top too, and in the folders of `apps`, `packages` and `services`. When it finds more than one app, the project's
page asks which of them run: choose them and press **Deploy**. Each becomes a service with an address of its own, and every push builds them
all. A program that is called `worker`, `queue` or the like gets no address, because it has no visitors.

In the terminal `oxa deploy --from-git` asks the same, and `--app web --app docs` answers beforehand. A repository whose `oxarium.toml` lists its
services is not asked about.

## What it needs beside its code

Your server reads that from the code too.

- **Keys** that only have to be secret, Laravel's `APP_KEY` or a `JWT_SECRET`, are made once and stay.
- **A database.** A project that works with PostgreSQL gets one, and its address under the names that its code reads: `DATABASE_URL`, or `DB_HOST`,
  `DB_USER` and the like.
- **Its own address.** Code that asks for it as `APP_URL`, `NEXTAUTH_URL`, `NEXT_PUBLIC_SITE_URL` or the like gets it, while it is built and when it
  runs. With a domain of its own it is that one, from the next deployment on.
- **Migrations** run before each release: those of Laravel, Django, Prisma, Drizzle and others.
- **A disk.** A project that keeps its data in a file, SQLite for example, gets a [disk](disks.md) with its first deployment, and the file lies there.
- **Redis or MySQL** is one press on the project's page.
- **What only you know,** the key of a payment service for example, is asked for on the project's page. The names come from the code and its
  `.env.example`.

A variable that you have set is never changed.

An app sees its variables when it runs. A build sees those that end up in the browser anyway, such as `NEXT_PUBLIC_` and `VITE_`, and the ones with a tick
at **Available while building**. A build that ends for want of one says which, and the page offers to set it and build again.

Other files that an app writes beside its code are gone with the next deployment. Put their folder on a [disk](disks.md), or keep them in a bucket. Where your
server finds data in a file beside the code, the project's page says so and offers a disk.

## What your server needs

| Memory of the server | One build may use | Of 84 sample projects it builds |
| --- | --- | --- |
| 1 GB | nothing: it has no room for builds | none |
| 2 GB | 784 MB | 80. Not Angular with a server side, T3, Next.js in a Turborepo, Strapi |
| 4 GB | 1.5 GB | 83. Not Strapi |
| 8 GB | 3.1 GB | all |
| 16 GB | 6.2 GB | all, and large ones such as Umami, Linkwarden and Excalidraw |

A build that needs more ends, and says so. Build such a project somewhere else: in [GitHub Actions](usage.md#deploy-from-github-actions), or with
`oxa deploy` on your machine. Or [give the server more memory](install.md#a-larger-server): its builds have more from the next start on.

While it runs, a build also needs room on the disk: 1 to 3 GB for most projects, 8 GB for the largest that we tried. It never takes the part that your
databases need to go on writing. On a disk of 40 GB it begins while 5 GB are free; with less it waits ten minutes, and then says what is missing.

One build runs at a time, and your apps go first. They still feel it a little: on a server with two processors, a WordPress page that takes 100 ms
took 140 ms for the minute in which a Next.js site was built.

## When something does not work

- **The build fails.** The deployment says what the program that failed has said, a package that nobody has or a type that does not fit, and shows all of
  its output below. What is live stays live.
- **It is built, and does not start.** The deployment says how the app ended, or that nothing listens on its port, and shows what the app has printed.
  An app has to listen on `0.0.0.0`, not on `localhost`, and on the port in `$PORT`. When it listens on another one, the page names that one:
  **Use port 3000** sets it and starts again. `port` in `oxarium.toml` does the same.
- **The key is refused.** It has to be a deploy key of this repository, not of your account.
- **"Its key has changed."** Another server answered than the last time. When its owner has changed the key, press **Forget** next to **The Git server's
  key** and deploy again.
- **A push does nothing.** The line **Deploy on push** says when the last one arrived. If none did, the host's own list of deliveries says why.
- **Forgejo or Gitea in your own network does not call.** They call no private address until `ALLOWED_HOST_LIST` in the `[webhook]` part of their settings
  allows it.
- Not yet: pull requests of these hosts, Git LFS, submodules on another host, and a Git server on a private network.
