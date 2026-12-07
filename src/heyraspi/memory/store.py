import hashlib
import json
import re
import sqlite3
import threading
import unicodedata
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def now() -> str:
    return datetime.now(UTC).isoformat()


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class Store:
    def __init__(self, path: str | Path):
        path = Path(path)
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False, timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS person(id TEXT PRIMARY KEY,display_name TEXT NOT NULL,role TEXT NOT NULL CHECK(role IN ('admin','member','guest')),pw_hash TEXT,totp_secret_enc BLOB,created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS account_invitation(token_hash TEXT PRIMARY KEY,role TEXT NOT NULL CHECK(role IN ('member','guest')),expires_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS session(id TEXT PRIMARY KEY,person_id TEXT NOT NULL REFERENCES person(id),created_at REAL NOT NULL,expires_at REAL NOT NULL,last_seen REAL,ip TEXT,csrf TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS channel_binding(person_id TEXT NOT NULL REFERENCES person(id),channel TEXT NOT NULL,external_id TEXT NOT NULL,dm_enabled INTEGER NOT NULL DEFAULT 0,notify_prefs TEXT,PRIMARY KEY(channel,external_id));
        CREATE TABLE IF NOT EXISTS device(id TEXT PRIMARY KEY,adapter TEXT NOT NULL,name TEXT,area TEXT,enrolled_at TEXT,revoked_at TEXT);
        CREATE TABLE IF NOT EXISTS entity(id TEXT PRIMARY KEY,device_id TEXT NOT NULL REFERENCES device(id),class TEXT NOT NULL,name TEXT NOT NULL,area TEXT,capabilities TEXT NOT NULL,policy TEXT,last_state TEXT,last_state_ts TEXT);
        CREATE TABLE IF NOT EXISTS simulated_replacement(
            entity_id TEXT PRIMARY KEY REFERENCES entity(id), fixture_id TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS brain_request(
            fingerprint TEXT PRIMARY KEY, expires REAL NOT NULL);
        CREATE INDEX IF NOT EXISTS brain_request_expiry ON brain_request(expires);
        CREATE TABLE IF NOT EXISTS plan_simulation(
            fixture TEXT PRIMARY KEY,kind TEXT NOT NULL,state TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS tool(name TEXT NOT NULL,version TEXT NOT NULL,risk INTEGER NOT NULL,manifest TEXT NOT NULL,enabled INTEGER NOT NULL DEFAULT 0,PRIMARY KEY(name,version));
        CREATE TABLE IF NOT EXISTS light_scene(id INTEGER PRIMARY KEY AUTOINCREMENT,key TEXT NOT NULL UNIQUE,name TEXT NOT NULL,changes TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS shopping_item(id INTEGER PRIMARY KEY, key TEXT NOT NULL UNIQUE, name TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS memory(id INTEGER PRIMARY KEY,person_id TEXT NOT NULL REFERENCES person(id),text TEXT NOT NULL,created_at TEXT NOT NULL);
        CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(text,content='memory',content_rowid='id');
        CREATE TRIGGER IF NOT EXISTS memory_ai AFTER INSERT ON memory BEGIN INSERT INTO memory_fts(rowid,text) VALUES(new.id,new.text); END;
        CREATE TRIGGER IF NOT EXISTS memory_ad AFTER DELETE ON memory BEGIN INSERT INTO memory_fts(memory_fts,rowid,text) VALUES('delete',old.id,old.text); END;
        CREATE TRIGGER IF NOT EXISTS memory_au AFTER UPDATE ON memory BEGIN INSERT INTO memory_fts(memory_fts,rowid,text) VALUES('delete',old.id,old.text); INSERT INTO memory_fts(rowid,text) VALUES(new.id,new.text); END;
        CREATE VIRTUAL TABLE IF NOT EXISTS tool_fts USING fts5(name,description);
        CREATE TABLE IF NOT EXISTS knowledge_chunk(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT NOT NULL,
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            chunk_index INTEGER NOT NULL,
            content_hash TEXT NOT NULL UNIQUE,
            indexed_at TEXT NOT NULL,
            UNIQUE(source,chunk_index)
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_fts
            USING fts5(title,content,source,content='knowledge_chunk',content_rowid='id');
        CREATE TRIGGER IF NOT EXISTS knowledge_ai AFTER INSERT ON knowledge_chunk BEGIN
            INSERT INTO knowledge_fts(rowid,title,content,source)
            VALUES(new.id,new.title,new.content,new.source);
        END;
        CREATE TRIGGER IF NOT EXISTS knowledge_ad AFTER DELETE ON knowledge_chunk BEGIN
            INSERT INTO knowledge_fts(knowledge_fts,rowid,title,content,source)
            VALUES('delete',old.id,old.title,old.content,old.source);
        END;
        CREATE TRIGGER IF NOT EXISTS knowledge_au AFTER UPDATE ON knowledge_chunk BEGIN
            INSERT INTO knowledge_fts(knowledge_fts,rowid,title,content,source)
            VALUES('delete',old.id,old.title,old.content,old.source);
            INSERT INTO knowledge_fts(rowid,title,content,source)
            VALUES(new.id,new.title,new.content,new.source);
        END;
        CREATE TABLE IF NOT EXISTS scheduled(id TEXT PRIMARY KEY,owner TEXT NOT NULL,due_at_utc REAL NOT NULL,tz TEXT NOT NULL,payload TEXT NOT NULL,state TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS calendar_event(person_id TEXT NOT NULL,uid TEXT NOT NULL,title TEXT,start_utc TEXT,end_utc TEXT,location TEXT,fetched_at TEXT,PRIMARY KEY(person_id,uid,start_utc));
        CREATE TABLE IF NOT EXISTS command(cmd_id TEXT PRIMARY KEY,request_id TEXT NOT NULL,entity_id TEXT,action TEXT,state TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT,owner TEXT,channel TEXT,payload TEXT,deadline REAL,risk INTEGER);
        CREATE INDEX IF NOT EXISTS command_created_state ON command(created_at,state);
        CREATE INDEX IF NOT EXISTS command_owner_action_created ON command(owner,action,created_at);
        CREATE TABLE IF NOT EXISTS audit(seq INTEGER PRIMARY KEY AUTOINCREMENT,ts TEXT NOT NULL,actor TEXT,channel TEXT,event TEXT NOT NULL,detail TEXT,prev_hash TEXT,hash TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS voice_audit_seq ON audit(seq) WHERE event='voice.completed';
        CREATE TABLE IF NOT EXISTS enrollment(id TEXT PRIMARY KEY,token_hash TEXT UNIQUE,expires_at REAL NOT NULL,used INTEGER NOT NULL DEFAULT 0,step INTEGER NOT NULL DEFAULT 1,payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS setting(key TEXT PRIMARY KEY,value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS house_scan(id INTEGER PRIMARY KEY CHECK(id=1),revision TEXT NOT NULL,model BLOB NOT NULL,pins TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS spotify_list(
            id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES person(id) ON DELETE CASCADE,
            name TEXT NOT NULL, url TEXT NOT NULL, UNIQUE(owner,url)
        );
        PRAGMA user_version=1;
        """)

    def rows(self, sql: str, args: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args)]

    def execute(self, sql: str, args: tuple[Any, ...] = ()) -> sqlite3.Cursor:
        with self.lock, self.db:
            return self.db.execute(sql, args)

    def audit(self, actor: str, channel: str, event: str, detail: dict[str, Any]) -> str:
        with self.lock, self.db:
            if not self.db.in_transaction:
                self.db.execute("BEGIN IMMEDIATE")
            last = self.db.execute(
                "SELECT seq,hash FROM audit ORDER BY seq DESC LIMIT 1"
            ).fetchone()
            prev = last["hash"] if last else "0" * 64
            seq = last["seq"] + 1 if last else 1
            record = dict(
                seq=seq,
                ts=now(),
                actor=actor,
                channel=channel,
                event=event,
                detail=canonical(detail),
            )
            digest = hashlib.sha256((prev + canonical(record)).encode()).hexdigest()
            self.db.execute(
                "INSERT INTO audit(seq,ts,actor,channel,event,detail,prev_hash,hash) VALUES(?,?,?,?,?,?,?,?)",
                (seq, record["ts"], actor, channel, event, record["detail"], prev, digest),
            )
            return digest

    def verify_audit(self) -> bool:
        prev = "0" * 64
        for expected, row in enumerate(self.rows("SELECT * FROM audit ORDER BY seq"), 1):
            digest = row.pop("hash")
            if row.pop("prev_hash") != prev or row["seq"] != expected:
                return False
            if hashlib.sha256((prev + canonical(row)).encode()).hexdigest() != digest:
                return False
            prev = digest
        return True

    def add_memory(self, owner: str, text: str) -> int:
        if not text.strip() or len(text) > 2000:
            raise ValueError("La memoria debe contener entre 1 y 2000 caracteres")
        return (
            self.execute(
                "INSERT INTO memory(person_id,text,created_at) VALUES(?,?,?)",
                (owner, text.strip(), now()),
            ).lastrowid
            or 0
        )

    def memories(self, owner: str) -> list[dict[str, Any]]:
        return self.rows(
            "SELECT id,text,created_at FROM memory WHERE person_id=? ORDER BY id DESC", (owner,)
        )

    def relevant_memories(self, owner: str, question: str) -> list[dict]:
        """Recupera hasta cuatro hechos de la persona antes de construir el turno local."""
        plain = "".join(
            c
            for c in unicodedata.normalize("NFD", question.casefold())
            if not unicodedata.combining(c)
        )
        stop = set(
            "que cual cuales quien como donde cuando tengo tienes tiene para por con una uno unos unas los las del mi mis soy son ser puedes favor recuerdas recuerdame recuerdo memoria guardado sabes sobre segun dime recomiendas recomienda recomiendame gusta favorito favorita favoritos favoritas".split()
        )
        tokens = [t for t in dict.fromkeys(re.findall(r"[a-z0-9]{3,32}", plain)) if t not in stop][
            :20
        ]
        # El vocabulario ampliado busca el mismo tipo de preferencia aunque la
        # pregunta y la declaración usen palabras distintas.
        groups = [
            (
                "comer comida cena cenar receta cocinar desayuno desayunar menu alimentacion dieta",
                "vegetarian vegana vegano alerg intoleran gluten lactosa comida cocina carne pescado",
            ),
            ("musica escuchar cancion canciones musical", "musica grupo rock jazz pop clasica"),
            ("nombre llamo llamas", "llamo nombre"),
            ("bebida beber bebidas", "cafe infusion refresco batido cerveza zumo leche"),
            (
                "leer lectura libro libros novela novelas",
                "lectura autor escritor novela literatura",
            ),
        ]
        extra = []
        for triggers, synonyms in groups:
            if set(tokens).intersection(triggers.split()):
                extra.extend(synonyms.split())
        terms = list(dict.fromkeys(tokens + extra))
        if terms:
            query = " OR ".join('"' + t + '"*' for t in terms)
            hits = self.rows(
                "SELECT m.id, substr(m.text,1,500) AS text FROM memory_fts "
                "JOIN memory m ON m.id=memory_fts.rowid WHERE memory_fts MATCH ? AND m.person_id=? "
                "ORDER BY bm25(memory_fts), m.id DESC LIMIT 4",
                (query, owner),
            )
            if hits:
                return hits
        if re.search(r"\b(?:mis (?:gustos|preferencias)|lo que sabes de mi)\b", plain):
            return self.rows(
                "SELECT id,substr(text,1,500) AS text FROM memory WHERE person_id=? ORDER BY id DESC LIMIT 4",
                (owner,),
            )
        return []

    def index_tools(self, descriptions: dict[str, str]) -> None:
        with self.lock, self.db:
            self.db.execute("DELETE FROM tool_fts")
            self.db.executemany(
                "INSERT INTO tool_fts(name,description) VALUES(?,?)", descriptions.items()
            )

    def find_tools(self, text: str) -> list[str]:
        words = list(dict.fromkeys(re.findall(r"[a-z0-9]{2,24}", text)))[:12]
        if not words:
            return []
        query = " OR ".join('"' + word + '"' for word in words)
        return [
            row["name"]
            for row in self.rows(
                "SELECT name FROM tool_fts WHERE tool_fts MATCH ? ORDER BY bm25(tool_fts) LIMIT 6",
                (query,),
            )
        ]

    def replace_knowledge_source(
        self, source: str, title: str, chunks: list[str]
    ) -> bool:
        """Reemplaza atómicamente los fragmentos de una fuente si su contenido ha cambiado."""
        if not source or len(source) > 240 or not title or len(title) > 240:
            raise ValueError("Fuente o título de conocimiento no válido")
        if len(chunks) > 1000:
            raise ValueError("La fuente contiene demasiados fragmentos")
        rows = []
        for index, chunk in enumerate(chunks):
            content = chunk.strip()
            if not content:
                continue
            if len(content) > 3000:
                raise ValueError("Un fragmento de conocimiento excede el límite")
            digest = hashlib.sha256(
                canonical([source, title, index, content]).encode("utf-8")
            ).hexdigest()
            rows.append((source, title, content, index, digest, now()))
        hashes = [row[4] for row in rows]
        with self.lock, self.db:
            current = [
                row["content_hash"]
                for row in self.db.execute(
                    "SELECT content_hash FROM knowledge_chunk WHERE source=? ORDER BY chunk_index",
                    (source,),
                )
            ]
            if current == hashes:
                return False
            self.db.execute("DELETE FROM knowledge_chunk WHERE source=?", (source,))
            if rows:
                self.db.executemany(
                    "INSERT INTO knowledge_chunk(source,title,content,chunk_index,content_hash,indexed_at) "
                    "VALUES(?,?,?,?,?,?)",
                    rows,
                )
        return True

    def search_knowledge(self, query: str, limit: int = 4) -> list[dict[str, Any]]:
        """Busca fragmentos locales; no consulta Internet ni ejecuta contenido recuperado."""
        if not isinstance(query, str) or not query.strip() or len(query) > 300:
            return []
        plain = "".join(
            char
            for char in unicodedata.normalize("NFD", query.casefold())
            if not unicodedata.combining(char)
        )
        stop = {
            "que", "cual", "cuales", "quien", "como", "donde", "cuando", "para",
            "por", "con", "una", "uno", "unos", "unas", "los", "las", "del",
            "sobre", "explica", "explicame", "dime", "puedes", "podrias", "sirve",
            "el", "la", "un", "de", "en", "es", "al", "lo", "se", "su", "mi",
            "tu", "no", "si", "me", "te", "ya", "yo", "ha", "he", "do", "da",
            "le", "ni", "re", "oh",
        }
        terms = [
            token
            for token in dict.fromkeys(re.findall(r"[a-z0-9]{2,32}|[0-9]", plain))
            if token not in stop
        ][:12]
        if not terms:
            return []
        safe_limit = min(max(int(limit), 1), 8)
        statement = (
            "SELECT k.source,k.title,"
            "snippet(knowledge_fts,1,'','',' … ',28) AS excerpt,"
            "k.content,k.chunk_index,k.indexed_at "
            "FROM knowledge_fts JOIN knowledge_chunk k ON k.id=knowledge_fts.rowid "
            "WHERE knowledge_fts MATCH ? "
            "ORDER BY bm25(knowledge_fts),k.source,k.chunk_index LIMIT ?"
        )

        def fts_term(token: str) -> str:
            # Los prefijos de palabras largas recuperan plurales y flexiones sin
            # debilitar los identificadores cortos como Pi, IP o ESP32.
            suffix = "*" if token.isalpha() and len(token) >= 5 else ""
            return '"' + token + '"' + suffix

        strict = " AND ".join(fts_term(token) for token in terms)
        results = self.rows(statement, (strict, safe_limit))
        match_mode = "all_terms"
        if not results and len(terms) > 1:
            broad = " OR ".join(fts_term(token) for token in terms)
            results = self.rows(statement, (broad, safe_limit))
            match_mode = "any_term"
        return [{**item, "match_mode": match_mode} for item in results]

    def prune_knowledge_sources(self, keep: set[str]) -> int:
        """Elimina documentos gestionados por el indexador que ya no existen."""
        with self.lock, self.db:
            sources = [
                row["source"]
                for row in self.db.execute("SELECT DISTINCT source FROM knowledge_chunk")
                if row["source"] == "README.md"
                or row["source"].startswith(("docs/", "local/"))
            ]
            stale = [source for source in sources if source not in keep]
            if stale:
                self.db.executemany(
                    "DELETE FROM knowledge_chunk WHERE source=?",
                    [(source,) for source in stale],
                )
        return len(stale)

    def backup(self, target: Path) -> None:
        with self.lock, closing(sqlite3.connect(target)) as destination:
            self.db.backup(destination)

    def close(self) -> None:
        self.db.close()
