# A Dockerfile of its own, whose start brings the tables up to date. Prisma has a lock for that, which belongs to a session.
put package.json <<'P'
{ "name": "notes", "private": true, "dependencies": { "@prisma/client": "6.19.0", "express": "^5", "prisma": "6.19.0" } }
P
put prisma/schema.prisma <<'P'
generator client {
  provider = "prisma-client-js"
}
datasource db {
  provider = "postgresql"
  url      = env("DATABASE_URL")
}
model Note {
  id   Int    @id @default(autoincrement())
  text String
}
P
put prisma/migrations/migration_lock.toml <<'P'
provider = "postgresql"
P
put prisma/migrations/20260101000000_first/migration.sql <<'P'
CREATE TABLE "Note" ("id" SERIAL NOT NULL, "text" TEXT NOT NULL, CONSTRAINT "Note_pkey" PRIMARY KEY ("id"));
P
put server.js <<'P'
const express = require("express");
const { PrismaClient } = require("@prisma/client");

const db = new PrismaClient();
const app = express();
app.get("/", async (_, res) => {
  await db.note.create({ data: { text: "one" } });
  res.json({ notes: (await db.note.count()) > 0 });
});
app.listen(process.env.PORT || 3000);
P
put Dockerfile <<'P'
FROM node:24-slim
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends openssl
WORKDIR /app
COPY package.json package-lock.json ./
COPY prisma prisma
RUN npm ci
COPY . .
USER node
EXPOSE 3000
CMD ["sh", "-c", "npx prisma migrate deploy && node server.js"]
P
printf 'node_modules\n' | tee "$made/$name/.dockerignore" | put .gitignore
lock
text='"notes":true'
