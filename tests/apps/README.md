# Every app of the catalogue, on a server

The workflow `apps` (`.github/workflows/apps.yml`, run by hand) installs Oxarium on fresh virtual machines, as the gate
`one-server` does (`tests/one-server/README.md`), and then the apps of [oxarium/apps](https://github.com/oxarium/apps) on
them, through the console's own API. It needs release dry runs of the components with the app store in them.

With `catalogue` a run installs from the catalogue of a branch of oxarium/apps, which is made in the run as the
repository's own workflow makes it, and `apps` names some of its apps, or with `new` those that are not published yet:

```sh
gh workflow run apps.yml -R oxarium/oxarium --ref <branch> -f catalogue=<branch of oxarium/apps> -f apps=new \
  -f machines=10 -f together=false -f backend_run=… -f node_run=… -f router_run=… -f http_router_run=… -f dashboard_run=…
```

For each app of the newest published catalogue, or of that branch, one after the other on a machine with 4 GB (12 GB for
those that take more than 2.4 GB):

1. The check of the install has no error, and only the questions that have no default are answered.
2. The click. The seconds count until the app's page answers through the server's HTTPS edge, the images loaded from
   their registries included. A page that asks for a password is a page that answers.
3. The app is installed over itself: new containers on the same disks and the same database. Its page answers again.
   Audiobookshelf gets a file of 300 MB before that, sent as its first visitor sends one: it has to lie on the disk as it
   was sent, and no program on the way may keep it in its memory.
   Apps that one of the files `signin*.py` knows are signed in to before and after that, with what the store shows, as a
   person does it: nothing opens without it, and what was written before is there afterwards. What is wrong there stands in
   the app's line and fails nothing, because it can be a mistake of the checker too: somebody looks at it.
4. Within a minute there are 20 seconds in which nothing of it stops or starts again, and the kernel has ended nothing
   because there was no memory. Then the memory of its containers is counted as Docker counts it.
5. The project is deleted, and the next app waits until the memory is there.
6. After the last one the containers of all of them are gone, and once the day is over in which they could be taken back, their
   disks and databases: nothing on the machine has one of their ids in its name, and their addresses answer nobody.

The summary has one line for each app, those that failed first, with what the page calls itself. An app of the branch that the
rules refuse, or whose image is not there, has its line too, and the last lines of a failed app's services are below the table.

On one more machine, with 2 GB, first the store in Chrome (`store.mjs`):

- It shows every app of the catalogue, with its logo.
- WordPress answers within 90 seconds of the click on "Install", with nothing typed.
- A `docker-compose.yml` with two services is pasted, installed, and changed where it runs.
- Both are deleted.

Then, all at the same time (`together`):

- An update to an image that takes more than half a minute to load: the page answers until the new version starts, and is
  away no longer than with an image that is there at once.
- While an app's image is loading, every connection to its registry is cut and refused for four seconds. The app is there
  all the same: the agent asks for the image once more.
- WordPress's first page is filled in as a person does it, and what was written is there after an update.
- Five apps share one Postgres.
- The `docker-compose.yml` of WordPress's page on Docker Hub runs as it is pasted.
- After a restart of the machine all of them are back, with their content.
- containerd rests beside all of them, and it stays down for two minutes while the health of one more app is looked at every
  30 seconds (`rests.py`).

On another one with 2 GB, when it is asked for (`backups`), backups of an app's disks, or with `database` of its disks and
its database on the shared Postgres, while the server is nearly full (`backups.py`). The app holds 1.2 GiB of memory and has 200,000 files, and somebody looks at its page ten times a second:

- A first backup, a check of it beside the next backup, a night in which one file has changed, and a restore. The kernel ends
  nobody for memory, every visit has an answer (but for the moment in which the app starts with the disks that came back), and in
  the usual night the app stands still for less than four seconds. 0.1.0 takes 1.2, with a database 2.5; the aim is one.
- Then the app takes nearly all that is left for apps: since 0.2.0 the server keeps a part for itself, and a backup uses that
  one. When the kernel has to end something now, it is the backup, and the next one goes well without a hand. The agent may end
  the app that has taken it all, and nobody else; it is there again within five minutes then, and visits that had no answer
  meanwhile are said and do not count.
- In none of all this the server stands still: that is when some program waits for memory more than half of the time, because
  the kernel takes the pages of the programs that run and they read them from the disk again. The agent has twenty seconds
  to see it and to end it.
- At last a backup is ended in the middle. The next one deletes what nobody needs of it in the server's storage, as it deletes
  the backups that are too old. It is red when a service says in its journal that something old could not be deleted.
- After that the app takes more and more, three times, until the server cannot start one more program. Either the kernel or the
  agent has to end it: it is there again within five minutes (up to twenty in 0.1.0 and 0.1.1), and a second app beside it is
  still the same process. So is everything else that runs there. The table says for how long nobody reached the first one.
  Then it does so once more, beside a backup of its disk. With `memory` the server does only this, six times and once beside
  a backup, up to the first time that something is wrong.
- Last of all, with a database too, a program beside Oxarium takes what the app leaves, also what the server keeps for itself.
  Nobody is at a limit then. The agent has to see that the server stands still and to end that app, and nobody else.
  The console is asked once a second meanwhile (`/readyz`, which needs its database): the report has the longest time without an answer.

On another one with 2 GB, when it is asked for (`git`), projects come from their Git repositories (`from_git.py`). At first the
server's names are in no DNS, and its certificate is one that nobody else knows, as on many a server at home:

- A public repository with a Next.js app: from its address to its page within five minutes, with nothing else to fill in.
- A private one in the server's own Forgejo, which comes from the store. Its owner gives the address and a token that may only read,
  and the page is there within five minutes. The data of its code (`notes/`) lies in a file of SQLite, so the server has made a disk
  for it. Nobody is asked about the compose file beside it, which is for developing. Then Forgejo gets one address to call, and a push
  is live, with the data.
- A push that cannot be built says why, and what is live stays. One that is built and does not start says how it ended, or on which
  port nothing listens, and what was live comes back. A push to another branch starts nothing, and neither does somebody without the
  secret. Neither the token nor the secret stands in a log, or open in the console's database.
- The `oxarium.toml` of a branch counts for the preview of that branch, and production is built and started as before.
- A repository with three apps (`several/`) and no word about them: the deployment says what there is. Two are chosen and answer, the
  third follows, a program without visitors, and a push that changes what all of them share builds them all. One is deleted while it runs:
  its address leads nowhere, nothing of it is left on the machine, and the next push builds the other two.
- The project goes back to a backup of its disk. After a restart of the machine it is there with its data, and the next push is live.
  Nothing is left of it once it is deleted.

On two others the repositories have a compose file that builds its services:

- With 2 GB (`git compose`) Docker's voting app in Chrome (`compose.mjs`), as it lies on GitHub: its address is typed in, everything in
  its file runs after one press, and a vote on one of its pages comes to the other, through programs in Python, .NET and Node.js, its
  Redis and its database. A build has 784 MiB there at first: one that needs 900 (`large-build`) begins once more by itself with all
  that is free, and is live. Then somebody signs in to FastAPI's template, which comes from its public address.
- With 4 GB (`git template`) FastAPI's full-stack template in the server's own Forgejo (`from_compose.py`), as it was in December 2026: its
  compose file is one of the answers, the passwords that stand in the repository open nothing, its first account signs in, and a push
  is live, with its data. A push that no server allows says all of its reasons within ten seconds, and one with a new name waits for
  the value; what is live stays meanwhile. The version before comes back without a build. After a restart of the machine it is there,
  and nothing is left of it once it is deleted.

A machine with 1 GB says that it is too small to build, before anybody has prepared a repository for it.

```sh
gh workflow run apps.yml -R oxarium/oxarium --ref <branch> -f apps=- -f together=false -f git=true \
  -f backend_run=… -f node_run=… -f router_run=… -f http_router_run=… -f dashboard_run=…
```

On others, when it is asked for (`frameworks`), projects of the usual frameworks come from their Git repositories, each with a Postgres
of its own (`frameworks.py`). Each is made anew with its framework's own create command (`frameworks.sh`), so that it is what people have
today: Laravel, Symfony, Django, Flask, Next.js with Prisma and with Drizzle, FastAPI, Sequelize, TypeORM, Go, Rails, Rust and Strapi.

- Its tables are made by a command before the release, or by the app itself at its start, as it is usual there. Its page writes to them and
  reads from them, and all of them belong to the same owner.
- A second version is deployed while four people look at that page. Each of their visits has its page.
- After a restart the page is there again.
- Nobody sets a size: a version that runs out of memory gets more by itself, and the results say how much its service has then. One of
  them is ready before it has loaded what it keeps in memory, and gets more while it serves.

```sh
gh workflow run apps.yml -R oxarium/oxarium --ref <branch> -f apps=- -f together=false -f frameworks=all \
  -f backend_run=… -f node_run=… -f router_run=… -f http_router_run=… -f dashboard_run=…
```

On another one, when it is asked for (`size`), its owner makes the server larger, and then as small as before, as providers do it: the
machine is shut down, and started with other hardware (`server_size.py`).

- With 1 GB an app with a database runs. An app whose file says that its three containers need 512 MiB each is refused, and the
  console says that the server is too small to build.
- With 4 GB, more processors and a larger disk the console knows all of it within a minute. The Postgres that the apps share may have
  half of the larger server, the app that was refused is there, and a project from Git is built with two fifths of the memory.
- With 1 GB again everything goes on in the same containers, though they count more than the server has. The next versions of all three
  run, each in the place of the one before. The large app is refused as a new one, and nothing is built.

```sh
gh workflow run apps.yml -R oxarium/oxarium --ref <branch> -f apps=- -f together=false -f size=true \
  -f backend_run=… -f node_run=… -f router_run=… -f http_router_run=… -f dashboard_run=…
```

On others, when it is asked for (`building`, with the memory of each), a project is built from Git beside two apps that have
visitors (`building.py`): WordPress twice a second, a small app ten times, and the console once. A Next.js app is deployed from
its repository, five commits one after the other; the first build loads everything:

- Everybody gets an answer, and the kernel ends nobody for memory but the build itself.
- The table says how long the visitors waited with and without a build, what the build took of the memory and of the processors,
  and what was left to the server. The aim is that 95 of 100 visitors wait no more than a tenth longer beside a build. That
  does not count here, because these machines have neighbours of their own.

```sh
gh workflow run apps.yml -R oxarium/oxarium --ref <branch> -f apps=- -f together=false -f building="2048 4096" \
  -f backend_run=… -f node_run=… -f router_run=… -f http_router_run=… -f dashboard_run=…
```

On another one with 4 GB, when it is asked for (`addons`), everything of the catalogue that can be added to a project: Redis, MySQL and
the others with `gives` in their `oxarium.json` (`addons.py`). A project has code of its own there (`client/`), which keeps a word in
each of them with the libraries that people use, and knows them by the variables that they give:

- Each of them alone: added while the project's code runs on, and used after its next start. The word is there after an update, after
  each question with a choice got another answer, and after it was taken away and brought back; the project's code finds it each
  time without a start of its own. Redis runs within 15 seconds of the click. No password stands in a log. The table says how much
  memory each takes, and what its settings say.
- Redis and MySQL beside the code of one project, which has names of its own for them (`CACHE_HOST`, `DATABASE_URL`), in a preview too:
  a deployment, a restart and a rollback leave them alone. A preview has its own, which are empty and gone with it, and reaches those
  of production not even by their addresses. MySQL goes back to a backup.
- After a restart of the machine both are back with what was written. Of those that were taken away nothing is left once their day is
  over, and of the others once their project is deleted.

```sh
gh workflow run apps.yml -R oxarium/oxarium --ref <branch> -f catalogue=<branch of oxarium/apps> -f apps=- -f together=false \
  -f addons=true -f backend_run=… -f node_run=… -f router_run=… -f http_router_run=… -f dashboard_run=…
```

On others, when it is asked for (`sandboxes`, with the memory of each), code that nobody has read runs in sandboxes (`sandboxes.py`): for a
project whose own code has the SDK (`sandbox-app/`), for somebody with `oxa`, and for an agent with its tools:

- A sandbox knows nothing of its project. The key of the project's code counts once an admin has switched it on, and no longer when it
  is switched off. A preview's code has a key of its own, sees only what it has made, and takes it along when it goes.
- The examples of the SDK's guide: files go in and out, a picture is one, something is installed first, a page is written, served and
  changed over several requests, and a visitor who goes away ends the command. A file of 100 MB goes there and back, and the console
  takes no more memory for it. A command that says nothing for 75 seconds has its answer.
- A port of one gets an address. Whoever has its link sees the page there, and whoever has its name only reads what is read at a name
  that nobody has. A page on Vite's development server changes while somebody looks at it. With 4 GB so does one on Next.js's, which
  answers for `localhost` only, and its form is taken.
- The words for how a command ends are those of the guide: too slow, too much memory, a full disk, no such program.
- With the internet a sandbox reaches the internet, and nothing of the server, its networks, the project or another sandbox. The list of
  what it is asked for comes from the server itself: every port that somebody listens on, at every address.
- `oxa sandbox run` takes a directory in, brings files back and ends with the command's own exit code. An agent sees the picture that
  came out.
- What runs in one goes on while the agent and the console start again. After a restart of the machine none is started again, and the next
  one runs. Nothing of any is left on the machine, in a log or in the console's database.

```sh
gh workflow run apps.yml -R oxarium/oxarium --ref <branch> -f apps=- -f together=false -f sandboxes="2048 4096" -f sdk=<branch> \
  -f cli_run=… -f backend_run=… -f node_run=… -f router_run=… -f http_router_run=… -f dashboard_run=…
```

On others, when it is asked for (`hungry`, with the memory of each), two apps take all the memory that they can get (`hungry.py`), while
somebody uses the console, somebody looks at a third app's page and somebody comes in over SSH, twice a second each:

- First both take it at the same time, then they leave hardly anything and stay there. Every visit has its answer within a
  second, and nobody ends for it but the two.
- With numbers behind the size (`2048:384:320:own:own`) it is done once for each, with so many MiB for the server itself, or with
  what the agent keeps for it (`own`), each on a machine that has just started. When nobody at all has an answer for a minute, that is
  said, the machine is reset, and no smaller number is tried. That is how the size of that part was found: it is said and does not count.

```sh
gh workflow run apps.yml -R oxarium/oxarium --ref <branch> -f apps=- -f together=false -f hungry="1024:own:own 2048:own:own" \
  -f backend_run=… -f node_run=… -f router_run=… -f http_router_run=… -f dashboard_run=…
```

On others, when it is asked for (`realtime`, with the memory of each), an app's pages hear of things the moment they happen
(`realtime.py`). Three people are signed in to it, each in a browser of their own (`realtime.mjs`), with `supabase-js`:

- The examples of the guide (`docs/realtime.md`) run as they stand there: who types and who is there, rows only for who may read
  them, private channels, messages from the database, and one from a server.
- Private channels only: the public ones end and are refused, and the others go on.
- The agent and the console start again while two people talk, and nothing gets lost. The service itself is ended, and the pages are
  back by themselves.
- The database does not sleep while somebody is in a channel. It does after the last one has left, and the next one wakes it.
- 300 pages are open and quiet. The table says what each costs, how long a message and a row take to all of them, and how long the
  Data API's answers take beside them.
- After a restart of the machine rows and messages are told again.

```sh
gh workflow run apps.yml -R oxarium/oxarium --ref <branch> -f apps=- -f together=false -f realtime="1024 2048" \
  -f backend_run=… -f node_run=… -f router_run=… -f http_router_run=… -f dashboard_run=…
```

The last job puts all machines into one table. A failed app fails the run, and its machine keeps what the services wrote.
