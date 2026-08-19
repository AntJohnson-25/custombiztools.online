"""
Three actions, from the numbers.

The dashboard already tells the owner *what* the feedback says. This turns that
into *what to do on Monday* — exactly three recommendations, ranked by expected
impact, each tied to a figure or a verbatim from their own data.

The prompt does most of the work here. Left unconstrained, models answer this
kind of question with advice that is true of every business ("improve
communication", "keep monitoring sentiment"). The rules below exist to make that
output impossible: every action has to name a change, cite the number that forces
it, and state the metric that proves it worked.
"""
import json

from ai_adapters import AIProviderError

SYSTEM_PROMPT = (
    "You advise the owner of a small business who has just read their customer "
    "feedback dashboard. Return ONLY a JSON object (no markdown, no prose) with a "
    '"recommendations" array holding exactly three objects, each with the keys '
    '"action", "evidence" and "measure". Rank them by expected impact, best first.\n'
    "\n"
    "Every recommendation must satisfy all three of these:\n"
    "1. ACTION — one concrete change this owner can start within a week: a script, "
    "a process step, a staffing or stocking decision, a specific message to a "
    "specific group. Name the thing being changed. If it could be pasted into any "
    "other business's report unchanged, it is wrong.\n"
    "2. EVIDENCE — the figure, topic count or customer phrase from the data below "
    "that forces this conclusion. Quote it. If you cannot point at something in the "
    "data, you do not have a recommendation.\n"
    "3. MEASURE — the single number that should move, the direction, and by when.\n"
    "\n"
    "Forbidden: hedging ('might', 'could consider', 'it may be worth'); restating "
    "the data back as though it were advice; recommending further analysis, more "
    "surveys, or more monitoring; and generic management advice.\n"
    "\n"
    "If the data is too thin to support a grounded action, say so plainly in that "
    "action ('Not enough data to act on X yet — N responses mention it') rather "
    "than inventing a plausible-sounding one. Padding is worse than a short answer."
)

# Bounds (minItems/maxItems, string lengths) aren't supported by Anthropic's
# structured outputs, so "exactly three" is enforced in the prompt and again in
# Python below. The schema's job is the shape.
RECOMMENDATIONS_SCHEMA = {
    "type": "object",
    "properties": {
        "recommendations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "action": {"type": "string"},
                    "evidence": {"type": "string"},
                    "measure": {"type": "string"},
                },
                "required": ["action", "evidence", "measure"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["recommendations"],
    "additionalProperties": False,
}

# Enough verbatims to ground three actions, few enough to keep one call cheap.
_MAX_QUOTES = 14
_QUOTE_CHARS = 280


def build_brief(data: dict) -> str:
    """Flattens the dashboard payload into the plain-text brief the model reads.

    Negative and neutral answers come first: praise confirms what already works,
    complaints are where the actions are.
    """
    counts = data["sentiment_counts"]
    scored = counts["positive"] + counts["neutral"] + counts["negative"]
    pct = lambda n: f"{round(n / scored * 100)}%" if scored else "0%"

    lines = [
        f"Form: {data['form_name']}",
        f"Responses collected: {data['total_responses']} "
        f"({data['total_answers']} individual answers, {scored} analysed)",
        "",
        "Sentiment split:",
        f"  positive {counts['positive']} ({pct(counts['positive'])})",
        f"  neutral  {counts['neutral']} ({pct(counts['neutral'])})",
        f"  negative {counts['negative']} ({pct(counts['negative'])})",
    ]

    if data.get("topic_counts"):
        lines += ["", "Topics mentioned (most first):"]
        lines += [f"  {t} — {n}" for t, n in data["topic_counts"].items()]

    if data.get("emotion_counts"):
        top_emotions = sorted(data["emotion_counts"].items(), key=lambda x: -x[1])[:8]
        lines += ["", "Emotions detected:"]
        lines += [f"  {e} — {n}" for e, n in top_emotions]

    if data.get("trend"):
        lines += ["", "By day (date: positive/neutral/negative):"]
        lines += [
            f"  {d['date']}: {d['positive']}/{d['neutral']}/{d['negative']}"
            for d in data["trend"]
        ]

    rank = {"negative": 0, "neutral": 1, "positive": 2}
    quotable = [
        r for r in data.get("responses", [])
        if r.get("status") == "complete" and (r.get("text") or "").strip()
    ]
    quotable.sort(key=lambda r: rank.get(r.get("sentiment"), 3))
    if quotable:
        lines += ["", "What customers actually wrote:"]
        for r in quotable[:_MAX_QUOTES]:
            text = " ".join((r.get("text") or "").split())[:_QUOTE_CHARS]
            emotion = f", {r['emotion']}" if r.get("emotion") else ""
            lines.append(f"  [{r.get('sentiment') or 'unknown'}{emotion}] {text}")

    return "\n".join(lines)


def _clean(rec: dict) -> dict:
    return {
        "action": (rec.get("action") or "").strip(),
        "evidence": (rec.get("evidence") or "").strip(),
        "measure": (rec.get("measure") or "").strip(),
    }


async def generate(provider, data: dict) -> list[dict]:
    """Three recommendations for this form, or an AIProviderError explaining why not."""
    scored = sum(data["sentiment_counts"].values())
    if not scored:
        raise AIProviderError(
            "Nothing has been analysed yet — no responses to base recommendations on."
        )

    result = await provider.complete_json(
        system=SYSTEM_PROMPT,
        user=build_brief(data),
        schema=RECOMMENDATIONS_SCHEMA,
        # Three grounded paragraphs plus whatever thinking the model does first.
        max_tokens=4096,
    )

    recs = result.get("recommendations")
    if not isinstance(recs, list) or not recs:
        raise AIProviderError(
            f"Provider returned no recommendations: {json.dumps(result)[:200]}"
        )
    # "Exactly three" is a prompt rule, not a schema constraint — hold the UI to
    # it here so a four-item answer doesn't quietly change the layout.
    return [_clean(r) for r in recs[:3] if isinstance(r, dict)]
