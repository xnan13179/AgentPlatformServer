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

    def put(self, kind, value):
        with self.lock, self.connection:
            if kind in ('decision', 'episode'):
                run_id = value['runId'] if kind == 'decision' else value['id']
                if self.connection.execute("SELECT 1 FROM documents WHERE kind='run-deletion' AND id=?", (run_id,)).fetchone():
                    raise KeyError('任务已删除')
            self.connection.execute('INSERT INTO documents(kind,id,body) VALUES(?,?,?) ON CONFLICT(kind,id) DO UPDATE SET body=excluded.body',
                                    (kind, value['id'], json.dumps(value, ensure_ascii=False)))
        return copy.deepcopy(value)

    def delete_run(self, ident):
        with self.lock, self.connection:
            row = self.connection.execute("SELECT body FROM documents WHERE kind='run' AND id=?", (ident,)).fetchone()
            if row:
                run = json.loads(row[0])
                # Retain only delivery identity, so an offline worker can stop and cannot restore deleted evidence.
                marker = {'id': ident, 'agentId': run.get('agentId'), 'leaseToken': run.get('leaseToken'),
                          'commandVersion': run.get('commandVersion', 0) + 1}
                self.connection.execute("INSERT OR REPLACE INTO documents(kind,id,body) VALUES('run-deletion',?,?)",
                                        (ident, json.dumps(marker)))
            self.connection.execute("DELETE FROM documents WHERE (kind IN ('run','episode') AND id=?) "
                                    "OR (kind='decision' AND json_extract(body,'$.runId')=?)", (ident, ident))

    def change(self, kind, ident, callback):
        with self.lock:
            value = self.get(kind, ident)
            callback(value)
            return self.put(kind, value)

    def close(self):
        with self.lock:
            self.connection.close()
