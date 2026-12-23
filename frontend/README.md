# PoliVerse AI – Frontend

This folder contains the Next.js frontend of PoliVerse AI.

For the project overview, setup (backend, database and frontend), environment
variables, API endpoints and testing, see the **[root README](../README.md)**.

Quick reference (from this folder):

```bat
npm ci          # install the exact dependency versions from package-lock.json
npm run dev     # development server on http://localhost:3000
npm test        # Node.js test runner (tests/*.test.mjs)
npm run lint    # ESLint
npm run build   # production build
```

Only `npm run dev` needs the backend running on `http://127.0.0.1:8000`
(the dashboard (`/`) and comparison (`/compare`) pages request their data
from it; the News page uses sample data). `npm ci`, `npm test`, `npm run lint` and
`npm run build` do not need the backend.

The News page (`/news`) currently shows sample data only; see the root README,
section 15.
