# TODO

Working notes for **Custom Inquiries**. Last updated 2026-08-16.
(Folder is still `sentiment-app/` — renaming it breaks `start.bat` and every
path in these notes, so it moves when the repo is first initialised, not before.)

Status: the **Python prototype works locally**; the **Supabase schema is
written but nothing is applied yet** and the web client does not exist.

---

## FIXED 2026-08-21 — logo/header not showing on the survey

Was actually two stacked bugs, both resolved:

1. `0004_storage.sql` had never been applied — the `branding` bucket didn't
   exist. Applied the bucket insert (the `create policy` statements had
   already been applied in some earlier partial run and errored as
   already-existing when re-run — harmless, left alone at the time).
2. Once the bucket existed, uploads still 403'd with "new row violates
   row-level security policy" — logged in as the correct Clerk user, with a
   valid `role: authenticated` JWT, and `forms.owner_id` matching `sub`
   exactly. Root cause: `branding_owner_write`/`_update`/`_delete` on
   `storage.objects` each ran `split_part(name, '/', 1)` inside a `exists
   (select ... from public.forms f where ...)` subquery. `public.forms` also
   has a `name` column (the form's title), so the unqualified `name`
   resolved to `f.name`, not the intended `storage.objects.name` — i.e. the
   policy was comparing a form's UUID against its own title text, which can
   never match. Every write was silently unsatisfiable regardless of auth
   being perfectly correct. Fixed by qualifying it as
   `storage.objects.name` in both `supabase/migrations/0004_storage.sql` and
   the live policies (dropped + recreated the three). Verified end-to-end:
   uploaded a logo + cover through `builder.html`, both render on `s.html`.

`supabase/migrations/0004_storage.sql` now has the corrected, live-matching
policy definitions (`storage.objects.name`, qualified). If this project is
ever rebuilt from the migrations from scratch, that file is correct as-is —
nothing further to paste.

- [x] Apply `0004_storage.sql`, fix the RLS bug it turned out to have, and
      confirm the logo renders on the public survey page. Done 2026-08-21 —
      see the two-bug writeup above. Verified end-to-end in the browser:
      uploaded a logo and cover image through `builder.html`, both render
      correctly on `s.html`.

---

## Beta v1 — scope, decided 2026-08-16

**Single tenant, concierge beta.** You are the only account. You build each beta
customer's form, they paste the link on their own site, you hand them the
dashboard or the PDF. Shipping the Python app as-is on a subdomain.

What that deliberately is *not*: self-serve signup. There is no owner concept in
the data model — `Form` has no `owner_id` and `Settings` is a single-row table,
so one API key and one logo serve the whole install. Multi-tenancy is the
Supabase + Clerk rewrite below, not v1.

Done for v1:

- [x] Operator password gate (`backend/auth.py`). Public surface is exactly:
      `GET /f/{id}`, `GET /api/forms/{id}`, `POST /api/forms/{id}/submit`,
      `/branding/*`, `/static/*`. Everything else 401s or bounces to `/signin`.
- [x] Copy-link button on the forms list — the distribution step.
- [x] Rating / yes-no / multiple-choice answers no longer sent for paid
      analysis. Was 3 billed calls on a 3-question submit; now 1.
- [x] Renamed to Custom Inquiries.

Still to do before it is live:

- [ ] **Host that runs Python.** GitHub Pages cannot — it is static only, and
      this needs a process plus a persistent disk for `data/sentiment.db` and
      `data/.keyfile`. Use GH Pages for the suite landing page on the apex and
      point `custominquiries.<domain>` at a small VPS.
- [ ] Set `CUSTOM_INQUIRIES_PASSWORD` and `CUSTOM_INQUIRIES_SECRET` in the
      environment. Without the password the app refuses all non-loopback
      requests — safe, but it looks like an outage.
- [ ] Set `CUSTOM_INQUIRIES_HTTPS=1` once TLS is terminating, so the session
      cookie gets the `Secure` flag.
- [ ] TLS + reverse proxy (Caddy gets certs automatically).
- [ ] Back up `data/` — SQLite plus the keyfile is the entire product state, and
      losing the keyfile means the stored API key can't be decrypted.

---

## Blocked — needs doing before anything else

- [x] **Install git** — found already present as a portable install at
      `F:\PortableGit`, not on PATH. Using the full path instead of
      installing a second copy.
- [x] `git init && git add -A` then **`git status` before committing**. Done
      2026-08-19: verified with my own eyes that `data/` (sentiment.db,
      .keyfile) was excluded before committing — nothing under `data/`
      appears in the initial commit.
- [x] First commit. Done 2026-08-19: 43 files on `main`
      (`366b8eb`). Not yet pushed to GitHub — no remote/account set up yet.
- [ ] **Choose a licence** before making the repo public

---

## Phase 1 — database

> ⛔ **Do not apply these migrations as written if auth is Clerk.** All three are
> written against Supabase Auth. `forms.owner_id` is
> `uuid references auth.users(id) default auth.uid()`, and every RLS policy
> compares `auth.uid() = owner_id`. Under Clerk-as-third-party-provider there are
> no `auth.users` rows at all and the user id is a **string** (`user_2abc…`) read
> from `auth.jwt()->>'sub'`. So before applying:
>
> - `owner_id` becomes `text not null default auth.jwt()->>'sub'`, FK dropped
> - every `auth.uid()` in `0002_rls.sql` becomes `auth.jwt()->>'sub'` (9 sites)
> - `rls_smoke.sql` sets a fake `auth.uid()` claim — it must set `sub` instead
>
> That last one is the dangerous one. As written, the smoke test under Clerk
> would assert against a claim the policies no longer read, so it can print
> `ALL RLS ASSERTIONS PASSED` while every policy is wide open. A green test
> would be worse than no test. Fix the test *before* trusting it.
>
> Nothing is applied yet, so this costs nothing today. It costs a data migration
> if discovered later.

- [ ] Create the Supabase project
- [x] Rewrite the three migrations + smoke test for Clerk (see above). Done
      2026-08-19: `owner_id` is `text default auth.jwt()->>'sub'` (no FK to
      `auth.users`), all 9 RLS sites read `auth.jwt()->>'sub'` instead of
      `auth.uid()`, and `rls_smoke.sql` sets fake Clerk-shaped ids
      (`user_alice_test`) instead of inserting into `auth.users`.
- [ ] Apply `supabase/migrations/0001_schema.sql`
- [ ] Apply `supabase/migrations/0002_rls.sql`
- [ ] Apply `supabase/migrations/0003_hardening.sql`
- [ ] **Run `supabase/tests/rls_smoke.sql` and confirm it prints
      `ALL RLS ASSERTIONS PASSED`.** Do not skip. The anon key is public, so
      these policies are the only thing protecting customer data, and the
      failure mode is silent — a leak throws no error.
- [x] Apply `supabase/migrations/0004_storage.sql` (Storage bucket for
      logos/covers + its access policy). Done 2026-08-21 — see the fixed
      **LIVE BUG** note at the top of this file: the bucket insert and the
      write/update/delete policies had a `storage.objects.name` vs.
      `forms.name` shadowing bug that made every write silently denied
      regardless of correct auth. Fixed in the migration file and live.

## Phase 2 — auth (Clerk)

Decided 2026-08-16: **Clerk**, not Supabase Auth magic links. Clerk supports
public browser clients via PKCE (no `client_secret` to hide), so it works from a
static host, and it is a first-class Supabase third-party auth provider — it
injects the `"role": "authenticated"` claim Supabase's APIs require. The old
Clerk↔Supabase *JWT template* approach is deprecated (superseded 2025-04-01); use
the native integration, which needs no shared Supabase JWT secret and no
per-request token fetch.

- [ ] Enable Clerk as a third-party auth provider in Supabase auth settings
- [ ] Clerk application + allowed origins for the tool's subdomain
- [ ] Drop in Clerk's prebuilt sign-in / sign-out components
- [ ] `createClerkSupabaseClient()` on the client for authenticated queries
- [ ] Route guard: unauthenticated users land on sign-in, not a broken dashboard
- [ ] **Verify the `sub` claim actually reaches Postgres** before trusting RLS —
      `select auth.jwt()->>'sub'` as the signed-in user should return the
      `user_…` id, not null. Null here means every policy silently denies (or,
      worse, a permissive policy allows everything).

## Phase 3 — form builder

- [ ] Port `frontend/templates/form_builder.html` to supabase-js
      (biggest chunk; mostly swapping `fetch('/api/...')` for client calls)
- [ ] Slug generation + uniqueness check against the `slug` constraint
- [ ] Draft / published / closed control
- [ ] Logo + cover upload to Supabase Storage

## Phase 4 — public form

- [ ] `s.html?f=<slug>` — GitHub Pages has no server-side routing, so the
      public URL is a query param on a real file
- [ ] Submit flow. **Two gotchas the schema forces** (both in the README):
      call `.insert()` **without** `.select()`, and mint the submission id in
      the browser with `crypto.randomUUID()`
- [ ] Port the branding/theme resolution from `backend/branding.py`
- [ ] Honeypot field to complement the DB rate limit

## Phase 5 — dashboard

- [ ] Read-only first: counts, charts, response table, no AI yet
- [ ] Port the free-form panel layout (drag/resize/reset) — carries over as-is.
      **Includes the translucent panel styling and click-to-select detail
      drawer** (`selectPanel` / `detailBody` in `dashboard.html`, `.panel-inner`
      + `.panel-detail` in `app.css`). The `@supports not (backdrop-filter)`
      fallback is load-bearing — without it, Firefox renders overlapping
      panels' text through each other.
- [ ] Port the charts, including the validated palette (see *Decisions*)

## Phase 6 — analysis (BYOK)

- [ ] Settings page: provider + model dropdown + key in `localStorage`
- [ ] Batched analysis, ~20 answers per API call, with a progress bar
- [ ] Anthropic: `output_config.format` (structured outputs). **Not** an
      assistant-turn prefill — that 400s on every current Claude model
- [ ] Handle `stop_reason: "refusal"` before reading `content`
- [ ] Browser CORS: Anthropic needs the
      `anthropic-dangerous-direct-browser-access: true` header
- [ ] Port the **three-recommendations** call (`backend/recommendations.py`).
      The system prompt is the whole feature — it is what stops the model
      answering "improve communication". Port it verbatim; don't paraphrase it.
      One call per press, never on dashboard load.

## Phase 7 — export

- [ ] Print stylesheet + browser print-to-PDF (replaces `pdf_export.py`)
- [ ] Keep the data tables beside each chart — print has no tooltip, and the
      table is how values stay readable in greyscale

---

## Known issues in the prototype

- [ ] **Rating and yes/no answers are sent for sentiment analysis.** `"5"` and
      `"Yes"` are currently queued and billed like free text. Sentiment on a
      rating value is meaningless — filter to `type = 'text'` at enqueue time.
      Cheap fix, real money.
- [ ] **The OpenAI model list in Settings is unverified.** The Anthropic IDs
      were looked up; the OpenAI ones are from memory. Check them against
      OpenAI's docs before launch.
- [ ] **Reasoning models are deliberately excluded** from the OpenAI dropdown.
      The adapter sends `temperature: 0`, which o-series/GPT-5 reject. Adding
      them needs an adapter change, not just a list entry.
- [x] ~~**Nothing has been tested against a real API key.**~~ Done 2026-08-16.
      The Anthropic structured-outputs path (`output_config.format`) now works
      end to end on `claude-haiku-4-5` — both sentiment analysis and the new
      recommendations call. Rows in `cba7a0031b13` are `complete`, not `failed`.
      **Still untested against a real key: OpenAI and openai_compatible.**
- [ ] `local_model.py` still imports scikit-learn (lazily). Harmless, but it
      goes away with the port.

---

## Decisions already made — don't relitigate

| Decision | Why |
|---|---|
| **BYOK, key in `localStorage`** | No server, no key custody, no encryption to build. Analysis is lazy (runs when the owner opens the dashboard) — the cost is a progress bar. Upgrade path to an Edge Function is drop-in; the results land in the same `analyses` table. |
| **Shared link, not embeddable widget** | Confirmed 2026-08-16. Survey lives on our domain; branding makes it feel like the customer's. No embed loader, no iframe sizing, no origin allowlist. |
| **Drop the local scikit-learn model** | Training needs Python running somewhere, which forfeits the "no server" property that makes the hosted version cheap. `training_examples` and `local_model_meta` are gone from the schema. |
| **`?f=slug` query param, not path routing** | GitHub Pages has no server-side routing. No 404 tricks, no hash routing. |
| **Static host + Supabase, no framework** | No build step. The free tier covers early usage. |
| **Chart palette is validated, not chosen by eye** | The old neutral `#8B9490` measured ΔE 9.8 from the positive green — below the 15 floor, so "neutral" and "positive" were hard to tell apart. `#6B7280` measures 17.7. Print uses its own darker steps; the screen colours fall below 3:1 on white. Re-run the validator before changing any of these. |
| **Trend is stacked columns, not three lines** | Three overlapping lines make a non-technical reader match colours to a legend and compare slopes. Columns also read correctly on the one or two days of data a new form has, where a line chart is an empty grid. |
| **Topic bars are blue, not green** | Green means "positive sentiment" everywhere else in the app; topics carry no verdict. |

---

## Later / maybe

- [ ] Cloudflare Turnstile on the public form (needs an Edge Function to
      verify the token — add when a form is actually abused, not before)
- [ ] Response export to CSV
- [ ] Custom domain for the survey links
- [ ] Eager analysis via Edge Function, if lazy analysis proves annoying
- [ ] Per-question analysis toggle in the builder
