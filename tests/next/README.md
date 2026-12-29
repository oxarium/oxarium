# All parts of one version together

The other gates look at one thing each. This one takes the parts of a version as they will be published, lets the installer
bring them to a server that somebody uses, and looks at what changes for the people on it. The workflow `next`
(`.github/workflows/next.yml`) runs it on virtual machines of its own (`tests/one-server/vm.sh`).

**Which parts** is the one line in [`parts`](parts): the run ids of the release dry runs, the published releases that a server
may come from (`from`, the first one goes the whole way), and the version that the build calls itself. Another set is another line:

    tests/next/start.sh ci/next-gate                          every gate for these parts, what matters most first
    tests/next/start.sh ci/next-gate upgrade recover          only these
    PARTS="backend=… from=0.1.0-rc.4.1 version=…" tests/next/start.sh ci/next-gate upgrade
    PARTS="published=0.1.1 from=0.1.0,0.1.0-rc.4.4" tests/next/start.sh ci/next-gate      a version that is out

A router or an `oxa` that keeps the release it had, by a line of `release/components/<version>`, is that published one in every
gate that knows the version (`tests/one-server/parts.sh`), whatever run the line here names.

## An upgrade under visitors (`upgrade.sh`, `upgrade.py`, `pages.mjs`)

A published release is installed by the line of its page, with a site that writes into its database. From then on:

- a visitor asks for every page in turn, four times a second on new connections and four times on kept ones, while the installer
  works and until the agent has replaced what it replaces. No request may go wrong;
- the installer ends well and warns of nothing: a step that it can do without is a warning when it does not work;
- containerd is started once at the most, and the site and its database are the same processes as before. So is a router whose
  image both releases name: its end would cut every connection to a database, and an app that asks for a pooled one gets an error;
- the owner stays signed in, and what is in the database is the same;
- a walk through the console in Chrome, by its links. An answer of 500 is always wrong, a refused call or a mistake of the page
  when the walk before did not have it. Of the store's apps each walk opens every fourth, and the next walk others: a page has the
  app's images looked up, and nobody may have all of them looked up in two minutes.

Then two apps from the store, one on the shared Postgres and one with a disk, and a restart. The first release goes further:
these apps are on the server before the upgrade (after it, if that release has no store), and the visitor asks for their pages
too. Then `oxarium-install rollback` with the same questions, and the same command once more to come forward, after which both
apps are installed over themselves. Before the way back the new release makes a project with a database and a sandbox, and adds
Redis to the site. The older agent may refuse the settings of none, its console deletes that project, and no sandbox runs on
under an agent that does not know them. A token that may run sandboxes and the setting for all of them are there too: the older
console opens its tokens and its settings all the same. After the way forward the site's code finds its Redis again without a
new start. Memory at rest and the speed of a page are measured on the same machine before and after each way. More than 3 MiB or
5 % worse stands in bold; it makes nothing red.

A server of a release before 0.1.0-rc.4 has no database without a bucket. `start.sh` gives those releases to the gate `recover`.

## A newer release, and one click (`new-version.sh`, `new-version.mjs`, `latest.py`)

The newest release in `from` becomes this build by its command, with the site and two apps of the store on the server. From then
on the console asks a test's own address for the newest release (`latest.py`) and finds two, one after the other: this build
under the next number, and one whose console never answers. For both the visitor asks all the time, as above, and

- the owner reads of it in a project, follows the line to the installation's page, and presses the button once in Chrome;
- the page says all the time that the upgrade runs. The first time it loads itself again and shows the new release. The second time
  the server goes back by itself, and the page says that it did not work, and why;
- the page calls no good backup a failed one, though the one before each upgrade is a file on the server and in no bucket;
- the program that runs is the right release's, the unit's journal has the installer's words, and the audit log who asked;
- the console asked once, and its question holds neither the version nor a name of the server.

At the end `uninstall` takes the platform away, and what waits for the click with it.

## "That was not me" (`not_me.py`)

On the same server, between the upgrade and the first click. Three people sign in to two apps of one workspace before the upgrade
and are still there after it. One of them gets a new password from somebody else, and an authenticator app; the button in the
first of the two mails is tried as the world tries it. Where the release from before has the button too, its mail is pressed as
well, on this build:

- the link is the same in both parts of the mail. Fifty `GET` and ten `HEAD` from another address, a form from another site, an
  altered link and one brought to another app change nothing;
- one press ends the passwords and sessions at both apps. The Data API gives nothing for the token of before within ten seconds,
  though it has not expired; a mailed code leads back, and the authenticator app has stayed;
- another visitor of both apps notices nothing; the console and the audit log say what happened, and no link stands in a journal;
- made-up links make the address wait that they come from, and no other;
- the workspace's database goes back to a moment before the upgrade: the password that the press had ended signs in again, and the
  button works there too.

The backend's own tests know the rules (`tests/not_me.rs`), and Chrome looks at the page in `tests/one-server/hosted.mjs`.

## An app that closes after each answer (`visited.py`)

Beside those steps, on the same server: an app with Python's own server, which sleeps after a minute without a visitor and has its
health asked for every ten seconds. With a visit every ten seconds it is never put to sleep in five minutes; without one it sleeps,
and wakes for the next. Its connections are open for milliseconds, so the agent has to know who has just gone.

## How fast it answers beside the release before (`numbers.sh`)

On a machine with 1 GB and on one with 2 GB the installer goes from the published release to this build and back, five times. Each
time the clients of `tests/one-server/speed.py` ask as fast as they get answers, 10, 60 and 600 of them: one row through the Postgres
router, a call of the API with a token, who a signed-in person is, and the console's page. The table has both, from the same
processor. A server with 1 GB has room for a little fewer than 600 connections to databases, so there it is 10 and 60 of those. The
one with 2 GB also opens a connection of its own for every request and renews sessions: every row of the table in
`docs/benchmarks.md`, from one run.

## Commands in containers, and alerts (`commands.sh`, `commands.py`, `hook.py`)

With the released `oxa` against a fresh server: the command's own exit code, `--json`, 100 MB through `oxa exec -- cat` with their
checksum, a terminal with Ctrl-C and a new window size, a fifth one at the same time, a quiet one of ten minutes; on production the
call with an approval that only a person can give; `services_exec` of `oxa mcp`; a password set with an app's own tool. Then the
same with two processes of the console behind one address, where the agent reaches the one and the person the other.

A service that crashes tells a webhook once that it does, and its repair once, both signed. At the end the server is searched for
what was typed and for the values of variables: neither its journal nor its database nor its files have them.
