"""Local, disposable preprocessing and translation checkpoints for Reader pages."""

import hashlib
import json
import logging
import os
import re
import tempfile
import zipfile
from pathlib import Path

import numpy as np

from .generic import Context, load_image
from .textblock import TextBlock


logger = logging.getLogger(__name__)
MASKS = ('mask_raw', 'mask', 'bubble_mask')


def _json_numpy_value(value):
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, np.ndarray):
        return value.tolist()
    raise TypeError(f'Unsupported checkpoint value: {type(value).__name__}')


def _file_digest(path):
    with open(path, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def checkpoint_signature(config, companion_paths=()):
    settings = config.model_dump(mode='json', exclude={'cli'})
    ocr = settings['ocr']
    if not ocr.get('mangat_reader_ocr_styles'):
        ocr.pop('mangat_reader_ocr_styles', None)
    # Use model/endpoint configuration to invalidate a cache created with another provider.
    # Only the digest is stored and neither credentials nor endpoint values are written.
    backend = {
        key: value for key, value in os.environ.items()
        if re.search(r'_(?:MODEL|API_BASE)(?:_\d+)?$', key)
    }
    from ..api_connections import desktop_translation_candidates

    candidates = [(endpoint.provider, endpoint.base_url, endpoint.model_name)
                  for endpoint in desktop_translation_candidates(config)]
    files = {str(path): _file_digest(path) for path in companion_paths if path and Path(path).is_file()}
    translator = settings['translator']
    payload = [2, settings, backend, candidates, files]
    if (translator['translator'] in ('openai_hq', 'gemini_hq')
            and translator['target_lang'] == 'VIN' and translator['mangat_page_continuity']):
        payload.append('dialogue-image-review')
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


class ReaderPageCheckpoints:
    def __init__(self, directory, signature, *, reuse=True):
        self.directory = Path(directory) / signature
        self.reuse = reuse

    def page_path(self, name):
        if not name:
            return None
        try:
            source = Path(name).resolve()
            digest = hashlib.sha256(f'{source}\0{_file_digest(source)}'.encode()).hexdigest()
        except OSError:
            return None
        return self.directory / f'{digest}.npz'

    def load(self, path, image):
        if not self.reuse or path is None or not path.is_file():
            return None
        try:
            rgb, alpha = load_image(image)
            with np.load(path, allow_pickle=False) as saved:
                payload = json.loads(saved['metadata'].item())
                if not isinstance(payload['translated'], bool):
                    raise ValueError('Invalid checkpoint phase')
                regions = []
                for data in payload['regions']:
                    note = data.pop('mangat_address_decision', None)
                    panel_bounds = data.pop('panel_bounds', None)
                    region = TextBlock(**data)
                    if note:
                        region.mangat_address_decision = note
                    if panel_bounds:
                        region.panel_bounds = tuple(panel_bounds)
                    region.text = data['text']
                    region.text_raw = data['text_raw']
                    regions.append(region)
                ctx = Context(input=image, upscaled=image, text_regions=regions,
                              img_rgb=rgb, img_alpha=alpha,
                              image_name=getattr(image, 'name', getattr(image, 'filename', None)),
                              reader_checkpoint_translated=payload['translated'],
                              reader_checkpoint_path=path)
                for key in MASKS:
                    mask = saved[key] if key in saved else None
                    if mask is not None and (mask.ndim != 2 or mask.shape != rgb.shape[:2]):
                        raise ValueError('Invalid checkpoint mask dimensions')
                    ctx[key] = mask
                if not regions:
                    ctx.result = image
                return ctx
        except (OSError, ValueError, AttributeError, KeyError, TypeError, EOFError, zipfile.BadZipFile):
            logger.warning('Ignoring unreadable Reader page checkpoint %s', path.name)
            return None

    def save(self, path, ctx, *, translated):
        if path is None or ctx.translation_error or not isinstance(ctx.text_regions, list):
            return
        region_data = []
        try:
            for region in ctx.text_regions:
                data = region.to_dict()
                data.pop('center', None)
                data.update(lines=region.lines.tolist(), fg_color=list(region.fg_colors),
                            bg_color=list(region.bg_colors), default_stroke_width=region.default_stroke_width,
                            adjust_bg_color=region.adjust_bg_color, text_raw=getattr(region, 'text_raw', region.text),
                            translation_rich=region.translation_rich)
                note = getattr(region, 'mangat_address_decision', None)
                if note:
                    data['mangat_address_decision'] = note
                if panel_bounds := getattr(region, 'panel_bounds', None):
                    data['panel_bounds'] = list(panel_bounds)
                region_data.append(data)
            metadata = json.dumps({'regions': region_data, 'translated': translated},
                                  ensure_ascii=False, default=_json_numpy_value)
            masks = {key: ctx[key] for key in MASKS if ctx.get(key) is not None}
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=path.parent, suffix='.tmp', delete=False) as file:
                temp = Path(file.name)
                try:
                    np.savez_compressed(file, metadata=metadata, **masks)
                    file.flush()
                    os.fsync(file.fileno())
                    file.close()
                    os.replace(temp, path)
                finally:
                    temp.unlink(missing_ok=True)
        except (AttributeError, OSError, TypeError, ValueError):
            logger.warning('Could not save Reader page checkpoint %s', path.name, exc_info=True)
