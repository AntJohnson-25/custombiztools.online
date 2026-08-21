// Port of backend/branding.py's colour math and design normalization —
// the same DEFAULT_DESIGN shape, stored in forms.design (jsonb) instead of
// Form.config_json. Images live in Supabase Storage (see
// supabase/migrations/0004_storage.sql) instead of on disk.
"use strict";

const DEFAULT_DESIGN = {
  theme: "dark",
  accent: "#4FB08F",
  headline: "",
  intro: "We read every response — thanks for taking the time.",
  thanks_title: "Thank you",
  thanks_body: "Your feedback has been received.",
  logo_path: null,
  cover_path: null,
  logo_position: "left",
  logo_size: 44,
};

const LOGO_POSITIONS = ["left", "center", "right"];
const LOGO_SIZE_MIN = 24, LOGO_SIZE_MAX = 120;

const TEXT_LIMITS = { headline: 120, intro: 400, thanks_title: 80, thanks_body: 400 };

function hexToRgb(value) {
  let v = (value || "").trim().replace(/^#/, "");
  if (v.length === 3) v = [...v].map(c => c + c).join("");
  if (v.length !== 6) throw new Error("bad hex");
  return [0, 2, 4].map(i => parseInt(v.slice(i, i + 2), 16));
}

function rgbToHex(rgb) {
  return "#" + rgb.map(c => Math.max(0, Math.min(255, Math.round(c))).toString(16).padStart(2, "0")).join("").toUpperCase();
}

function isHexColor(value) {
  try { hexToRgb(value); return true; } catch { return false; }
}

function mix(a, b, t) {
  const ra = hexToRgb(a), rb = hexToRgb(b);
  return rgbToHex(ra.map((c, i) => c + (rb[i] - c) * t));
}

function luminance(value) {
  const [r, g, b] = hexToRgb(value).map(c => c / 255);
  const lin = c => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
  return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
}

function contrast(a, b) {
  const la = luminance(a), lb = luminance(b);
  const hi = Math.max(la, lb), lo = Math.min(la, lb);
  return (hi + 0.05) / (lo + 0.05);
}

const DARK_INK = "#0C1310", LIGHT_INK = "#FFFFFF";

function readableOn(background) {
  return contrast(DARK_INK, background) >= contrast(LIGHT_INK, background) ? DARK_INK : LIGHT_INK;
}

function normalizeDesign(raw) {
  raw = raw && typeof raw === "object" ? raw : {};
  const d = { ...DEFAULT_DESIGN };
  if (raw.theme === "dark" || raw.theme === "light") d.theme = raw.theme;
  if (isHexColor(raw.accent || "")) d.accent = rgbToHex(hexToRgb(raw.accent));
  for (const [key, limit] of Object.entries(TEXT_LIMITS)) {
    if (typeof raw[key] === "string") d[key] = raw[key].trim().slice(0, limit);
  }
  if (typeof raw.logo_path === "string") d.logo_path = raw.logo_path;
  if (typeof raw.cover_path === "string") d.cover_path = raw.cover_path;
  if (LOGO_POSITIONS.includes(raw.logo_position)) d.logo_position = raw.logo_position;
  if (typeof raw.logo_size === "number" && isFinite(raw.logo_size)) {
    d.logo_size = Math.min(LOGO_SIZE_MAX, Math.max(LOGO_SIZE_MIN, Math.round(raw.logo_size)));
  }
  return d;
}

const LIGHT_SURFACES = { bg: "#F7F6F3", surface: "#FFFFFF", surface_2: "#F1EFEA", line: "#E4E2DB", line_strong: "#D6D3CA", ink: "#1C1E26", ink_soft: "#585B66", ink_faint: "#8A8578", field: "#FFFFFF" };
const DARK_SURFACES  = { bg: "#0F1210", surface: "#161A18", surface_2: "#1C211E", line: "#252B27", line_strong: "#333A36", ink: "#E9ECE9", ink_soft: "#98A19B", ink_faint: "#6B736E", field: "#121614" };

function designCss(design) {
  const d = normalizeDesign(design);
  const s = d.theme === "light" ? LIGHT_SURFACES : DARK_SURFACES;
  const accent = d.accent;
  return `:root{` +
    `--bg:${s.bg};--paper:${s.bg};` +
    `--surface:${s.surface};--card:${s.surface};--surface-2:${s.surface_2};` +
    `--line:${s.line};--line-strong:${s.line_strong};` +
    `--ink:${s.ink};--ink-soft:${s.ink_soft};--ink-faint:${s.ink_faint};` +
    `--field:${s.field};` +
    `--accent:${accent};` +
    `--accent-bright:${mix(accent, "#FFFFFF", .18)};` +
    `--accent-dim:${mix(accent, s.bg, .45)};` +
    `--accent-soft:${mix(accent, s.bg, .86)};` +
    `--on-accent:${readableOn(accent)};` +
    `--focus:${accent};` +
    `--positive:${accent};--positive-soft:${mix(accent, s.bg, .86)};` +
    `}`;
}
