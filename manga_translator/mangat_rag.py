"""Retrieve Vietnamese style examples for the current Reader translation batch."""

from contextlib import closing
import getpass
from itertools import groupby
import json
import logging
from operator import itemgetter
import os
from pathlib import Path
import sqlite3
from urllib.parse import quote
from urllib.request import Request, urlopen

import numpy as np

logger = logging.getLogger(__name__)


def research_path():
    fallback = Path('/run/media') / getpass.getuser() / 'MANGAT/canonical_rag_v2_vec.sqlite3'
    return Path(os.environ.get('MANGAT_RAG_DB') or fallback)


def _queries(texts):
    lines = [text.strip() for text in texts if text and text.strip()]
    indices = [i for i, text in enumerate(lines) if len(text) >= 25]
    indices = indices[::max(1, len(indices) // 6)][:7] or list(range(min(2, len(lines))))
    queries = []
    for i in indices:
        previous = ' | '.join(text[:400] for text in lines[max(0, i - 2):i])
        prefix = f'Ngữ cảnh: {previous}\n' if previous else ''
        queries.append(f'{prefix}Thoại: {lines[i][:600]}')
    return queries


def _embed(queries, account, token):
    base = 'https://api.cloudflare.com/client/v4/accounts/'
    url = base + quote(account, safe='') + '/ai/run/@cf/qwen/qwen3-embedding-0.6b'
    request = Request(url, json.dumps({'text': queries}, ensure_ascii=False).encode('utf-8'),
                      {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'})
    with urlopen(request, timeout=8) as response:
        body = json.load(response)
    vectors = np.asarray(body['result']['data'], dtype=np.float32)
    if vectors.ndim != 2 or vectors.shape[0] != len(queries) or vectors.shape[1] < 512:
        raise ValueError('Unexpected Qwen response shape')
    vectors = vectors[:, :512].copy()
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    if not np.isfinite(norms).all() or (norms <= 0).any():
        raise ValueError('Invalid Qwen vectors')
    return vectors / norms


def _rank_examples(db, work, queries):
    work_id = work.removeprefix('mangadex:')
    candidates = db.execute("""
        SELECT r.chunk_id, r.chunk_offset, m.vec_rowid
        FROM vec_turn_map m JOIN vec_turns_rowids r ON r.rowid=m.vec_rowid
        WHERE m.language='vi' AND m.work_id NOT IN (?, ?)
          AND m.pronoun_pair IS NOT NULL AND m.tone IS NOT NULL
        ORDER BY r.chunk_id
    """, (work_id, f'mangadex:{work_id}'))

    best = [[] for _ in queries]
    for chunk, slot_rows in groupby(candidates, key=itemgetter(0)):
        blob = db.execute('SELECT vectors FROM vec_turns_vector_chunks00 WHERE rowid=?', (chunk,)).fetchone()
        if blob is None:
            continue
        vectors = np.frombuffer(blob[0], dtype='<f4').reshape(-1, 512)
        slots = [(offset, rowid) for _, offset, rowid in slot_rows if 0 <= offset < len(vectors)]
        if not slots:
            continue
        offsets, ids = zip(*slots)
        scores = queries @ vectors[list(offsets)].T
        count = min(12, len(slots))
        for n, indices in enumerate(np.argpartition(scores, -count, axis=1)[:, -count:]):
            hits = [(float(scores[n, i]), ids[i]) for i in indices]
            best[n] = sorted(best[n] + hits, reverse=True)[:12]

    examples, works, lines = [], set(), set()
    hits = sorted({hit for ranked in best for hit in ranked}, reverse=True)
    for _, rowid in hits:
        row = db.execute("""
            SELECT m.work_id, m.pronoun_pair, m.tone, t.text FROM vec_turn_map m
            JOIN dialogue_turns t ON t.turn_id=m.turn_id
            WHERE m.vec_rowid=? AND t.is_noise=0 AND t.char_len BETWEEN 12 AND 200
        """, (rowid,)).fetchone()
        if row is None:
            continue
        work_id, pair, tone, text = row
        text = text.strip()
        if not text or work_id in works or text.casefold() in lines:
            continue
        works.add(work_id)
        lines.add(text.casefold())
        examples.append({'kind': 'external_style_example',
                         'subject': 'Ví dụ ngoài truyện chỉ để tham khảo giọng thoại',
                         'value': f'{text} [Nhãn nghiên cứu: {tone}, {pair}]',
                         'known_from': '', 'evidence_id': str(rowid)})
        if len(examples) == 4:
            break
    return examples


def style_examples(work, texts):
    """Fail open so missing optional retrieval never blocks a Reader translation."""
    path = research_path()
    account = os.environ.get('CLOUDFLARE_ACCOUNT_ID', '').strip()
    token = os.environ.get('CLOUDFLARE_API_TOKEN', '').strip()
    queries = _queries(texts)
    if not (account and token and queries and path.is_file()):
        return []
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
            # Check the schema before sending OCR to the embedding service.
            db.execute('SELECT vectors FROM vec_turns_vector_chunks00 LIMIT 0')
            db.execute('SELECT m.vec_rowid, t.text FROM vec_turn_map m JOIN dialogue_turns t ON t.turn_id=m.turn_id LIMIT 0')
            db.execute('SELECT chunk_id, chunk_offset FROM vec_turns_rowids LIMIT 0')
            examples = _rank_examples(db, work, _embed(queries, account, token))
        logger.info('[MangaT RAG] Retrieved %d style examples for %d query turns', len(examples), len(queries))
        return examples
    except (OSError, sqlite3.Error, ValueError, KeyError, IndexError, TypeError) as error:
        # Log the class only. API failures can contain account or request data.
        logger.warning('[MangaT RAG] Style retrieval unavailable (%s); using existing context', type(error).__name__)
        return []
