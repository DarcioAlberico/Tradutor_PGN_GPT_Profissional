"""Consentimentos versionados, com gravação atômica entre processos."""

import sqlite3
from contextlib import closing
from pathlib import Path


class ConsentChanged(Exception):
    """Uma revogação ocorreu enquanto o aviso estava aberto."""


class ConsentStore:
    def __init__(self, path):
        self.path = Path(path)

    def accepted(self, provider, version):
        if not self.path.exists():
            return False
        with closing(sqlite3.connect(self.path.resolve().as_uri() + '?mode=rw', uri=True, timeout=5)) as conn:
            row = conn.execute('SELECT version FROM consents WHERE provider=?', (provider,)).fetchone()
        return row is not None and type(row[0]) is int and row[0] == version

    def accept(self, provider, version):
        with closing(sqlite3.connect(str(self.path), timeout=5)) as conn:
            with conn:
                conn.execute('CREATE TABLE IF NOT EXISTS consents (provider TEXT PRIMARY KEY, version INTEGER NOT NULL)')
                conn.execute(
                    'INSERT INTO consents (provider, version) VALUES (?, ?) '
                    'ON CONFLICT(provider) DO UPDATE SET version=excluded.version',
                    (provider, version),
                )

    @staticmethod
    def _generation(conn):
        has_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='consent_metadata'"
        ).fetchone()
        if not has_table:
            return 0
        row = conn.execute("SELECT generation FROM consent_metadata WHERE id=1").fetchone()
        if row is None or type(row[0]) is not int or row[0] < 0:
            raise ValueError("Geração de consentimento inválida")
        return row[0]

    @staticmethod
    def _ensure_tables(conn):
        conn.execute('CREATE TABLE IF NOT EXISTS consents (provider TEXT PRIMARY KEY, version INTEGER NOT NULL)')
        metadata_exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='consent_metadata'"
        ).fetchone()
        if metadata_exists:
            ConsentStore._generation(conn)
        else:
            conn.execute('CREATE TABLE consent_metadata (id INTEGER PRIMARY KEY CHECK(id=1), generation INTEGER NOT NULL)')
            conn.execute('INSERT INTO consent_metadata (id, generation) VALUES (1, 0)')

    def snapshot(self, provider, version):
        """Lê a escolha e a geração em uma mesma fotografia do banco."""
        if not self.path.exists():
            return False, 0
        with closing(sqlite3.connect(self.path.resolve().as_uri() + '?mode=rw', uri=True, timeout=5)) as conn:
            conn.execute('BEGIN')
            row = conn.execute('SELECT version FROM consents WHERE provider=?', (provider,)).fetchone()
            generation = self._generation(conn)
            return row is not None and type(row[0]) is int and row[0] == version, generation

    def accept_if_unchanged(self, provider, version, expected_generation):
        """Não recria uma escolha apagada enquanto a pergunta estava aberta."""
        with closing(sqlite3.connect(str(self.path), timeout=5)) as conn:
            with conn:
                conn.execute('BEGIN IMMEDIATE')
                self._ensure_tables(conn)
                if self._generation(conn) != expected_generation:
                    raise ConsentChanged()
                conn.execute(
                    'INSERT INTO consents (provider, version) VALUES (?, ?) '
                    'ON CONFLICT(provider) DO UPDATE SET version=excluded.version', (provider, version),
                )

    def revoke_all(self):
        """Esquece as escolhas persistidas sem remover a base ou as chaves de API."""
        with closing(sqlite3.connect(str(self.path), timeout=5)) as conn:
            with conn:
                conn.execute('BEGIN IMMEDIATE')
                self._ensure_tables(conn)
                conn.execute('UPDATE consent_metadata SET generation=generation+1 WHERE id=1')
                conn.execute('DELETE FROM consents')
