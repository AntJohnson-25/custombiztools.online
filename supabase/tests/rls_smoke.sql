-- =====================================================================
-- rls_smoke.sql — run this in the Supabase SQL editor after applying
-- migrations 0001-0003. It asserts the leak cases, not the happy path:
-- the happy path fails loudly during development, a leak does not.
--
-- Auth is Clerk: there is no `auth.users` row to create and no `auth.uid()`
-- to read. Policies read `auth.jwt()->>'sub'` as text, so this test sets the
-- `sub` claim directly to fake Clerk-shaped ids ("user_alice_test").
-- A prior version of this test set `sub` too, but the *policies* read
-- `auth.uid()` (a uuid cast) — so it could print PASS while asserting
-- against a claim the real policies never look at. Don't reintroduce that.
--
-- Safe to run against a project with real data: everything happens inside a
-- transaction that ROLLBACKs at the end.
-- =====================================================================

begin;

-- ---- as Alice: create a published form with one question -------------
set local role authenticated;
set local request.jwt.claims = '{"sub":"user_alice_test","role":"authenticated"}';

insert into public.forms (id, owner_id, name, slug, status) values
  ('aaaaaaaa-0000-0000-0000-000000000001',
   'user_alice_test',
   'Alice form', 'alice-form-test', 'published');

insert into public.questions (id, form_id, text, type) values
  ('aaaaaaaa-0000-0000-0000-000000000002',
   'aaaaaaaa-0000-0000-0000-000000000001', 'How was it?', 'text');

-- ---- as an anonymous respondent --------------------------------------
set local role anon;
set local request.jwt.claims = '{"role":"anon"}';

-- Should SUCCEED: the form is published, so its questions are readable.
do $$
begin
  if (select count(*) from public.questions) <> 1 then
    raise exception 'FAIL: anon cannot read a published form''s questions';
  end if;
end $$;

-- Should SUCCEED: anon may submit. Note the client-side id — see README,
-- anon has no SELECT so INSERT ... RETURNING is unavailable.
insert into public.submissions (id, form_id) values
  ('cccccccc-0000-0000-0000-000000000001',
   'aaaaaaaa-0000-0000-0000-000000000001');

insert into public.answers (submission_id, question_id, value) values
  ('cccccccc-0000-0000-0000-000000000001',
   'aaaaaaaa-0000-0000-0000-000000000002', 'it was fine');

-- THE CRITICAL ASSERTION: anon must not read back any response.
do $$
begin
  if (select count(*) from public.submissions) <> 0 then
    raise exception 'LEAK: anon can read submissions';
  end if;
  if (select count(*) from public.answers) <> 0 then
    raise exception 'LEAK: anon can read answers';
  end if;
end $$;

-- ---- as Bob: a different authenticated user --------------------------
set local role authenticated;
set local request.jwt.claims = '{"sub":"user_bob_test","role":"authenticated"}';

do $$
begin
  -- Bob may see Alice's form only because it is published (that is intended).
  -- He must not see a single response to it.
  if (select count(*) from public.submissions) <> 0 then
    raise exception 'LEAK: another user can read Alice''s submissions';
  end if;
  if (select count(*) from public.answers) <> 0 then
    raise exception 'LEAK: another user can read Alice''s answers';
  end if;
end $$;

-- Bob must not be able to edit Alice's form. UPDATE under RLS silently
-- affects zero rows rather than erroring, so assert the row count.
do $$
declare
  touched integer;
begin
  update public.forms set name = 'hijacked'
   where id = 'aaaaaaaa-0000-0000-0000-000000000001';
  get diagnostics touched = row_count;
  if touched <> 0 then
    raise exception 'LEAK: another user can update Alice''s form';
  end if;
end $$;

-- ---- as Alice again: she can see her own responses -------------------
set local role authenticated;
set local request.jwt.claims = '{"sub":"user_alice_test","role":"authenticated"}';

do $$
begin
  if (select count(*) from public.submissions) <> 1 then
    raise exception 'FAIL: owner cannot read their own submissions';
  end if;
end $$;

select 'ALL RLS ASSERTIONS PASSED' as result;

rollback;
