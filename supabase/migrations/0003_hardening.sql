-- =====================================================================
-- 0003_hardening.sql — abuse limits on the public insert path
--
-- Anonymous INSERT is required (respondents are not logged in), which means
-- anyone with a published form's link can post to it in a loop. Postgres has
-- no built-in rate limiting, so this is a trigger.
--
-- This is a speed bump, not bot protection. It stops a naive script and an
-- accidental double-submit; it does not stop a distributed flood. Real bot
-- protection (Cloudflare Turnstile) needs server-side token verification,
-- which reintroduces an Edge Function — worth adding when someone actually
-- abuses a form, not before.
-- =====================================================================

-- Tunable without a migration: select set_config or just edit and re-run.
create or replace function public.max_submissions_per_hour()
returns integer
language sql
immutable
as $$ select 120 $$;


create or replace function public.enforce_submission_rate_limit()
returns trigger
language plpgsql
security definer          -- must see rows the inserting anon role cannot
set search_path = public
as $$
declare
  recent integer;
begin
  select count(*) into recent
  from public.submissions
  where form_id = new.form_id
    and created_at > now() - interval '1 hour';

  if recent >= public.max_submissions_per_hour() then
    raise exception
      'Too many responses for this form in the last hour. Try again later.'
      using errcode = 'check_violation';
  end if;

  return new;
end;
$$;

create trigger submissions_rate_limit
  before insert on public.submissions
  for each row execute function public.enforce_submission_rate_limit();


-- Cap answers per submission so one POST can't insert ten thousand rows.
create or replace function public.enforce_answers_per_submission()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
declare
  existing integer;
begin
  select count(*) into existing
  from public.answers
  where submission_id = new.submission_id;

  if existing >= 200 then
    raise exception 'Too many answers for one submission.'
      using errcode = 'check_violation';
  end if;

  return new;
end;
$$;

create trigger answers_per_submission_cap
  before insert on public.answers
  for each row execute function public.enforce_answers_per_submission();
