# Repository Guidelines

## Project Structure & Modules

KnowFlow AI is a full-stack document intelligence application. The FastAPI service lives in `backend/`: `main.py` defines API routes, `models.py` contains Pydantic schemas, `services/` holds extraction and graph logic, and `data/` stores seed data and local caches. The React 19 and Vite client is in `frontend/src/`, split into `pages/`, `components/`, and `services/`. Sample input documents are in `sample_documents/`. The root `main.py` exposes the backend app for deployment.

## Build, Test, and Development

- `run_backend.bat` starts the API on `127.0.0.1:8000` (expects dependencies installed; see `requirements.txt`).
- `cd frontend; npm install; npm run dev` installs client dependencies and starts Vite locally.
- `cd frontend; npm run build` creates the production client bundle; `npm run preview` serves it locally.
- `cd frontend; npm run lint` runs Oxlint.
- `python run_full_system_test.py` exercises API endpoints and agent queries; start the backend first.

## Coding Style & Naming

Follow existing conventions: four spaces for Python, semicolons omitted in JavaScript/JSX, and descriptive camelCase variables/functions in the client. Use PascalCase for React components and page files (for example, `DocumentsPage.jsx`); use snake_case for Python modules and functions. Keep API schemas in `backend/models.py` and UI API access in `frontend/src/services/` rather than duplicating them across pages. Run the frontend linter before submitting client changes.

## Testing Guidelines

The repository’s integration check is `run_full_system_test.py`; it expects a live backend at `http://127.0.0.1:8000`. There is no separate Python unit-test configuration or declared coverage threshold. For frontend changes, run `npm run lint` and `npm run build`, then manually check affected screens and API-backed flows.

## Commits and Pull Requests

Recent commits generally use Conventional Commit prefixes such as `feat:`, `fix:`, `docs:`, and `chore(test):`; keep subjects concise and imperative. Pull requests should explain the user-visible change, list verification commands and results, link related issues when available, and include screenshots for visual changes.

## Configuration and Data

Use `backend/.env.example` as a reference for optional integrations and keep real credentials in an untracked local environment file. Do not commit secrets, generated build output, or unintended changes to `backend/data/` caches.
