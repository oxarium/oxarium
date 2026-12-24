CREATE TABLE notes (id bigint PRIMARY KEY, body text NOT NULL);
INSERT INTO notes (id, body) SELECT g, md5('note ' || g) FROM generate_series(1, 5000) AS g;
