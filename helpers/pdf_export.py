import json
import os
from datetime import datetime, timezone
from io import BytesIO
from typing import Any

from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer


def normalize_analysis_content(analysis_content: Any) -> str:
    """Convert analysis payloads from dict/list/string into a readable text block."""
    if analysis_content is None:
        return "No analysis content available."

    if isinstance(analysis_content, dict):
        if analysis_content.get("raw_analysis"):
            return str(analysis_content["raw_analysis"])
        if analysis_content.get("complete_analysis"):
            return str(analysis_content["complete_analysis"])
        return json.dumps(analysis_content, indent=2, ensure_ascii=False)

    if isinstance(analysis_content, (list, tuple)):
        return json.dumps(analysis_content, indent=2, ensure_ascii=False)

    return str(analysis_content)


def build_analysis_pdf(analysis_content: Any, title: str = "DocuMind Analysis Report") -> bytes:
    """Build a downloadable PDF report from the analysis content using reportlab."""
    content_text = normalize_analysis_content(analysis_content).strip()
    if not content_text:
        content_text = "No analysis content available."

    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        rightMargin=0.75 * inch,
        leftMargin=0.75 * inch,
        topMargin=0.75 * inch,
        bottomMargin=0.75 * inch,
    )

    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="DocuMindTitle", parent=styles["Title"], alignment=TA_CENTER, spaceAfter=12))
    styles.add(ParagraphStyle(name="DocuMindBody", parent=styles["BodyText"], fontSize=10, leading=14, spaceAfter=8))

    story = []
    story.append(Paragraph(title, styles["DocuMindTitle"]))
    story.append(
        Paragraph(
            f"Generated on: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
            styles["DocuMindBody"],
        )
    )
    story.append(Spacer(1, 0.15 * inch))

    for paragraph in content_text.split("\n\n"):
        cleaned_paragraph = paragraph.replace("\n", "<br />")
        if cleaned_paragraph.strip():
            story.append(Paragraph(cleaned_paragraph, styles["DocuMindBody"]))

    document.build(story)
    buffer.seek(0)
    return buffer.getvalue()
