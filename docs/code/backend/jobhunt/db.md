# `backend/jobhunt/db.py`

**Source:** [db.py](../../../../backend/jobhunt/db.py)
**In one sentence:** Creates the single database connection pool ("engine") and the session factory every other module uses to talk to the database.

## What it does

The project uses SQLAlchemy, a Python library that lets code work with database tables as Python classes (an *ORM*, object-relational mapper). This file sets it up:

- `Base` is the parent class every table class in [models.py](models.md) inherits from.
- `engine` is the connection to the database named by `JOBHUNT_DATABASE_URL` (default: the SQLite file `data/jobhunt.db`). Switching to Postgres only needs a different URL.
- `SessionLocal` makes *sessions*: a session is one unit of work (read some rows, change them, commit).

For SQLite, every new connection gets three settings ("PRAGMAs"):
- `foreign_keys=ON`: enforce links between tables (SQLite leaves this off by default).
- `journal_mode=WAL`: *write-ahead logging*; readers don't block the writer and a crash never leaves a half-written transaction.
- `busy_timeout=60000`: if another process is writing, wait up to 60 seconds instead of failing with "database is locked". This matters because the scheduler's fast and slow lanes are two scrape processes that can save at the same moment.

## Where it fits

- **Used by:** nearly every module: `SessionLocal` in [scrape.py](scrape.md), [checkpoint.py](checkpoint.md), [storage.py](storage.md), [planner.py](planner.md), [reports.py](reports.md), [seed.py](seed.md), [manual_import.py](manual_import.md), [run_history.py](run_history.md), [discover.py](discover.md), the API scheduler; `get_session` in the API routers ([main.py](main.md), [api/](api/README.md)); `Base` in [models.py](models.md).
- **Depends on:** [settings.py](settings.md) (`database_url`).
- **Files:** the SQLite database file (plus its `-wal` and `-shm` companions).

## Functions and classes

### `class Base(DeclarativeBase)`
- Empty base class for ORM models.

### `make_engine(url) -> Engine`
- **What it does:** creates a SQLAlchemy engine. For SQLite URLs it sets `check_same_thread=False` (so connections can be used from worker threads, which the scraper and FastAPI both do) and registers the three PRAGMAs above on every new connection.

### `engine`, `SessionLocal`
- Module-level objects created at import time. Sessions do not auto-flush and keep loaded values usable after commit (`expire_on_commit=False`), so code can read a row's fields after the session closes.

### `get_session() -> Iterator[Session]`
- A FastAPI *dependency*: each API request gets its own session, closed automatically when the request ends.

## Gotchas and limits

- The engine is created on import, so the database URL must be set (environment or `.env`) before `jobhunt.db` is first imported.
- With `busy_timeout` a waiting writer can stall up to 60 seconds before an error.
