"""Claude API summarization for detected competitor changes."""

import os
from typing import List

from anthropic import Anthropic

from core.schema import DetectedChange


def summarize_changes(
    changes: List[DetectedChange],
    model: str = "claude-sonnet-4-20250514",
) -> List[DetectedChange]:
    """Attach concise strategic summaries to detected changes using Anthropic."""
    if not changes:
        return changes

    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY is not set.")

    client = Anthropic(api_key=api_key)
    for change in changes:
        prompt = (
            f"Company: {change.company}\n"
            f"Source: {change.source_type}\n"
            f"Change type: {change.change_type}\n"
            f"Title: {change.title}\n"
            f"Previous:\n{change.previous_content or '(none)'}\n\n"
            f"Current:\n{change.current_content}\n\n"
            "Summarize what changed and why it matters competitively in 2-3 bullet points."
        )
        response = client.messages.create(
            model=model,
            max_tokens=300,
            messages=[{"role": "user", "content": prompt}],
        )
        change.summary = response.content[0].text if response.content else ""

    return changes

