# `frontend/src/main.tsx`

**Source:** [main.tsx](../../../../frontend/src/main.tsx)
**In one sentence:** the console's entry point: it creates the shared data cache and router and mounts [App](App.md) into the page's `#root` element.

## What it does

It imports the global stylesheet ([index.css](index.md)), creates one TanStack Query `QueryClient`
(the in-browser cache of API responses), and renders `<App />` wrapped in:

- `StrictMode`: React's development checks (renders components twice in dev to surface bugs).
- `QueryClientProvider`: gives every page access to the cache. Default `staleTime` is 30 seconds,
  so a page revisited within 30 s reuses cached data instead of refetching immediately. Individual
  queries override this (Analytics uses 0; several pages poll).
- `BrowserRouter`: page routes use normal URL paths (`/companies`, `/jobs/12`).

## Where it fits

- Loaded by `frontend/index.html`.
- Renders [App.tsx](App.md), which holds the header and routes.
