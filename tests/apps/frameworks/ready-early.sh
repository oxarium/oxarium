# It listens at once, and only then loads what it keeps in memory: ready before it has all that it needs.
put package.json <<'P'
{ "name": "notes", "private": true, "scripts": { "start": "node server.js" }, "dependencies": { "express": "^5", "pg": "^8" } }
P
put server.js <<'P'
const express = require("express");
const { Pool } = require("pg");

const db = new Pool({ connectionString: process.env.DATABASE_URL });
const app = express();
const held = [];
const loads = () => held.length < 12 && held.push(Buffer.alloc(50 << 20, 1));
app.get("/", async (_, res) => {
  await db.query("INSERT INTO notes (text) VALUES ('one')");
  const { rows } = await db.query("SELECT count(*)::int AS n FROM notes");
  res.json({ notes: rows[0].n > 0 });
});
db.query("CREATE TABLE IF NOT EXISTS notes (id serial PRIMARY KEY, text text NOT NULL)").then(() =>
  app.listen(process.env.PORT || 3000, () => setTimeout(() => setInterval(loads, 250), 3000)),
);
P
echo node_modules | put .gitignore
lock
text='"notes":true' grows=1024
