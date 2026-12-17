"""Safe rendering helpers for Markdown agent reports."""
from __future__ import annotations

import html


_ALLOWED_TAGS = [
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "p",
    "br",
    "hr",
    "ul",
    "ol",
    "li",
    "strong",
    "em",
    "code",
    "pre",
    "blockquote",
    "table",
    "thead",
    "tbody",
    "tr",
    "th",
    "td",
    "a",
]
_ALLOWED_ATTRIBUTES = {
    "a": ["href", "title"],
    "th": ["align"],
    "td": ["align"],
}


def markdown_to_safe_html(markdown_text: str) -> str:
    """Render Markdown as sanitised HTML, with a plain-text fallback.

    The optional ``markdown``/``bleach`` dependencies keep the agent report
    readable. If they are not installed PerfCattle still works and shows the
    Markdown report as escaped preformatted text.
    """
    text = markdown_text or ""
    try:
        import markdown as markdown_lib
        import bleach
    except ImportError:
        return "<pre class=\"agent-markdown\">{}</pre>".format(html.escape(text))
    rendered = markdown_lib.markdown(
        text,
        extensions=["extra", "tables", "fenced_code", "sane_lists"],
        output_format="html5",
    )
    cleaned = bleach.clean(
        rendered,
        tags=_ALLOWED_TAGS,
        attributes=_ALLOWED_ATTRIBUTES,
        protocols=["http", "https", "mailto"],
        strip=True,
    )
    return cleaned
