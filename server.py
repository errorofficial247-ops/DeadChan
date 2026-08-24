import http.server
import socketserver
import sqlite3
import json
import os
import time
import uuid
import threading
import urllib.parse

HOST = "0.0.0.0"
PORT = 8080

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")
DB_FILE = os.path.join(BASE_DIR, "deadchan.db")

CATEGORIES = {
    "general": "Conversas gerais",
    "games": "Jogos e gaming",
    "tech": "Tecnologia e programação",
    "anime": "Anime e manga",
    "music": "Música",
    "offtopic": "Tudo o resto"
}

# ============================================================
# UTILIZADORES ONLINE
# ============================================================

online_users = {}
online_lock = threading.Lock()

ONLINE_TIMEOUT = 45


def cleanup_online():
    now = time.time()

    with online_lock:
        expired = [
            session_id
            for session_id, last_seen in online_users.items()
            if now - last_seen > ONLINE_TIMEOUT
        ]

        for session_id in expired:
            del online_users[session_id]


def register_online(session_id):
    with online_lock:
        online_users[session_id] = time.time()


def get_online_count():
    cleanup_online()

    with online_lock:
        return len(online_users)


# ============================================================
# DATABASE
# ============================================================

def db():
    connection = sqlite3.connect(
        DB_FILE,
        timeout=10
    )

    connection.row_factory = sqlite3.Row

    return connection


def init_database():

    connection = db()

    cursor = connection.cursor()

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS threads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category TEXT NOT NULL,
            title TEXT NOT NULL,
            message TEXT NOT NULL,
            username TEXT NOT NULL DEFAULT 'Anonymous',
            created_at INTEGER NOT NULL,
            views INTEGER NOT NULL DEFAULT 0
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS posts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            thread_id INTEGER NOT NULL,
            message TEXT NOT NULL,
            username TEXT NOT NULL DEFAULT 'Anonymous',
            created_at INTEGER NOT NULL,
            FOREIGN KEY(thread_id) REFERENCES threads(id)
        )
    """)

    connection.commit()

    cursor.execute(
        "SELECT COUNT(*) AS total FROM threads"
    )

    total = cursor.fetchone()["total"]

    if total == 0:

        now = int(time.time())

        demo_threads = [
            (
                "general",
                "Bem-vindos ao DeadChan",
                "Esta é a primeira thread do DeadChan.",
                "Anonymous",
                now
            ),
            (
                "games",
                "Qual é o vosso jogo favorito?",
                "Mandem sugestões de jogos.",
                "Anonymous",
                now
            ),
            (
                "tech",
                "Projetos feitos no Termux",
                "Mostrem os projetos que estão a desenvolver.",
                "Anonymous",
                now
            )
        ]

        cursor.executemany("""
            INSERT INTO threads
            (category, title, message, username, created_at)
            VALUES (?, ?, ?, ?, ?)
        """, demo_threads)

        connection.commit()

    connection.close()


# ============================================================
# HELPERS
# ============================================================

def send_json(handler, data, status=200):

    body = json.dumps(
        data,
        ensure_ascii=False
    ).encode("utf-8")

    handler.send_response(status)

    handler.send_header(
        "Content-Type",
        "application/json; charset=utf-8"
    )

    handler.send_header(
        "Content-Length",
        str(len(body))
    )

    handler.send_header(
        "Access-Control-Allow-Origin",
        "*"
    )

    handler.end_headers()

    handler.wfile.write(body)


def read_json(handler):

    length = int(
        handler.headers.get(
            "Content-Length",
            0
        )
    )

    if length <= 0:
        return {}

    raw = handler.rfile.read(length)

    return json.loads(
        raw.decode("utf-8")
    )


def format_thread(row):

    return {
        "id": row["id"],
        "category": row["category"],
        "title": row["title"],
        "message": row["message"],
        "username": row["username"],
        "created_at": row["created_at"],
        "views": row["views"]
    }


# ============================================================
# HTTP SERVER
# ============================================================

class DeadChanHandler(
    http.server.SimpleHTTPRequestHandler
):

    def __init__(
        self,
        *args,
        **kwargs
    ):
        super().__init__(
            *args,
            directory=STATIC_DIR,
            **kwargs
        )

    def log_message(
        self,
        format,
        *args
    ):
        print(
            "[HTTP]",
            format % args
        )

    # --------------------------------------------------------
    # GET
    # --------------------------------------------------------

    def do_GET(self):

        parsed = urllib.parse.urlparse(
            self.path
        )

        path = parsed.path

        if path == "/api/stats":

            session_id = self.headers.get(
                "X-Session-ID"
            )

            if session_id:
                register_online(session_id)

            send_json(
                self,
                {
                    "online": get_online_count()
                }
            )

            return

        if path == "/api/heartbeat":

            session_id = self.headers.get(
                "X-Session-ID"
            )

            if not session_id:
                send_json(
                    self,
                    {
                        "error":
                            "Missing session"
                    },
                    400
                )
                return

            register_online(session_id)

            send_json(
                self,
                {
                    "online":
                        get_online_count()
                }
            )

            return

        if path == "/api/categories":

            send_json(
                self,
                {
                    "categories":
                        CATEGORIES
                }
            )

            return

        if path == "/api/threads":

            query = urllib.parse.parse_qs(
                parsed.query
            )

            category = query.get(
                "category",
                [None]
            )[0]

            search = query.get(
                "search",
                [None]
            )[0]

            connection = db()

            cursor = connection.cursor()

            if search:

                search_value = "%" + search + "%"

                cursor.execute("""
                    SELECT *
                    FROM threads
                    WHERE title LIKE ?
                       OR message LIKE ?
                    ORDER BY created_at DESC
                """, (
                    search_value,
                    search_value
                ))

            elif category and category in CATEGORIES:

                cursor.execute("""
                    SELECT *
                    FROM threads
                    WHERE category = ?
                    ORDER BY created_at DESC
                """, (category,))

            else:

                cursor.execute("""
                    SELECT *
                    FROM threads
                    ORDER BY created_at DESC
                """)

            rows = cursor.fetchall()

            connection.close()

            send_json(
                self,
                {
                    "threads":
                        [
                            format_thread(row)
                            for row in rows
                        ]
                }
            )

            return

        if path.startswith("/api/thread/"):

            try:
                thread_id = int(
                    path.split("/")[-1]
                )
            except ValueError:

                send_json(
                    self,
                    {
                        "error":
                            "Invalid thread"
                    },
                    400
                )

                return

            connection = db()

            cursor = connection.cursor()

            cursor.execute("""
                UPDATE threads
                SET views = views + 1
                WHERE id = ?
            """, (thread_id,))

            cursor.execute("""
                SELECT *
                FROM threads
                WHERE id = ?
            """, (thread_id,))

            thread = cursor.fetchone()

            cursor.execute("""
                SELECT *
                FROM posts
                WHERE thread_id = ?
                ORDER BY created_at ASC
            """, (thread_id,))

            posts = cursor.fetchall()

            connection.commit()

            connection.close()

            if not thread:

                send_json(
                    self,
                    {
                        "error":
                            "Thread not found"
                    },
                    404
                )

                return

            send_json(
                self,
                {
                    "thread":
                        format_thread(thread),

                    "posts": [
                        {
                            "id": post["id"],
                            "message":
                                post["message"],
                            "username":
                                post["username"],
                            "created_at":
                                post["created_at"]
                        }
                        for post in posts
                    ]
                }
            )

            return

        return super().do_GET()

    # --------------------------------------------------------
    # POST
    # --------------------------------------------------------

    def do_POST(self):

        parsed = urllib.parse.urlparse(
            self.path
        )

        path = parsed.path

        # ----------------------------------------------------
        # HEARTBEAT
        # ----------------------------------------------------

        if path == "/api/heartbeat":

            session_id = self.headers.get(
                "X-Session-ID"
            )

            if not session_id:

                send_json(
                    self,
                    {
                        "error":
                            "Missing session"
                    },
                    400
                )

                return

            register_online(session_id)

            send_json(
                self,
                {
                    "online":
                        get_online_count()
                }
            )

            return

        # ----------------------------------------------------
        # CREATE THREAD
        # ----------------------------------------------------

        if path == "/api/threads":

            try:
                data = read_json(self)
            except Exception:

                send_json(
                    self,
                    {
                        "error":
                            "JSON inválido"
                    },
                    400
                )

                return

            category = str(
                data.get(
                    "category",
                    ""
                )
            ).strip()

            title = str(
                data.get(
                    "title",
                    ""
                )
            ).strip()

            message = str(
                data.get(
                    "message",
                    ""
                )
            ).strip()

            username = str(
                data.get(
                    "username",
                    "Anonymous"
                )
            ).strip()

            if category not in CATEGORIES:

                send_json(
                    self,
                    {
                        "error":
                            "Categoria inválida"
                    },
                    400
                )

                return

            if not title:

                send_json(
                    self,
                    {
                        "error":
                            "Título obrigatório"
                    },
                    400
                )

                return

            if not message:

                send_json(
                    self,
                    {
                        "error":
                            "Mensagem obrigatória"
                    },
                    400
                )

                return

            title = title[:200]
            message = message[:10000]
            username = username[:40] or "Anonymous"

            connection = db()

            cursor = connection.cursor()

            cursor.execute("""
                INSERT INTO threads
                (category, title, message, username, created_at)
                VALUES (?, ?, ?, ?, ?)
            """, (
                category,
                title,
                message,
                username,
                int(time.time())
            ))

            thread_id = cursor.lastrowid

            connection.commit()

            connection.close()

            send_json(
                self,
                {
                    "success": True,
                    "id": thread_id
                },
                201
            )

            return

        # ----------------------------------------------------
        # CREATE POST
        # ----------------------------------------------------

        if path.startswith("/api/thread/") and path.endswith("/posts"):

            parts = path.split("/")

            try:
                thread_id = int(parts[3])
            except Exception:

                send_json(
                    self,
                    {
                        "error":
                            "Thread inválida"
                    },
                    400
                )

                return

            try:
                data = read_json(self)
            except Exception:

                send_json(
                    self,
                    {
                        "error":
                            "JSON inválido"
                    },
                    400
                )

                return

            message = str(
                data.get(
                    "message",
                    ""
                )
            ).strip()

            username = str(
                data.get(
                    "username",
                    "Anonymous"
                )
            ).strip()

            if not message:

                send_json(
                    self,
                    {
                        "error":
                            "Mensagem obrigatória"
                    },
                    400
                )

                return

            connection = db()

            cursor = connection.cursor()

            cursor.execute(
                """
                SELECT id
                FROM threads
                WHERE id = ?
                """,
                (thread_id,)
            )

            exists = cursor.fetchone()

            if not exists:

                connection.close()

                send_json(
                    self,
                    {
                        "error":
                            "Thread não existe"
                    },
                    404
                )

                return

            cursor.execute("""
                INSERT INTO posts
                (thread_id, message, username, created_at)
                VALUES (?, ?, ?, ?)
            """, (
                thread_id,
                message[:10000],
                username[:40] or "Anonymous",
                int(time.time())
            ))

            connection.commit()

            connection.close()

            send_json(
                self,
                {
                    "success": True
                },
                201
            )

            return

        send_json(
            self,
            {
                "error":
                    "Endpoint não encontrado"
            },
            404
        )

    # --------------------------------------------------------
    # OPTIONS
    # --------------------------------------------------------

    def do_OPTIONS(self):

        self.send_response(204)

        self.send_header(
            "Access-Control-Allow-Origin",
            "*"
        )

        self.send_header(
            "Access-Control-Allow-Methods",
            "GET, POST, OPTIONS"
        )

        self.send_header(
            "Access-Control-Allow-Headers",
            "Content-Type, X-Session-ID"
        )

        self.end_headers()


# ============================================================
# START
# ============================================================

if __name__ == "__main__":

    init_database()

    print()
    print("=" * 55)
    print("              DEADCHAN SERVER")
    print("=" * 55)
    print()
    print(f"Servidor: http://127.0.0.1:{PORT}")
    print(f"Rede:     http://0.0.0.0:{PORT}")
    print()
    print("Backend: Python")
    print("Database: SQLite")
    print("Online: REAL")
    print()
    print("CTRL+C para desligar.")
    print("=" * 55)
    print()

    class ThreadingHTTPServer(
        socketserver.ThreadingMixIn,
        http.server.HTTPServer
    ):
        daemon_threads = True

    with ThreadingHTTPServer(
        (HOST, PORT),
        DeadChanHandler
    ) as server:

        server.serve_forever()
