"""Masked artwork repair. RGB arrays are always in source-page coordinates."""

import cv2
import numpy as np
from PIL import Image, ImageOps


def read_rgb(path):
    with Image.open(path) as im:
        return np.array(ImageOps.exif_transpose(im).convert("RGB"))


def context_box(mask):
    x, y, w, h = cv2.boundingRect(mask)
    if not w:
        raise ValueError("Hãy chọn vùng cần sửa.")
    pad = max(96, w, h)
    return (max(0, x-pad), max(0, y-pad), min(mask.shape[1], x+w+pad), min(mask.shape[0], y+h+pad))


def match_reference(source, reference, mask):
    detector = cv2.SIFT_create(nfeatures=3500)
    src, a = detector.detectAndCompute(cv2.cvtColor(source, cv2.COLOR_RGB2GRAY), 255-mask)
    ref, b = detector.detectAndCompute(cv2.cvtColor(reference, cv2.COLOR_RGB2GRAY), None)
    if a is None or b is None or len(a) < 2:
        raise ValueError("Ảnh thiếu điểm đối chiếu.")
    pairs = cv2.BFMatcher().knnMatch(b, a, k=2)
    good = [p for p, q in pairs if p.distance < .72*q.distance]
    if len(good) < 8:
        raise ValueError("Không đủ nét trùng khớp để ghép.")
    transform, inliers = cv2.estimateAffinePartial2D(
        np.float32([ref[m.queryIdx].pt for m in good]), np.float32([src[m.trainIdx].pt for m in good]))
    if transform is None or inliers.sum() < max(8, len(good)*.5):
        raise ValueError("Ảnh đối chiếu không khớp ổn định.")
    size = source.shape[1::-1]
    coverage = cv2.warpAffine(np.full(reference.shape[:2], 255, np.uint8), transform, size)
    if np.any(coverage[mask > 0] < 255):
        raise ValueError("Ảnh đối chiếu thiếu một phần vùng đã chọn.")
    return cv2.warpAffine(reference, transform, size)


def recover_source_art(source, base, selection):
    if source is base:
        return None
    selected = selection > 0
    _, _, width, height = cv2.boundingRect(selection)
    if min(width, height) < 12 or np.count_nonzero(selected) < 120:
        return None
    original = cv2.cvtColor(source, cv2.COLOR_RGB2GRAY)[selected].astype(np.int16)
    displayed = cv2.cvtColor(base, cv2.COLOR_RGB2GRAY)[selected].astype(np.int16)
    erased = displayed - original > 45
    obscured = original - displayed > 45
    # Look for lost dark linework or a flat, dark replacement hiding intact detail.
    missing_ink = erased.mean() >= .10 and erased.sum() >= 3 * obscured.sum()
    dark_cover = obscured.mean() >= .45 and np.percentile(displayed, 90) < 90
    if not (missing_ink or dark_cover):
        return None
    return np.where(selected[:, :, None], source, base)


def configured_repair_provider(config):
    from manga_translator.config import Renderer
    from manga_translator.rendering.model_api_renderer import get_api_renderer

    providers = [Renderer.openai_renderer, Renderer.gemini_renderer]
    preferred = config.render.renderer
    if preferred in providers:
        providers.remove(preferred)
        providers.insert(0, preferred)
    for provider in providers:
        if get_api_renderer(provider)._read_runtime_config(config).api_key:
            return provider.value
    raise ValueError("Chưa có kết nối API ảnh. Hãy mở Cấu hình API để thiết lập OpenAI hoặc Gemini.")


async def ai_patch(config, provider, source, mask, references, *, clear_mask=None):
    from manga_translator.config import Renderer
    from manga_translator.rendering.model_api_renderer import get_api_renderer
    from manga_translator.utils.openai_image_interface import ImageEditHTTPError

    renderer = get_api_renderer(Renderer(provider))
    x, y, r, b = context_box(mask)
    target = Image.fromarray(source[y:b, x:r])
    selection = mask[y:b, x:r]
    reference_images = [ImageOps.contain(Image.fromarray(ref), (1024, 1024)) for ref in references]
    try:
        await renderer.ensure_client(config)
        if renderer.client is None:
            raise ValueError("Hãy cấu hình API ảnh trong Cấu hình API.")
        if Renderer(provider) == Renderer.openai_renderer:
            clear = selection if clear_mask is None else clear_mask[y:b, x:r]
            try:
                result = await _openai_patch(renderer, config, target, selection, clear, reference_images)
            except ImageEditHTTPError as error:
                if not references or error.status_code not in {400, 413, 415, 422, 429, 500, 502, 503, 504}:
                    raise
                try:
                    aligned = match_reference(source, references[0], mask)
                except ValueError:
                    raise error from None
                guided = target.copy()
                guided.paste(Image.fromarray(aligned[y:b, x:r]), (0, 0), Image.fromarray(clear))
                if error.status_code == 429:
                    raise ValueError(
                        "API ảnh đang giới hạn lượt gọi. Ảnh đối chiếu đã có thể căn với trang này. "
                        "Bạn có thể dùng Ghép ảnh và vá mép bằng LaMa trong Tùy chọn nâng cao."
                    ) from error
                renderer.logger.info("Retrying HTTP %s as an edit of one reference-guided image", error.status_code)
                result = await _openai_patch(renderer, config, guided, selection, np.zeros_like(clear),
                                             [], guided=True)
        else:
            if clear_mask is not None:
                target.paste("white", (0, 0, target.width, target.height),
                             Image.fromarray(clear_mask[y:b, x:r]))
            result = await _gemini_patch(renderer, config, target, selection, reference_images)
    finally:
        await renderer._close_current_client()
    restored = source.copy()
    restored[y:b, x:r] = np.array(result)
    return restored


async def _openai_patch(renderer, config, target, selection, clear, references, *, guided=False):
    from manga_translator.utils.ai_image_preprocess import prepare_square_ai_image, restore_square_ai_image

    image, placement = prepare_square_ai_image(target)
    offset = (placement.offset_x, placement.offset_y)
    alpha = Image.new("L", image.size, 255)
    alpha.paste(Image.fromarray(255-selection), offset)
    mask = Image.new("RGBA", image.size, (0, 0, 0, 255))
    mask.putalpha(alpha)

    # Clear the occlusion in the editable pixels before sending the image.
    image.paste("white", (offset[0], offset[1], offset[0]+target.width, offset[1]+target.height),
                Image.fromarray(clear))
    prompt = (
        "Edit the first image and return it at the same framing. The transparent region of the supplied "
        "mask is missing artwork. Fill it with the continuation of the surrounding manga drawing. "
        "Continue individual ink strokes across the boundary at their original positions, including thin lines "
        "that enter the opening from the hair, face or background. Match the existing paper tone, line weight "
        "and hatching at the boundary. Keep visible linework fixed in its original position. "
        "Avoid straight patch edges, borders, shadows or tonal steps. Preserve framing and lettering. "
        "Redraw the missing features directly and do not hide the opening by extending an adjacent object into it."
    )
    if guided:
        prompt = (
            "Retouch this manga drawing in place. The masked area already contains an aligned ink repair. "
            "Preserve its shapes and identifying details. Make the existing strokes and shading meet the "
            "surrounding ink seamlessly. Remove visible patch boundaries, match line weight and paper tone, "
            "and keep the framing, geometry and unmasked area fixed."
        )
    if references:
        prompt += (
            " Use later images as visual references for the first image. If a reference shows the same drawing, "
            "use it to recover the missing forms and their positions while matching the first image's ink and tone."
        )
    output = await renderer._request_rendered_image(
        image, prompt, config, mask=mask, references=references,
    )
    return restore_square_ai_image(output, placement)


async def _gemini_patch(renderer, config, target, selection, references):
    # Gemini's renderer takes one input image. Align both panes on the sheet.
    sheet = Image.new("RGB", (1024, 1024), "white")
    panels = [target, Image.fromarray(selection).convert("RGB"), *references]
    for i, panel in enumerate(panels):
        tile = (512, 512) if i < 2 else (256, 512)
        origin = (512*i, 0) if i < 2 else ((i-2)*256, 512)
        sheet.paste(ImageOps.contain(panel, tile), origin)
    prompt = ("Restore missing drawing in the upper-left image. Upper-right is its mask, white means edit. "
              "Lower images are visual references. Return only the restored upper-left image tightly cropped "
              "to its original aspect ratio. Continue existing strokes across the selected boundary in place, "
              "matching line weight, paper tone and hatching. Preserve framing and lettering.")
    result = await renderer._request_rendered_image(sheet, prompt, config)
    return result.convert("RGB").resize(target.size, Image.Resampling.LANCZOS)


async def redraw_with_transition(config, provider, source, base, selection, references, *, feather=True):
    selected = selection > 0
    if not feather or np.all(selected):
        patch = await ai_patch(config, provider, source, selection, references)
        return np.where(selected[:, :, None], patch, base)

    context_box(selection)
    distance = cv2.distanceTransform((~selected).astype(np.uint8), cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
    radius = min(52, max(20, round(min(selection.shape) * .051)))
    # Keep the first few pixels around the brush opaque in case the occlusion has a soft edge.
    opaque = max(3, radius // 5)
    clear = (distance <= opaque).astype(np.uint8) * 255
    edit = distance < radius
    if base is not source:
        edit &= selected | np.all(base == source, axis=2)
    patch = await ai_patch(config, provider, source, edit.astype(np.uint8) * 255,
                           references, clear_mask=np.where(edit, clear, 0).astype(np.uint8))

    # Fade out in the outer part of the model's edit, where both images have visible context.
    transition = np.clip((radius - distance[edit]) / (radius - opaque), 0, 1)
    weight = (transition * transition * (3 - 2 * transition))[:, None]
    preview = base.copy()
    preview[edit] = np.rint(base[edit] * (1 - weight) + patch[edit] * weight).astype(np.uint8)
    return preview


async def local_patch(source, mask, config):
    from manga_translator.config import Inpainter
    from manga_translator.inpainting import dispatch

    x, y, r, b = context_box(mask)
    patch = await dispatch(Inpainter.lama_large, source[y:b, x:r].copy(),
                           mask[y:b, x:r].copy(), config.inpainter, device="cpu")
    result = source.copy()
    result[y:b, x:r] = patch
    return result


async def match_and_repair_seam(source, base, reference, mask, config):
    aligned = match_reference(source, reference, mask)
    selection = mask > 0
    composite = base.copy()
    composite[selection] = aligned[selection]
    # Use only a thin inner strip so the matched detail survives inpainting.
    width = min(6, max(2, round(min(mask.shape) / 250)))
    distance = cv2.distanceTransform(mask, cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
    seam = selection & (distance <= width)
    if not np.any(selection & ~seam) or not np.any(seam):
        return composite
    repaired = await local_patch(composite, seam.astype(np.uint8) * 255, config)
    # Blend the repair into the matched interior and keep the original outside.
    weight = np.clip((width + 1 - distance[seam]) / width, 0, 1)[:, None]
    composite[seam] = np.rint(composite[seam] * (1 - weight) + repaired[seam] * weight).astype(np.uint8)
    return composite
