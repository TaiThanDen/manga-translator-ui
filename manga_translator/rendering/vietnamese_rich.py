"""Preserve explicit emphasis when automatically fitting Vietnamese dialogue."""

import copy
import re

from .rich_text import (
    Paragraph,
    RichTextDocument,
    RubyRun,
    TcyRun,
    TextRun,
    TextStyle,
    ensure_rich_text_document,
    normalize_rich_linebreaks,
)
from .rich_text_sync import document_after_edit_ops


_EMPHASIS = re.compile(
    r'<(?P<tag>b|strong|i|em|upper)>(?P<html>[^<>]+)</(?P=tag)>'
    r'|(?P<stars>\*{1,3})(?=\S)(?P<markdown>[^*\n]+?)(?<=\S)(?P=stars)(?!\*)',
    re.IGNORECASE,
)

# A period between digit groups is a Vietnamese thousands separator. A
# single legacy break or extra space beside it must not separate the digits.
_NUMBER_GAP = r'[^\S\r\n]*(?:(?:\[BR\]|【BR】|<br[ \t]*/?>|\r\n?|\n)[^\S\r\n]*)?'
_SPACED_THOUSANDS_SEPARATOR = re.compile(
    rf'(?<=\d)(?P<before>{_NUMBER_GAP})\.(?P<after>{_NUMBER_GAP})(?=\d{{3}}(?!\d))',
    re.IGNORECASE,
)


def repair_thousands_separator_spacing(region) -> None:
    document = region.translation_rich
    text = ensure_rich_text_document(document).plain_text() if document is not None else region.translation
    gaps = [match.span(group) for match in _SPACED_THOUSANDS_SEPARATOR.finditer(text)
            for group in ('before', 'after') if match[group]]
    if not gaps:
        return
    repaired = text
    for start, end in reversed(gaps):
        repaired = repaired[:start] + repaired[end:]
    if document is None:
        region.translation = repaired
    else:
        operations = [(start, end - start, '') for start, end in reversed(gaps)]
        updated = document_after_edit_ops(document, operations, text, repaired, collapse_linebreaks=False)
        if updated is not None:
            region.set_translation_rich(updated, sync_plain=True)


def _emphasis_parts(text):
    end = 0
    for match in _EMPHASIS.finditer(text):
        if match.start() > end:
            yield text[end:match.start()], False, False, False
        tag = (match['tag'] or '').lower()
        stars = len(match['stars'] or '')
        yield (
            match['html'] or match['markdown'],
            tag in ('b', 'strong') or stars in (2, 3),
            tag in ('i', 'em') or stars in (1, 3),
            tag == 'upper',
        )
        end = match.end()
    if end < len(text):
        yield text[end:], False, False, False


def prepare_dialogue_styles(region, base_font_size: int, *, uppercase: bool | None = None) -> None:
    """Copy whole-balloon source emphasis and scale authored span sizes together."""
    change_case = str.upper if uppercase else str.lower if uppercase is False else None
    if region.translation_rich is not None:
        document = copy.deepcopy(ensure_rich_text_document(region.translation_rich))
        changed = False
        for block in document.blocks:
            for inline in block.inlines:
                if isinstance(inline, RubyRun):
                    runs = [*inline.base, *inline.text]
                elif isinstance(inline, TcyRun):
                    runs = inline.content
                else:
                    runs = [inline]
                body_runs = len(inline.base) if isinstance(inline, RubyRun) else len(runs)
                for index, run in enumerate(runs):
                    if change_case is not None and index < body_runs:
                        text = change_case(run.text)
                        if text != run.text:
                            run.text = text
                            changed = True
                    style = getattr(run, 'style', None)
                    if style is not None and style.font_size is not None:
                        style.scale = style.font_size / max(1, base_font_size)
                        style.font_size = None
                        changed = True
        if changed:
            region.set_translation_rich(document, sync_plain=True)
        return

    parts = list(_emphasis_parts(normalize_rich_linebreaks(region.translation)))
    source_parts = list(_emphasis_parts((region.text or '').strip()))
    # A marked span within a source sentence needs a translation-side alignment.
    # Only inherit source markup when the whole balloon has the same style.
    inherited = source_parts[0][1:] if len(source_parts) == 1 else (False, False, False)
    if not any(inherited) and not any(any(part[1:]) for part in parts):
        if change_case is not None:
            region.translation = change_case(region.translation)
        return

    blocks = [Paragraph()]
    for text, bold, italic, upper in parts:
        style = TextStyle(bold=bold or inherited[0], italic=italic or inherited[1])
        if upper or inherited[2]:
            text = text.upper()
        elif change_case is not None:
            text = change_case(text)
        lines = text.split('\n')
        for index, line in enumerate(lines):
            if index:
                blocks.append(Paragraph())
            if line:
                blocks[-1].inlines.append(TextRun(line, style.copy()))
    region.set_translation_rich(RichTextDocument(blocks=blocks), sync_plain=True)


def wrap_styled_dialogue(document, wrapped_text: str):
    """Project whitespace-only layout changes onto existing, aligned rich spans."""
    before = document.plain_text()
    after = normalize_rich_linebreaks(wrapped_text)
    if before == after or '\n' in before:
        return document
    before_words = list(re.finditer(r'\S+', before))
    after_words = list(re.finditer(r'\S+', after))
    if [word[0] for word in before_words] != [word[0] for word in after_words]:
        return document

    operations = []
    for index in range(len(before_words) - 1, 0, -1):
        start, end = before_words[index - 1].end(), before_words[index].start()
        whitespace = after[after_words[index - 1].end():after_words[index].start()]
        if before[start:end] != whitespace:
            operations.append((start, end - start, whitespace))
    if not operations:
        return document
    return document_after_edit_ops(document, operations, before, after) or document
