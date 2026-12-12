"""Retrieve Vietnamese style examples for the current Reader translation batch."""

from contextlib import closing
from dataclasses import dataclass, field
from functools import lru_cache
from threading import Lock
import getpass
from itertools import groupby
import json
import logging
from operator import itemgetter
import os
from pathlib import Path
import re
import sqlite3
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

import numpy as np
import requests

from .mangat_embedding_install import DATABASE_NAME, database_ready, embedding_directory, managed_model, model_ready

logger = logging.getLogger(__name__)
QWEN_MODEL = 'Qwen/Qwen3-Embedding-0.6B'
EMBEDDING_PROVIDER_ENV = 'MANGAT_EMBEDDING_PROVIDER'
EMBEDDING_ACCOUNT_ENV = 'CLOUDFLARE_ACCOUNT_ID'


@dataclass(frozen=True)
class EmbeddingProvider:
    label: str
    default_base: str = ''
    model: str = QWEN_MODEL


EMBEDDING_PROVIDERS = {
    'cloudflare': EmbeddingProvider('Cloudflare Workers AI', model='@cf/qwen/qwen3-embedding-0.6b'),
    'siliconflow': EmbeddingProvider('SiliconFlow', 'https://api.siliconflow.com/v1'),
    'ollama': EmbeddingProvider('Ollama', 'http://127.0.0.1:11434/v1', 'qwen3-embedding:0.6b-fp16'),
    'lm_studio': EmbeddingProvider('LM Studio', 'http://127.0.0.1:1234/v1'),
    'vllm': EmbeddingProvider('vLLM', 'http://127.0.0.1:8000/v1'),
    'hugging_face_tei': EmbeddingProvider('Hugging Face TEI', 'http://127.0.0.1:8080/v1', 'text-embeddings-inference'),
    'openai_compatible': EmbeddingProvider('OpenAI-compatible embeddings'),
}


def embedding_endpoint_env_keys(provider):
    prefix = 'MANGAT_EMBEDDING'
    if provider != 'openai_compatible':
        prefix += '_' + provider.upper()
    return f'{prefix}_API_BASE', f'{prefix}_API_KEY'


EMBEDDING_ENV_KEYS = (
    EMBEDDING_PROVIDER_ENV, EMBEDDING_ACCOUNT_ENV, 'CLOUDFLARE_API_TOKEN',
    *(key for provider in EMBEDDING_PROVIDERS if provider != 'cloudflare'
      for key in embedding_endpoint_env_keys(provider)),
)


@dataclass(frozen=True)
class EmbeddingConnection:
    provider: str
    account: str
    token: str = field(repr=False)
    api_base: str
    api_key: str = field(repr=False)

    @classmethod
    def from_env(cls, env):
        provider = (env.get(EMBEDDING_PROVIDER_ENV) or '').strip() or 'cloudflare'
        account = (env.get(EMBEDDING_ACCOUNT_ENV) or '').strip()
        token = (env.get('CLOUDFLARE_API_TOKEN') or '').strip()
        base_key, api_key = embedding_endpoint_env_keys(provider)
        api_base = (env.get(base_key) or '').strip().rstrip('/')
        return cls(provider, account, token, api_base, (env.get(api_key) or '').strip())

    @property
    def base_url(self):
        return self.api_base or EMBEDDING_PROVIDERS[self.provider].default_base

    def is_configured(self):
        if self.provider == 'cloudflare':
            return bool(re.fullmatch(r'[0-9a-fA-F]{32}', self.account) and self.token)
        if self.provider not in EMBEDDING_PROVIDERS:
            return False
        try:
            url = urlsplit(self.base_url)
            local = url.hostname in {'localhost', '127.0.0.1', '::1'}
            safe = url.scheme == 'https' or (url.scheme == 'http' and local)
            return bool(safe and url.hostname and not (
                url.username or url.password or url.query or url.fragment or url.port == 0
            ) and (self.api_key or local))
        except ValueError:
            return False

    def embed(self, queries):
        if not self.is_configured():
            raise ValueError('Invalid embedding connection')
        if self.provider == 'cloudflare':
            return _embed(queries, self.account, self.token)
        model = EMBEDDING_PROVIDERS[self.provider].model
        headers = {'Authorization': f'Bearer {self.api_key}'} if self.api_key else {}
        endpoint = self.base_url
        if not endpoint.endswith('/embeddings'):
            endpoint += '/embeddings'
        response = requests.post(
            endpoint,
            headers=headers,
            json={'model': model, 'input': queries, 'encoding_format': 'float'},
            timeout=8, allow_redirects=False,
        )
        if response.status_code != 200:
            raise OSError(f'Embedding API HTTP {response.status_code}')
        body = response.json()
        rows = sorted(body['data'], key=itemgetter('index'))
        if [row['index'] for row in rows] != list(range(len(queries))):
            raise ValueError('Unexpected embedding response indices')
        return _normalize_vectors([row['embedding'] for row in rows], len(queries))


def research_path():
    fallback = Path('/run/media') / getpass.getuser() / 'MANGAT' / DATABASE_NAME
    explicit = os.environ.get('MANGAT_RAG_DB')
    installed = embedding_directory() / DATABASE_NAME
    if explicit and (not installed.is_file() or database_ready(Path(explicit).expanduser())):
        return Path(explicit).expanduser()
    return installed if installed.is_file() else fallback


_local_model_lock = Lock()


@lru_cache(maxsize=1)
def _load_local_model(path):
    from transformers import AutoModel, AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True, padding_side='left')
    model = AutoModel.from_pretrained(path, local_files_only=True, use_safetensors=True).eval()
    return tokenizer, model


def _embed_local(queries):
    import torch

    with _local_model_lock:
        tokenizer, model = _load_local_model(managed_model())
        inputs = tokenizer(queries, padding=True, truncation=True, max_length=2048, return_tensors='pt')
        with torch.inference_mode():
            hidden = model(**inputs).last_hidden_state[:, -1].float().cpu().numpy()
    return _normalize_vectors(hidden, len(queries))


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
    url = base + quote(account, safe='') + '/ai/run/' + EMBEDDING_PROVIDERS['cloudflare'].model
    request = Request(url, json.dumps({'text': queries}, ensure_ascii=False).encode('utf-8'),
                      {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'})
    with urlopen(request, timeout=8) as response:
        body = json.load(response)
    return _normalize_vectors(body['result']['data'], len(queries))


def _normalize_vectors(data, count):
    vectors = np.asarray(data, dtype=np.float32)
    if vectors.ndim != 2 or vectors.shape[0] != count or vectors.shape[1] < 512:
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
    connection = EmbeddingConnection.from_env(os.environ)
    queries = _queries(texts)
    remote = connection.is_configured()
    if not (queries and path.is_file() and (remote or model_ready())):
        return []
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
            # Check the schema before sending OCR to the embedding service.
            db.execute('SELECT vectors FROM vec_turns_vector_chunks00 LIMIT 0')
            db.execute('SELECT m.vec_rowid, t.text FROM vec_turn_map m JOIN dialogue_turns t ON t.turn_id=m.turn_id LIMIT 0')
            db.execute('SELECT chunk_id, chunk_offset FROM vec_turns_rowids LIMIT 0')
            vectors = connection.embed(queries) if remote else _embed_local(queries)
            examples = _rank_examples(db, work, vectors)
        logger.info('[MangaT RAG] Retrieved %d style examples for %d query turns', len(examples), len(queries))
        return examples
    except (OSError, sqlite3.Error, ValueError, KeyError, IndexError, TypeError, OverflowError, ImportError, RuntimeError) as error:
        # Log the class only. API failures can contain account or request data.
        logger.warning('[MangaT RAG] Style retrieval unavailable (%s); using existing context', type(error).__name__)
        return []
