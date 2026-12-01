# `frontend/package.json`

**Source:** [package.json](../../../frontend/package.json)
**In one sentence:** the npm manifest: which libraries the console uses and the commands to run, build and lint it.

## What it does

npm (Node's package manager) reads this file to install libraries into `node_modules/` and to run
named scripts. The package is `private` (never published) and uses ES modules (`"type": "module"`).
Exact installed versions are pinned in `package-lock.json`.

## Where it fits

- Installed by `make setup` (`npm install`) and by the frontend [Dockerfile](../../../frontend/Dockerfile) (`npm ci`).
- `make frontend` runs `npm run dev`; `make test` runs `npm run build`. See [root-files.md](../root-files.md).

## Scripts

| Script | Command | Purpose |
|---|---|---|
| `dev` | `vite` | Dev server with hot reload and the `/api` proxy ([vite.config.ts](vite.config.md)). |
| `build` | `tsc -b && vite build` | Type-check all TypeScript, then bundle into `dist/`. Used as a check, not for serving. |
| `lint` | `oxlint` | Fast linter (rules in `.oxlintrc.json`). |
| `preview` | `vite preview` | Serve the built `dist/` locally (Vite's own preview port, not 5180, since only `server.port` is set; Vite's `preview.proxy` defaults to `server.proxy`, so `/api` should still be forwarded). Not used by any make target. |

## Dependencies

| Library | Used for |
|---|---|
| `react`, `react-dom` (19) | UI components and rendering. |
| `react-router-dom` (7) | Page routes and URL query parameters. |
| `@tanstack/react-query` (5) | Fetching API data, caching it, polling, refetching. |
| `dompurify` (pinned 3.4.17) | Cleaning scraped job-description HTML before display ([JobDetail](src/pages/JobDetail.md)). |

Dev-only: `vite` 8 and `@vitejs/plugin-react` (build/dev server), `tailwindcss` 4 with
`@tailwindcss/vite` (styling), `typescript` 7, `@types/*` (type definitions), `oxlint` (linting).
