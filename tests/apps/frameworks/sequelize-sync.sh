# Its tables follow its models at each start: made at the first, looked through and changed at the others.
put package.json <<'P'
{
  "name": "notes", "private": true, "scripts": { "start": "node server.js" },
  "dependencies": { "express": "^5", "pg": "^8", "pg-hstore": "^2", "sequelize": "^6" }
}
P
put server.js <<'P'
const express = require("express");
const { DataTypes, Sequelize } = require("sequelize");

const db = new Sequelize(process.env.DATABASE_URL);
const Note = db.define("note", { text: { type: DataTypes.STRING, allowNull: false }, kind: DataTypes.ENUM("short", "long") });
const app = express();
app.get("/", async (_, res) => {
  await Note.create({ text: "one", kind: "short" });
  res.json({ notes: (await Note.count()) > 0 });
});
db.sync({ alter: true }).then(() => app.listen(process.env.PORT || 3000));
P
echo node_modules | put .gitignore
lock
text='"notes":true'
