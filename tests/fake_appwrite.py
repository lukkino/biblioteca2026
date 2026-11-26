"""Finto TablesDB di Appwrite, in memoria, per i test (solo i metodi usati dal backend)."""
import json
import sqlite3
from types import SimpleNamespace as NS

from appwrite.exception import AppwriteException


class FakeAuth:
    """Sostituti di appwrite_client.login / user_for_session / logout."""

    def __init__(self):
        self.users: dict[str, tuple[str, dict]] = {}   # email -> (password, utente)
        self.sessions: dict[str, dict] = {}            # secret -> utente
        self._n = 0

    def add_user(self, email, password, name, labels=("biblioteca",)):
        self.users[email] = (password, {"id": email, "name": name, "email": email, "labels": list(labels),
                                        "created_at": "2026-11-19T10:00:00.000+00:00", "prefs": {}})

    def update_prefs(self, secret, prefs):
        user = self.user_for_session(secret)
        user["prefs"] = dict(prefs)
        return user

    def login(self, email, password):
        pw, user = self.users.get(email, (None, None))
        if pw is None or pw != password:
            raise AppwriteException("Invalid credentials", 401, "user_invalid_credentials")
        self._n += 1
        secret = f"segreto-{self._n}"
        self.sessions[secret] = user
        return secret, user

    def user_for_session(self, secret):
        if secret not in self.sessions:
            raise AppwriteException("Unauthorized", 401, "user_unauthorized")
        return self.sessions[secret]

    def logout(self, secret):
        if self.sessions.pop(secret, None) is None:
            raise AppwriteException("Unauthorized", 401, "user_unauthorized")


class FakeTablesDB:
    def __init__(self):
        self.databases: dict[str, str] = {}               # id -> nome
        self.rows: dict[tuple[str, str], dict[str, dict]] = {}  # (db, tabella) -> {row_id: dati}
        self.table_names: dict[tuple[str, str], str] = {}       # (db, tabella) -> nome

    def load_sqlite(self, dbid: str, nome: str, path, sfx: str = "", nome_tabella: str = "Libri") -> None:
        """Carica un .db3 nelle tabelle libri{sfx}/generi{sfx} del database dbid."""
        self.databases.setdefault(dbid, nome)
        self.table_names[(dbid, f"libri{sfx}")] = nome_tabella
        con = sqlite3.connect(path)
        self.rows[(dbid, f"generi{sfx}")] = {
            str(i): {"genere_id": i, "descrizione": d} for i, d in con.execute("select * from Genere")}
        cols = "Libro_Id, CodiceLibro, Autore, Titolo, Editore, Anno, Premi, Collocazione, Note, Genere_Id"
        keys = ["libro_id", "codice", "autore", "titolo", "editore", "anno", "premi", "collocazione", "note", "genere_id"]
        self.rows[(dbid, f"libri{sfx}")] = {
            str(r[0]): dict(zip(keys, r)) for r in con.execute(f"select {cols} from Biblioteca")}
        con.close()

    def _table(self, dbid, tid):
        if (dbid, tid) not in self.rows:
            raise AppwriteException("Table not found", 404)
        return self.rows[(dbid, tid)]

    # --- database ---
    def list(self, queries=None, search=None, total=None):
        return NS(databases=[NS(id=i, name=n) for i, n in self.databases.items()], total=len(self.databases))

    def list_tables(self, database_id, queries=None, **_):
        tabs = [NS(id=t, name=self.table_names.get((d, t), t)) for (d, t) in self.rows if d == database_id]
        return NS(tables=tabs, total=len(tabs))

    def get_table(self, database_id, table_id):
        self._table(database_id, table_id)  # 404 se non c'è
        return NS(id=table_id, name=self.table_names.get((database_id, table_id), table_id))

    def update_table(self, database_id, table_id, name=None, **_):
        self._table(database_id, table_id)
        self.table_names[(database_id, table_id)] = name

    def update(self, database_id, name=None, **_):
        self.databases[database_id] = name

    # --- righe ---
    def list_rows(self, database_id, table_id, queries=None, total=None, **_):
        table = self._table(database_id, table_id)
        q = {d["method"]: d.get("values", []) for d in map(json.loads, queries or [])}
        ids = list(table)
        if "cursorAfter" in q:
            ids = ids[ids.index(q["cursorAfter"][0]) + 1:]
        ids = ids[: q.get("limit", [25])[0]]
        return NS(rows=[NS(id=i, data=dict(table[i])) for i in ids], total=len(table))

    def create_row(self, database_id, table_id, row_id, data, **_):
        table = self._table(database_id, table_id)
        if row_id in table:
            raise AppwriteException("Row already exists", 409)
        table[row_id] = dict(data)

    def update_row(self, database_id, table_id, row_id, data=None, **_):
        table = self._table(database_id, table_id)
        if row_id not in table:
            raise AppwriteException("Row not found", 404)
        table[row_id].update(data or {})

    def delete_row(self, database_id, table_id, row_id, **_):
        table = self._table(database_id, table_id)
        if row_id not in table:
            raise AppwriteException("Row not found", 404)
        del table[row_id]
