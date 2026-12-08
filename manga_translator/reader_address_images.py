"""Select local source evidence for a Reader dialogue review."""

from PIL import Image, ImageOps

from .reader_address import MAX_EVIDENCE_IMAGES, MAX_IMAGE_CHECKS
from .utils.image_modes import normalize_rgb_image


def _crop(page, index):
    image = normalize_rgb_image(page['image'])
    width, height = image.size
    detection_height, detection_width = page.get('upscaled_size') or (height, width)
    region = page['text_regions'][page['text_order'].index(index)]
    x1, y1, x2, y2 = region.xyxy
    panel = getattr(region, 'panel_bounds', None)
    if panel:
        px1, py1, px2, py2 = panel
        mx, my = detection_width * .045, detection_height * .035
        box = (min(x1, px1) - mx, min(y1, py1) - my,
               max(x2, px2) + mx, max(y2, py2) + my)
    else:
        # Without panel boundaries, keep the whole row so the speaker can be off to either side.
        dy = detection_height * .24
        box = (0, y1 - dy, detection_width, y2 + dy)
    left, top, right, bottom = box
    sx, sy = width / detection_width, height / detection_height
    bounds = (max(0, int(left * sx)), max(0, int(top * sy)),
              min(width, int(right * sx)), min(height, int(bottom * sy)))
    left, top, right, bottom = bounds
    if right <= left or bottom <= top:
        raise ValueError('Invalid dialogue crop')
    position = (round(100 * ((x1 + x2) * sx / 2 - left) / (right - left)),
                round(100 * ((y1 + y2) * sy / 2 - top) / (bottom - top)))
    return image.crop(bounds), position


def select_evidence(pages, requests):
    evidence = []
    eligible = set()
    preceding = []
    locations = {index: page for page in pages for index in page['text_order']}
    for index, view in list(requests.items())[:MAX_IMAGE_CHECKS]:
        page = locations.get(index)
        if page is None:
            continue
        try:
            image, position = _crop(page, index)
        except (AttributeError, IndexError, KeyError, OSError, TypeError, ValueError, ZeroDivisionError):
            continue
        evidence.append({'image': image, 'description': f'bubble {index} at {position[0]}% x, {position[1]}% y'})
        eligible.add(index)
        if view == 'previous':
            preceding.append((page, index))
    for page, index in preceding:
        if len(evidence) >= MAX_EVIDENCE_IMAGES:
            break
        try:
            if index - 1 in page['text_order']:
                previous, position = _crop(page, index - 1)
                description = f'preceding bubble {index - 1} at {position[0]}% x, {position[1]}% y for bubble {index}'
            elif page.get('previous_source'):
                with Image.open(page['previous_source']) as source:
                    source = ImageOps.exif_transpose(source)
                    previous = source.crop((0, source.height * 3 // 5, source.width, source.height))
                description = f'previous source page ending, for bubble {index}'
            else:
                continue
        except (AttributeError, IndexError, KeyError, OSError, TypeError, ValueError, ZeroDivisionError):
            continue
        evidence.append({'image': previous, 'description': description})
    return evidence, eligible
