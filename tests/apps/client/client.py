"""The project's own code: it keeps words in whatever was added to its project, and knows it by its variables alone, as any
app does, with the libraries that people use.

    /                                          that it runs
    /write?what=redis&word=WORD[&NAME=OTHER]   keeps one more word. A variable may have another name in this project
    /read?what=redis[&NAME=OTHER]              the words, the oldest first
    /finds?host=HOST&port=PORT                 the address that a name leads to, and whether anything takes a connection there

Every request connects anew, so that it needs the name again.
"""
import http.server
import json
import os
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

WAIT_S = 10


def redis(env):
    from redis import Redis

    db = Redis.from_url(env["REDIS_URL"], decode_responses=True, socket_connect_timeout=WAIT_S, socket_timeout=WAIT_S)
    return lambda word: db.rpush("words", word), lambda: db.lrange("words", 0, -1)


def mysql(env):
    import pymysql

    more = {"autocommit": True, "connect_timeout": WAIT_S, "read_timeout": WAIT_S, "write_timeout": WAIT_S}
    words = "CREATE TABLE IF NOT EXISTS words (id bigint AUTO_INCREMENT PRIMARY KEY, word varchar(64) NOT NULL)"

    def write(word):
        with pymysql.connect(
            host=env["MYSQL_HOST"], port=int(env["MYSQL_PORT"]), user=env["MYSQL_USER"], password=env["MYSQL_PASSWORD"],
            database=env["MYSQL_DATABASE"], **more,
        ) as db, db.cursor() as cursor:
            cursor.execute(words)
            cursor.execute("INSERT INTO words (word) VALUES (%s)", (word,))

    def read():
        url = urllib.parse.urlsplit(env["MYSQL_URL"])
        with pymysql.connect(
            host=url.hostname, port=url.port, user=url.username, password=url.password, database=url.path[1:], **more
        ) as db, db.cursor() as cursor:
            cursor.execute(words)
            cursor.execute("SELECT word FROM words ORDER BY id")
            return [word for word, in cursor.fetchall()]

    return write, read


def mongodb(env):
    import pymongo

    words = pymongo.MongoClient(env["MONGODB_URI"], serverSelectionTimeoutMS=WAIT_S * 1000).get_default_database()["words"]
    return lambda word: words.insert_one({"word": word}), lambda: [one["word"] for one in words.find().sort("_id")]


def rabbitmq(env):
    import pika

    def queue():
        server = pika.BlockingConnection(pika.URLParameters(env["RABBITMQ_URL"]))
        channel = server.channel()
        channel.queue_declare("words", durable=True)
        return server, channel

    def write(word):
        server, channel = queue()
        channel.confirm_delivery()
        channel.basic_publish("", "words", word, pika.BasicProperties(delivery_mode=2))
        server.close()

    def read():
        server, channel = queue()
        words = []
        while (found := channel.basic_get("words"))[0]:
            words.append(found[2].decode())
        server.close()  # what nobody has confirmed goes back into the queue
        return words

    return write, read


def ask(method, url, body=None, headers=None, but=()):
    """The JSON of an HTTP answer, or what it says; None for a status in `but`."""
    data = body if body is None or isinstance(body, bytes) else json.dumps(body).encode()
    kind = {} if data is None or data is body else {"Content-Type": "application/json"}
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data, {**kind, **(headers or {})}, method=method), timeout=WAIT_S) as answer:
            said = answer.read().decode()
    except urllib.error.HTTPError as error:
        if error.code in but:
            return None
        raise RuntimeError(f"{error.code} {error.read(300).decode(errors='replace')}") from None
    try:
        return json.loads(said)
    except ValueError:
        return said


def clickhouse(env):
    url = urllib.parse.urlsplit(env["CLICKHOUSE_URL"])
    where = f"http://{url.hostname}:{url.port}/?{urllib.parse.urlencode({'database': url.path[1:]})}"

    def query(sql):
        return ask("POST", where, sql.encode(), {"X-ClickHouse-User": url.username, "X-ClickHouse-Key": url.password})

    query("CREATE TABLE IF NOT EXISTS words (at DateTime64(6) DEFAULT now64(6), word String) ENGINE = MergeTree ORDER BY at")
    return (
        lambda word: query(f"INSERT INTO words (word) VALUES ('{word}')"),
        lambda: [row[0] for row in query("SELECT word FROM words ORDER BY at FORMAT JSONCompact")["data"]],
    )


def qdrant(env):
    where, key = env["QDRANT_URL"] + "/collections/words", {"api-key": env["QDRANT_API_KEY"]}
    ask("PUT", where, {"vectors": {"size": 2, "distance": "Dot"}}, key, but=(409,))

    def write(word):
        ask("PUT", where + "/points?wait=true", {"points": [{"id": time.time_ns(), "vector": [1, 0], "payload": {"word": word}}]}, key)

    def read():
        found = ask("POST", where + "/points/scroll", {"limit": 100, "with_payload": True}, key)["result"]["points"]
        return [point["payload"]["word"] for point in sorted(found, key=lambda point: point["id"])]

    return write, read


def meilisearch(env):
    where, key = env["MEILISEARCH_HOST"], {"Authorization": f"Bearer {env['MEILISEARCH_KEY']}"}

    def write(word):
        task = ask("POST", where + "/indexes/words/documents", [{"id": time.time_ns(), "word": word}], key)["taskUid"]
        for _ in range(100):
            state = ask("GET", f"{where}/tasks/{task}", None, key)
            if state["status"] == "succeeded":
                return
            if state["status"] == "failed":
                raise RuntimeError(f"{state['error']}")
            time.sleep(0.1)
        raise RuntimeError("the word was not taken within 10 s")

    def read():
        found = ask("GET", where + "/indexes/words/documents?limit=100", None, key, but=(404,)) or {"results": []}
        return [one["word"] for one in sorted(found["results"], key=lambda one: one["id"])]

    return write, read


KNOWN = {
    "redis": redis, "valkey": redis, "mysql": mysql, "mariadb": mysql, "mongodb": mongodb, "rabbitmq": rabbitmq, "clickhouse": clickhouse,
    "qdrant": qdrant, "meilisearch": meilisearch,
}


class Named(dict):
    """The variables, by the names that they have in the catalogue."""

    def __missing__(self, name):
        raise RuntimeError(f"there is no variable {name}")


def answer(path, asked):
    if path == "/":
        return {"runs": True}
    if path == "/finds":
        address = socket.gethostbyname(asked["host"])
        try:
            socket.create_connection((address, int(asked["port"])), timeout=3).close()
        except OSError:
            return {"address": address, "answers": False}
        return {"address": address, "answers": True}
    env = Named(os.environ)
    env |= {name: env[other] for name, other in asked.items() if name.isupper()}
    write, read = KNOWN[asked["what"]](env)
    if path == "/write":
        write(asked["word"])
    return {"words": read()}


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        path, _, query = self.path.partition("?")
        try:
            status, said = 200, answer(path, dict(urllib.parse.parse_qsl(query)))
        except Exception as error:  # noqa: BLE001 - whoever asked reads it
            status, said = 503, {"error": f"{type(error).__name__}: {error}"[:500]}
        body = json.dumps(said).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


if __name__ == "__main__":
    http.server.ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8080"))), Handler).serve_forever()
