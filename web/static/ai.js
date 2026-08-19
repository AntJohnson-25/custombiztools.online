// Port of backend/ai_adapters.py for direct browser calls (BYOK — the key
// never touches Supabase or any server of ours, see README).
"use strict";

const AI_SYSTEM_PROMPT =
  "You are a customer feedback analysis engine. Analyze the customer " +
  "response and return ONLY a JSON object (no markdown, no prose) with " +
  "exactly these fields:\n" +
  '{"sentiment": "positive|neutral|negative", ' +
  '"sentiment_score": <float -1.0 to 1.0>, ' +
  '"emotion": "<single word, e.g. frustrated, delighted, confused>", ' +
  '"topics": ["<short topic tags>"], ' +
  '"confidence": <float 0.0 to 1.0>}';

const ANALYSIS_SCHEMA = {
  type: "object",
  properties: {
    sentiment: { type: "string", enum: ["positive", "neutral", "negative"] },
    sentiment_score: { type: "number" },
    emotion: { type: "string" },
    topics: { type: "array", items: { type: "string" } },
    confidence: { type: "number" },
  },
  required: ["sentiment", "sentiment_score", "emotion", "topics", "confidence"],
  additionalProperties: false,
};

class AIProviderError extends Error {}

function parseJsonBlock(raw) {
  raw = (raw || "").trim();
  if (raw.startsWith("```")) {
    raw = raw.replace(/^```(json)?/i, "").replace(/```$/, "").trim();
  }
  try {
    return JSON.parse(raw);
  } catch (e) {
    throw new AIProviderError(`Provider returned non-JSON output: ${e.message}`);
  }
}

async function completeJsonOpenAI({ apiKey, model, system, user }) {
  const r = await fetch("https://api.openai.com/v1/chat/completions", {
    method: "POST",
    headers: {
      Authorization: `Bearer ${apiKey}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      model,
      messages: [
        { role: "system", content: system },
        { role: "user", content: user },
      ],
      response_format: { type: "json_object" },
      temperature: 0,
    }),
  });
  if (!r.ok) throw new AIProviderError(`OpenAI API error ${r.status}: ${(await r.text()).slice(0, 300)}`);
  const data = await r.json();
  return parseJsonBlock(data.choices[0].message.content);
}

async function completeJsonAnthropic({ apiKey, model, system, user, schema, maxTokens = 2048 }) {
  const r = await fetch("https://api.anthropic.com/v1/messages", {
    method: "POST",
    headers: {
      "x-api-key": apiKey,
      "anthropic-version": "2023-06-01",
      // Required for calls made directly from a browser instead of a server.
      "anthropic-dangerous-direct-browser-access": "true",
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      model,
      max_tokens: maxTokens,
      system,
      output_config: { format: { type: "json_schema", schema } },
      messages: [{ role: "user", content: user }],
    }),
  });
  if (!r.ok) throw new AIProviderError(`Anthropic API error ${r.status}: ${(await r.text()).slice(0, 300)}`);
  const data = await r.json();
  if (data.stop_reason === "refusal") throw new AIProviderError("Anthropic declined to analyze this response.");
  const content = (data.content || []).filter(b => b.type === "text").map(b => b.text).join("");
  return parseJsonBlock(content);
}

async function completeJsonOpenAICompatible({ apiKey, model, baseUrl, system, user }) {
  if (!baseUrl) throw new AIProviderError("A base URL is required for this provider.");
  const headers = { "Content-Type": "application/json" };
  if (apiKey) headers.Authorization = `Bearer ${apiKey}`;
  const r = await fetch(baseUrl.replace(/\/+$/, "") + "/chat/completions", {
    method: "POST",
    headers,
    body: JSON.stringify({
      model,
      messages: [
        { role: "system", content: system },
        { role: "user", content: user },
      ],
      temperature: 0,
    }),
  });
  if (!r.ok) throw new AIProviderError(`Provider error ${r.status}: ${(await r.text()).slice(0, 300)}`);
  const data = await r.json();
  return parseJsonBlock(data.choices[0].message.content);
}

// One JSON-shaped completion, dispatched by provider. `schema` is honoured
// natively where the provider supports it (Anthropic) and described in
// `system` everywhere else, same contract as the Python adapters.
async function completeJson(cfg, { system, user, schema, maxTokens }) {
  if (cfg.provider === "openai") return completeJsonOpenAI({ ...cfg, system, user });
  if (cfg.provider === "anthropic") return completeJsonAnthropic({ ...cfg, system, user, schema, maxTokens });
  if (cfg.provider === "openai_compatible") return completeJsonOpenAICompatible({ ...cfg, system, user });
  throw new AIProviderError(`Unknown provider: ${cfg.provider}`);
}

async function analyzeText(cfg, text) {
  return completeJson(cfg, { system: AI_SYSTEM_PROMPT, user: text || "", schema: ANALYSIS_SCHEMA });
}

/* ------------------------------------------------------- local settings -- */
// BYOK: stored only in this browser's localStorage, never sent to Supabase.
const AI_SETTINGS_KEY = "custom_inquiries_ai_settings";

function loadAISettings() {
  try {
    return JSON.parse(localStorage.getItem(AI_SETTINGS_KEY) || "null");
  } catch {
    return null;
  }
}

function saveAISettings(cfg) {
  localStorage.setItem(AI_SETTINGS_KEY, JSON.stringify(cfg));
}
