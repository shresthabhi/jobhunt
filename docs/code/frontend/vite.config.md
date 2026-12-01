# `frontend/vite.config.ts`

**Source:** [vite.config.ts](../../../frontend/vite.config.ts)
**In one sentence:** configures the Vite dev server: React and Tailwind plugins, port 5180, and a proxy that sends `/api/*` requests to the FastAPI backend.

## What it does

Vite is the tool that serves the console during development. This file tells it three things:

1. Use the React plugin (JSX, fast refresh) and the Tailwind CSS plugin.
2. Listen on all network interfaces (`host: true`, needed inside Docker) on port
   `FRONTEND_PORT` or 5180, and fail rather than silently pick another port if it is taken
   (`strictPort`). Ports 5173/5174 are avoided because other local projects use them.
3. Proxy: any browser request whose path starts with `/api` is forwarded to the backend with the
   `/api` prefix removed. `changeOrigin` rewrites the `Host` header to the backend's.

## Where it fits

- Every API call in the console starts with `/api` ([lib/api.ts](src/lib/api.md)), so this proxy is
  the only link between console and backend.
- Shares the port variable `UVICORN_PORT` with the [Makefile](../root-files.md#makefile) and uvicorn,
  so all three agree on where the backend listens.

## How the backend address is chosen

| Order | Source |
|---|---|
| 1 | `VITE_BACKEND_URL` environment variable (Docker sets `http://backend:8000`). |
| 2 | `http://localhost:` + `UVICORN_PORT` from the shell environment. |
| 3 | `http://localhost:` + `UVICORN_PORT` from the repo-root `.env` (read with `loadEnv('development', '..', 'UVICORN_')`). |
| 4 | `http://localhost:8427`. |

## Gotchas and limits

- Only `server` options are set. `vite preview` uses Vite's defaults for its port; its proxy
  defaults to this `server.proxy` per Vite's documented behaviour (not exercised by any make target).
- `loadEnv` reads `..` relative to the directory Vite is started from (`frontend/`), i.e. the repo root.
