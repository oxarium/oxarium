# Moving from Supabase

`oxa import` copies the database and the users of a Supabase project into a preview here. You try the preview and read a report of what
came and what did not. Production changes only when an admin approves the switch. Supabase is only read, and your app keeps running there.

## What comes along

| | |
|---|---|
| **Database** | Tables with their rows, keys and indexes, views, enums, sequences, triggers, and functions in SQL and PL/pgSQL |
| **Row level security** | The policies, and what visitors may read and write. Only if the project's Data API is on |
| **Users** | With the same id, their password, their logins with Google, GitHub and the other providers that Oxarium has, their authenticator app and their passkeys |
| **Sessions** | Whoever is signed in stays signed in |
| **Extensions** | `vector`, `pg_trgm`, `citext`, `pgcrypto`, `pg_stat_statements` |

**Stays behind:** files in Storage, Edge Functions, Realtime, `pg_cron` jobs, partitioned and foreign tables, logins with SAML, and second steps
by phone.

The report names every table, policy, function and extension that did not come. It also says what came but needs a change, for example a
trigger on `auth.users`: accounts are not in your database here, and the webhook `user.created` does that job.

## Before you start

1. **Create a project** and leave its production database empty.
2. **Switch the Data API on** (**Database → Settings → Data API**) if your app calls `from()` or `rpc()` or has policies. Without it the policies
   stay behind.
3. **Switch on the sign-in** for your app's users: **Sign-in** in the workspace's sidebar, with the providers that they use.
4. **Get two things from Supabase:** the connection string, direct or of the session pooler, with `sslmode=require`; and the CA certificate, in the
   database settings under SSL.

## Try it

In the console it is **Settings → Imports** of the project. From a terminal:

```sh
oxa import supabase --ca-file supabase.crt    # asks for the connection string
oxa import status --wait
```

Open the preview, sign in as one of your users, and read the report. It waits 7 days for the switch. To try again, cancel the import
(`oxa import cancel`) and start a new one. Production is as it was, and the old preview stays until you delete it.

## Switch

1. **Add the callback addresses** that the report names at Google, GitHub and the others.
2. **Stop what writes to Supabase,** for example with a maintenance page. What is written there after the import has read it does not come.
3. **Ask for the switch** with **Ask for cutover** or `oxa import cutover`. Once an admin has approved it, everything is read from Supabase once
   more and written into production.
4. **Give your app the new URL and key, under the address that it has now.** Browsers keep a session for that address, so your users stay signed
   in. Add this where the app starts:

   ```js
   const { error } = await supabase.auth.getUser()
   if (error?.status === 403) await supabase.auth.refreshSession()
   ```

   A browser may hold a token of Supabase for up to an hour, and it opens nothing here.
5. **Pause the Supabase project, but do not empty it.** For up to 24 hours Oxarium asks there who has signed out in the meantime. `oxa import
   disconnect` ends that at once.

## From Vercel

```sh
oxa import vercel my-app                                       # variables, domains and build settings
oxa import supabase --vercel my-app --ca-file supabase.crt     # both in one import
```

Vercel does not give out the values of variables that are marked as sensitive; the report names them, and you set them by hand. Your DNS stays as it is: after
the switch each domain shows the records to set.

## What happens to the secrets

The connection string is kept encrypted, for 7 days at most and up to 24 hours longer while sessions move over. It never appears in a log, the
report or the audit log. The Vercel token is used while the import starts and is not stored. `oxa` takes neither as an argument, because other users of
your machine could see it: it asks, reads a pipe, or takes `OXA_SUPABASE_DATABASE_URL` and `OXA_VERCEL_TOKEN`.
