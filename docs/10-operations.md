# 10. Operations

Step-by-step installation is in [INSTALL.md](INSTALL.md). This chapter is the reference.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | `postgresql://veritas@127.0.0.1:5544/veritas` | PostgreSQL 16+ with `vector` and `pg_trgm` available |
| `VERITAS_PUBLIC_URL` | request's base URL | public `https://` address; used in links, OAuth metadata, Telegram webhook |
| `VERITAS_SECRET` | generated into `var/session.key` | signs session cookies; **required** when the public URL is `https://` |
| `VERITAS_HTTPS` | unset | `1` marks cookies `Secure` |
| `VERITAS_VAR` | `./var` | local working directory (session key on a laptop) |
| `VERITAS_WORKER` | `1` | `0` disables background threads in this process |
| `VERITAS_POLL_SECONDS` | `1800` | worker's idle re-check interval (new jobs wake it at once); lower on an always-on server |
| `VERITAS_DEMO` | unset | `1` allows demo sign-in even for a non-demo club (never in production) |
| `DB_POOL`, `DB_POOL_MIN` | `8`, `0` | pool size; minimum 0 lets a serverless database scale to zero |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | | Sign in with Google |
| `GEMINI_API_KEY` | | the club's key (overrides the Settings page) |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_USERNAME`, `TELEGRAM_WEBHOOK_SECRET` | | the bot; the webhook secret defaults to the Telegram connection's secret |
| `SLACK_BOT_TOKEN`, `SLACK_SIGNING_SECRET` | | Slack |
| `DISCORD_BOT_TOKEN`, `DISCORD_PUBLIC_KEY` | | Discord |

A template is in `.env.example`.

## Deployment topologies

```mermaid
flowchart LR
  subgraph Free["B. Free club hosting"]
    R[Render free web service\nDocker image] --- N[(Neon free PostgreSQL)]
    AS1[Apps Script: ping every minute] --> R
  end
  subgraph Company["C. Own server"]
    RP[HTTPS reverse proxy] --> APP[app container] --- DB[(pgvector/pgvector:pg17)]
    BK[backup container\nnightly pg_dump, 14 days] --- DB
  end
  subgraph Laptop["A. Laptop"]
    RUN[./run.sh] --- LPG[(private PostgreSQL in ./var/pg)]
  end
```

- **Image:** `Dockerfile` (Python 3.13 slim, non-root user, `uvicorn --proxy-headers`). Not yet built on the development machine, whose Docker daemon was off; CI does not build it either.
- **Render:** `render.yaml` blueprint, health check `/hooks/ping`.
- **Compose:** `docker-compose.yml` with `db`, `app` (bound to `127.0.0.1:8000`), `backup`.

## Real limits of the free setup

| Service | Limit | Effect on Veritas |
|---|---|---|
| Render free web | sleeps after 15 min idle, ~1 min to wake, may restart any time, disk wiped on restart, 750 instance-hours a month per workspace | the Apps Script's one-minute ping keeps it awake (~744 h), so use one free service per workspace; files live in PostgreSQL |
| Render free Postgres | deleted 30 days after creation | do not use |
| Neon free | 1 GB storage, 100 CU-hours a month, scales to zero after 5 min, 5 GB transfer, 6 h restore history | pool minimum 0, worker re-check every 30 min, ping does not touch the database; recordings are stored only until read |
| Apps Script (gmail.com) | 90 min trigger runtime a day, 20,000 mail reads and URL fetches a day, 100 mail recipients a day | a quiet minute costs about a second; mail answers capped at 100 a day |
| Telegram | retries undelivered webhooks for an unpublished while | a long outage can lose group messages |
| Slack | three retries within about five minutes | a longer outage loses those messages |
| Discord | live messages only over a websocket | polled every 2 minutes |
| Gemini Transcribe 1 | diarization up to 15 minutes of audio per request | longer recordings are transcribed without speaker labels unless split |

## Backups, export and restore

| What | Where | How often | Restore |
|---|---|---|---|
| Full export (wiki Markdown, sources, facts CSV, tables JSON) | club Drive "Veritas backups" | weekly, keeps 8 (Apps Script) | readable on its own; `data/*.json` for re-import (no importer yet) |
| Full export | download from Settings | on demand (core) | as above |
| `pg_dump -Fc` | `./backups` | nightly, keeps 14 (compose) | `pg_restore --clean` |
| Neon history | Neon | continuous, 6 h on free | Neon console |

## Monitoring and logs

- `/healthz` checks the database and returns the memory version; `/hooks/ping` checks only the process.
- Uvicorn logs to stdout; failed jobs keep their error in `jobs.error` and appear on `/sources` ("Recent imports") and `/settings` (queue).
- Connection cards show last sync and the last error; model usage is on Settings.
- Core reads are in `access_log`.

## Troubleshooting

| Symptom | Likely cause and fix |
|---|---|
| Nothing arrives from Gmail | the script's `install` was not run, or `VERITAS_URL`/`VERITAS_TOKEN` are wrong: check the script's Executions page; `/hooks/apps-script` answers 401 for a wrong token |
| A vendor's mail is missing | it is in quarantine (Review → Unknown sender): trust the sender |
| The bot ignores group messages | privacy mode is still on in BotFather |
| Everyone is signed out after a restart | `VERITAS_SECRET` is not set |
| Photos and recordings say "waiting for the model" | no key, the cap is reached, or the free tier refused Core material |
| A figure is in the wrong category or event | fix it in review (discard, or "both are right"), merge or split the name; the rule-based reader is tuned on the demo |
| Pages look stale after a direct database edit | call `db.bump()` or any write through the app; caches key on the memory version |
| `could not open extension control file "vector"` | install pgvector for your PostgreSQL version |
