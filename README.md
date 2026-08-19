# Sentiment & Insights

Build a branded feedback survey, share the link, and read the sentiment behind
the answers.

This repository currently holds **two things**:

| | What it is | State |
|---|---|---|
| `backend/` + `frontend/` | A single-user Python app that runs on one machine | **Working** — this is the prototype |
| `supabase/` | Postgres schema + Row Level Security for the hosted, multi-tenant version | **Schema only** — the web client is not built yet |

> ⚠️ **The Python app is not multi-tenant and must not be deployed to a public
> server as-is.** It has no authentication of any kind: every route in
> `backend/main.py` is open, `/api/forms` returns every form to every visitor,
> and there is one global AI provider key per install. It is safe on
> `127.0.0.1`, which is what it was built for. See *Why the rewrite* below.

---

## Running the prototype locally

Requires Python 3.13 and the dependencies in `requirements.txt`.

```bash
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python run.py
```

Or double-click `start.bat`, which pins the interpreter so a missing `python`
on `PATH` isn't fatal. The app opens on <http://127.0.0.1:8731> once the server
is actually accepting connections.

First run takes a moment; subsequent starts are ~1.5s.

**Add an API key in Settings before expecting any analysis.** Without one,
every response is collected but lands at status `failed` with
"No AI provider configured" — the dashboard shows this as a banner.

### Layout

```
backend/           FastAPI app
  main.py            routes
  models.py          SQLAlchemy schema (SQLite)
  ai_adapters.py     OpenAI / Anthropic / OpenAI-compatible providers
  analysis_worker.py background queue: response -> provider -> analysis row
  branding.py        per-form theming, colour resolution
  pdf_export.py      PDF digest, including the charts
  local_model.py     offline classifier (see "dropped in the port")
frontend/
  templates/         Jinja pages
  static/css/        one stylesheet
supabase/
  migrations/        Postgres schema + RLS  <- apply in order
  tests/             RLS assertions
data/                SQLite db, uploaded logos — gitignored, never committed
```

---

## Why the rewrite

The prototype was built as a desktop tool: one person, one machine, one
database file. Hosting it means one deployment serving many unrelated
businesses, and several of its design decisions actively prevent that:

| Prototype | Problem when hosted |
|---|---|
| No auth on any route | Any visitor can read, edit, and delete every customer's forms |
| One `settings` row for the provider key (`secrets_store.py`) | All customers would share one API key and one bill |
| One logo on disk (`branding.py`) | One customer's branding would apply to everyone |
| SQLite file | No concurrent writers; lost on redeploy |
| `local_model_meta` keyed to `id = 1` | One classifier per install, not per customer |

These are not bugs. They are correct for a local tool and wrong for a hosted
one, which is why the answer is a port rather than a patch.

---

## The hosted architecture

Static HTML/CSS/JS on GitHub Pages + Supabase. No server to run.

```
GitHub Pages (static)            Supabase
  index.html    dashboard   -->   Postgres + Row Level Security
  builder.html  form editor -->   Auth (magic link)
  s.html        public form -->   Storage (logos)
        |
        +--> AI provider, called directly from the owner's browser
             with the owner's own key (BYOK)
```

### Bring-your-own-key

Each customer supplies their own OpenAI/Anthropic key. It is held in their
browser's `localStorage` and **never sent to Supabase or to us**. Analysis is
therefore lazy: it runs when the owner opens their dashboard, batching ~20
answers per API call, rather than the instant a response arrives.

The trade is a progress bar on first load. The benefit is that there is no
server, no key custody, and no per-customer secret to encrypt — and it stays
true that we never see a customer's credentials.

Upgrading later to eager, server-side analysis means one Supabase Edge
Function writing into the same `analyses` table; nothing else changes.

### Routing on GitHub Pages

Pages has no server-side routing, so public form URLs use a query parameter on
a real file rather than a path:

```
https://yoursite.com/s.html?f=<slug>
```

No 404 tricks, no hash routing.

---

## Applying the database

In the Supabase SQL editor, run in order:

1. `supabase/migrations/0001_schema.sql`
2. `supabase/migrations/0002_rls.sql`
3. `supabase/migrations/0003_hardening.sql`

Then run `supabase/tests/rls_smoke.sql`. It wraps everything in a transaction
and rolls back, so it is safe against a project with real data. It should
print `ALL RLS ASSERTIONS PASSED`. **Do not skip this** — it asserts the leak
cases (can an anonymous visitor read responses? can one customer read
another's?), which is exactly what silently breaks.

### Two client-side gotchas the schema forces

**1. Insert must not return rows.** Anonymous users have `INSERT` but no
`SELECT` on `submissions` and `answers`. PostgREST returns the inserted row by
default, which RLS then refuses — so a submission that *succeeded* surfaces as
an error. Call `.insert(x)` **without** `.select()`, which sends
`Prefer: return=minimal`.

**2. Generate the submission id in the browser.** Because there is no
`SELECT`, you cannot read back a server-generated id to attach answers to.
Mint it client-side with `crypto.randomUUID()` and pass it explicitly to both
inserts.

```js
const submissionId = crypto.randomUUID();
await supabase.from('submissions').insert({ id: submissionId, form_id: formId });
await supabase.from('answers').insert(
  answers.map(a => ({ submission_id: submissionId, ...a }))
);
```

---

## Dropped in the port

- **`local_model.py` / `training_examples` / `local_model_meta`.** Training a
  scikit-learn classifier on accumulated results was sensible for an offline
  desktop tool. In a static-host architecture it would require running Python
  somewhere purely to train, which forfeits the "no server" property that makes
  the hosted version cheap.
- **`pdf_export.py` as-is.** reportlab is Python. The hosted version uses a
  print stylesheet and the browser's own print-to-PDF.
- **`secrets_store.py`.** With BYOK there is no server-side secret to encrypt.

---

## Security notes

- The Supabase **anon key is public by design** and ships in the JS bundle.
  Row Level Security is what protects data, not key secrecy.
- The `service_role` key must **never** appear in this repository or in any
  client bundle. It bypasses RLS entirely.
- `data/` and `.keyfile` are gitignored. `.keyfile` decrypts the stored
  provider key; `data/sentiment.db` holds real customer responses.

## Licence

Not yet chosen — add one before making the repository public.
