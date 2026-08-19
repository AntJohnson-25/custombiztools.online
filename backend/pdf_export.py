"""
PDF export of insights: form-level or all-forms digest.
Built with reportlab (pure Python, no system deps) — fine for PyInstaller bundling.
"""
import io
import json
import datetime as dt
from collections import Counter, OrderedDict
from reportlab.lib.pagesizes import letter
from reportlab.lib.units import inch
from reportlab.lib import colors
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, KeepTogether
)
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.graphics.shapes import Drawing, Rect, String
from reportlab.graphics.charts.barcharts import VerticalBarChart, HorizontalBarChart

# ---------------------------------------------------------------- palette --
# Print gets its own steps, not the dashboard's. The screen colours measure
# 2.6:1 and 2.9:1 on white — below the 3:1 floor — so they wash out on paper.
# These were validated against a white surface: normal-vision separation 24.2
# (floor 15), all three clear 3:1. Green/coral sit at CVD ΔE 7.4, the 6-8 warn
# band, which is permitted only alongside secondary encoding — here the value
# labels on every bar, the legend, and the data tables that follow each chart.
PRINT_POSITIVE = colors.HexColor("#177A5B")
PRINT_NEUTRAL  = colors.HexColor("#A9AFB8")
PRINT_NEGATIVE = colors.HexColor("#C0492C")
PRINT_TOPIC    = colors.HexColor("#2A78D6")   # counts, not a verdict
PRINT_INK      = colors.HexColor("#52514E")
PRINT_GRID     = colors.HexColor("#E1E0D9")
PRINT_TRACK    = colors.HexColor("#EFEEEA")

CHART_W = 6.5 * inch


def _int_step(max_value: int) -> int:
    """Counts are whole numbers, so the axis must be too — left alone,
    reportlab labels a 3-response chart 0, 0.5, 1, 1.5… which reads as though
    half a person replied."""
    return max(1, -(-max_value // 6))   # ceil(max/6), never 0


def _mix_bar(pos: int, neu: int, neg: int, width: float = CHART_W):
    """Part-to-whole in one line. A 2-3 slice pie would be the wrong form;
    a single stacked bar reads as 'the mix' at a glance."""
    total = pos + neu + neg
    d = Drawing(width, 66)
    bar_y, bar_h = 34, 16
    d.add(Rect(0, bar_y, width, bar_h, fillColor=PRINT_TRACK, strokeColor=None))
    if total:
        x = 0
        for value, colour, name in (
            (pos, PRINT_POSITIVE, "Positive"),
            (neu, PRINT_NEUTRAL,  "Neutral"),
            (neg, PRINT_NEGATIVE, "Negative"),
        ):
            if not value:
                continue
            w = (value / total) * width
            # 2px surface gap between segments — the secondary encoding that
            # keeps the poles separable without relying on hue alone.
            d.add(Rect(x, bar_y, max(w - 2, 1), bar_h, fillColor=colour, strokeColor=None))
            if w > 42:  # only label a segment wide enough to hold the text
                d.add(String(x + w / 2 - 2, bar_y + 4,
                             f"{round(value / total * 100)}%",
                             fontName="Helvetica-Bold", fontSize=9,
                             fillColor=colors.white, textAnchor="middle"))
            x += w

    # Legend below, with counts — identity never rests on colour alone.
    lx = 0
    for value, colour, name in (
        (pos, PRINT_POSITIVE, "Positive"),
        (neu, PRINT_NEUTRAL,  "Neutral"),
        (neg, PRINT_NEGATIVE, "Negative"),
    ):
        d.add(Rect(lx, 14, 9, 9, fillColor=colour, strokeColor=None))
        label = f"{name} {value}"
        d.add(String(lx + 14, 15, label, fontName="Helvetica", fontSize=9, fillColor=PRINT_INK))
        lx += 16 + len(label) * 5.0
    return d


def _trend_chart(trend: "OrderedDict", width: float = CHART_W):
    """Stacked columns per day: volume and mood in one mark. Three lines would
    make the reader match colours to a legend and compare slopes, and would be
    an empty grid on the one or two days a new form has."""
    days = list(trend.keys())
    d = Drawing(width, 200)
    bc = VerticalBarChart()
    bc.x, bc.y = 34, 42
    bc.width, bc.height = width - 44, 140
    bc.data = [
        [trend[k]["positive"] for k in days],
        [trend[k]["neutral"]  for k in days],
        [trend[k]["negative"] for k in days],
    ]
    bc.categoryAxis.categoryNames = [k[5:] for k in days]   # MM-DD; year is in the header
    bc.categoryAxis.labels.fontName = "Helvetica"
    bc.categoryAxis.labels.fontSize = 8
    bc.categoryAxis.labels.fillColor = PRINT_INK
    bc.categoryAxis.strokeColor = PRINT_GRID
    bc.categoryAxis.style = "stacked"
    bc.valueAxis.valueMin = 0
    bc.valueAxis.valueStep = _int_step(max(
        (trend[k]["positive"] + trend[k]["neutral"] + trend[k]["negative"]) for k in days
    ))
    bc.valueAxis.labels.fontName = "Helvetica"
    bc.valueAxis.labels.fontSize = 8
    bc.valueAxis.labels.fillColor = PRINT_INK
    bc.valueAxis.strokeColor = PRINT_GRID
    bc.valueAxis.gridStrokeColor = PRINT_GRID   # solid hairline, never dashed
    bc.valueAxis.visibleGrid = 1
    bc.groupSpacing = 6
    for i, colour in enumerate((PRINT_POSITIVE, PRINT_NEUTRAL, PRINT_NEGATIVE)):
        bc.bars[i].fillColor = colour
        # A white stroke on a white page is the 2px surface gap, not a border.
        bc.bars[i].strokeColor = colors.white
        bc.bars[i].strokeWidth = 1.5
    d.add(bc)

    lx = 34
    for name, colour in (("Positive", PRINT_POSITIVE), ("Neutral", PRINT_NEUTRAL), ("Negative", PRINT_NEGATIVE)):
        d.add(Rect(lx, 12, 9, 9, fillColor=colour, strokeColor=None))
        d.add(String(lx + 14, 13, name, fontName="Helvetica", fontSize=9, fillColor=PRINT_INK))
        lx += 22 + len(name) * 5.0
    return d


def _topics_chart(pairs: list, width: float = CHART_W):
    """Horizontal bars — compare magnitude across named categories, with the
    long labels running along the axis where they have room. One series, one
    colour: shading each bar by its own value would just re-encode length."""
    # reportlab draws the first category at the bottom, so reverse the
    # most_common order to put the biggest topic at the top where it's read first.
    pairs = list(reversed(pairs))
    d = Drawing(width, 26 + 20 * len(pairs))
    bc = HorizontalBarChart()
    bc.x, bc.y = 96, 18
    bc.width, bc.height = width - 130, 20 * len(pairs)
    bc.data = [[c for _, c in pairs]]
    bc.categoryAxis.categoryNames = [t[:22] for t, _ in pairs]
    bc.categoryAxis.labels.fontName = "Helvetica"
    bc.categoryAxis.labels.fontSize = 8
    bc.categoryAxis.labels.fillColor = PRINT_INK
    bc.categoryAxis.labels.boxAnchor = "e"
    bc.categoryAxis.labels.dx = -4
    bc.categoryAxis.strokeColor = PRINT_GRID
    bc.valueAxis.valueMin = 0
    bc.valueAxis.valueStep = _int_step(max(c for _, c in pairs))
    bc.valueAxis.labels.fontSize = 8
    bc.valueAxis.labels.fillColor = PRINT_INK
    bc.valueAxis.strokeColor = PRINT_GRID
    bc.valueAxis.gridStrokeColor = PRINT_GRID
    bc.valueAxis.visibleGrid = 1
    bc.bars[0].fillColor = PRINT_TOPIC
    bc.bars[0].strokeColor = None
    bc.barLabelFormat = "%d"          # print has no tooltip; the value is on the bar
    bc.barLabels.fontName = "Helvetica"
    bc.barLabels.fontSize = 8
    bc.barLabels.fillColor = PRINT_INK
    bc.barLabels.dx = 5
    bc.barLabels.boxAnchor = "w"
    d.add(bc)
    return d


def build_digest_pdf(form_name: str, responses: list, analyses: dict) -> bytes:
    """
    responses: list of models.Response (with .question relationship not required)
    analyses: dict[response_id] -> models.Analysis
    Returns raw PDF bytes.
    """
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=letter, topMargin=0.75 * inch, bottomMargin=0.75 * inch)
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle("TitleX", parent=styles["Title"], spaceAfter=4)
    h2 = styles["Heading2"]
    body = styles["BodyText"]

    story = []
    story.append(Paragraph(f"Customer Insights Digest — {form_name}", title_style))
    story.append(Paragraph(dt.datetime.now().strftime("Generated %B %d, %Y"), body))
    story.append(Spacer(1, 0.25 * inch))

    completed = [r for r in responses if r.response_id in analyses and analyses[r.response_id].status == "complete"]
    sentiments = Counter(analyses[r.response_id].sentiment for r in completed)
    total = len(responses)

    story.append(Paragraph("Summary", h2))
    summary_data = [
        ["Total responses", str(total)],
        ["Analyzed", str(len(completed))],
        ["Positive", str(sentiments.get("positive", 0))],
        ["Neutral", str(sentiments.get("neutral", 0))],
        ["Negative", str(sentiments.get("negative", 0))],
    ]
    t = Table(summary_data, colWidths=[2.5 * inch, 2 * inch])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f3f4f6")),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#d1d5db")),
        ("FONTSIZE", (0, 0), (-1, -1), 10),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(t)
    story.append(Spacer(1, 0.25 * inch))

    # Each chart is followed by (or paired with) its numbers, so no value is
    # reachable only by reading a colour.
    if completed:
        # KeepTogether so a heading never strands itself at the foot of a page
        # with its chart overleaf.
        story.append(KeepTogether([
            Paragraph("Sentiment mix", h2),
            _mix_bar(
                sentiments.get("positive", 0),
                sentiments.get("neutral", 0),
                sentiments.get("negative", 0),
            ),
        ]))
        story.append(Spacer(1, 0.2 * inch))

        trend = OrderedDict()
        for r in sorted(completed, key=lambda x: x.timestamp):
            day = r.timestamp.strftime("%Y-%m-%d")
            bucket = trend.setdefault(day, {"positive": 0, "neutral": 0, "negative": 0})
            s = analyses[r.response_id].sentiment
            if s in bucket:
                bucket[s] += 1
        # One column is not a trend — the mix bar above already says it better.
        if len(trend) > 1:
            story.append(KeepTogether([
                Paragraph("Responses over time", h2),
                _trend_chart(trend),
            ]))
            story.append(Spacer(1, 0.25 * inch))

    # Top topics
    topic_counter = Counter()
    for r in completed:
        try:
            for topic in json.loads(analyses[r.response_id].topics or "[]"):
                topic_counter[topic] += 1
        except (json.JSONDecodeError, TypeError):
            pass
    if topic_counter:
        story.append(KeepTogether([
            Paragraph("Top Topics", h2),
            _topics_chart(topic_counter.most_common(10)),
        ]))
        story.append(Spacer(1, 0.15 * inch))
        topic_rows = [["Topic", "Mentions"]] + [[t, str(c)] for t, c in topic_counter.most_common(10)]
        tt = Table(topic_rows, colWidths=[3 * inch, 1.5 * inch])
        tt.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f3f4f6")),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#d1d5db")),
            ("FONTSIZE", (0, 0), (-1, -1), 10),
        ]))
        story.append(tt)
        story.append(Spacer(1, 0.3 * inch))

    # Notable negative responses (top complaints)
    negatives = [r for r in completed if analyses[r.response_id].sentiment == "negative"]
    if negatives:
        story.append(Paragraph("Notable Negative Feedback", h2))
        for r in negatives[:10]:
            a = analyses[r.response_id]
            txt = (r.response_text or "").strip()
            if len(txt) > 300:
                txt = txt[:300] + "…"
            story.append(Paragraph(
                f"<b>[{a.sentiment} · {a.emotion or 'n/a'}]</b> {txt}", body
            ))
            story.append(Spacer(1, 0.1 * inch))
        story.append(Spacer(1, 0.2 * inch))

    positives = [r for r in completed if analyses[r.response_id].sentiment == "positive"]
    if positives:
        story.append(Paragraph("Notable Positive Feedback", h2))
        for r in positives[:10]:
            a = analyses[r.response_id]
            txt = (r.response_text or "").strip()
            if len(txt) > 300:
                txt = txt[:300] + "…"
            story.append(Paragraph(
                f"<b>[{a.sentiment} · {a.emotion or 'n/a'}]</b> {txt}", body
            ))
            story.append(Spacer(1, 0.1 * inch))

    doc.build(story)
    return buf.getvalue()
