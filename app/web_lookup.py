"""Bounded Anthropic web-search routing and citation rendering.

Search is opt-in per turn.  It is enabled for explicit web/current-information
requests and event-switch discovery, not for stable coaching math or ordinary
conversation.  Intent enables it; a topic word alone never does.  Anthropic executes the server tool and returns source metadata;
we preserve those source links when converting content blocks to chat text.
"""
from __future__ import annotations

import re
from typing import Any


# Search costs latency and puts a tool in front of a question the plan already
# answers, so it is switched on by intent and never by a topic word. "schedule",
# "gear", "shoe", "price", "latest" and "race ... course" used to enable it for
# "What's my schedule this week?" and "How was my latest run?".
_EXPLICIT_WEB_RE = re.compile(
    r"\b(?:look(?:ing)?\s*(?:it\s+|this\s+|that\s+)?up|"
    r"search\s+(?:the\s+)?(?:web|internet|online)|search\s+(?:online\s+)?for|"
    r"google|browse\s+(?:the\s+)?(?:web|internet)|"
    r"find\s+(?:me\s+)?(?:the\s+)?official|"
    r"check\s+(?:the\s+)?(?:official|race|event)\s+(?:web)?site|"
    r"on\s+the\s+(?:web|internet)|"
    r"current\s+(?:details?|information|rules?|course)|"
    r"what\s+(?:does|do)\s+(?:the\s+)?(?:research|science|literature|evidence|stud(?:y|ies))\s+"
    r"(?:say|show|suggest)s?)\b|https?://",
    re.I,
)
# Things only the outside world knows today.
_CURRENT_HELP_RE = re.compile(
    r"\b(?:recipes?|meal\s+ideas?|restaurants?|weather|forecast|opening\s+hours|"
    r"worth\s+buying|should\s+i\s+buy|(?:best|which)\s+[\w\s-]{0,40}\bto\s+buy|"
    r"reviews?\s+(?:of|for)|flights?\s+to|hotels?\s+(?:in|near|for))\b",
    re.I,
)
# An explicit goal-changing command names an event the app may know nothing about.
_SWITCH_COMMAND_RE = re.compile(
    r"^\s*(?:please\s+)?(?:switch\s+to\s+.+|change\s+(?:my\s+)?(?:mode|goal|event|race)\s+to\s+.+|"
    r"(?:start|begin)\s+training\s+for\s+.+|make\s+.+\s+my\s+(?:goal|event|race))",
    re.I,
)
# Event facts (date, distance, course) are worth a search only while a switch is
# being staged. For the active race they come from the saved profile.
_EVENT_DISCOVERY_RE = re.compile(
    r"\b(?:event|race|marathon|half[ -]?marathon|triathlon|duathlon|"
    r"ultra(?:marathon)?|10k|5k)\b.*\b(?:date|distance|course|guide|official|mode)\b",
    re.I,
)

# The most sources ever listed under a chat reply.
MAX_VISIBLE_SOURCES = 3


def should_enable(message: str, *, switch_pending: Any = False) -> bool:
    """True only when current external information can materially help.

    `switch_pending` may be a bool or a zero-argument callable; the callable is
    only evaluated when the message asks about event facts, so an ordinary turn
    never pays for the lookup.
    """
    text = (message or "").strip()
    if not text:
        return False
    if (_EXPLICIT_WEB_RE.search(text) or _CURRENT_HELP_RE.search(text)
            or _SWITCH_COMMAND_RE.search(text)):
        return True
    if _EVENT_DISCOVERY_RE.search(text):
        try:
            return bool(switch_pending() if callable(switch_pending) else switch_pending)
        except Exception:  # noqa: BLE001 - an unreadable profile state means no search
            return False
    return False


def tool_definition(*, max_uses: int = 3, allowed_domains: list[str] | None = None,
                    dynamic: bool = True) -> dict[str, Any]:
    """Web search tool. The dynamic-filtering version needs Sonnet/Opus; Haiku
    callers (recipe discovery) pass dynamic=False for the basic version, whose
    raw result blocks recipe verification reads directly."""
    tool = {
        "type": "web_search_20260209" if dynamic else "web_search_20250305",
        "name": "web_search",
        "max_uses": max(1, min(int(max_uses), 8)),
        "user_location": {
            "type": "approximate",
            "city": "Vancouver",
            "region": "British Columbia",
            "country": "CA",
            "timezone": "America/Vancouver",
        },
    }
    if allowed_domains:
        tool["allowed_domains"] = list(dict.fromkeys(allowed_domains))
    return tool


def citation_sources(message: Any, *, include_raw: bool = True) -> list[dict[str, str]]:
    """Unique source URLs from an Anthropic web-search response.

    With `include_raw` (the default, used by recipe discovery) every search
    result is returned. Chat passes False and gets only the pages the reply
    actually cites.
    """
    sources: list[dict[str, str]] = []
    seen: set[str] = set()
    for block in getattr(message, "content", []) or []:
        if getattr(block, "type", None) == "web_search_tool_result":
            if not include_raw:
                continue
            # Preserve raw search-result URLs too. A long search can exhaust
            # the response budget before Claude writes citation-bearing prose;
            # those source blocks are still real results and recipe discovery
            # verifies their publisher JSON-LD independently.
            content = getattr(block, "content", None)
            if isinstance(content, list):
                for item in content:
                    url = str(getattr(item, "url", None) or "").strip()
                    if not url or url in seen:
                        continue
                    seen.add(url)
                    sources.append({
                        "title": str(getattr(item, "title", None) or "Source"),
                        "url": url,
                    })
            continue
        if getattr(block, "type", None) != "text":
            continue
        for citation in getattr(block, "citations", None) or []:
            url = str(getattr(citation, "url", None) or "").strip()
            if not url or url in seen:
                continue
            seen.add(url)
            sources.append({
                "title": str(getattr(citation, "title", None) or "Source"),
                "url": url,
            })
    return sources


_SOURCES_TAIL_RE = re.compile(r"\n\nSources: \[[^\n]*$")


def text_with_citations(message: Any) -> str:
    """Return assistant text plus the Markdown links it cites.

    Web-search citations live on individual text blocks.  Joining ``block.text``
    alone silently discards them, which would leave the athlete unable to audit
    event facts used for a profile switch. Only cited pages are listed, at most
    ``MAX_VISIBLE_SOURCES``: a search that returned thirty results used to hang
    thirty links under a two-sentence answer.
    """
    pieces: list[str] = []
    sources = citation_sources(message, include_raw=False)[:MAX_VISIBLE_SOURCES]
    for block in getattr(message, "content", []) or []:
        if getattr(block, "type", None) != "text":
            continue
        text = getattr(block, "text", None)
        if text:
            pieces.append(str(text))
    rendered = "".join(pieces).strip()
    if sources:
        links = " · ".join(f"[{source['title']}]({source['url']})" for source in sources)
        rendered = f"{rendered}\n\nSources: {links}" if rendered else f"Sources: {links}"
    return rendered


def without_sources(text: str) -> str:
    """The reply as it should be kept in private history: no link tail.

    The athlete sees the sources under the answer; replaying them on every later
    turn only spends tokens.
    """
    return _SOURCES_TAIL_RE.sub("", text or "").rstrip()
