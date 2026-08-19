import json
from sqlalchemy.orm import Session
import models
import secrets_store

_SETTINGS_KEY = "ai_config"


def get_ai_config(db: Session) -> dict | None:
    row = db.get(models.Settings, _SETTINGS_KEY)
    if not row:
        return None
    cfg = json.loads(row.value)
    if cfg.get("api_key_enc"):
        cfg["api_key"] = secrets_store.decrypt(cfg["api_key_enc"])
    return cfg


def save_ai_config(db: Session, provider: str, model: str, api_key: str, base_url: str | None = None):
    cfg = {
        "provider": provider,
        "model": model,
        "base_url": base_url,
        "api_key_enc": secrets_store.encrypt(api_key) if api_key else None,
    }
    row = db.get(models.Settings, _SETTINGS_KEY)
    if not row:
        row = models.Settings(key=_SETTINGS_KEY, value=json.dumps(cfg))
        db.add(row)
    else:
        row.value = json.dumps(cfg)
    db.commit()


def get_ai_config_public(db: Session) -> dict:
    """Version safe to send to the frontend (no raw key)."""
    cfg = get_ai_config(db)
    if not cfg:
        return {"configured": False}
    return {
        "configured": bool(cfg.get("api_key_enc")),
        "provider": cfg.get("provider"),
        "model": cfg.get("model"),
        "base_url": cfg.get("base_url"),
    }
