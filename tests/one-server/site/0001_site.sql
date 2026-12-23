CREATE TABLE visits (n bigint NOT NULL);
INSERT INTO visits VALUES (0);
CREATE TABLE notes (id bigserial PRIMARY KEY, body text NOT NULL);
INSERT INTO notes (body) SELECT 'note ' || g FROM generate_series(1, 20) AS g;
