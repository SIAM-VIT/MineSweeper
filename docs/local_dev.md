# Local development guide

## 1. Requirements

| Item | Version | Notes |
| --- | --- | --- |
| Python | 3.14 | Check with `python --version` |
| PostgreSQL | 18 | Check with `psql --version` |
| Git | Any | Required to clone the repository |
| PowerShell (Windows) or a shell (macOS, Linux) | Any | Examples below use PowerShell |

---

## 2. Set up PostgreSQL

Create a role and two databases. The database used by the tests must end in `_test`, because the tests drop and recreate its schema.

Using `psql` as a superuser:

```sql
CREATE ROLE app WITH LOGIN PASSWORD '<local password>' CREATEDB;
CREATE DATABASE app OWNER app;
CREATE DATABASE app_test OWNER app;
```

---

## 3. Set up the project

From the project folder:

1. Copy the template:

   ```powershell
   Copy-Item .env.example .env
   ```

   On macOS or Linux: `cp .env.example .env`.

2. Edit `.env`. Set these values:

   ```powershell
   APP_JWT_SECRET=<at least 32 random characters>
   APP_DATABASE_URL=postgresql+asyncpg://app:<local password>@localhost:5432/app
   APP_TEST_DATABASE_URL=postgresql+asyncpg://app:<local password>@localhost:5432/app_test
   ```

   Generate a token:

   ```powershell
   python -c "import secrets; print(secrets.token_urlsafe(48))"
   ```

---

## 4. Install the dependencies

### Windows (PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.lock.txt
pip install -e ".[dev]"
```

### macOS or Linux

```bash
make setup
source .venv/bin/activate
```

`make setup` creates `.venv` and installs the dependencies, including the development tools.

Check the installation:

```powershell
python -c "import app; print('ok')"
```

---

## 5. Apply the database migrations

With the virtual environment active:

```powershell
alembic upgrade head
```

Expected: lines ending with `Running upgrade`, or no output if the database is already current. No error.
To check the current state:

```powershell
alembic current
```

Expected: a revision identifier followed by `(head)`.

---

## 6. Run the server

```powershell
uvicorn app.main:app --reload
```

Open `http://localhost:8000/health`. Expected: `{"status":"ok", ...}`.

`--reload` restarts the server when a file changes. Do not use it on Render (see the runbook).
Stop the server with `Ctrl+C`.

---

## 7. Run the checks

### Full check (lint, type check and tests)

```powershell
make check
```

On Windows, without `make`, run each step:

```powershell
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\ruff.exe format --check .
.\.venv\Scripts\mypy.exe
.\.venv\Scripts\python.exe -m pytest -q
```

### Expected results

- `ruff check`: `All checks passed!`
- `ruff format --check`: `... files already formatted`
- `mypy`: `Success: no issues found`
- `pytest`: all tests pass. Some tests are skipped. Run `pytest -q -rs` to list each skip and its reason. On Windows, the metrics test that reads Linux-only files is expected to skip.

### Reference numbers

Last result reported from the team's PC (Windows, Python 3.14): 274 passed, 3 skipped. Counts change as tests are added or removed, so a failure matters more than the count. If skips differ from the `-rs` output, check that `APP_TEST_DATABASE_URL` is set and that the database is reachable.

---

## 8. Auto-format

```powershell
make format
```

Windows, without `make`:

```powershell
.\.venv\Scripts\ruff.exe format .
.\.venv\Scripts\ruff.exe check --fix .
```

Review the changes with `git diff` before committing.

---

## 9. Run the load test locally

Start the server (section 6) in one window. In another, with the environment active:

```powershell
python scripts/load_test.py --base-url http://127.0.0.1:8000 --origin http://localhost:5173 --players 6 --seconds 30
```

Before a larger run, raise the login limit in `.env`: `APP_AUTH_ATTEMPTS_PER_WINDOW=1000`, and restart the server. Set it back afterwards.

Local results are not a substitute for the host results (see the capacity document).

---

## 10. Common problems

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| Server refuses to start, error about `APP_JWT_SECRET` | Missing or short secret | Set a secret of at least 32 characters in `.env` |
| `connection refused` on port 5432 | PostgreSQL is not running | Start the PostgreSQL service |
| `password authentication failed` | `APP_DATABASE_URL` password is wrong | Check the role's password |
| Database tests skipped | `APP_TEST_DATABASE_URL` not set | Set it in `.env` |
| `relation ... does not exist` | Migrations not applied | Run `alembic upgrade head` |
| Login returns `429` during tests | Too many attempts from one address | Raise `APP_AUTH_ATTEMPTS_PER_WINDOW` for local tests |
| `ModuleNotFoundError: app` | Package not installed | Run `pip install -e .` in the active environment |
| PowerShell says scripts are disabled | Execution policy | Run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` |

---

## 11. Before you push

1. `make check` (or the Windows steps in section 7) passes.
2. `git status` shows no `.env`, no recovery drill state file, no export files, and no `.venv`. `.gitignore` covers `.env` and `.venv` only, so keep drill and export files outside the repository folder.
3. Commit with a one-line message that describes the change.
4. Open a pull request into `backend`. Do not push directly to the default branch.
