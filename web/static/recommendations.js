// Port of backend/recommendations.py. The system prompt is the whole
// feature — it is what stops the model answering "improve communication."
// Ported verbatim; do not paraphrase it.
"use strict";

const RECOMMENDATIONS_SYSTEM_PROMPT =
  "You advise the owner of a small business who has just read their customer " +
  "feedback dashboard. Return ONLY a JSON object (no markdown, no prose) with a " +
  '"recommendations" array holding exactly three objects, each with the keys ' +
  '"action", "evidence" and "measure". Rank them by expected impact, best first.\n' +
  "\n" +
  "Every recommendation must satisfy all three of these:\n" +
  "1. ACTION — one concrete change this owner can start within a week: a script, " +
  "a process step, a staffing or stocking decision, a specific message to a " +
  "specific group. Name the thing being changed. If it could be pasted into any " +
  "other business's report unchanged, it is wrong.\n" +
  "2. EVIDENCE — the figure, topic count or customer phrase from the data below " +
  "that forces this conclusion. Quote it. If you cannot point at something in the " +
  "data, you do not have a recommendation.\n" +
  "3. MEASURE — the single number that should move, the direction, and by when.\n" +
  "\n" +
  "Forbidden: hedging ('might', 'could consider', 'it may be worth'); restating " +
  "the data back as though it were advice; recommending further analysis, more " +
  "surveys, or more monitoring; and generic management advice.\n" +
  "\n" +
  "If the data is too thin to support a grounded action, say so plainly in that " +
  "action ('Not enough data to act on X yet — N responses mention it') rather " +
  "than inventing a plausible-sounding one. Padding is worse than a short answer.";

const RECOMMENDATIONS_SCHEMA = {
  type: "object",
  properties: {
    recommendations: {
      type: "array",
      items: {
        type: "object",
        properties: {
          action: { type: "string" },
          evidence: { type: "string" },
          measure: { type: "string" },
        },
        required: ["action", "evidence", "measure"],
        additionalProperties: false,
      },
    },
  },
  required: ["recommendations"],
  additionalProperties: false,
};

const _MAX_QUOTES = 14;
const _QUOTE_CHARS = 280;

// Negative and neutral answers come first: praise confirms what already
// works, complaints are where the actions are.
function buildBrief(data) {
  const counts = data.sentiment_counts;
  const scored = counts.positive + counts.neutral + counts.negative;
  const pct = (n) => (scored ? `${Math.round((n / scored) * 100)}%` : "0%");

  const lines = [
    `Form: ${data.form_name}`,
    `Responses collected: ${data.total_responses} (${data.total_answers} individual answers, ${scored} analysed)`,
    "",
    "Sentiment split:",
    `  positive ${counts.positive} (${pct(counts.positive)})`,
    `  neutral  ${counts.neutral} (${pct(counts.neutral)})`,
    `  negative ${counts.negative} (${pct(counts.negative)})`,
  ];

  if (data.topic_counts && Object.keys(data.topic_counts).length) {
    lines.push("", "Topics mentioned (most first):");
    for (const [t, n] of Object.entries(data.topic_counts)) lines.push(`  ${t} — ${n}`);
  }

  if (data.emotion_counts && Object.keys(data.emotion_counts).length) {
    const topEmotions = Object.entries(data.emotion_counts).sort((a, b) => b[1] - a[1]).slice(0, 8);
    lines.push("", "Emotions detected:");
    for (const [e, n] of topEmotions) lines.push(`  ${e} — ${n}`);
  }

  if (data.trend && data.trend.length) {
    lines.push("", "By day (date: positive/neutral/negative):");
    for (const d of data.trend) lines.push(`  ${d.date}: ${d.positive}/${d.neutral}/${d.negative}`);
  }

  const rank = { negative: 0, neutral: 1, positive: 2 };
  const quotable = (data.responses || [])
    .filter(r => r.status === "complete" && (r.text || "").trim())
    .sort((a, b) => (rank[a.sentiment] ?? 3) - (rank[b.sentiment] ?? 3));

  if (quotable.length) {
    lines.push("", "What customers actually wrote:");
    for (const r of quotable.slice(0, _MAX_QUOTES)) {
      const text = (r.text || "").split(/\s+/).join(" ").slice(0, _QUOTE_CHARS);
      const emotion = r.emotion ? `, ${r.emotion}` : "";
      lines.push(`  [${r.sentiment || "unknown"}${emotion}] ${text}`);
    }
  }

  return lines.join("\n");
}

function cleanRec(rec) {
  return {
    action: (rec.action || "").trim(),
    evidence: (rec.evidence || "").trim(),
    measure: (rec.measure || "").trim(),
  };
}

async function generateRecommendations(cfg, data) {
  const scored = Object.values(data.sentiment_counts).reduce((a, b) => a + b, 0);
  if (!scored) {
    throw new AIProviderError("Nothing has been analysed yet — no responses to base recommendations on.");
  }

  const result = await completeJson(cfg, {
    system: RECOMMENDATIONS_SYSTEM_PROMPT,
    user: buildBrief(data),
    schema: RECOMMENDATIONS_SCHEMA,
    maxTokens: 4096,
  });

  const recs = result.recommendations;
  if (!Array.isArray(recs) || !recs.length) {
    throw new AIProviderError(`Provider returned no recommendations: ${JSON.stringify(result).slice(0, 200)}`);
  }
  return recs.slice(0, 3).filter(r => typeof r === "object").map(cleanRec);
}
