"""Transactional SQLite persistence. Agent snapshots and control decisions commit together."""
import copy
import json
import sqlite3
import threading
from pathlib import Path


class Database:
    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self._revisions = {}
        self._data_version = None
        self.connection = sqlite3.connect(path, check_same_thread=False)
        self.connection.execute('PRAGMA journal_mode=WAL')
        self.connection.execute('PRAGMA foreign_keys=ON')
        self.connection.execute('CREATE TABLE IF NOT EXISTS documents (kind TEXT NOT NULL, id TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY(kind,id))')
        self.connection.commit()

    def get(self, kind, ident):
        with self.lock:
            row = self.connection.execute('SELECT body FROM documents WHERE kind=? AND id=?', (kind, ident)).fetchone()
            if not row:
                raise KeyError('记录不存在')
            return json.loads(row[0])

    def all(self, kind):
        with self.lock:
            return [json.loads(row[0]) for row in self.connection.execute('SELECT body FROM documents WHERE kind=? ORDER BY rowid', (kind,))]

    def run_revision(self, ident):
        # Polling should not hydrate or copy a multi-megabyte evidence log until it changes.
        with self.lock:
            version = self.connection.execute('PRAGMA data_version').fetchone()[0]
            if version != self._data_version:
                self._revisions.clear()
                self._data_version = version
            if ident not in self._revisions:
                row = self.connection.execute(
                    "SELECT json_extract(body,'$.revision') FROM documents WHERE kind='run' AND id=?", (ident,)
                ).fetchone()
                if not row:
                    raise KeyError('记录不存在')
                self._revisions[ident] = row[0]
            return self._revisions[ident]

    def inspection_candidates(self, scope, excluded):
        # Narrow by metadata before loading potentially very large task payloads into Python.
        with self.lock:
            rows = self.connection.execute("""
                SELECT id FROM documents WHERE kind='run' AND id<>?
                AND json_extract(body, '$.status') IN ('completed', 'partial')
                AND json_extract(body, '$.siteId')=? AND json_extract(body, '$.networkId')=?
                AND json_extract(body, '$.agentId')=? AND json_extract(body, '$.request.mode')=?
                AND json_extract(body, '$.request.scope')=?
                ORDER BY julianday(json_extract(body, '$.operations[#-1].completedAt')) DESC
            """, (excluded, *scope))
            return [row[0] for row in rows]

    def put(self, kind, value):
        with self.lock, self.connection:
            if kind == 'run':
                self._revisions.pop(value['id'], None)
            self.connection.execute('INSERT INTO documents(kind,id,body) VALUES(?,?,?) ON CONFLICT(kind,id) DO UPDATE SET body=excluded.body',
                                    (kind, value['id'], json.dumps(value, ensure_ascii=False)))
        return copy.deepcopy(value)

    def change(self, kind, ident, callback):
        with self.lock:
            value = self.get(kind, ident)
            callback(value)
            return self.put(kind, value)

    def close(self):
        with self.lock:
            self.connection.close()
