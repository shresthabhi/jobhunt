# Design documents

Proposals for changes to jobhunt, written before implementation. Each records the problem, the decisions made, the alternatives rejected and a file-by-file implementation plan.

| Design | Date | Author | Status | Components | Description |
|---|---|---|---|---|---|
| [Scraper backend ready for a 4 GB Hetzner server](scraper-hetzner-readiness.md) | 2026-12-08 | abhinav_github | Proposed | API, scheduler, runners, adapters, storage, crawl, deploy | Jobs page speed (done), safe detail-fetch skip with a job-ID gate, cache and file budget, two runner containers plus a scheduler, admin auth, config boundaries, backups and alerts |
