-- =====================================================================
-- 0002_rls.sql — Row Level Security
--
-- READ THIS BEFORE CHANGING ANYTHING IN THIS FILE.
--
-- The browser holds the Supabase anon key, and that key is public by design
-- (it ships in the JS bundle of a public GitHub Pages repo). These policies
-- are therefore the ONLY thing standing between one customer's response data
-- and the entire internet. A missing policy here is a data breach, not a bug.
--
-- Two audiences:
--   owner (authenticated) — full control of their own forms, nothing else
--   respondent (anon)     — may READ a published form's questions and
--                           INSERT a submission. May never read any response,
--                           including one they just wrote.
--
-- Auth is Clerk, not Supabase Auth, so `auth.uid()` is unusable here — it
-- reads a uuid out of Supabase Auth's own `sub` claim and casts it, and
-- Clerk's ids ("user_2abc…") aren't uuids. Every ownership check below reads
-- `auth.jwt()->>'sub'` directly as text instead.
-- =====================================================================

alter table public.forms       enable row level security;
alter table public.questions   enable row level security;
alter table public.submissions enable row level security;
alter table public.answers     enable row level security;
alter table public.analyses    enable row level security;

-- Deny by default: with RLS on and no matching policy, access is refused.
-- Everything below is an explicit grant.


-- ------------------------------------------------------------- forms ------
create policy forms_owner_all on public.forms
  for all
  to authenticated
  using      ((auth.jwt()->>'sub') = owner_id)
  with check ((auth.jwt()->>'sub') = owner_id);

-- A published form is readable by anyone with the link — that is the product.
-- Note this exposes `name` and `design` (branding is meant to be seen) and
-- `owner_id` (an opaque Clerk user id). It does NOT expose any response.
create policy forms_public_read on public.forms
  for select
  to anon
  using (status = 'published');


-- --------------------------------------------------------- questions ------
create policy questions_owner_all on public.questions
  for all
  to authenticated
  using (exists (
    select 1 from public.forms f
    where f.id = questions.form_id and f.owner_id = (auth.jwt()->>'sub')
  ))
  with check (exists (
    select 1 from public.forms f
    where f.id = questions.form_id and f.owner_id = (auth.jwt()->>'sub')
  ));

create policy questions_public_read on public.questions
  for select
  to anon
  using (
    not is_archived
    and exists (
      select 1 from public.forms f
      where f.id = questions.form_id and f.status = 'published'
    )
  );


-- ------------------------------------------------------- submissions ------
-- INSERT only. There is deliberately no anon SELECT policy: a respondent
-- must not be able to read submissions, their own included.
create policy submissions_public_insert on public.submissions
  for insert
  to anon
  with check (exists (
    select 1 from public.forms f
    where f.id = submissions.form_id and f.status = 'published'
  ));

create policy submissions_owner_read on public.submissions
  for select
  to authenticated
  using (exists (
    select 1 from public.forms f
    where f.id = submissions.form_id and f.owner_id = (auth.jwt()->>'sub')
  ));

create policy submissions_owner_delete on public.submissions
  for delete
  to authenticated
  using (exists (
    select 1 from public.forms f
    where f.id = submissions.form_id and f.owner_id = (auth.jwt()->>'sub')
  ));


-- ----------------------------------------------------------- answers ------
-- Same shape, one join deeper. The question must belong to the same form as
-- the submission, or a respondent could staple answers onto another form.
--
-- This check needs to read `submissions` to find the answer's form, but anon
-- has no SELECT policy on submissions (deliberately — a respondent must not
-- read back their own answer, see above). Under RLS, a `with check` runs as
-- the inserting role, so a plain join against submissions here would see
-- zero rows even for the submission anon just inserted a moment ago in the
-- same request — every anon answer insert would fail. The security-definer
-- function below reads unfiltered (same pattern as the rate-limit triggers
-- in 0003_hardening.sql) so the check can see the submission without
-- granting anon a SELECT policy that would let it read back the row.
create or replace function public.can_insert_answer(p_submission_id uuid, p_question_id uuid)
returns boolean
language sql
security definer
set search_path = public
as $$
  select exists (
    select 1
    from public.submissions s
    join public.forms f     on f.id = s.form_id
    join public.questions q on q.id = p_question_id
    where s.id = p_submission_id
      and f.status = 'published'
      and q.form_id = f.id
      and not q.is_archived
  );
$$;

create policy answers_public_insert on public.answers
  for insert
  to anon
  with check (public.can_insert_answer(answers.submission_id, answers.question_id));

create policy answers_owner_read on public.answers
  for select
  to authenticated
  using (exists (
    select 1
    from public.submissions s
    join public.forms f on f.id = s.form_id
    where s.id = answers.submission_id and f.owner_id = (auth.jwt()->>'sub')
  ));


-- ---------------------------------------------------------- analyses ------
-- Owner-only in every direction. The owner's own browser writes these after
-- calling the AI provider with their key, so it needs insert and update too.
create policy analyses_owner_all on public.analyses
  for all
  to authenticated
  using (exists (
    select 1
    from public.answers a
    join public.submissions s on s.id = a.submission_id
    join public.forms f       on f.id = s.form_id
    where a.id = analyses.answer_id and f.owner_id = (auth.jwt()->>'sub')
  ))
  with check (exists (
    select 1
    from public.answers a
    join public.submissions s on s.id = a.submission_id
    join public.forms f       on f.id = s.form_id
    where a.id = analyses.answer_id and f.owner_id = (auth.jwt()->>'sub')
  ));
