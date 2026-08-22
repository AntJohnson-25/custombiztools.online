-- =====================================================================
-- 0001_schema.sql — tables, indexes, triggers
--
-- Port of the SQLite schema in backend/models.py, with three changes:
--   1. submission_id becomes a real `submissions` table. In SQLite it was a
--      loose string with no foreign key, so nothing stopped two answers from
--      claiming the same submission across different forms.
--   2. training_examples / local_model_meta are gone. The local scikit-learn
--      classifier does not survive the move to a static host — see README.
--   3. Every table carries owner-derivable lineage, because Row Level
--      Security (0002) is the only thing separating one customer from another.
--
-- Auth is Clerk, not Supabase Auth. Clerk user ids are strings ("user_2abc…")
-- read from the `sub` claim of the JWT Clerk mints, not rows in `auth.users`
-- — so owner_id is `text`, not `uuid`, and has no FK to `auth.users`.
--
-- Apply order: 0001 -> 0002 -> 0003.
-- =====================================================================

-- gen_random_uuid() lives here on older Postgres; harmless if already present.
create extension if not exists pgcrypto;


-- ------------------------------------------------------------- forms ------
create table public.forms (
  id          uuid primary key default gen_random_uuid(),
  owner_id    text not null default auth.jwt()->>'sub',
  name        text not null check (length(trim(name)) between 1 and 200),
  -- The public URL key. Separate from the id so a customer can have a
  -- readable link, and so the id is never guessable from the URL.
  slug        text not null unique
                check (slug ~ '^[a-z0-9][a-z0-9-]{2,63}$'),
  status      text not null default 'draft'
                check (status in ('draft', 'published', 'closed')),
  -- Branding, theme, copy — the `design` blob from branding.py.
  design      jsonb not null default '{}'::jsonb,
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now()
);

create index forms_owner_idx  on public.forms (owner_id, created_at desc);
create index forms_slug_idx   on public.forms (slug) where status = 'published';


-- --------------------------------------------------------- questions ------
create table public.questions (
  id           uuid primary key default gen_random_uuid(),
  form_id      uuid not null references public.forms (id) on delete cascade,
  text         text not null check (length(trim(text)) between 1 and 500),
  type         text not null
                 check (type in ('text', 'rating', 'multiple_choice', 'yes_no')),
  options      jsonb not null default '[]'::jsonb,
  order_index  integer not null default 0,
  is_required  boolean not null default false,
  -- Removing a question archives it. Answers already collected still point
  -- here, and deleting the row would orphan them (and cascade them away).
  is_archived  boolean not null default false
);

create index questions_form_idx on public.questions (form_id, order_index);


-- ------------------------------------------------------- submissions ------
-- One row per person who completed the form. This is what "responses" means
-- on the dashboard; `answers` below is one row per question answered.
create table public.submissions (
  id          uuid primary key default gen_random_uuid(),
  form_id     uuid not null references public.forms (id) on delete cascade,
  meta        jsonb not null default '{}'::jsonb,   -- user agent, etc.
  created_at  timestamptz not null default now()
);

create index submissions_form_idx on public.submissions (form_id, created_at desc);


-- ----------------------------------------------------------- answers ------
create table public.answers (
  id             uuid primary key default gen_random_uuid(),
  submission_id  uuid not null references public.submissions (id) on delete cascade,
  question_id    uuid not null references public.questions (id) on delete cascade,
  value          text
);

create index answers_submission_idx on public.answers (submission_id);
create index answers_question_idx   on public.answers (question_id);


-- ---------------------------------------------------------- analyses ------
-- Written by the form owner's browser after it calls the AI provider with
-- their own key. One row per answer; absent means "not analyzed yet".
create table public.analyses (
  answer_id   uuid primary key references public.answers (id) on delete cascade,
  sentiment   text check (sentiment in ('positive', 'neutral', 'negative')),
  score       real,
  emotion     text,
  topics      jsonb not null default '[]'::jsonb,
  confidence  real,
  status      text not null default 'pending'
                check (status in ('pending', 'complete', 'failed')),
  model       text,
  error       text,
  updated_at  timestamptz not null default now()
);

create index analyses_status_idx on public.analyses (status);


-- ------------------------------------------------------- updated_at -------
create or replace function public.touch_updated_at()
returns trigger
language plpgsql
as $$
begin
  new.updated_at = now();
  return new;
end;
$$;

create trigger forms_touch
  before update on public.forms
  for each row execute function public.touch_updated_at();

create trigger analyses_touch
  before update on public.analyses
  for each row execute function public.touch_updated_at();
