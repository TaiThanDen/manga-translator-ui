import asyncio
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from desktop_qt_ui import mangat_review


def record(text, translation, reason="outside_balloon"):
    return dict(text=text, translation=translation, target_lang="VIN", direction="h",
                reader_layout_fallback={"reason": reason, "text": translation} if reason else None)


def test_review_repairs_balloon_and_caption_and_skips_back_matter(monkeypatch):
    balloon = record("MY HAND IS MOVING", "Tay tôi đang cử động", "no_readable_fit")
    caption = record("BETTER PUT SOME INSURANCE IN PLACE", "Tốt hơn là nên phòng trước")
    untranslated = record("L-LORD HARDLETT", "L-LORD HARDLETT", None)
    credit = record("ALL THE UPCOMING CHAPTERS ARE AVAILABLE ON EXAMPLE.COM", "Các chương tiếp theo")
    pages = {"one": [balloon, caption, untranslated], "promo": [credit]}
    monkeypatch.setattr(mangat_review.lettering, "load_lettering_metadata",
                        lambda source, path: {"regions": pages[source]})
    monkeypatch.setattr(mangat_review.lettering, "load_lettering_page",
                        lambda source, path, language: SimpleNamespace(regions=[
                            SimpleNamespace(index=i, data=data) for i, data in enumerate(pages[source])]))
    preview = SimpleNamespace(merged=(), pixels=object(), data={"reader_layout_fallback": None})
    fit = Mock(return_value=preview)
    paint = AsyncMock(return_value=preview)
    retry = AsyncMock(return_value={"L-LORD HARDLETT": "Đ-đại nhân Hardlett!"})
    publish = Mock(side_effect=(Path("draft-2.png"), Path("draft-3.png"), Path("draft-4.png")))
    monkeypatch.setattr(mangat_review, "replace", lambda region, **kw: SimpleNamespace(index=region.index, **kw))
    monkeypatch.setattr(mangat_review, "_balloon_preview", fit)
    monkeypatch.setattr(mangat_review, "_artwork_preview", paint)
    monkeypatch.setattr(mangat_review, "_retry_text", retry)
    monkeypatch.setattr(mangat_review.lettering, "publish_lettering", publish)

    result = asyncio.run(mangat_review.review_chapter(
        "chapter", "VIN", [(0, "one", "draft.png"), (1, "promo", "promo.png")], {}, Event(),
    ))

    assert (result.repaired, result.unresolved) == (3, 0)
    assert [call.args[3] for call in publish.call_args_list] == [
        "draft.png", Path("draft-2.png"), Path("draft-3.png")
    ]
    assert fit.call_args.args[1].data["translation_pre_layout"] == "Đ-đại nhân Hardlett!"
    paint.assert_awaited_once()
    retry.assert_awaited_once()


def test_review_preserves_source_when_an_artwork_patch_is_uncertain(monkeypatch):
    caption = record("IF THEY FIGHT SHOW NO MERCY", "Nếu họ chống trả thì không nương tay")
    monkeypatch.setattr(mangat_review.lettering, "load_lettering_metadata",
                        lambda *args: {"regions": [caption]})
    monkeypatch.setattr(mangat_review.lettering, "load_lettering_page",
                        lambda *args: SimpleNamespace(regions=[SimpleNamespace(index=0, data=caption)]))
    monkeypatch.setattr(mangat_review, "_artwork_preview", AsyncMock(return_value=None))
    publish = Mock()
    monkeypatch.setattr(mangat_review.lettering, "publish_lettering", publish)
    cancelled = Event()
    result = asyncio.run(mangat_review.review_chapter(
        "chapter", "VIN", [(0, "source.png", "translated.png")], {}, cancelled,
    ))
    assert (result.repaired, result.unresolved) == (0, 1)
    publish.assert_not_called()

    cancelled.set()
    result = asyncio.run(mangat_review.review_chapter(
        "chapter", "VIN", [(0, "source.png", "translated.png")], {}, cancelled,
    ))
    assert (result.repaired, result.unresolved) == (0, 0)
