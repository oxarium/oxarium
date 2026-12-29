# The same with sqlx.
put Cargo.toml <<'P'
[package]
name = "notes"
version = "0.1.0"
edition = "2024"

[dependencies]
axum = "0.8"
sqlx = { version = "0.8", features = ["runtime-tokio", "tls-rustls", "postgres", "macros", "migrate"] }
tokio = { version = "1", features = ["full"] }
P
put migrations/1_notes.sql <<'P'
CREATE TABLE notes (id bigserial PRIMARY KEY, text text NOT NULL);
P
put src/main.rs <<'P'
use axum::{Router, extract::State, routing::get};
use sqlx::PgPool;

async fn notes(State(db): State<PgPool>) -> String {
    sqlx::query("INSERT INTO notes (text) VALUES ('one')").execute(&db).await.unwrap();
    let all: i64 = sqlx::query_scalar("SELECT count(*) FROM notes").fetch_one(&db).await.unwrap();
    format!("notes in the database: {}", all > 0)
}

#[tokio::main]
async fn main() {
    let db = PgPool::connect(&std::env::var("DATABASE_URL").unwrap()).await.unwrap();
    sqlx::migrate!().run(&db).await.unwrap();
    let listener = tokio::net::TcpListener::bind(format!("0.0.0.0:{}", std::env::var("PORT").unwrap())).await.unwrap();
    axum::serve(listener, Router::new().route("/", get(notes)).with_state(db)).await.unwrap();
}
P
# Somewhere else: the repository around it is a workspace of its own.
apart=$(mktemp -d); cp -R "$made/$name/." "$apart"; (cd "$apart" && cargo generate-lockfile); cp "$apart/Cargo.lock" "$made/$name/"
echo target | put .gitignore
text="notes in the database: true"
