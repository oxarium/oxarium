# Redis, MySQL and others for a project

Your app needs Redis or MySQL beside it? Open the project, then **Compute**, **Services**, and pick one under **Add-ons**. You see which variables
it gives and how much memory it takes. Press **Add**: Oxarium loads the image, makes the passwords and starts it, and your services find it through a
variable such as `REDIS_URL`.

| | Gives your services |
| --- | --- |
| Redis, Valkey | `REDIS_URL` |
| MySQL, MariaDB | `MYSQL_URL`, and `MYSQL_HOST`, `_PORT`, `_DATABASE`, `_USER`, `_PASSWORD` |
| MongoDB | `MONGODB_URI` |
| RabbitMQ | `RABBITMQ_URL` |
| ClickHouse | `CLICKHOUSE_URL` |
| Qdrant | `QDRANT_URL`, `QDRANT_API_KEY` |
| Meilisearch | `MEILISEARCH_HOST`, `MEILISEARCH_KEY` |

Postgres is not in the list, because every environment can have [a database of its own](usage.md#first-steps) with `DATABASE_URL`.

## When your app sees it

Adding one restarts nothing. Your services get the variables when they start the next time: with the next deployment, or at once with
**Restart to apply**. Until then they run on as they are.

The variables belong to the add-on. They stand among the project's own as **From add-ons**, and nobody can write them by hand.

Only the services of the same environment reach it. It has no port on the internet, and no other project finds it.

## The names that your code has for it

Your code reads `CACHE_HOST` and `CACHE_PASSWORD`, or `DB_HOST` like Laravel? The add-on gives those too. When Oxarium builds your code, it looks
up which names it has for Redis, MySQL and MongoDB. An add-on has them when you add it, and you see them before. When the add-on was there first,
it gets them from the deployment that brings the code.

Oxarium does not guess. With two of a kind, or when a variable of yours already says where another server is, it leaves the names to you:

```sh
oxa addons add mysql --part DB_HOST=host --part DB_DATABASE=name --part DB_USERNAME=user --part DB_PASSWORD=password
```

A part is `host`, `port`, `user`, `password`, `name`, `url`, `direct_url`, or a word such as `type:mysql`, which the variable then says. MySQL can give
`DATABASE_URL` as well, as long as the environment has no Postgres of Oxarium's.

To rename a variable of the list above, use **Rename**.

## Your deployments leave it alone

An add-on has versions of its own. When you deploy, roll back or restart your code, its process keeps running. Changing one of its
settings, such as the memory of Redis, restarts the add-on and nothing else.

A newer version in the catalogue changes nothing by itself: the add-on's page shows **Update**. An update never brings another main version of a
database, so MySQL 8.4 stays 8.4.

## Previews

Each new preview gets the same add-ons with the same names, empty and with passwords of their own. Its first deployment waits until they run, five
minutes at most. They are gone with the preview. A test in a preview can never touch the data of production.

You don't need one in previews? Choose **None** under **Previews**, and set the variable for previews yourself.

An add-on that needs a secret from you, such as a licence key, is left out: previews never get a secret of production.

## Backups, and taking it back

Its disk is backed up each night and before each update, [as an app's](apps.md#backups). The add-ons of a preview are not backed up.

**Remove** takes the variables away at once and deletes the data after 24 hours. Until then **Recover** brings it back as it was, unless the
server was lost meanwhile.

## From a terminal

```sh
oxa apps --addons                             # what can be added
oxa addons add redis                          # with --check it only shows what it would create and give
oxa addons add redis --name cache --set MEMORY=1gb
oxa addons                                    # what this environment has
oxa addons set cache MEMORY=4gb               # restarts the add-on
oxa addons rename cache REDIS_URL=CACHE_URL
oxa addons rename cache --part CACHE_HOST=host
oxa addons backups cache                      # also: backup, restore, update
oxa addons remove cache                       # recover brings it back, for a day
oxa exec cache -- redis-cli info memory       # a command inside it
```

The variables of an add-on have its name in front when theirs are taken: a second Redis called `redis-2` gives `REDIS_2_REDIS_URL`.

## For agents

An agent finds the MCP tools `addons_list`, `addons_add` and `addons_update`. On production, what a token adds or changes waits for a person's
yes. No tool removes one, and no answer has its passwords: an admin can show them on the add-on's page.

## Good to know

- An environment can have 10 of them.
- An app from the store has none: its own file says what it consists of.
- Redis writes what it has to its disk. When `MEMORY` is full it refuses new data (`noeviction`), so that no job in a queue is lost. For a cache choose
  `allkeys-lru`: it forgets what was not used for the longest time.
- MongoDB needs a processor with AVX, which some small virtual servers do not have.
- It shares the memory of your server with everything else there. Before you add one you see what it takes and what is free.

## Add another one

The list is the public repository [oxarium/apps](https://github.com/oxarium/apps). An entry whose `oxarium.json` has `gives` can be added to a
project; the [rules](https://github.com/oxarium/apps/blob/main/CONTRIBUTING.md) say how.
