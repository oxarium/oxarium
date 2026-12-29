# The same with TypeORM, and with ids that the database makes.
put package.json <<'P'
{
  "name": "notes", "private": true, "scripts": { "start": "node server.js" },
  "dependencies": { "express": "^5", "pg": "^8", "reflect-metadata": "^0.2", "typeorm": "^0.3" }
}
P
put server.js <<'P'
const express = require("express");
const { DataSource, EntitySchema } = require("typeorm");

const Note = new EntitySchema({ name: "Note", columns: { id: { primary: true, type: "uuid", generated: "uuid" }, text: { type: "text" } } });
const db = new DataSource({ type: "postgres", url: process.env.DATABASE_URL, entities: [Note], synchronize: true });
const app = express();
app.get("/", async (_, res) => {
  const notes = db.getRepository(Note);
  const { id } = await notes.save({ text: "one" });
  res.json({ notes: (await notes.count()) > 0, id });
});
db.initialize().then(() => app.listen(process.env.PORT || 3000));
P
echo node_modules | put .gitignore
lock
text='"notes":true'
