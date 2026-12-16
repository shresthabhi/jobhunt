# `backend/jobhunt/settings.py`

**Source:** [settings.py](../../../../backend/jobhunt/settings.py)
**In one sentence:** Reads the program's runtime settings from environment variables and `.env` files, and the user-editable options from `config.yaml`.

## What it does

There are two kinds of configuration:

- **Runtime settings** (`Settings`): where the database and data folder are, where the job-matching config, vector file and embedding model live, the User-Agent string, timeouts, which browser origins may call the API, and whether the scheduler and auto-resume are on. These come from environment variables whose names start with `JOBHUNT_` (for example `JOBHUNT_DATABASE_URL`), or from a `.env` file at the repository root or in `backend/`. Secrets are meant to live there, never in code. The library used is *pydantic-settings*, which reads and type-checks the values.
- **User config** (`config.yaml` at the repository root): filters, the scrape schedule, and crawl options, editable without touching code. `load_user_config` reads it as a plain dictionary.

It also builds the User-Agent used by the headless browser (Playwright), so browser requests look like a normal Chrome but still name this tool at the end.

## Where it fits

- **Used by almost every module:** [db.py](db.md) (`database_url`), [storage.py](storage.md), [scrape.py](scrape.md), [reports.py](reports.md), [live.py](live.md) (`data_dir`), [seed.py](seed.md) (`input_csv`), [main.py](main.md) (`cors_origins`, `scheduler_enabled`, `auto_resume`), [crawl/polite.py](crawl/polite.md) (`user_agent`, `per_domain_delay_seconds`, `http_timeout_seconds`, `respect_robots_txt`, `load_user_config`), [discover.py](discover.md) (`browser_user_agent`, `input_csv`), [api/launcher.py](api/launcher.md) (`REPO_ROOT`), [matching/config.py](matching/config.md) (`scoring_config_file`), [matching/vectors.py](matching/vectors.md) (`embeddings_db`, `fastembed_cache`), [matching/launcher.py](matching/launcher.md) (`REPO_ROOT`, `data_dir`).
- **`load_user_config` callers:** [api/scheduler.py](api/scheduler.md), [api/query.py](api/query.md), [api/scrape_health.py](api/scrape_health.md), [crawl/cooldowns.py](crawl/cooldowns.md), and several adapters (Workday, SuccessFactors, Eightfold, Phenom, Oracle HCM) for the `scrape.countries` filter.
- **Files read:** `.env`, `backend/.env`, `config.yaml`.

## Functions and classes

### `REPO_ROOT`
- The repository's root folder, found as two levels above the `jobhunt` package folder.

### `BROWSER_UA_PREFIX`
- A Chrome-on-macOS User-Agent template with a `{version}` placeholder. Used only for Playwright browser contexts, so they don't announce themselves as "HeadlessChrome".

### `class Settings`
Fields (environment variable = `JOBHUNT_` + upper-case name):
- `database_url`: default `sqlite:///<repo>/data/jobhunt.db`.
- `data_dir`: default `<repo>/data`.
- `input_csv`: default `<repo>/data/input/companies.csv` (the company list for [seed.py](seed.md)).
- `config_file`: default `<repo>/config.yaml`.
- `user_agent`: default `jobhunt-personal/0.1 (+personal job-search tool)`. The code comment suggests setting your own, with a contact URL or email.
- `per_domain_delay_seconds`: default 1.0 (minimum gap between requests to one site).
- `http_timeout_seconds`: default 30.0.
- `cors_origins`: browser origins allowed to call the API; default `http://localhost:5180` and `http://localhost:5173` (the frontend dev servers).
- `scheduler_enabled`: default `False`. Turns on the daytime scrape queue.
- `auto_resume`: default `True`. While the API runs, resume scrape runs that were stopped or crashed (see [checkpoint.py](checkpoint.md)). The same one-minute tick also marks dead match runs as failed (see [matching/launcher.py](matching/launcher.md)).
- `scoring_config_file`: default `<repo>/scoring.yaml`. The job-matching config; read at the start of every match run (see [matching/config.py](matching/config.md)).
- `embeddings_db`: default `<repo>/data/embeddings.db`. The SQLite file holding title and requirements vectors for matching; safe to delete, it is rebuilt by embedding again (see [matching/vectors.py](matching/vectors.md)). Like `database_url`, its default is built from the repository root, not from `data_dir`.
- `fastembed_cache`: default `~/.cache/fastembed`. Where the embedding model's files are downloaded and kept.
- Unknown variables are ignored (`extra="ignore"`).

### `browser_user_agent(chromium_version) -> str`
- The Chrome User-Agent with the real Chromium version filled in, followed by a space and the configured `user_agent`.

### `respect_robots_txt() -> bool`
- `config.yaml` → `crawl.respect_robots_txt`, default `True`. `False` means robots.txt is not fetched at all.
- **Side effects:** reads `config.yaml` on every call.

### `get_settings() -> Settings`
- Builds `Settings` once and caches it (`lru_cache`), so every caller shares one object. Changes to the environment after the first call are not picked up.

### `load_user_config(path=None) -> dict`
- Reads `config.yaml` (or `path`) with a safe YAML loader. Returns `{}` if the file is missing or empty.

## Gotchas and limits

- `get_settings()` is cached for the life of the process; `load_user_config()` is not (it re-reads the file each time), so `config.yaml` edits take effect without a restart wherever it is called.
