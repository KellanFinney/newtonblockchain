# Newton Insights DLT

An immutable distributed ledger for inline spectroscopy data in chemical and pharmaceutical manufacturing. Designed for FDA 21 CFR Part 11 audit-trail compliance.

---

## Architecture

```
blockchain.py        Core ledger: SHA-256 + HMAC-signed blocks, batch state machine
contracts.py         Smart contracts: quality monitoring, auto-release, lifecycle
api.py               FastAPI REST API (auth, rate limiting, CORS, DB persistence)
config.py            Settings loaded from environment variables
database.py          SQLAlchemy ORM + SQLite/PostgreSQL persistence
logging_config.py    Structured JSON logging
```

## Quick Start

### 1. Install dependencies

```bash
pip install -r requirements.txt
```

### 2. Configure environment

```bash
cp .env.example .env
# Edit .env and set SECRET_KEY, API_KEY, and CORS_ORIGINS
```

### 3. Run the API server

```bash
python api.py
# Swagger UI: http://localhost:8000/docs
```

### 4. Run tests

```bash
pytest tests/ -v
```

---

## Authentication

All endpoints (except `GET /` and `GET /health`) require an `X-API-Key` header:

```http
X-API-Key: your-api-key-from-env
```

Set `API_KEY=` (empty) to disable authentication in development.

---

## Key API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/batches` | Create a manufacturing batch |
| `GET` | `/batches` | List batches (filter by `?status=`) |
| `GET` | `/batches/{id}` | Batch details |
| `PUT` | `/batches/{id}/status` | Update status (state machine enforced) |
| `POST` | `/measurements` | Record a spectroscopy measurement |
| `GET` | `/batches/{id}/measurements` | All measurements for a batch |
| `GET` | `/batches/{id}/audit` | Full audit trail (FDA compliant) |
| `POST` | `/batches/{id}/release` | Attempt batch release |
| `GET` | `/batches/{id}/release-check` | Check release conditions |
| `GET` | `/coas/{id}` | Get Certificate of Analysis |
| `GET` | `/alerts` | Quality alerts |
| `GET` | `/chain/validate` | Full chain integrity check |
| `GET` | `/chain/export` | Export entire chain |

---

## Security Model

### Block signing
Every block carries two integrity fields:
- **SHA-256 hash** over the block content (standard chain linkage).
- **HMAC-SHA256 signature** computed from that hash using `SECRET_KEY` (authenticity guard — prevents in-memory tampering that preserves the hash).

Both are verified by `validate_chain`.

### Authentication
API key via `X-API-Key` header. Set `API_KEY` in `.env`. If unset, auth is disabled with a startup warning.

### CORS
Allowed origins are configured via `CORS_ORIGINS` (comma-separated). The default is `http://localhost:3000`; the old wildcard `"*"` has been removed.

### Rate limiting
Default: 200 requests/minute per IP. Write endpoints (POST/PUT) have tighter limits (20–60/min). Powered by `slowapi`.

### Batch state machine
`BatchStatus` follows enforced transitions:

```
IN_PROGRESS → PENDING_RELEASE | ON_HOLD | REJECTED
PENDING_RELEASE → RELEASED | IN_PROGRESS | ON_HOLD | REJECTED
ON_HOLD → IN_PROGRESS | REJECTED
RELEASED → (terminal)
REJECTED → (terminal)
```

Invalid transitions raise HTTP 400. The `force` release flag has been removed; to override, update status via the status endpoint to revert the batch, resolve the issue, then re-trigger release.

---

## Persistence

Data is persisted to SQLite (default) via SQLAlchemy. Tables are created automatically at startup.

To use PostgreSQL:
```
DATABASE_URL=postgresql://user:password@host:5432/newton_dlt
```

State is loaded from the database on server restart, so the blockchain survives process restarts.

---

## Certificate of Analysis (CoA)

Generated automatically when all release conditions are met. The `batch_chain_root` field is a proper binary **Merkle tree root** computed from the hashes of all measurement blocks for the batch (not a naive concatenation as in v1.0).

---

## Logging

Set `LOG_FORMAT=json` for structured JSON logs (recommended for production/audit). Set `LOG_FORMAT=text` for human-readable output during development.

```bash
LOG_LEVEL=INFO LOG_FORMAT=json python api.py
```

---

## Configuration Reference

| Variable | Default | Description |
|----------|---------|-------------|
| `SECRET_KEY` | _(random, ephemeral)_ | HMAC signing key — **must be set in production** |
| `API_KEY` | _(empty = disabled)_ | API authentication key |
| `CORS_ORIGINS` | `http://localhost:3000` | Comma-separated allowed origins |
| `DATABASE_URL` | `sqlite:///./newton_dlt.db` | SQLAlchemy database URL |
| `MIN_MEASUREMENTS` | `5` | Minimum measurements before release |
| `LOOKBACK_MEASUREMENTS` | `3` | Recent measurements checked for in-spec |
| `HOST` | `0.0.0.0` | Server bind host |
| `PORT` | `8000` | Server bind port |
| `LOG_LEVEL` | `INFO` | Logging verbosity |
| `LOG_FORMAT` | `json` | `json` or `text` |
