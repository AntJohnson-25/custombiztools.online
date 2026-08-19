import os
import json
import uuid
import datetime as dt

from fastapi import FastAPI, Depends, HTTPException, File, UploadFile, Response as FastAPIResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.requests import Request
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from sqlalchemy import func

import models
import schemas
import settings_service
import local_model
import branding
import pdf_export
import recommendations
import auth
from database import engine, Base, get_db, get_app_dir, run_migrations
from analysis_worker import enqueue, start_background_worker, reanalyze
from ai_adapters import get_provider, AIProviderError

Base.metadata.create_all(bind=engine)
run_migrations()

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND_DIR = os.path.join(APP_ROOT, "frontend")
STATIC_DIR = os.path.join(FRONTEND_DIR, "static")
CSS_PATH = os.path.join(STATIC_DIR, "css", "app.css")

app = FastAPI(title="Custom Inquiries")
app.middleware("http")(auth.middleware)
start_background_worker(app)

app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
templates = Jinja2Templates(directory=os.path.join(FRONTEND_DIR, "templates"))


def asset_version() -> int:
    """Cache-buster for the stylesheet, taken from its mtime.

    Browsers hold onto /static/css/app.css aggressively, so an edited
    stylesheet can keep rendering the old theme until a hard refresh.
    Stamping the URL means a saved file is always the file you see.
    """
    try:
        return int(os.path.getmtime(CSS_PATH))
    except OSError:
        return 0


@app.on_event("startup")
def _report_auth():
    auth.report()


@app.on_event("startup")
def _report_stylesheet():
    """Prints which stylesheet is actually being served. If the theme in
    the browser doesn't match the file you edited, this line says why."""
    if not os.path.exists(CSS_PATH):
        print(f"[startup] WARNING: no stylesheet at {CSS_PATH} — pages will render unstyled.")
        return
    with open(CSS_PATH, "r", encoding="utf-8") as f:
        head = f.read(2000)
    theme = "dark" if "--bg:#0F1210" in head.replace(" ", "") else "light (original)"
    print(f"[startup] stylesheet: {CSS_PATH}")
    print(f"[startup] theme detected: {theme}  (cache stamp v={asset_version()})")


# ---------------------------------------------------------------- pages ----

def _page(request: Request, template: str, db: Session, **extra):
    """Every page render carries the header logo, so it paints with the
    document instead of popping in after a fetch."""
    ctx = dict(branding.get_public(db))
    ctx["css_v"] = asset_version()
    ctx.update(extra)
    return templates.TemplateResponse(request, template, ctx)


@app.get("/")
def home(request: Request, db: Session = Depends(get_db)):
    return _page(request, "index.html", db)


@app.get("/builder")
def builder_page(request: Request, db: Session = Depends(get_db)):
    return _page(request, "form_builder.html", db)


@app.get("/builder/{form_id}")
def builder_edit_page(request: Request, form_id: str, db: Session = Depends(get_db)):
    return _page(request, "form_builder.html", db, form_id=form_id)


@app.get("/dashboard")
def dashboard_page(request: Request, db: Session = Depends(get_db)):
    return _page(request, "dashboard.html", db)


@app.get("/settings")
def settings_page(request: Request, db: Session = Depends(get_db)):
    return _page(request, "settings.html", db)


# ------------------------------------------------------------------ auth ----

@app.get("/signin")
def signin_page(request: Request, db: Session = Depends(get_db)):
    if auth.is_signed_in(request):
        return FastAPIResponse(status_code=303, headers={"Location": "/"})
    return _page(request, "signin.html", db, next_url=request.query_params.get("next", "/"))


@app.post("/api/signin")
def signin(payload: dict):
    if not auth.check_password(payload.get("password", "")):
        # One message for "no password configured" and "wrong password" alike —
        # telling an attacker which one it is tells them whether to keep going.
        raise HTTPException(401, "That password isn't right.")
    resp = FastAPIResponse(status_code=204)
    resp.set_cookie(
        auth.COOKIE_NAME, auth.issue_token(),
        max_age=auth.MAX_AGE, httponly=True, samesite="lax",
        # Set on HTTPS only. Behind a TLS-terminating proxy the app itself sees
        # plain HTTP, so this is driven by config rather than by the request.
        secure=bool(os.environ.get("CUSTOM_INQUIRIES_HTTPS")),
    )
    return resp


@app.post("/api/signout")
def signout():
    resp = FastAPIResponse(status_code=204)
    resp.delete_cookie(auth.COOKIE_NAME)
    return resp


@app.get("/f/{form_id}")
def public_form_page(request: Request, form_id: str, db: Session = Depends(get_db)):
    form = db.get(models.Form, form_id)
    if not form:
        raise HTTPException(404, "Form not found")
    ctx = branding.public_form_context(db, form)
    ctx["css_v"] = asset_version()
    ctx["form_id"] = form_id
    return templates.TemplateResponse(request, "public_form.html", ctx)


# ---------------------------------------------------------------- forms ----

@app.post("/api/forms")
def create_form(payload: schemas.FormCreate, db: Session = Depends(get_db)):
    form = models.Form(form_name=payload.form_name, config_json=json.dumps(payload.config or {}))
    db.add(form)
    db.flush()
    for q in payload.questions:
        db.add(models.Question(
            form_id=form.form_id,
            question_text=q.question_text,
            question_type=q.question_type,
            options_json=json.dumps(q.options or []),
            logic_rules=json.dumps(q.logic_rules or {}),
            order_index=q.order_index,
            is_required=bool(q.is_required),
        ))
    db.commit()
    return {"form_id": form.form_id}


@app.get("/api/forms")
def list_forms(db: Session = Depends(get_db)):
    forms = db.query(models.Form).order_by(models.Form.created_at.desc()).all()
    out = []
    for f in forms:
        # COALESCE so rows predating submission_id still count as one each,
        # instead of collapsing into a single NULL group.
        count = db.query(func.count(func.distinct(
            func.coalesce(models.Response.submission_id, models.Response.response_id)
        ))).filter(models.Response.form_id == f.form_id).scalar()
        out.append({
            "form_id": f.form_id, "form_name": f.form_name,
            "created_at": f.created_at.isoformat(), "response_count": count or 0,
        })
    return out


@app.get("/api/forms/{form_id}")
def get_form(form_id: str, db: Session = Depends(get_db)):
    form = db.get(models.Form, form_id)
    if not form:
        raise HTTPException(404, "Form not found")
    questions = db.query(models.Question).filter(
        models.Question.form_id == form_id,
        models.Question.is_archived.isnot(True),
    ).order_by(models.Question.order_index).all()
    return {
        "form_id": form.form_id,
        "form_name": form.form_name,
        "config": json.loads(form.config_json or "{}"),
        "design": branding.read_design(form),
        "questions": [
            {
                "question_id": q.question_id,
                "question_text": q.question_text,
                "question_type": q.question_type,
                "options": json.loads(q.options_json or "[]"),
                "logic_rules": json.loads(q.logic_rules or "{}"),
                "order_index": q.order_index,
                "is_required": bool(q.is_required),
            } for q in questions
        ],
    }


@app.put("/api/forms/{form_id}")
def update_form(form_id: str, payload: schemas.FormUpdate, db: Session = Depends(get_db)):
    form = db.get(models.Form, form_id)
    if not form:
        raise HTTPException(404, "Form not found")
    if payload.form_name is not None:
        form.form_name = payload.form_name
    if payload.config is not None:
        form.config_json = json.dumps(payload.config)

    question_ids = []
    if payload.questions is not None:
        # Update in place, keyed on question_id. Deleting and recreating (the
        # previous behaviour) issued fresh ids on every save, which detached
        # every answer already collected against the old ids.
        existing = {
            q.question_id: q
            for q in db.query(models.Question).filter(models.Question.form_id == form_id).all()
        }
        kept = set()
        for idx, q in enumerate(payload.questions):
            row = existing.get(q.question_id) if q.question_id else None
            if row is None:
                row = models.Question(form_id=form_id)
                db.add(row)
            row.question_text = q.question_text
            row.question_type = q.question_type
            row.options_json = json.dumps(q.options or [])
            row.logic_rules = json.dumps(q.logic_rules or {})
            row.order_index = idx
            row.is_required = bool(q.is_required)
            row.is_archived = False
            # Flush after the fields are set: question_id is generated on
            # insert, and the row has NOT NULL columns to satisfy first.
            db.flush()
            kept.add(row.question_id)
            question_ids.append(row.question_id)

        for qid, row in existing.items():
            if qid not in kept:
                # Archive rather than delete so historical answers still resolve.
                row.is_archived = True

    db.commit()
    return {"ok": True, "question_ids": question_ids}


@app.delete("/api/forms/{form_id}")
def delete_form(form_id: str, db: Session = Depends(get_db)):
    form = db.get(models.Form, form_id)
    if not form:
        raise HTTPException(404, "Form not found")
    db.delete(form)
    db.commit()
    branding.delete_form_assets(form_id)
    return {"ok": True}


# --------------------------------------------------------- form branding ---

def _require_form(form_id: str, db: Session) -> models.Form:
    form = db.get(models.Form, form_id)
    if not form:
        raise HTTPException(404, "Form not found")
    return form


@app.get("/api/forms/{form_id}/design")
def get_form_design(form_id: str, db: Session = Depends(get_db)):
    return branding.read_design(_require_form(form_id, db))


@app.put("/api/forms/{form_id}/design")
def save_form_design(form_id: str, payload: dict, db: Session = Depends(get_db)):
    form = _require_form(form_id, db)
    # Image slots are owned by the upload endpoints — a design save must not
    # be able to point a form at an asset that was never uploaded.
    current = branding.read_design(form)
    incoming = dict(payload or {})
    for key in ("logo_ext", "cover_ext", "asset_version"):
        incoming[key] = current.get(key)
    return branding.write_design(db, form, incoming)


@app.post("/api/forms/{form_id}/branding/{kind}")
async def upload_form_asset(
    form_id: str, kind: str, file: UploadFile = File(...), db: Session = Depends(get_db)
):
    form = _require_form(form_id, db)
    data = await file.read()
    try:
        return branding.save_form_asset(db, form, kind, file.content_type, data)
    except branding.BrandingError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/forms/{form_id}/branding/{kind}")
def delete_form_asset(form_id: str, kind: str, db: Session = Depends(get_db)):
    form = _require_form(form_id, db)
    try:
        return branding.clear_form_asset(db, form, kind)
    except branding.BrandingError as e:
        raise HTTPException(400, str(e))


@app.get("/branding/forms/{form_id}/{kind}")
def serve_form_asset(form_id: str, kind: str, db: Session = Depends(get_db)):
    form = _require_form(form_id, db)
    path, media_type = branding.form_asset_file(form, kind)
    if not path:
        raise HTTPException(404, "No image uploaded")
    return FileResponse(path, media_type=media_type, headers={"Cache-Control": "public, max-age=31536000"})


# ----------------------------------------------------------- submission ----

@app.post("/api/forms/{form_id}/submit")
async def submit_form(form_id: str, payload: schemas.SubmissionIn, db: Session = Depends(get_db)):
    form = db.get(models.Form, form_id)
    if not form:
        raise HTTPException(404, "Form not found")

    questions = {
        q.question_id: q
        for q in db.query(models.Question).filter(
            models.Question.form_id == form_id,
            models.Question.is_archived.isnot(True),
        ).all()
    }

    # Validate before writing anything. The browser checks too, but the
    # endpoint is public — it can be called directly.
    answered = {}
    for ans in payload.answers:
        if ans.question_id not in questions:
            raise HTTPException(400, "An answer referenced a question that isn't on this form.")
        if (ans.response_text or "").strip():
            answered[ans.question_id] = ans.response_text

    missing = [
        {"question_id": qid, "question_text": q.question_text}
        for qid, q in questions.items()
        if q.is_required and qid not in answered
    ]
    if missing:
        raise HTTPException(400, {"error": "required_missing", "missing": missing})
    if not answered:
        raise HTTPException(400, "Please answer at least one question.")

    submission_id = uuid.uuid4().hex[:12]
    created_ids = []
    for question_id, text in answered.items():
        resp = models.Response(
            form_id=form_id,
            question_id=question_id,
            response_text=text,
            metadata_json=json.dumps(payload.metadata or {}),
            submission_id=submission_id,
        )
        db.add(resp)
        db.flush()
        created_ids.append(resp.response_id)
    db.commit()

    # Only free-text answers go to the AI. Sentiment on a rating value is
    # meaningless — "5" and "Yes" carry no tone to read — and every one of them
    # was previously a billed API call returning nothing the chart couldn't
    # already show. The question type is the filter, not the answer's content.
    analysable = [
        rid for rid in created_ids
        if (r := db.get(models.Response, rid)) is not None
        and (r.response_text or "").strip()
        and questions[r.question_id].question_type == "text"
    ]
    for rid in analysable:
        db.add(models.Analysis(response_id=rid, status="pending"))
    db.commit()
    for rid in analysable:
        await enqueue(rid)

    return {"submission_id": submission_id, "response_ids": created_ids}


# ------------------------------------------------------------- dashboard ---

def _dashboard_payload(form: models.Form, db: Session) -> dict:
    """The aggregate behind /api/dashboard — shared with the recommendations
    endpoint so the model is briefed on exactly what the owner is looking at."""
    form_id = form.form_id
    responses = db.query(models.Response).filter(models.Response.form_id == form_id).all()
    analyses = {a.response_id: a for a in db.query(models.Analysis).join(
        models.Response, models.Analysis.response_id == models.Response.response_id
    ).filter(models.Response.form_id == form_id).all()}

    sentiment_counts = {"positive": 0, "neutral": 0, "negative": 0}
    emotion_counts = {}
    topic_counts = {}
    trend = {}  # date -> {positive,neutral,negative}
    pending = 0
    failed = 0

    for r in responses:
        a = analyses.get(r.response_id)
        if not a:
            continue
        if a.status == "pending":
            pending += 1
            continue
        if a.status == "failed":
            failed += 1
            continue
        if a.sentiment in sentiment_counts:
            sentiment_counts[a.sentiment] += 1
        if a.emotion:
            emotion_counts[a.emotion] = emotion_counts.get(a.emotion, 0) + 1
        try:
            for t in json.loads(a.topics or "[]"):
                topic_counts[t] = topic_counts.get(t, 0) + 1
        except (json.JSONDecodeError, TypeError):
            pass
        day = r.timestamp.strftime("%Y-%m-%d")
        trend.setdefault(day, {"positive": 0, "neutral": 0, "negative": 0})
        if a.sentiment in trend[day]:
            trend[day][a.sentiment] += 1

    responses_out = []
    for r in sorted(responses, key=lambda x: x.timestamp, reverse=True)[:200]:
        a = analyses.get(r.response_id)
        responses_out.append({
            "response_id": r.response_id,
            "text": r.response_text,
            "timestamp": r.timestamp.isoformat(),
            "sentiment": a.sentiment if a else None,
            "emotion": a.emotion if a else None,
            "confidence": a.confidence if a else None,
            "status": a.status if a else "n/a",
            "source": a.source if a else None,
            # Surfaced in the dashboard: without it a failed row gives the user
            # no way to tell a missing API key from a provider outage.
            "error": a.error if a else None,
        })

    # A "response" is one person's submission; a single submission holds one
    # answer per question. Counting rows here reported 3x the real figure on a
    # 3-question form, and disagreed with the count on the forms list.
    submissions = {r.submission_id or r.response_id for r in responses}

    return {
        "form_name": form.form_name,
        "total_responses": len(submissions),
        "total_answers": len(responses),
        "sentiment_counts": sentiment_counts,
        "emotion_counts": emotion_counts,
        "topic_counts": dict(sorted(topic_counts.items(), key=lambda x: -x[1])[:15]),
        "trend": [{"date": d, **v} for d, v in sorted(trend.items())],
        "pending": pending,
        "failed": failed,
        "responses": responses_out,
    }


@app.get("/api/dashboard/{form_id}")
def dashboard_data(form_id: str, db: Session = Depends(get_db)):
    form = db.get(models.Form, form_id)
    if not form:
        raise HTTPException(404, "Form not found")
    return _dashboard_payload(form, db)


@app.post("/api/dashboard/{form_id}/actions")
async def dashboard_actions(form_id: str, db: Session = Depends(get_db)):
    """Three actions drawn from this form's numbers. Runs on demand, not on
    every dashboard load — it's one paid API call per press."""
    form = db.get(models.Form, form_id)
    if not form:
        raise HTTPException(404, "Form not found")

    cfg = settings_service.get_ai_config(db)
    if not cfg or not cfg.get("api_key"):
        raise HTTPException(400, "No AI provider configured. Add an API key in Settings.")

    try:
        provider = get_provider(
            provider_key=cfg["provider"],
            api_key=cfg["api_key"],
            model=cfg["model"],
            base_url=cfg.get("base_url"),
        )
        recs = await recommendations.generate(provider, _dashboard_payload(form, db))
    except AIProviderError as e:
        raise HTTPException(400, str(e))
    return {"recommendations": recs, "model": cfg["model"], "provider": cfg["provider"]}


@app.post("/api/responses/{response_id}/reanalyze")
async def reanalyze_response(response_id: str, db: Session = Depends(get_db)):
    r = db.get(models.Response, response_id)
    if not r:
        raise HTTPException(404, "Response not found")
    await reanalyze(response_id)
    return {"ok": True}


# --------------------------------------------------------------- settings --

@app.get("/api/settings/ai")
def get_ai_settings(db: Session = Depends(get_db)):
    return settings_service.get_ai_config_public(db)


@app.post("/api/settings/ai")
def save_ai_settings(payload: schemas.AIConfigIn, db: Session = Depends(get_db)):
    settings_service.save_ai_config(db, payload.provider, payload.model, payload.api_key, payload.base_url)
    return {"ok": True}


@app.post("/api/settings/ai/test")
async def test_ai_connection(payload: schemas.TestConnectionIn):
    try:
        provider = get_provider(payload.provider, payload.api_key, payload.model, payload.base_url)
        result = await provider.analyze("This product is great, I love it!")
        return {"ok": True, "sample_result": result}
    except AIProviderError as e:
        return {"ok": False, "error": str(e)}


# --------------------------------------------------------------- branding --

@app.get("/api/branding")
def get_branding(db: Session = Depends(get_db)):
    return branding.get_public(db)


@app.post("/api/branding/logo")
async def upload_branding_logo(file: UploadFile = File(...), db: Session = Depends(get_db)):
    data = await file.read()
    try:
        return branding.save_logo(db, file.content_type, data)
    except branding.BrandingError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/branding/logo")
def delete_branding_logo(db: Session = Depends(get_db)):
    branding.clear_logo(db)
    return {"ok": True}


@app.get("/branding/logo")
def serve_branding_logo(db: Session = Depends(get_db)):
    path, media_type = branding.logo_file(db)
    if not path:
        raise HTTPException(404, "No logo uploaded")
    # Long cache is safe: the URL carries a ?v= stamp that changes on upload.
    return FileResponse(path, media_type=media_type, headers={"Cache-Control": "public, max-age=31536000"})


# ------------------------------------------------------------ local model --

@app.get("/api/local-model/status")
def local_model_status(db: Session = Depends(get_db)):
    readiness = local_model.training_readiness(db)
    meta = db.get(models.LocalModelMeta, 1)
    return {
        "readiness": readiness,
        "trained": local_model.is_trained(),
        "trained_at": meta.trained_at.isoformat() if meta and meta.trained_at else None,
        "accuracy": meta.accuracy if meta else None,
        "example_count": meta.example_count if meta else 0,
        "hybrid_enabled": meta.hybrid_enabled if meta else False,
        "confidence_threshold": meta.confidence_threshold if meta else 0.65,
    }


@app.post("/api/local-model/train")
def local_model_train(db: Session = Depends(get_db)):
    try:
        result = local_model.train(db)
        return {"ok": True, **result}
    except local_model.LocalModelNotReady as e:
        raise HTTPException(400, str(e))


@app.post("/api/local-model/hybrid")
def toggle_hybrid(enabled: bool, db: Session = Depends(get_db)):
    meta = db.get(models.LocalModelMeta, 1)
    if not meta:
        meta = models.LocalModelMeta(id=1)
        db.add(meta)
    meta.hybrid_enabled = enabled
    db.commit()
    return {"ok": True, "hybrid_enabled": enabled}


# ---------------------------------------------------------------- export --

@app.get("/api/forms/{form_id}/export/pdf")
def export_pdf(form_id: str, db: Session = Depends(get_db)):
    form = db.get(models.Form, form_id)
    if not form:
        raise HTTPException(404, "Form not found")
    responses = db.query(models.Response).filter(models.Response.form_id == form_id).all()
    analyses = {a.response_id: a for a in db.query(models.Analysis).join(
        models.Response, models.Analysis.response_id == models.Response.response_id
    ).filter(models.Response.form_id == form_id).all()}
    pdf_bytes = pdf_export.build_digest_pdf(form.form_name, responses, analyses)
    filename = f"{form.form_name.replace(' ', '_')}_digest.pdf"
    return FastAPIResponse(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )