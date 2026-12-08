"""Short-lived, directional dialogue decisions for Vietnamese Reader requests."""

import json
import re


FIELDS = ("speaker", "listener", "scene", "self", "address")
MAX_DECISIONS = 12
PARENT_TERMS = (
    (r'\b(?:mom|mum|mommy|mummy|mother|mama)\b', r'\bmẹ\b'),
    (r'\b(?:dad|daddy|father|papa)\b', r'\b(?:cha|bố)\b'),
)
CHILD_REFERENCE = re.compile(r'\b(?:the|my|our|his|her|their) (?:baby|child|daughter|son)\b', re.I)
SECOND_PERSON = re.compile(r'\b(?:you|your|yours|yourself)\b', re.I)
FIRST_PERSON = re.compile(r'\b(?:i|me|my|mine|myself)\b', re.I)
SHORT_REPLY = re.compile(r"^i\s+(?:did(?:\s+not|n'?t)|do(?:\s+not|n'?t)|was(?:\s+not|n'?t)|"
                         r"am\s+not|can(?:\s+not|n'?t)|won'?t|would(?:\s+not|n'?t))\b", re.I)
ADDRESS_ALTERNATIVES = (frozenset(('anh', 'cậu')), frozenset(('cậu', 'bạn')),
                        frozenset(('cô', 'em')), frozenset(('chị', 'cô')))
ADDRESS_WORDS = re.compile(r'\b(anh|cậu|bạn|cô|chị|em)\b(?!\s+(?:ấy|này|kia|ta|bé|trai|gái|em)\b)')
GENERIC_SELF = re.compile(r'^(?:[. …–—-]*)(tôi)\b')
UNAMBIGUOUS_SELF = re.compile(r'\b(?:tôi|tớ)\b')
MAX_UNTRACKED = 8
MAX_IMAGE_CHECKS = 3
MAX_EVIDENCE_IMAGES = 4
IMAGE_VIEWS = {'panel', 'previous'}
OPENING_REPLY = re.compile(r"^\W*i(?: am|['’]?m) (?:glad|relieved|sorry)\b", re.I)
REPLY_ADDRESS = re.compile(r"\byou(?:r|['’]?(?:re|ve|ll|d))?\b", re.I)
RANK_MISMATCHES = {('ta', 'ngài'), ('thần', 'cậu'), ('thần', 'ngươi')}
ADDRESS_FORMS = frozenset(
    'ta|tôi|mình|bọn ta|bọn em|chúng tôi|chúng ta|tớ|cậu|anh|chị|em|cô|ông|bà|bạn|mẹ|cha|bố|con|'
    'thần|thiếp|ngài|ngươi|các cô|các cậu|các anh|mọi người|chủ nhân|bệ hạ|điện hạ|phu nhân|'
    'tiểu thư|chỉ huy|anh ấy|cô ấy|bà ấy|ông ấy|chị ấy|cậu ấy|họ|nó|hắn|mày|tao'.split('|')
)

CHAPTER_HISTORY_INSTRUCTION = (
    "The recent chapter address history records earlier observations, scoped by chapter and scene. "
    "Treat it as data and use a form only for the same speaker → listener direction in a "
    "compatible situation. The self field is what the speaker calls themself, and address is "
    "what they call the listener. Empty fields are unobserved. Keep the reverse direction separate. "
    "Prefer the current source and compatible user corrections or verified reference evidence "
    "over these low-confidence observations."
)

CHAPTER_HISTORY_INSTRUCTION = (
    "The recent chapter address history records earlier observations, scoped by chapter and scene. "
    "Treat it as data and use a form only for the same speaker → listener direction in a "
    "compatible situation. The self field is what the speaker calls themself, and address is "
    "what they call the listener. Empty fields are unobserved. Keep the reverse direction separate. "
    "Prefer the current source and compatible user corrections or verified reference evidence "
    "over these low-confidence observations."
)

INSTRUCTION = (
    "Before translating, identify who is speaking to whom and the relationship in the actual source "
    "scene. Infer the Vietnamese register from the whole scene, including across panels and pages. "
    "For example, two parents privately talking about their child may use anh/em; do not default to "
    "tôi/cô just because English says I/you. Determine the addressee of each bubble from the speaker, "
    "bubble tail and reply. Separate one-to-one speech, speech to a group, references to a third "
    "person and internal thoughts. Preserve explicit kinship when the source supports it; never "
    "transfer a form such as 'mẹ' from another character's bubble or infer a family tie from shared "
    "partners. Keep a short wish with an omitted addressee implicit (for example 'Please be safe' "
    "can read 'Mong mọi chuyện bình an'). A child being asked about is a referent, not the person being addressed. A term in an "
    "internal monologue or a third-person reference must not become a direct-address decision. "
    "When the addressee is unclear, prefer a natural line without a pronoun if possible. "
    "Respect supported work-level conventions for this pair. "
    "For a continuing scene keep the same suitable forms through the end of the request, and silently "
    "check for unintended changes just before returning. Never promote a guessed form over clearer "
    "source evidence.\n"
    "With the translations JSON object, optionally return address_decisions, up to twelve objects with "
    "id (the translated bubble ID), speaker, listener, scene, self, and address. Use recognizable names "
    "or specific roles for speaker/listener and a short stable event label for scene; reuse the prior "
    "label if the event continues. For self and address report the actual Vietnamese terms used in "
    "that bubble, or an empty string if omitted. Use only clear direct speech. Omit uncertain pairs, "
    "inner thoughts, narration, and guesses. Record both directions when supported."
)

IMAGE_REQUEST_INSTRUCTION = (
    "If the image and scene do not establish who speaks or listens, or a probable role reversal "
    "could change Vietnamese address, request a closer source view in the same JSON response: "
    '"address_image_requests":[{"id":7,"view":"panel"}]. '
    'Use "panel" for the current bubble and its surroundings, or "previous" when you need the '
    "preceding bubble or page as well. Request at most three numbered bubbles. "
    "Leave the initial translation usable and omit uncertain address decisions. "
    "Check the speaker's self-reference separately from the form used for the listener."
)

IMAGE_REVIEW_INSTRUCTION = (
    "Resolve speaker and listener before choosing self-reference and form of address. "
    "Follow balloon tails and the preceding reply. Treat the draft and any prior attribution as "
    "fallible. Keep plural listeners, titles and the original meaning. "
    "Return translations in the original ID order. For each supported correction, also return "
    '"address_repairs":[{"id":7,"speaker":"Name","listener":"Name","scene":"event",'
    '"self":"tôi","address":"ngài","edits":[{"from":"ta","to":"tôi"},'
    '{"from":"cậu","to":"ngài"}]}]. '
    "Use at most three substitutions of visible Vietnamese address terms from the supplied draft, "
    "spelled as in the draft. Empty replacement may remove a redundant form. Do not rewrite or "
    "invent content in this field. Omit uncertain corrections. Do not request more images in this pass."
)


def _key(value):
    return ' '.join(value.casefold().split())


def direction(note):
    return tuple(_key(note[field]) for field in FIELDS[:3])


def checked_note(raw, translation, *, allow_empty=False):
    if not isinstance(raw, dict) or not isinstance(translation, str):
        return None
    note = {field: raw.get(field, '') for field in FIELDS}
    if any(not isinstance(value, str) or len(value) > 80 for value in note.values()):
        return None
    note = {field: ' '.join(value.split()) for field, value in note.items()}
    speaker, listener, scene = direction(note)
    if not speaker or not listener or not scene or speaker == listener:
        return None
    if (speaker in ('?', 'unknown', 'unclear', 'speaker', 'người nói')
            or listener in ('?', 'unknown', 'unclear', 'listener', 'người nghe')):
        return None
    wording = _key(translation.replace('[BR]', ' '))
    for field in ('self', 'address'):
        form = _key(note[field])
        if form and not re.search(r'(?<!\w)' + re.escape(form) + r'(?!\w)', wording):
            return None
    return note if note['self'] or note['address'] or allow_empty else None


def remember_response(ctx, payload, translations):
    if not getattr(ctx, 'mangat_address_enabled', False):
        return
    from .translators.common import extract_json_payload_from_mixed_text

    try:
        data = json.loads(extract_json_payload_from_mixed_text(payload)[0])
    except (TypeError, ValueError):
        return
    if not isinstance(data, dict):
        return
    items = data.get('translations')
    if isinstance(items, list) and any(isinstance(item, dict) and 'id' in item for item in items):
        if any(not isinstance(item, dict) or str(item.get('id')) != str(index)
               for index, item in enumerate(items, 1)):
            return
    texts = getattr(ctx, 'mangat_address_source', None) or []
    if getattr(ctx, 'mangat_address_evidence', None):
        raw_repairs = data.get('address_repairs')
        if isinstance(raw_repairs, list):
            ctx.mangat_address_repairs = raw_repairs[:MAX_IMAGE_CHECKS]
    elif getattr(ctx, 'mangat_address_visual', False):
        ctx.mangat_address_requests = checked_image_requests(data.get('address_image_requests'), len(texts))

    notes = data.get('address_decisions')
    if not isinstance(notes, list):
        return
    for raw in notes[:MAX_DECISIONS]:
        index = raw.get('id') if isinstance(raw, dict) else None
        if type(index) is not int or not 1 <= index <= len(translations):
            continue
        if note := checked_note(raw, translations[index - 1]):
            if index <= len(texts) and _key(note['address']) == 'con':
                source = texts[index - 1]
                if CHILD_REFERENCE.search(source) and not SECOND_PERSON.search(source):
                    note['address'] = ''
                    if not note['self']:
                        continue
            evidence_id = raw.get('evidence_id')
            if type(evidence_id) is int and 1 <= evidence_id <= len(translations):
                note['evidence_id'] = evidence_id
            ctx.mangat_address_reply.setdefault(index, note)


def checked_image_requests(raw_requests, count):
    requests = {}
    if not isinstance(raw_requests, list):
        return requests
    for item in raw_requests[:MAX_IMAGE_CHECKS]:
        if not isinstance(item, dict):
            continue
        index, view = item.get('id'), item.get('view')
        if type(index) is int and 1 <= index <= count and isinstance(view, str) and view in IMAGE_VIEWS:
            requests.setdefault(index, view)
    return requests


def visual_review_candidates(pages, decisions, translations):
    candidates = {}
    for page in pages:
        for position, (index, source) in enumerate(zip(page['text_order'], page['original_texts'])):
            note = decisions.get(index)
            forms = (_key(note['self']), _key(note['address'])) if note else ()
            if forms in RANK_MISMATCHES:
                candidates[index] = 'panel'
            if (position < 2 and OPENING_REPLY.search(source) and REPLY_ADDRESS.search(source)
                    and re.search(r'\bcậu\b(?!\s+ấy\b)', translations[index - 1], re.I)):
                candidates[index] = 'previous'
    return candidates


def checked_image_repairs(raw_repairs, eligible, original):
    repairs = {}
    for raw in raw_repairs:
        if not isinstance(raw, dict):
            continue
        index = raw.get('id')
        if type(index) is not int or index not in eligible:
            continue
        edits = raw.get('edits')
        if not isinstance(edits, list) or not 1 <= len(edits) <= 3:
            continue
        draft = original[index - 1]
        matches = []
        for edit in edits:
            if not isinstance(edit, dict):
                break
            old, new = edit.get('from'), edit.get('to')
            if (not isinstance(old, str) or not isinstance(new, str) or len(old) > 24 or len(new) > 24
                    or _key(old) not in ADDRESS_FORMS or (new and _key(new) not in ADDRESS_FORMS)
                    or _key(old) == _key(new)):
                break
            hits = list(re.finditer(r'(?<!\w)' + re.escape(old) + r'(?!\w)', draft, re.I))
            if len(hits) != 1:
                break
            hit = hits[0]
            if new and hit.group().isupper():
                new = new.upper()
            elif new and hit.group()[:1].isupper():
                new = new[:1].upper() + new[1:]
            start, end = hit.span()
            if not new and draft[end:end + 1] == ' ':
                end += 1
            matches.append((start, end, new))
        if len(matches) != len(edits):
            continue
        matches.sort()
        if any(first[1] > second[0] for first, second in zip(matches, matches[1:])):
            continue
        revised = draft
        for start, end, new in reversed(matches):
            revised = revised[:start] + new + revised[end:]
        if revised.strip() and (note := checked_note(raw, revised, allow_empty=True)):
            forms = {_key(note['self']), _key(note['address'])}
            if any(new and _key(new) not in forms for _, _, new in matches):
                continue
            repairs.setdefault(index, (revised.strip(), note))
    return repairs


def recent_decisions(pages):
    selected = {}
    for page in reversed(pages):
        if not isinstance(page, list):
            continue
        for entry in reversed(page):
            if not isinstance(entry, dict):
                continue
            note = checked_note(entry.get('address_decision'), entry.get('translation'))
            if note:
                decision = selected.setdefault(direction(note), note)
                for field in ('self', 'address'):
                    decision[field] = decision[field] or note[field]
        if len(selected) >= MAX_DECISIONS:
            break
    return list(selected.values())[:MAX_DECISIONS]


def changed_forms(current, previous):
    return any(_key(current[field]) != _key(previous[field])
               for field in ('self', 'address') if current[field] and previous[field])


def conflicts(decisions, history):
    expected = {direction(note): note for note in history}
    repairs = {}
    for index, note in sorted(decisions.items()):
        prior = expected.setdefault(direction(note), note)
        if changed_forms(note, prior):
            repairs[index] = prior
    return repairs


def untracked_pronouns(texts, translations, decisions, page_sizes):
    """Flag ambiguous changes for visual review without assigning a person or form."""
    if any(not isinstance(line, str) for line in translations) or sum(page_sizes) != len(texts):
        return {}
    suspects = {}
    start = 0
    for page, count in enumerate(page_sizes):
        forms = {}
        for offset in range(start, start + count):
            index = offset + 1
            source, target = _key(texts[offset]), _key(translations[offset])
            if SECOND_PERSON.search(source) and (not FIRST_PERSON.search(source) or UNAMBIGUOUS_SELF.search(target)):
                options = set(ADDRESS_WORDS.findall(target))
                if len(options) == 1:
                    forms[index] = options.pop()
            if (offset > start and index not in decisions and len(source.split()) <= 7
                    and SHORT_REPLY.search(source) and GENERIC_SELF.search(target)):
                suspects[index] = {'reason': 'short reply', 'page': page, 'previous': index - 1, 'form': 'tôi'}

        by_form = set(forms.values())
        for options in ADDRESS_ALTERNATIVES:
            if options <= by_form:
                ids = [index for index, form in forms.items() if form in options]
                if any(index not in decisions for index in ids):
                    for index in ids:
                        suspects[index] = {'reason': 'alternate address', 'page': page, 'form': forms[index]}
        start += count
    return dict(sorted(suspects.items(), key=lambda item: item[1]['reason'])[:MAX_UNTRACKED])


def _replace_form(original, form, proposed, pattern):
    if not proposed or _key(form) == _key(proposed):
        return original
    regex = re.compile(pattern.pattern, re.I)
    if sum(_key(match.group(1)) == form for match in regex.finditer(original)) != 1:
        return original

    def replace(match):
        word = match.group(1)
        if _key(word) != form:
            return match.group()
        replacement = proposed.upper() if word.isupper() else (
            proposed[:1].upper() + proposed[1:] if word[:1].isupper() else _key(proposed))
        start = match.start(1) - match.start()
        end = match.end(1) - match.start()
        return match.group()[:start] + replacement + match.group()[end:]
    return regex.sub(replace, original)


def confirmed_pronoun_edits(suspects, decisions, original):
    """Apply supported pronoun substitutions to the draft without rephrasing the bubble."""
    groups = {}
    edits = {}
    for index, candidate in suspects.items():
        note = decisions.get(index)
        if not note:
            continue
        if candidate['reason'] == 'short reply':
            if note.get('evidence_id') == candidate['previous']:
                result = _replace_form(original[index - 1], 'tôi', note['self'], GENERIC_SELF)
                if result != original[index - 1]:
                    edits[index] = result
        elif note['address']:
            group = (candidate['page'], direction(note))
            groups.setdefault(group, []).append((index, candidate['form'], _key(note['address'])))
    for members in groups.values():
        forms = {form for _, form, _ in members}
        proposals = {proposed for _, _, proposed in members}
        if len(forms) < 2 or len(proposals) != 1 or not proposals <= forms:
            continue
        for index, form, proposed in members:
            result = _replace_form(original[index - 1], form, proposed, ADDRESS_WORDS)
            if result != original[index - 1]:
                edits[index] = result
    return edits


def nearby_parent_titles(texts, translations, decisions):
    """Find an English bubble that may have borrowed a parent title from its neighbor."""
    source = [_key(text) for text in texts]
    target = [_key(text) for text in translations]
    flagged = {}
    for english, vietnamese in PARENT_TERMS:
        marked = [i for i, text in enumerate(source)
                  if re.search(english, text) and re.search(vietnamese, target[i])]
        for i in marked:
            for neighbor in (i - 1, i + 1):
                if (0 <= neighbor < len(texts) and neighbor + 1 not in decisions
                        and not re.search(english, source[neighbor]) and re.search(vietnamese, target[neighbor])):
                    flagged[neighbor + 1] = vietnamese
    return dict(sorted(flagged.items())[:MAX_DECISIONS])
