# R75 React Dashboard

This is the optional React/Vite UI extracted from the provided `r75-dashboard.tar.gz`. It is wired to the existing FastAPI backend APIs (`/api/*`) and can be served under `/ui` once built.

## Quick start

1. Install dependencies:

```bash
npm install
```

2. Run the dev server (defaults to `http://localhost:5173`):

```bash
npm run dev
```

If you want it to match the `/ui` path used by the backend, launch with:

```bash
BASE_PATH=/ui/ npm run dev
```

3. Build for production (served by FastAPI at `/ui` when enabled):

```bash
npm run build
```

## Backend integration

Enable the React UI in your environment:

```
DASHBOARD_USE_REACT_UI=true
```

Then start the dashboard server. When the build output exists in `dashboard/react_app/dist/public`, the UI will be served at:

```
http://localhost:8000/
```

If the build output is missing or the flag is off, the existing Jinja dashboard remains active at:

```
http://localhost:8000/overview
```

If you want to keep the UI under `/ui`, build with:

```bash
BASE_PATH=/ui/ npm run build
```

## Build (Railway)

Railway build runs from the repo root. The project uses `nixpacks.toml` to
install Node.js and build the React UI when the dashboard service is deploying.
Set this env var in the Railway **dashboard** service:

```
SERVICE_TYPE=dashboard
```

That will run:

```
cd dashboard/react_app
npm install --no-audit --no-fund
npm run build
```

The backend serves `dashboard/react_app/dist` directly.
