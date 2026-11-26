# backend/appwrite_client.py
"""Collegamento ad Appwrite (TablesDB).

Configurazione in .env (o nelle variabili d'ambiente del server):
    APPWRITE_ENDPOINT, APPWRITE_PROJECT_ID, APPWRITE_API_KEY

Una biblioteca è una coppia di tabelle in un database Appwrite (create da scripts/migra_appwrite.py):
- "libri" e "generi": la biblioteca principale del database; id e nome = id e nome del database;
- "libri_<id>" e "generi_<id>": altre biblioteche nello stesso database (il piano gratuito di
  Appwrite consente un solo database per progetto); nome = nome della tabella "libri_<id>".
"""
from __future__ import annotations

import os
import threading
import time

from appwrite.client import Client
from appwrite.exception import AppwriteException
from appwrite.query import Query
from appwrite.services.account import Account
from appwrite.services.tables_db import TablesDB

ENV = ("APPWRITE_ENDPOINT", "APPWRITE_PROJECT_ID", "APPWRITE_API_KEY")
DATABASES_TTL = 60  # secondi: l'elenco delle biblioteche cambia di rado

_lock = threading.Lock()
_tables: TablesDB | None = None
_databases: tuple[float, list[tuple[str, str, str, str]]] | None = None


def configured() -> bool:
    return all(os.getenv(k) for k in ENV)


def tables() -> TablesDB:
    global _tables
    with _lock:
        if _tables is None:
            client = (Client()
                      .set_endpoint(os.environ["APPWRITE_ENDPOINT"])
                      .set_project(os.environ["APPWRITE_PROJECT_ID"])
                      .set_key(os.environ["APPWRITE_API_KEY"]))
            _tables = TablesDB(client)
        return _tables


def _base_client() -> Client:
    return Client().set_endpoint(os.environ["APPWRITE_ENDPOINT"]).set_project(os.environ["APPWRITE_PROJECT_ID"])


# --- utenti -------------------------------------------------------------------------------
# I dati restituiti sono dict semplici: {"id", "name", "email", "labels", "created_at", "prefs"}.

def _user_dict(u) -> dict:
    prefs = getattr(u.prefs, "data", None) or {}
    return {"id": u.id, "name": u.name, "email": u.email, "labels": list(u.labels or []),
            "created_at": u.createdat, "prefs": dict(prefs)}


def login(email: str, password: str) -> tuple[str, dict]:
    """Crea una sessione Appwrite; restituisce (secret della sessione, utente)."""
    # con la API key Appwrite restituisce anche il "secret" della sessione
    keyed = Account(_base_client().set_key(os.environ["APPWRITE_API_KEY"]))
    session = keyed.create_email_password_session(email, password)
    return session.secret, user_for_session(session.secret)


def user_for_session(secret: str) -> dict:
    """Utente della sessione (errore 401 di Appwrite se la sessione non è valida o è scaduta)."""
    return _user_dict(Account(_base_client().set_session(secret)).get())


def logout(secret: str) -> None:
    Account(_base_client().set_session(secret)).delete_session("current")


def update_prefs(secret: str, prefs: dict) -> dict:
    """Sostituisce tutte le preferenze dell'utente della sessione; restituisce l'utente aggiornato."""
    return _user_dict(Account(_base_client().set_session(secret)).update_prefs(prefs))


def list_biblioteche() -> list[tuple[str, str, str, str]]:
    """[(id, nome, id del database, suffisso delle tabelle)] delle biblioteche del progetto.

    Sono biblioteche solo le coppie di tabelle libri[_x]/generi[_x]: lo stesso progetto Appwrite
    può ospitare anche altri database o tabelle (es. di altre app) che qui vanno ignorati.
    Ordine: per database, prima la biblioteca principale, poi le altre per id.
    """
    global _databases
    with _lock:
        if _databases and time.monotonic() - _databases[0] < DATABASES_TTL:
            return _databases[1]
    items: list[tuple[str, str, str, str]] = []
    for d in sorted(tables().list([Query.limit(100)]).databases, key=lambda d: d.id):
        tabs = {t.id: t.name for t in tables().list_tables(d.id, [Query.limit(100)]).tables}
        if "libri" in tabs and "generi" in tabs:
            items.append((d.id, d.name, d.id, ""))
        for tid in sorted(tabs):
            bid = tid.removeprefix("libri_")
            if tid.startswith("libri_") and bid and f"generi_{bid}" in tabs:
                items.append((bid, tabs[tid], d.id, f"_{bid}"))
    seen: set[str] = set()
    items = [x for x in items if not (x[0] in seen or seen.add(x[0]))]  # id duplicati: vale il primo
    with _lock:
        _databases = (time.monotonic(), items)
    return items


def rename_biblioteca(database_id: str, suffisso: str, nome: str) -> None:
    global _databases
    if suffisso:
        tables().update_table(database_id, f"libri{suffisso}", name=nome)
    else:
        tables().update(database_id, name=nome)
    with _lock:
        _databases = None


def fetch_all(database_id: str, table_id: str) -> list[dict]:
    """Tutte le righe di una tabella (dati delle colonne, senza i campi interni $...)."""
    out: list[dict] = []
    last = None
    while True:
        q = [Query.limit(1000)]
        if last:
            q.append(Query.cursor_after(last))
        res = tables().list_rows(database_id, table_id, q, total=False)
        if not res.rows:
            return out
        out.extend(dict(r.data) for r in res.rows)
        last = res.rows[-1].id
