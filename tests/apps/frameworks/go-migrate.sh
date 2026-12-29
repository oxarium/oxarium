# The program has its migrations inside and runs them at its start, behind a lock that belongs to a session.
put go.mod <<'P'
module example.com/notes

go 1.25
P
put migrations/1_notes.up.sql <<'P'
CREATE TABLE notes (id bigserial PRIMARY KEY, text text NOT NULL);
P
put migrations/1_notes.down.sql <<'P'
DROP TABLE notes;
P
put main.go <<'P'
package main

import (
	"database/sql"
	"embed"
	"errors"
	"fmt"
	"log"
	"net/http"
	"os"

	"github.com/golang-migrate/migrate/v4"
	"github.com/golang-migrate/migrate/v4/database/postgres"
	"github.com/golang-migrate/migrate/v4/source/iofs"
	_ "github.com/lib/pq"
)

//go:embed migrations/*.sql
var files embed.FS

func upToDate(db *sql.DB) error {
	source, err := iofs.New(files, "migrations")
	if err != nil {
		return err
	}
	driver, err := postgres.WithInstance(db, &postgres.Config{})
	if err != nil {
		return err
	}
	all, err := migrate.NewWithInstance("iofs", source, "postgres", driver)
	if err != nil {
		return err
	}
	if err := all.Up(); err != nil && !errors.Is(err, migrate.ErrNoChange) {
		return err
	}
	return nil
}

func main() {
	db, err := sql.Open("postgres", os.Getenv("DATABASE_URL"))
	if err != nil {
		log.Fatal(err)
	}
	if err := upToDate(db); err != nil {
		log.Fatal(err)
	}
	http.HandleFunc("/", func(w http.ResponseWriter, _ *http.Request) {
		var all int
		if _, err := db.Exec("INSERT INTO notes (text) VALUES ($1)", "one"); err != nil {
			http.Error(w, err.Error(), http.StatusInternalServerError)
			return
		}
		if err := db.QueryRow("SELECT count(*) FROM notes WHERE text = $1", "one").Scan(&all); err != nil {
			http.Error(w, err.Error(), http.StatusInternalServerError)
			return
		}
		fmt.Fprintf(w, "notes in the database: %t\n", all > 0)
	})
	log.Fatal(http.ListenAndServe(":"+os.Getenv("PORT"), nil))
}
P
go mod tidy
text="notes in the database: true"
