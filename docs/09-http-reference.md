# 9. HTTP reference

**Auth column:** *session* = signed-in member (cookie); *core/admin* = real person is core or technical admin; *bearer* as noted. All POSTs with a session must be same-origin. Every "not found or not allowed" answer is the same 404 page.

## Pages (session)

| Method | Path | Screen | Extra rule |
|---|---|---|---|
| GET | `/` | home | redirects to `/setup` if no club |
| GET | `/ask?q=` | answer (or past attempts for "did we ever…") | |
| GET | `/wiki`, `/wiki/{slug}`, `/wiki/money` | wiki index, page, all amounts | |
| GET | `/source/{id}?p={passage}&frag=1` | original with a passage highlighted; `frag=1` returns the drawer fragment | |
| GET | `/timeline?season=&kind=&team=` | year view | |
| GET | `/map`, `/map/{slug}` | connections map | |
| GET | `/tasks?show=open\|mine\|outsiders\|done` | promise tracker | |
| GET | `/meetings`, `/meetings/{id}` | meetings and minutes | |
| GET | `/review` | review queue | core or lead |
| GET | `/sources` | connections and recently filed | |
| GET | `/import/{job}` | import progress and summary | |
| GET | `/people` | members, posts, terms, Core access log | |
| GET | `/handover/{post}` | handover pack | |
| GET | `/exit/{person}` | exit interview | core or that person |
| GET | `/playbook/{slug}`, `/ideas?q=`, `/digest`, `/start`, `/knows?q=`, `/time-machine?on=&slug=` | club features | |
| GET | `/connect/{google\|telegram\|extension\|ai\|slack\|discord}` | setup guides, tokens, simulator | secrets shown to core/admin only |
| GET | `/settings` | model key, tier, cap, usage, export | core/admin |
| GET | `/export.zip` | full export | core |

## Actions (session, POST)

| Path | Does | Rule |
|---|---|---|
| `/questions` | route a question to a member or the committee | |
| `/questions/{id}/answer` | answer a routed question (filed as a source) | the recipient |
| `/capture` | quick capture of one line | |
| `/review/{id}` with `action` | `first`, `second`, `both`, `confirm`, `discard`, `merge`, `different`, `trust`, `accept`, `delete`, `ack`, `skip`; JSON reply when `Accept: application/json` | core or lead |
| `/facts/{id}/done`, `/facts/{id}/confirm-task` | promise tracker | owner or core |
| `/facts/{id}/level` | set level, open a money figure to members | core |
| `/entities/{id}/merge`, `/entities/{id}/split` | names | core or lead |
| `/import` (multipart `files`) | queue a bulk import | core, lead, admin |
| `/meetings/upload`, `/meetings/{id}/speakers` | recordings and transcripts; name speakers | members; naming: core or lead |
| `/source/{id}/forget`, `/connections/{id}/toggle`, `/connections/{id}/forget` | remove and forget; pause | core/admin |
| `/people/add`, `/people/handover` | invite; move a post | core/admin |
| `/view-as`, `/view-as/clear` | narrowed view | core/admin |
| `/exit/{person}/answer`, `/exit/{person}/send` | file an answer; send questions on Telegram | person or core; core |
| `/settings/model` | key (`-` removes), tier, cap, provider | core/admin |
| `/connect/extension/token`, `/connect/tokens/{id}/revoke` | panel tokens | own |
| `/connect/telegram/link`, `/connect/telegram/simulate` | one-time link code; simulator | |
| `/theme`, `/signout` | | |

## Sign-in and setup

| Method | Path | Notes |
|---|---|---|
| GET | `/signin?next=` | Google button when configured; member picker for a demo club |
| POST | `/signin/demo` | demo club (or `VERITAS_DEMO=1`) only; 403 otherwise |
| GET | `/auth/google` → `/auth/callback` | OpenID Connect, scopes `openid email profile`, state checked, ID token audience and `email_verified` checked, invited e-mails only |
| GET | `/setup?step=` | first run |
| POST | `/setup/club`, `/setup/members`, `/setup/sources`, `/setup/finish`, `/setup/demo` | `/setup/demo` replaces a demo club; refuses over a real club unless core |

## Machine endpoints

| Method | Path | Auth | Body and reply |
|---|---|---|---|
| POST | `/hooks/apps-script` | `Bearer <club_mail secret>` (any Google connection's secret) | `{items: [...], simulated?: bool}` → `{ok, results: [{id, status}], replies: [{messageId, threadId, to, body}]}`; at most 50 items |
| GET | `/hooks/ping` | none | `{ok: true}`, touches no database (safe to call every minute) |
| GET | `/hooks/backup` | `Bearer <club_mail secret>` | the export zip, built from the current president's view |
| POST | `/hooks/telegram` | `X-Telegram-Bot-Api-Secret-Token` | Telegram `Update` |
| POST | `/hooks/slack` | Slack signature | Events API; answers `url_verification` |
| POST | `/hooks/discord` | Ed25519 signature | interactions; PING → PONG; `/ask` → type 4 reply |
| GET | `/api/jobs/{id}` | session | `{status, progress, total, summary, error}` |
| GET | `/api/context/{slug}?core=0\|1` | session | `{text, left_out, level, includes_core, can_include_core}` |
| GET | `/api/ext/me` | `Bearer vt_panel_…` | `{name, role, club, posts}` |
| POST | `/api/ext/ask` | panel | `{q, selection}` → answer with `mode`, `values`, `disputed`, `passages`, `related`, `ask` |
| POST | `/api/ext/recall` | panel | `{text, subject}` → `{query, found, options: [{insert, attribute, subject, disputed, source, date, url, said, level, status}]}` |
| POST | `/api/ext/check` | panel | `{body, subject, recipients}` → `{ok, warnings: [{kind: disagrees\|restricted, text, message, url}]}` |
| GET | `/api/ext/context?topic=&core=` | panel | brief for the named entity |
| OPTIONS | `/api/ext/*` | — | CORS for `chrome-extension://` origins |
| POST | `/mcp` | `Bearer` (MCP or panel token) | JSON-RPC: `initialize`, `tools/list`, `tools/call`, `ping`, `resources/list`, `prompts/list` |
| GET | `/.well-known/oauth-protected-resource[/mcp]`, `/.well-known/oauth-authorization-server`, `/.well-known/openid-configuration` | none | OAuth metadata |
| POST | `/oauth/register` | none | dynamic client registration (`https://` or localhost redirect URIs) |
| GET/POST | `/oauth/authorize` | session | consent page; issues a 5-minute single-use code |
| POST | `/oauth/token` | PKCE | `authorization_code` and `refresh_token` grants |

## Other

`/manifest.webmanifest`, `/sw.js` (caches only `/static/`; pages are never cached because they are per viewer), `/static/*`, `/healthz` (`{ok, version}`, queries the database), `/connect/extension.zip`, `/connect/files/{Code.gs|appsscript.json}`.
