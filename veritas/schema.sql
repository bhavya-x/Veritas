-- Veritas: one PostgreSQL store for sources, facts, wiki inputs, access and jobs.
create extension if not exists vector;
create extension if not exists pg_trgm;

do $$ begin
  create type access_level as enum ('club', 'team', 'core', 'personal');
exception when duplicate_object then null; end $$;
do $$ begin
  create type role_kind as enum ('core', 'lead', 'member', 'junior', 'alumni', 'advisor');
exception when duplicate_object then null; end $$;
do $$ begin
  create type fact_status as enum ('new', 'confirmed', 'disputed', 'replaced');
exception when duplicate_object then null; end $$;

create table if not exists club (
  id int primary key default 1 check (id = 1),
  name text not null,
  short_name text,
  address text,              -- the club mail address
  settings jsonb not null default '{}'::jsonb,
  setup_step int not null default 0,
  is_demo boolean not null default false,
  created_at timestamptz not null default now()
);

create table if not exists teams (
  id serial primary key,
  name text not null unique,
  slug text not null unique
);

create table if not exists people (
  id serial primary key,
  name text not null,
  email text unique,
  phone text,
  telegram_id bigint unique,
  telegram_username text,
  slack_id text,
  discord_id text,
  is_admin boolean not null default false,   -- technical admin: settings only, no extra content
  invited boolean not null default true,
  last_seen_at timestamptz,
  prev_seen_at timestamptz,
  created_at timestamptz not null default now()
);

create table if not exists posts (
  id serial primary key,
  title text not null,
  role role_kind not null,
  team_id int references teams(id) on delete set null,
  unique (title, team_id)
);

create table if not exists terms (
  id serial primary key,
  post_id int not null references posts(id) on delete cascade,
  person_id int not null references people(id) on delete cascade,
  starts_on date not null,
  ends_on date,
  created_at timestamptz not null default now()
);
create index if not exists terms_person on terms(person_id);

create table if not exists connections (
  id serial primary key,
  kind text not null,              -- club_mail, drive, calendar, telegram, whatsapp, slack, discord, meetings, bulk, capture, personal_mail
  label text not null,
  enabled boolean not null default true,
  simulated boolean not null default false,
  default_level access_level not null default 'club',
  default_team_id int references teams(id) on delete set null,
  owner_id int references people(id) on delete cascade,   -- personal mailboxes
  config jsonb not null default '{}'::jsonb,
  secret text,
  status text not null default 'not connected',
  last_sync_at timestamptz,
  last_error text,
  created_at timestamptz not null default now()
);

create table if not exists sources (
  id serial primary key,
  connection_id int references connections(id) on delete cascade,
  kind text not null,              -- email, chat, file, sheet, transcript, calendar, note, image, minutes
  external_id text,
  title text not null,
  author_name text,
  author_email text,
  author_person_id int references people(id) on delete set null,
  author_is_outsider boolean not null default false,
  organisation text,               -- for outsiders: the company they speak for
  origin text not null,            -- "Club mail", "WhatsApp export: Sprint core" ...
  occurred_at timestamptz not null,
  received_at timestamptz not null default now(),
  body text not null default '',   -- as received, after secret masking
  body_hash text not null,
  level access_level not null default 'club',
  team_id int references teams(id) on delete set null,
  owner_id int references people(id) on delete cascade,
  level_override boolean not null default false,
  status text not null default 'active',   -- active | quarantined
  duplicate_of int references sources(id) on delete set null,
  parent_id int references sources(id) on delete cascade,   -- attachment -> mail
  flags jsonb not null default '{}'::jsonb,
  meta jsonb not null default '{}'::jsonb,
  version int not null default 1
);
create unique index if not exists sources_external on sources(connection_id, external_id) where external_id is not null;
create index if not exists sources_hash on sources(body_hash);

create table if not exists passages (
  id serial primary key,
  source_id int not null references sources(id) on delete cascade,
  version int not null default 1,
  is_current boolean not null default true,
  ordinal int not null,
  start_at int not null,
  end_at int not null,
  text text not null,
  speaker text,
  speaker_person_id int references people(id) on delete set null,
  said_at timestamptz,
  msg_hash text,                   -- chat message identity, used to skip re-imported messages
  level access_level not null,
  team_id int references teams(id) on delete set null,
  owner_id int references people(id) on delete cascade,
  is_money boolean not null default false,
  money_open boolean not null default false,
  tsv tsvector generated always as (to_tsvector('simple', coalesce(speaker, '') || ' ' || text)) stored,
  embedding vector(768)
);
create index if not exists passages_tsv on passages using gin(tsv);
create index if not exists passages_source on passages(source_id);
create unique index if not exists passages_msg on passages(source_id, msg_hash) where msg_hash is not null;

create table if not exists entities (
  id serial primary key,
  kind text not null,              -- person, event, team, sponsor, vendor, place, project
  name text not null,
  slug text not null unique,
  person_id int references people(id) on delete set null,
  team_id int references teams(id) on delete set null,
  owner_team_id int references teams(id) on delete set null,   -- which team runs this event
  merged_into int references entities(id) on delete set null,
  created_at timestamptz not null default now()
);

create table if not exists aliases (
  id serial primary key,
  entity_id int not null references entities(id) on delete cascade,
  alias text not null,
  norm text not null,
  origin text not null default 'auto',   -- auto | manual | member-list
  unique (entity_id, norm)
);
create index if not exists aliases_norm on aliases(norm);
create index if not exists aliases_trgm on aliases using gin(norm gin_trgm_ops);

create table if not exists facts (
  id serial primary key,
  kind text not null,              -- amount, date, decision, task, promise, contact, responsibility, attendance, note
  attribute text not null,         -- "venue cost", "event date", ...
  fact_key text not null,          -- normalised subject+attribute, used to spot updates and contradictions
  subject_id int references entities(id) on delete set null,
  statement text not null,         -- readable sentence, built from the quote
  quote text not null,             -- exact words in the passage
  value text,                      -- exact figure / date as written
  value_num numeric,               -- parsed from the exact figure, never estimated
  currency text,
  date_value date,
  due_date date,
  owner_person_id int references people(id) on delete set null,
  attributed_to text,              -- outsider claims: "Shree Sai Decorators said"
  said_by_person_id int references people(id) on delete set null,
  passage_id int not null references passages(id) on delete cascade,
  source_id int not null references sources(id) on delete cascade,
  quote_start int not null,
  quote_end int not null,
  status fact_status not null default 'new',
  replaced_by int references facts(id) on delete set null,
  replaced_note text,              -- superseded | edited out | resolved in review
  is_update boolean not null default false,
  until_date date,
  confidence real not null default 0.8,
  extractor text not null default 'rules',
  level access_level not null,
  team_id int references teams(id) on delete set null,
  owner_id int references people(id) on delete cascade,
  is_money boolean not null default false,
  money_open boolean not null default false,   -- admin override: members may see this figure (never juniors)
  level_override boolean not null default false,
  task_done boolean not null default false,
  task_confirmed boolean not null default false,
  observed_at timestamptz not null,
  confirmed_by int references people(id) on delete set null,
  confirmed_at timestamptz,
  created_at timestamptz not null default now()
);
create index if not exists facts_key on facts(fact_key);
create index if not exists facts_subject on facts(subject_id);
create index if not exists facts_source on facts(source_id);
create index if not exists facts_text on facts using gin(to_tsvector('simple', attribute || ' ' || statement));

create table if not exists fact_entities (
  fact_id int not null references facts(id) on delete cascade,
  entity_id int not null references entities(id) on delete cascade,
  role text not null default 'mentioned',
  primary key (fact_id, entity_id)
);

create table if not exists reviews (
  id serial primary key,
  kind text not null,              -- conflict, money, deadline, unsure, merge, quarantine, instruction
  reason text not null,
  fact_id int references facts(id) on delete cascade,
  other_fact_id int references facts(id) on delete cascade,
  entity_id int references entities(id) on delete cascade,
  other_entity_id int references entities(id) on delete cascade,
  source_id int references sources(id) on delete cascade,
  status text not null default 'open',
  resolution text,
  resolved_by int references people(id) on delete set null,
  resolved_at timestamptz,
  created_at timestamptz not null default now()
);
create index if not exists reviews_open on reviews(status);

create table if not exists questions (
  id serial primary key,
  asked_by int references people(id) on delete cascade,
  text text not null,
  via text not null default 'web',
  routed_to int references people(id) on delete set null,
  status text not null default 'open',
  answer text,
  answer_source_id int references sources(id) on delete set null,
  created_at timestamptz not null default now(),
  answered_at timestamptz
);

create table if not exists access_log (
  id bigserial primary key,
  person_id int references people(id) on delete set null,
  via text not null,
  object_kind text not null,
  object_id int not null,
  note text,
  at timestamptz not null default now()
);

create table if not exists usage (
  id bigserial primary key,
  at timestamptz not null default now(),
  provider text not null,
  model text not null,
  purpose text not null,
  input_tokens int not null default 0,
  output_tokens int not null default 0,
  cost_usd numeric(12, 6) not null default 0,
  ok boolean not null default true,
  note text
);

create table if not exists jobs (
  id serial primary key,
  kind text not null,
  payload jsonb not null default '{}'::jsonb,
  status text not null default 'queued',   -- queued, running, done, failed, waiting
  progress int not null default 0,
  total int not null default 0,
  summary jsonb not null default '{}'::jsonb,
  error text,
  attempts int not null default 0,
  run_after timestamptz not null default now(),
  created_by int references people(id) on delete set null,
  created_at timestamptz not null default now(),
  finished_at timestamptz
);

create table if not exists memory_version (
  id int primary key default 1 check (id = 1),
  n bigint not null default 0
);
insert into memory_version (id, n) values (1, 0) on conflict do nothing;

create table if not exists api_tokens (
  id serial primary key,
  person_id int not null references people(id) on delete cascade,
  kind text not null,              -- panel | mcp
  label text not null,
  token_hash text not null unique,
  created_at timestamptz not null default now(),
  last_used_at timestamptz
);

create table if not exists oauth_clients (
  client_id text primary key,
  name text not null,
  redirect_uris jsonb not null,
  created_at timestamptz not null default now()
);
create table if not exists oauth_codes (
  code_hash text primary key,
  client_id text not null references oauth_clients(client_id) on delete cascade,
  person_id int not null references people(id) on delete cascade,
  redirect_uri text not null,
  challenge text not null,
  expires_at timestamptz not null
);
create table if not exists chat_groups (
  id serial primary key,
  channel text not null,            -- telegram | slack | discord
  chat_id text not null,
  title text,
  level access_level not null default 'club',
  team_id int references teams(id) on delete set null,
  unique (channel, chat_id)
);
create table if not exists chat_members (
  channel text not null,
  chat_id text not null,
  user_id text not null,            -- the platform's user id
  person_id int references people(id) on delete cascade,
  display text,
  primary key (channel, chat_id, user_id)
);
create table if not exists chat_links (
  channel text not null,
  user_id text not null,
  person_id int not null references people(id) on delete cascade,
  primary key (channel, user_id)
);
create table if not exists outbox (
  id bigserial primary key,
  channel text not null,
  chat_id text not null,
  text text not null,
  sent boolean not null default false,
  error text,
  created_at timestamptz not null default now()
);
create table if not exists reminders_sent (
  fact_id int not null references facts(id) on delete cascade,
  kind text not null,
  sent_on date not null,
  primary key (fact_id, kind, sent_on)
);

create table if not exists files (
  key text primary key,            -- sha256 of the content
  name text not null,
  mime text,
  size int not null,
  data bytea not null,
  created_at timestamptz not null default now()
);
create index if not exists passages_embedding on passages using hnsw (embedding vector_cosine_ops);
