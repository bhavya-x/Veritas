# Installing Veritas

Three ways to run it. All three use the same code and one PostgreSQL database (with `pgvector`).

| | Cost | Reachable by | Good for |
|---|---|---|---|
| **A. On your laptop** | free | you only | trying it, the demo club |
| **B. Free hosting** (Render + Neon) | free | everyone, over HTTPS | a college club |
| **C. Your own server** (Docker) | your server | your network | a company |

## A. Laptop

```sh
brew install postgresql@18 pgvector        # macOS; on Linux install PostgreSQL 16+ and postgresql-NN-pgvector
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh                                   # private database in ./var/pg, app on http://127.0.0.1:8000
```

Open the address, choose **Open the demo club**, and sign in as different members. Hosted AI assistants (Claude, ChatGPT) cannot reach `127.0.0.1`; use B or C for MCP.

## B. Free hosting for a club

You need: a Neon account, a Render account (both sign in with GitHub or Google), and the club's Google account.

1. **Database.** On neon.com create a project (region: Singapore or Mumbai if offered). Copy the connection string (`postgresql://…?sslmode=require`).
2. **App.** On render.com: New → Blueprint → this repository and branch. It reads `render.yaml`. Fill in `DATABASE_URL` (from Neon) and `VERITAS_PUBLIC_URL` (the `https://….onrender.com` address Render shows, or your own domain).
3. **Google sign-in.** console.cloud.google.com → new project → APIs & Services → OAuth consent screen (External, app name, support email; only the basic `openid email profile` scopes, so no verification is needed) → Credentials → OAuth client ID, type *Web application*, redirect URI `https://YOUR-ADDRESS/auth/callback`. Put the ID and secret in Render.
4. Open the address, **Set up your club**, paste the member list, switch on sources.
5. **Club mail, Drive, Calendar:** follow `/connect/google` inside the app (five minutes in the club account).
6. **Telegram:** @BotFather → `/newbot`, then `/setprivacy` → Disable. Put `TELEGRAM_BOT_TOKEN` and `TELEGRAM_BOT_USERNAME` in Render. The app registers its webhook when it starts.
7. **Model key:** Settings → paste the Gemini key, choose the tier, set a monthly cap.

### The real limits of free hosting

- **Render free web service** sleeps after 15 minutes without traffic and takes about a minute to wake; it may restart at any time; its disk is wiped on every restart (Veritas keeps all files in PostgreSQL for this reason); 750 free hours a month per workspace. The Apps Script calls the app every minute, which keeps it awake: that is about 744 hours a month, inside the 750, so **run only one free service in that Render workspace**. If the hours run out, Render suspends the service until the 1st; nothing is lost, the Apps Script keeps retrying and catches up.
- **Intake while asleep:** the Apps Script wakes the app, waits, and only moves its bookmark after the app has accepted the items, so mail is never skipped. Telegram keeps retrying undelivered webhooks for a while (it does not publish how long), so a long outage can lose Telegram messages. Discord is polled every two minutes and catches up. Slack retries a failed event three times within about five minutes; anything longer loses those Slack messages.
- **Neon free:** 1 GB storage, 100 compute-hours a month, scales to zero after 5 minutes idle (first query after that waits about half a second), 5 GB transfer a month, 6 hours of point-in-time restore. A club's text fits easily; recordings and large PDFs fill it quickly, so the app stores them only until they are read. Check usage in the Neon console.
- **Apps Script (free gmail.com account):** triggers may run 90 minutes a day in total; a quiet one-minute check takes about a second, so roughly half of that. 20,000 mail reads and 20,000 web requests a day. Answers by mail count against 100 recipients a day.
- **Do not use Render's free PostgreSQL**: it is deleted 30 days after creation.

### Backups on free hosting

- Every week the Apps Script saves a full export into the club's Drive folder **Veritas backups** and keeps the last eight.
- Neon keeps 6 hours of history and one manual snapshot on the free plan.
- The core committee can download a full export at any time (Settings → Export): the wiki as Markdown, every source, all facts as CSV, tables as JSON.

## C. A company server (Docker)

```sh
cp .env.example .env        # fill in VERITAS_PUBLIC_URL, VERITAS_SECRET, POSTGRES_PASSWORD, GOOGLE_*, GEMINI_API_KEY
docker compose up -d
```

This starts PostgreSQL with pgvector, the app on `127.0.0.1:8000`, and a backup container that writes a `pg_dump` to `./backups` every night and keeps 14 days. Put your HTTPS reverse proxy in front (for example Caddy: `memory.example.com { reverse_proxy 127.0.0.1:8000 }`).

- To use your own model provider, choose *OpenAI-compatible endpoint* on the Settings page and give its base URL and model name.
- Restore: `docker compose exec -T db pg_restore -U veritas -d veritas --clean < backups/veritas-YYYY-MM-DD.dump`.
- Google sign-in for a Workspace domain: make the OAuth consent screen *Internal*.

## Install the browser panel

Inside the app: your name → **Browser panel**. Download, then `chrome://extensions` → Developer mode → Load unpacked. Create a panel token on the same page and paste it with the club address.

## Connect your own AI

Your name → **Your AI assistant**. Add `https://YOUR-ADDRESS/mcp` as a custom connector; you sign in as yourself.
