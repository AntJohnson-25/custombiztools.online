"""
Branding: the global header logo, plus per-form design used to dress a
public feedback form up as part of a campaign.

Two layers, and the second falls back to the first:

  global  — one logo per install (Settings). Appears in the app nav and
            on any form that hasn't overridden it.
  form    — theme, accent colour, cover image, logo, and the copy shown
            around the questions. Stored in Form.config_json under
            "design"; images live on disk beside the database.

Colours are resolved server-side into the same CSS variables the rest of
the app already uses, so a branded form is the normal stylesheet with a
different palette rather than a second set of components.
"""
import os
import json
import time
import glob

import models
from database import get_app_dir

_SETTINGS_KEY = "branding"

BRAND_DIR = os.path.join(get_app_dir(), "branding")
FORMS_DIR = os.path.join(BRAND_DIR, "forms")

ALLOWED_TYPES = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/svg+xml": ".svg",
}
EXT_TO_TYPE = {v: k for k, v in ALLOWED_TYPES.items()}

MAX_BYTES = 2 * 1024 * 1024        # header logo
MAX_COVER_BYTES = 5 * 1024 * 1024  # cover images are photographic, allow more

FORM_ASSETS = {"logo": MAX_BYTES, "cover": MAX_COVER_BYTES}


class BrandingError(Exception):
    pass


# ----------------------------------------------------------------- colour --

def _hex_to_rgb(value: str):
    v = (value or "").strip().lstrip("#")
    if len(v) == 3:
        v = "".join(c * 2 for c in v)
    if len(v) != 6:
        raise ValueError("bad hex")
    return tuple(int(v[i:i + 2], 16) for i in (0, 2, 4))


def _rgb_to_hex(rgb) -> str:
    return "#%02X%02X%02X" % tuple(max(0, min(255, int(round(c)))) for c in rgb)


def is_hex_color(value: str) -> bool:
    try:
        _hex_to_rgb(value)
        return True
    except (ValueError, TypeError):
        return False


def _mix(a: str, b: str, t: float) -> str:
    """Blend a toward b by t (0..1)."""
    ra, rb = _hex_to_rgb(a), _hex_to_rgb(b)
    return _rgb_to_hex([ra[i] + (rb[i] - ra[i]) * t for i in range(3)])


def _luminance(value: str) -> float:
    r, g, b = (c / 255 for c in _hex_to_rgb(value))

    def lin(c):
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def _contrast(a: str, b: str) -> float:
    la, lb = _luminance(a), _luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


DARK_INK = "#0C1310"
LIGHT_INK = "#FFFFFF"


def readable_on(background: str) -> str:
    """Ink colour with the better measured contrast against `background`.

    A luminance threshold gets this wrong for mid-tone brand colours —
    a coral like #E0715A reads clearly better with dark ink even though
    it looks 'dark enough' for white. So compare both and take the
    higher ratio.
    """
    return DARK_INK if _contrast(DARK_INK, background) >= _contrast(LIGHT_INK, background) else LIGHT_INK


# --------------------------------------------------------- global branding --

def _read(db) -> dict:
    row = db.get(models.Settings, _SETTINGS_KEY)
    if not row or not row.value:
        return {}
    try:
        return json.loads(row.value)
    except json.JSONDecodeError:
        return {}


def _write(db, cfg: dict):
    row = db.get(models.Settings, _SETTINGS_KEY)
    if not row:
        row = models.Settings(key=_SETTINGS_KEY, value=json.dumps(cfg))
        db.add(row)
    else:
        row.value = json.dumps(cfg)
    db.commit()


def _validate(kind: str, content_type: str, data: bytes) -> str:
    ext = ALLOWED_TYPES.get((content_type or "").split(";")[0].strip().lower())
    if not ext:
        raise BrandingError("That file type isn't supported. Use a PNG, JPG, WEBP, GIF, or SVG.")
    if not data:
        raise BrandingError("The file came through empty. Try uploading it again.")
    limit = FORM_ASSETS.get(kind, MAX_BYTES)
    if len(data) > limit:
        raise BrandingError(f"That image is larger than {limit // (1024 * 1024)} MB. Upload a smaller version.")
    return ext


def _clear_matching(directory: str, stem: str):
    for path in glob.glob(os.path.join(directory, f"{stem}.*")):
        try:
            os.remove(path)
        except OSError:
            pass


def save_logo(db, content_type: str, data: bytes) -> dict:
    ext = _validate("logo", content_type, data)
    os.makedirs(BRAND_DIR, exist_ok=True)
    _clear_matching(BRAND_DIR, "logo")
    with open(os.path.join(BRAND_DIR, f"logo{ext}"), "wb") as f:
        f.write(data)
    cfg = _read(db)
    cfg["logo_ext"] = ext
    cfg["logo_version"] = int(time.time())
    _write(db, cfg)
    return get_public(db)


def clear_logo(db):
    _clear_matching(BRAND_DIR, "logo")
    cfg = _read(db)
    cfg.pop("logo_ext", None)
    cfg.pop("logo_version", None)
    _write(db, cfg)


def logo_file(db):
    cfg = _read(db)
    ext = cfg.get("logo_ext")
    if not ext:
        return None, None
    path = os.path.join(BRAND_DIR, f"logo{ext}")
    if not os.path.exists(path):
        return None, None
    return path, EXT_TO_TYPE.get(ext, "application/octet-stream")


def get_public(db) -> dict:
    path, _ = logo_file(db)
    cfg = _read(db)
    if not path:
        return {"logo_url": None}
    return {"logo_url": f"/branding/logo?v={cfg.get('logo_version', 0)}"}


# ----------------------------------------------------------- form branding --

DEFAULT_DESIGN = {
    "theme": "dark",
    "accent": "#4FB08F",
    "headline": "",          # falls back to the form name
    "intro": "We read every response — thanks for taking the time.",
    "thanks_title": "Thank you",
    "thanks_body": "Your feedback has been received.",
    "use_global_logo": True,
    "logo_ext": None,
    "cover_ext": None,
    "asset_version": 0,
}

_TEXT_LIMITS = {"headline": 120, "intro": 400, "thanks_title": 80, "thanks_body": 400}


def normalize_design(raw: dict | None) -> dict:
    """Coerces stored or submitted design data into a known-good shape.
    Anything unrecognised is dropped rather than trusted."""
    raw = raw if isinstance(raw, dict) else {}
    d = dict(DEFAULT_DESIGN)

    if raw.get("theme") in ("dark", "light"):
        d["theme"] = raw["theme"]
    if is_hex_color(raw.get("accent", "")):
        d["accent"] = _rgb_to_hex(_hex_to_rgb(raw["accent"]))
    for key, limit in _TEXT_LIMITS.items():
        if isinstance(raw.get(key), str):
            d[key] = raw[key].strip()[:limit]
    d["use_global_logo"] = bool(raw.get("use_global_logo", True))
    for key in ("logo_ext", "cover_ext"):
        if raw.get(key) in EXT_TO_TYPE:
            d[key] = raw[key]
    try:
        d["asset_version"] = int(raw.get("asset_version") or 0)
    except (TypeError, ValueError):
        d["asset_version"] = 0
    return d


def read_design(form) -> dict:
    try:
        cfg = json.loads(form.config_json or "{}")
    except json.JSONDecodeError:
        cfg = {}
    return normalize_design(cfg.get("design"))


def write_design(db, form, design: dict) -> dict:
    try:
        cfg = json.loads(form.config_json or "{}")
    except json.JSONDecodeError:
        cfg = {}
    cfg["design"] = normalize_design(design)
    form.config_json = json.dumps(cfg)
    db.commit()
    return cfg["design"]


def _form_dir(form_id: str) -> str:
    return os.path.join(FORMS_DIR, form_id)


def save_form_asset(db, form, kind: str, content_type: str, data: bytes) -> dict:
    if kind not in FORM_ASSETS:
        raise BrandingError("Unknown image slot.")
    ext = _validate(kind, content_type, data)
    directory = _form_dir(form.form_id)
    os.makedirs(directory, exist_ok=True)
    _clear_matching(directory, kind)
    with open(os.path.join(directory, f"{kind}{ext}"), "wb") as f:
        f.write(data)

    design = read_design(form)
    design[f"{kind}_ext"] = ext
    design["asset_version"] = int(time.time())
    if kind == "logo":
        design["use_global_logo"] = False
    return write_design(db, form, design)


def clear_form_asset(db, form, kind: str) -> dict:
    if kind not in FORM_ASSETS:
        raise BrandingError("Unknown image slot.")
    _clear_matching(_form_dir(form.form_id), kind)
    design = read_design(form)
    design[f"{kind}_ext"] = None
    design["asset_version"] = int(time.time())
    if kind == "logo":
        design["use_global_logo"] = True
    return write_design(db, form, design)


def form_asset_file(form, kind: str):
    design = read_design(form)
    ext = design.get(f"{kind}_ext")
    if not ext:
        return None, None
    path = os.path.join(_form_dir(form.form_id), f"{kind}{ext}")
    if not os.path.exists(path):
        return None, None
    return path, EXT_TO_TYPE.get(ext, "application/octet-stream")


def delete_form_assets(form_id: str):
    """Called when a form is deleted so its images don't linger."""
    directory = _form_dir(form_id)
    if not os.path.isdir(directory):
        return
    for path in glob.glob(os.path.join(directory, "*")):
        try:
            os.remove(path)
        except OSError:
            pass
    try:
        os.rmdir(directory)
    except OSError:
        pass


# ------------------------------------------------------ rendering payloads --

LIGHT_SURFACES = {
    "bg": "#F7F6F3",
    "surface": "#FFFFFF",
    "surface_2": "#F1EFEA",
    "line": "#E4E2DB",
    "line_strong": "#D6D3CA",
    "ink": "#1C1E26",
    "ink_soft": "#585B66",
    "ink_faint": "#8A8578",
    "field": "#FFFFFF",
}
DARK_SURFACES = {
    "bg": "#0F1210",
    "surface": "#161A18",
    "surface_2": "#1C211E",
    "line": "#252B27",
    "line_strong": "#333A36",
    "ink": "#E9ECE9",
    "ink_soft": "#98A19B",
    "ink_faint": "#6B736E",
    "field": "#121614",
}


def design_css(design: dict) -> str:
    """Builds the :root override block injected into a public form."""
    d = normalize_design(design)
    s = LIGHT_SURFACES if d["theme"] == "light" else DARK_SURFACES
    accent = d["accent"]
    return (
        ":root{"
        f"--bg:{s['bg']};--paper:{s['bg']};"
        f"--surface:{s['surface']};--card:{s['surface']};--surface-2:{s['surface_2']};"
        f"--line:{s['line']};--line-strong:{s['line_strong']};"
        f"--ink:{s['ink']};--ink-soft:{s['ink_soft']};--ink-faint:{s['ink_faint']};"
        f"--field:{s['field']};"
        f"--accent:{accent};"
        f"--accent-bright:{_mix(accent, '#FFFFFF', .18)};"
        f"--accent-dim:{_mix(accent, s['bg'], .45)};"
        f"--accent-soft:{_mix(accent, s['bg'], .86)};"
        f"--on-accent:{readable_on(accent)};"
        f"--focus:{accent};"
        f"--positive:{accent};--positive-soft:{_mix(accent, s['bg'], .86)};"
        "}"
    )


def public_form_context(db, form) -> dict:
    """Everything the public form template needs to render branded."""
    d = read_design(form)
    v = d.get("asset_version", 0)

    logo_url = None
    if d.get("logo_ext"):
        logo_url = f"/branding/forms/{form.form_id}/logo?v={v}"
    elif d.get("use_global_logo"):
        logo_url = get_public(db)["logo_url"]

    cover_url = f"/branding/forms/{form.form_id}/cover?v={v}" if d.get("cover_ext") else None

    return {
        "design": d,
        "design_css": design_css(d),
        "logo_url": logo_url,
        "cover_url": cover_url,
        "headline": d["headline"] or form.form_name,
        "intro": d["intro"],
        "thanks_title": d["thanks_title"],
        "thanks_body": d["thanks_body"],
    }