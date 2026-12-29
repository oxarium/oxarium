# Realtime: messages, who is there, and rows as they change

The page hears of something the moment it happens, without asking again. Code written with `supabase-js` stays as it is: `channel()`, `send()`,
`track()` and `postgres_changes`.

An admin switches it on for the project: **Database → Settings → Data API**, then **Realtime**.

```js
const room = oxarium.channel('room-1')

room
  .on('postgres_changes', { event: 'INSERT', schema: 'public', table: 'messages', filter: 'room=eq.1' }, ({ new: row }) => add(row))
  .on('broadcast', { event: 'typing' }, ({ payload }) => typing(payload.name))
  .on('presence', { event: 'sync' }, () => online(room.presenceState()))
  .subscribe((status) => {
    if (status === 'SUBSCRIBED') room.track({ name })
  })

room.send({ type: 'broadcast', event: 'typing', payload: { name } })
```

## Rows as they change

Say for each table that its changes are told: with **Realtime** beside the table in the console, or in a migration.

```sql
ALTER PUBLICATION supabase_realtime ADD TABLE messages;
```

- Somebody hears of a new or changed row only if they may read it. The table's policies decide, as they do for `from()`.
- The table needs a primary key.
- For a deleted row only its key is told, and everybody who listens to the table hears it.

## Private channels

Everybody who opens your app has the public key, and with it they can join any channel whose name they know. Make a channel private, and policies
say who may be in it: `SELECT` is for hearing, `INSERT` for sending. Here `members` is a table of yours whose own rows people may read:

```sql
CREATE POLICY "members hear" ON realtime.messages FOR SELECT TO authenticated
  USING ((SELECT realtime.topic()) IN (SELECT 'room-' || room FROM members WHERE person = (SELECT auth.uid())));
CREATE POLICY "members send" ON realtime.messages FOR INSERT TO authenticated
  WITH CHECK ((SELECT realtime.topic()) IN (SELECT 'room-' || room FROM members WHERE person = (SELECT auth.uid())));
```

```js
const room = oxarium.channel('room-1', { config: { private: true } })
```

**Private channels only**, below the switch, refuses all others.

## Messages from the database

A trigger tells a channel what happened, when the transaction is done:

```sql
CREATE FUNCTION tell_room() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
BEGIN
  PERFORM realtime.broadcast_changes('room-' || NEW.room, TG_OP, TG_OP, TG_TABLE_NAME, TG_TABLE_SCHEMA, NEW, OLD);
  RETURN NULL;
END $$;
CREATE TRIGGER tell_room AFTER INSERT OR UPDATE ON messages FOR EACH ROW EXECUTE FUNCTION tell_room();
```

`realtime.send('{"text": "Hi"}', 'news', 'room-1')` sends any message. Both go to private channels, unless the last argument of `send` is `false`.

## From your server

```sh
curl "$OXARIUM_API_URL/realtime/v1/api/broadcast" -H "apikey: $OXARIUM_SECRET_KEY" -H 'Content-Type: application/json' \
  -d '{"messages": [{"topic": "room-1", "event": "news", "payload": {"text": "Hi"}, "private": true}]}'
```

## Good to know

- Nothing is kept: whoever joins later does not hear earlier messages. Read what they need with `from()` when they join.
- A message has at most 256 KB, and one connection sends at most 100 a second.
- When very much changes at once, some of it is left out, and the channel is told to read again what it shows.
- While somebody is in a channel, the project's database does not sleep.
- An open page takes about 19 KB of your server's memory. With 300 of them open on a server with 1 GB, a message reached all of them in 8 ms, and a changed row in 110 ms.
- An app whose pages live somewhere else names their address under the project's **Redirect addresses** before people sign up there.
- When people sign out, they leave private channels at once.
