# `backend/jobhunt/discovery/`

The building blocks of **discovery** (phase 1): finding out, for each company, which job platform (ATS: applicant tracking system, the software companies use to post jobs) its careers site uses and how to reach its job list. The command that runs discovery over all companies is [discover.py](../discover.md); this folder holds the parts it uses.

| File | Summary |
|---|---|
| [__init__.py](__init__.md) | Empty package marker. |
| [browser.py](browser.md) | Loads a page in a headless browser and records links, iframes, scripts, network calls and job-like JSON responses; detects bot walls; picks careers and job-list links to follow. |
| [jobjson.py](jobjson.md) | Heuristic that finds the list of job postings inside any JSON response, and the reported total. |
| [platforms.py](platforms.md) | Pure URL rules that detect the platform and board token (Greenhouse, Lever, Workday, ...), rank the evidence, and spot external job boards. |
| [probes.py](probes.md) | One cheap request to the platform's public API (or the CSV's API URL) to confirm a token works and read the job count. |
