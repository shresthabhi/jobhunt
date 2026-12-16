# `backend/jobhunt/matching/config.py`

**Source:** [config.py](../../../../../backend/jobhunt/matching/config.py)
**In one sentence:** Reads `scoring.yaml`, checks every key and value, and returns the checked config together with its canonical JSON and SHA-256 hash, or raises a `ConfigError` that names the bad key.

## What it does

Every number, list and pattern the scoring uses lives in [`scoring.yaml`](../../../../../scoring.yaml) at the repository root (path: setting `scoring_config_file`, env `JOBHUNT_SCORING_CONFIG_FILE`). The file is edited by hand while tuning, so this module checks it strictly before any run starts:

- **No defaults.** A key missing from the file is an error. There is nothing in code to fall back on.
- **No unknown keys.** Every section forbids extra keys, so a misspelt key is an error instead of being ignored.
- **Strict types.** Words must be strings (YAML's `true`, `1` or `on` without quotes are rejected), counts must be whole numbers, scores must be in 0..1, years must be `>= 0`.
- **Checks types cannot express** (in `_check`): the four `weights` add up to 1 (within 0.001); each `rescale.low` is below its `high`; each tier A bar is `>=` the tier B bar; `recency.half_at_days > full_days`; `max_min_years <= max_max_years`; every `[low, high]` pair in `level_years` and `fresher_years` has `0 <= low <= high`; every regex pattern compiles (with `re.IGNORECASE`; `alias_boundary_chars` is compiled inside `[...]`); `years_pattern` has at least one group; and no skill alias belongs to two skills (compared ignoring case, except aliases listed in `case_sensitive_aliases`).
- **Problems with the file itself** are a `ConfigError` with key `file`: `not found: <path>`, `cannot read: <reason>`, `invalid YAML at line <n>: <problem>`, `empty or not a mapping`.

The message always has the form `<key>: <message>`, for example `weights: must add up to 1, got 1.1` or `title.noise_words[12]: ...`. The API returns it as a 400 when a run is started, and `GET /scoring-config` returns it so the page can show it before the user clicks.

**The record.** After checking, the config is dumped to a dict (`body`), turned into canonical JSON (sorted keys, no spaces) and hashed with SHA-256. [launcher.py](launcher.md) stores each distinct config once in `match_configs` (hash, body, the raw file text with comments) and every run points at its hash. Because keys are sorted, nothing may depend on mapping order: the one ordered setting, `title.spelling_merges`, is a list of `[pattern, replacement]` pairs.

The file is read on every call (no cache), so an edit takes effect on the next run without restarting the backend. A run uses the config stored when it was created, read back with `config_from_body`, not the file as it is when the child starts.

## Where it fits

- **Called by:** [launcher.py](launcher.md) (`load_config`, `LoadedConfig` in `start`), [run.py](run.md) (`config_from_body`, `ScoringConfig`), [api/matches.py](../api/matches.md) (`load_config`, `ConfigError`), and [text.py](text.md), [scores.py](scores.md), [vectors.py](vectors.md) for the section types.
- **Depends on:** [settings.py](../settings.md) (`scoring_config_file`), pydantic, PyYAML.
- **DB tables:** none.
- **Files:** reads `scoring.yaml`.

## Functions and classes

### Value types
- `Score` (float in 0..1), `Years` (float `>= 0`), `PositiveInt` (whole number `> 0`, no floats or booleans), `Word` (non-empty string, strict).

### Section models
- `_Strict`: base class; `extra="forbid"` and frozen.
- One model per section of the file: `EmbeddingConfig`, `Weights`, `TierBars`, `Tiers`, `Shortlist`, `Rescale`, `FitWeights`, `PastTitleWeights`, `TitleConfig`, `EvidenceWeights`, `RequirementsConfig`, `RecencyConfig`, `Confidence`, `SimilarTitles`, `DescriptionYears`, `ExperienceConfig`.
- `ScoringConfig`: the whole file. `version` must be `1`; sections `embedding`, `weights`, `tiers`, `shortlist`, `title`, `requirements`, `recency`, `experience`. The meaning of each key is explained by the comments in `scoring.yaml` itself.

### `class ConfigError(Exception)`
- Has `key` (dotted path such as `tiers.A.title`, or `file`) and `message`; `str(e)` is `"<key>: <message>"`.

### `class LoadedConfig` (frozen dataclass)
- `config` (`ScoringConfig`), `raw_text` (the file as read, comments included), `body` (the dict stored in `match_configs.body`), `canonical_json`, `sha256`.

### `load_config(path=None) -> LoadedConfig`
- **What it does:** reads the file (default `settings.scoring_config_file`), parses it with `yaml.safe_load`, checks it with `config_from_body`, and computes the canonical JSON and hash.
- **Raises:** `ConfigError` for any problem.
- **Side effects:** reads one file.

### `config_from_body(data) -> ScoringConfig`
- **What it does:** checks a config dict, from the file or from a run's stored `match_configs.body`. Pydantic errors become one `ConfigError` for the first error; when a misspelt key causes both a "missing" and an "extra" error, the "extra" one is reported, because it names the typo. Then runs `_check`.

### `_path(loc) -> str`
- Turns a pydantic error location into the key path: `('title', 'noise_words', 12)` becomes `title.noise_words[12]`; a bad mapping key gets ` (key)` appended.

### `_check(c)`, `_pair(key, pair)`, `_compile(key, pattern)`
- The checks listed under "What it does" that pydantic types cannot express. Each raises `ConfigError` with the key.

## Gotchas and limits

- Patterns are compiled here only to check them; [text.py](text.md) compiles them again (and caches them) when it uses them.
- Adding a key to `scoring.yaml` means adding it to the matching model here, or every load fails with "Extra inputs are not permitted". Stored configs are checked again only when a run starts (`config_from_body` in [run.py](run.md) step 1), so a change to the models affects a run that was queued before the change, not finished runs (the API returns their stored `body` as it is).
