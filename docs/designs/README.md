# Design documents

Proposals for changes to jobhunt, written before implementation. Each records the problem, the decisions made, the alternatives rejected and a file-by-file implementation plan. Review reports for each design are in [reviews/](reviews/), one folder per design; the brainstorms they came from are in [../brainstorms/](../brainstorms/).

| Design | Date | Author | Status | Components | Description |
|---|---|---|---|---|---|
| [Scraper backend ready for a 4 GB Hetzner server](scraper-hetzner-readiness.md) | 2026-12-08 | abhinav_github | Proposed | API, scheduler, runners, adapters, storage, crawl, deploy | Jobs page speed (done), cache and file budget, a schedule-only scheduler plus fast/slow runner containers coordinated through the database, session-cookie login, laptop and server Compose files, backups |
| [Detail-fetch skip](detail-fetch-skip.md) | 2026-12-09 | abhinav_github | Proposed | adapters, scrape, storage, scrape health | Skip re-downloading job pages whose list entry hasn't changed, using three stored list values, switched on per adapter only after job-ID tests pass. Split from the hosting design |
