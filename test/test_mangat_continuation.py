import asyncio
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from desktop_qt_ui import mangat_continuation as continuation
from desktop_qt_ui import mangat_store as store


class ContinuationTest(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict("os.environ", {"MANGAT_LIBRARY_SETTINGS_DIR": str(Path(temp) / "settings")}))
        self.enterContext(patch.object(store, "ROOT", Path(temp)))
        self.enterContext(patch.object(continuation, "research_examples", return_value=[]))
        with store.database() as db:
            db.executemany("INSERT INTO works(id,title) VALUES (?,?)",
                           [("work", "Fixture"), ("other", "Other work")])
            for number in range(1, 10):
                db.execute("INSERT INTO chapters(id,work,number,language) VALUES (?,?,?,?)",
                           (f"en{number}", "work", str(number), "en"))
            db.execute("INSERT INTO chapters(id,work,number,language) VALUES ('vi7','work','7','vi')")

    def test_context_keeps_five_chapter_window_without_filling_gaps_with_old_chapters(self):
        with store.database() as db:
            for n in (1, 2, 3, 4, 6, 7, 8, 9):
                db.execute("INSERT INTO chapter_summaries VALUES (?,?,?,?)",
                           (f"en{n}", "VIN", f"rev{n}", f"Summary {n}"))
            db.execute("INSERT INTO chapter_summaries VALUES ('en5','JPN','rev','Other language')")
        notes = continuation.continuation_context("en8", "VIN")
        self.assertEqual([row["known_from"] for row in notes], ["7", "6", "4", "3"])

    def test_recent_address_uses_the_same_five_chapters_and_published_revision(self):
        observation = dict(speaker="An", listener="Hạ", self="anh", address="em",
                           scene="ở nhà", page="1")
        with store.database() as db:
            db.execute("INSERT INTO chapters(id,work,number,language) VALUES ('other7','other','7','en')")
            for chapter, target, revision in (("en2", "VIN", "rev"), ("en3", "VIN", "rev"),
                                               ("en4", "VIN", "stale"), ("en5", "JPN", "rev"),
                                               ("en7", "VIN", "rev"), ("en8", "VIN", "rev"),
                                               ("en9", "VIN", "rev"), ("other7", "VIN", "rev")):
                db.execute("INSERT INTO chapter_summaries VALUES (?,?,?,?)", (chapter, target, "rev", "Plot"))
                db.execute("INSERT INTO chapter_address_observations VALUES (?,?,?,?)",
                           (chapter, target, revision, json.dumps([observation])))
        context = continuation.continuation_context("en8", "VIN")
        self.assertEqual([note["known_from"] for note in context if note["kind"] == "short"], ["7", "4", "3"])
        self.assertEqual([note["evidence_id"] for note in context if note["kind"] == "recent_address"],
                         ["en7:1", "en3:1"])

    def test_recent_address_is_published_and_sent_with_separate_directions_and_scenes(self):
        from manga_translator.config import Config
        from manga_translator.translators.none import NoneTranslator
        from manga_translator.utils import Context
        from manga_translator.utils.path_manager import get_json_path

        image = store.ROOT / "history.png"
        image.touch()
        Path(get_json_path(str(image))).write_text(json.dumps({"regions": [
            dict(text="I will wait for you.", translation_pre_layout="Anh sẽ đợi em."),
            dict(text="I want you to stay.", translation_pre_layout="Em muốn anh ở lại."),
            dict(text="Please proceed.", translation_pre_layout="Mời cô tiếp tục."),
        ]}))
        forward = dict(speaker="An", listener="Hạ", scene="ở nhà", self="anh", address="em",
                       page=1, quote="I will wait for you.")
        reverse = dict(forward, speaker="Hạ", listener="An", self="em", address="anh",
                       quote="I want you to stay.")
        different_scene = dict(forward, scene="họp công khai", self="", address="cô", quote="Please proceed.")
        reply = {"summary": "Tóm tắt.", "address_observations": [
            forward, reverse, different_scene, forward,
            dict(forward, self="tôi"), dict(forward, quote="Anh sẽ đợi em."),
        ]}
        ask = Mock(return_value=(reply, "fixture"))
        self.assertTrue(continuation.publish_chapter("en7", "VIN", [str(image)], "rev", ask=ask))
        ask.assert_called_once()
        self.assertIn("address_observations", ask.call_args.args[0])
        context = continuation.continuation_context("en8", "VIN")
        addresses = [note for note in context if note["kind"] == "recent_address"]
        self.assertEqual([(note["speaker"], note["listener"], note["scene"], note["self"], note["address"])
                          for note in addresses], [
            ("An", "Hạ", "ở nhà", "anh", "em"), ("Hạ", "An", "ở nhà", "em", "anh"),
            ("An", "Hạ", "họp công khai", "", "cô"),
        ])
        self.assertTrue(all(note["confidence"] == "low" and note["evidence_id"] == "en7:1" for note in addresses))
        ctx = Context(config=Config(translator={"mangat_context": context}))
        translator = NoneTranslator()
        with (patch.object(continuation, "image_bytes", return_value=b"fixture"),
              patch.object(continuation, "ask_gemini", return_value=({
                  "lines": [dict(source="Hello", translation="Xin chào")],
              }, "fixture")) as preview_provider):
            continuation.preview("en8", 1, str(image), "VIN", context)
        prompts = (translator._build_user_prompt_for_texts(["Hello"], ctx),
                   translator._build_user_prompt_for_hq([{"original_texts": ["Hello"]}], ctx),
                   preview_provider.call_args.args[0])
        for prompt in prompts:
            summary, address_history = prompt.split("Recent chapter address history:\n", 1)
            self.assertIn("Tóm tắt.", summary)
            self.assertNotIn('"kind": "recent_address"', summary)
            self.assertEqual(json.JSONDecoder().raw_decode(address_history)[0], addresses)
        ask.return_value = ({"summary": "Bản sửa.", "address_observations": [reverse]}, "fixture")
        self.assertTrue(continuation.publish_chapter("en7", "VIN", [str(image)], "new-rev", ask=ask))
        notes = continuation.continuation_context("en8", "VIN")
        self.assertEqual([(note["speaker"], note["listener"]) for note in notes if note["kind"] == "recent_address"],
                         [("Hạ", "An")])

    def test_image_reviewed_attribution_takes_precedence_in_chapter_memory(self):
        from manga_translator.utils.path_manager import get_json_path

        image = store.ROOT / "reviewed.png"
        image.touch()
        source = "You asked to take An back."
        translated = "Cô đã đòi đưa An về."
        reviewed = dict(speaker="Mai", listener="Hoa", scene="tranh cãi", self="", address="cô",
                        image_reviewed=True)
        Path(get_json_path(str(image))).write_text(json.dumps({"regions": [
            dict(text=source, translation_pre_layout=translated, target_lang="VIN"),
            dict(text="Will you go?", translation_pre_layout="Anh sẽ đi chứ?", target_lang="VIN"),
        ], "mangat_page_context": [
            dict(text=source, translation=translated, address_decision=reviewed),
        ]}))
        wrong = dict(speaker="Mai", listener="An", scene="tranh cãi", self="", address="cô",
                     page=1, quote="take An back")
        other = dict(wrong, address="anh", quote="Will you go?")
        reply = dict(summary="Tóm tắt.", address_observations=[wrong, other], notes=[
            dict(kind="address", subject="Mai → An", value="Gọi là cô.", page=1, quote=wrong["quote"]),
            dict(kind="term", subject="An", value="An", page=1, quote=wrong["quote"]),
        ])
        self.assertTrue(continuation.publish_chapter("en7", "VIN", [str(image)], "rev",
                                                     ask=Mock(return_value=(reply, "fixture"))))
        context = continuation.continuation_context("en8", "VIN")
        observations = [note for note in context if note["kind"] == "recent_address"]
        self.assertEqual([(note["listener"], note["address"]) for note in observations],
                         [("Hoa", "cô"), ("An", "anh")])
        with store.database() as db:
            self.assertEqual([tuple(row) for row in db.execute("SELECT kind,subject FROM memory")],
                             [("term", "An")])

    def test_existing_chapter_reuses_only_matching_vietnamese_sidecar_observations(self):
        from manga_translator.utils.path_manager import get_json_path

        image = store.ROOT / "saved.png"
        image.touch()
        source, translation = "I will wait for you.", "Anh sẽ đợi em."
        note = dict(speaker="An", listener="Hạ", self="anh", address="em", scene="ở nhà")
        entry = dict(regions=[dict(text=source, translation_pre_layout=translation, target_lang="VIN")],
                     mangat_page_context=[dict(text=source, translation=translation, address_decision=note)])
        sidecar = Path(get_json_path(str(image)))
        sidecar.write_text(json.dumps(entry))
        with store.database() as db:
            db.execute("UPDATE chapters SET pages=? WHERE id='en7'", (json.dumps([str(image)]),))
            db.execute("INSERT INTO chapter_summaries VALUES ('en7','VIN','old','Plot')")
        notes = continuation.continuation_context("en8", "VIN")
        self.assertEqual([item["kind"] for item in notes], ["short", "recent_address"])
        entry["regions"][0]["target_lang"] = "JPN"
        sidecar.write_text(json.dumps(entry))
        self.assertEqual([item["kind"] for item in continuation.continuation_context("en8", "VIN")], ["short"])
        entry["regions"][0]["target_lang"] = "VIN"
        entry["regions"][0]["translation_pre_layout"] = "Tôi sẽ đợi cô."
        sidecar.write_text(json.dumps(entry))
        self.assertEqual([item["kind"] for item in continuation.continuation_context("en8", "VIN")], ["short"])

    def test_batch_translation_accepts_config_without_optional_rag_field(self):
        from manga_translator.config import Config
        from manga_translator.manga_translator import MangaTranslator
        from manga_translator.utils import Context

        config = Config(translator={"translator": "gemini_hq", "target_lang": "VIN",
                                    "mangat_page_continuity": True, "mangat_scene_translation": True})
        del config.translator.mangat_rag_work
        engine = Mock(_cancel_check_callback=None, all_page_translations=[], context_size=0)
        provider = Mock(_translate=AsyncMock(return_value=["Xin chào"]))
        ctx = Context(from_lang="ENG")

        with patch("manga_translator.manga_translator.get_configured_translator", return_value=provider):
            result = asyncio.run(MangaTranslator._batch_translate_texts(
                engine, ["Hello"], config, ctx, batch_original_texts=[{"original_texts": ["Hello"]}]
            ))
        self.assertEqual(result, ["Xin chào"])
        self.assertEqual(ctx.mangat_page_texts, [["Hello"]])
        provider._translate.assert_awaited_once_with("ENG", "VIN", ["Hello"], ctx)

    def test_paired_images_require_corroboration_and_earlier_chapter(self):
        notes = [
            dict(subject="A → B", value="anh–em", page=4, kind="address", evidence="image_ocr"),
            dict(subject="Unconfirmed", value="guess", page=4, kind="address", evidence="image_candidate"),
        ]
        with store.database() as db:
            db.execute("INSERT INTO contrast_notes VALUES ('en7','vi7','rev',?)", (json.dumps(notes),))
        self.assertEqual(continuation.continuation_context("en7", "VIN"), [])
        self.assertEqual(continuation.continuation_context("en8", "ENG"), [])
        result = continuation.continuation_context("en8", "VIN")
        self.assertEqual([(item["subject"], item["evidence_id"]) for item in result], [("A → B", "vi7:4")])

    def test_reference_short_notes_fill_the_window_with_prompt_compatible_evidence(self):
        from manga_translator.config import TranslatorConfig

        with store.database() as db:
            db.executemany("""INSERT INTO memory(work,kind,subject,value,known_from,evidence,target_language)
                              VALUES (?,'short','Event',?,?,'reference',?)""", [
                ("work", "Outside the window", "2", "VIN"),
                ("work", "First scene", "6", "VIN"),
                ("work", "Second scene", "6", "VIN"),
                ("work", "Superseded by chapter summary", "7", "VIN"),
                ("work", "Current chapter", "8", "VIN"),
                ("work", "Another language", "5", "JPN"),
                ("other", "Another work", "5", "VIN"),
            ])
            db.execute("INSERT INTO chapter_summaries VALUES ('en7','VIN','rev','Complete summary')")
        notes = continuation.continuation_context("en8", "VIN")
        self.assertEqual([row["known_from"] for row in notes], ["7", "6"])
        self.assertEqual(notes[0]["value"], "Complete summary")
        self.assertCountEqual(notes[1]["value"].splitlines(), ["First scene", "Second scene"])
        self.assertEqual(len(notes[1]["evidence_id"].split(",")), 2)
        self.assertEqual(TranslatorConfig(mangat_context=notes).mangat_context, notes)

    def test_page_prompt_preserves_directional_address_and_labels_complete_batches(self):
        from manga_translator.config import Config
        from manga_translator.translators.none import NoneTranslator
        from manga_translator.utils import Context

        ctx = Context(config=Config(translator={"mangat_page_continuity": True}),
                      mangat_page_texts=[["One", "Two"], ["Three"]])
        translator = NoneTranslator()
        prompt = translator._build_user_prompt_for_texts(["One", "Two", "Three"], ctx)
        self.assertIn("same listener in the same situation", prompt)
        self.assertIn("Page 1 of this request: input IDs 1–2", prompt)
        self.assertIn("Page 2 of this request: input IDs 3–3", prompt)
        self.assertNotIn("Page 1 of this request", translator._build_user_prompt_for_texts(["Three"], ctx))
        ctx.config.translator.mangat_page_continuity = False
        self.assertNotIn("Vietnamese dialogue continuity", translator._build_user_prompt_for_texts(["One"], ctx))

    def test_page_sidecar_and_resume_use_text_before_lettering(self):
        from manga_translator.config import Config
        from manga_translator.manga_translator import MangaTranslator
        from manga_translator.utils import Context, TextBlock
        from manga_translator.utils.batch_skip import _load_resume_pages
        from manga_translator.utils.path_manager import get_json_path

        image = str(store.ROOT / "page.png")
        translator = MangaTranslator(params={"use_gpu": False, "context_size": 2})
        region = TextBlock(lines=[[[0, 0], [20, 0], [20, 10], [0, 10]]],
                           texts=["You look well."], translation="Nhóc trông kh[BR]ỏe đấy.",
                           translation_pre_layout="Nhóc trông khỏe đấy.")
        region.mangat_address_decision = dict(speaker="Lucy", listener="Aegir", scene="greeting",
                                              self="", address="nhóc")
        ctx = Context(text_regions=[region], original_size=(20, 10))
        self.assertTrue(translator._save_text_to_file(image, ctx, Config(translator={"mangat_page_continuity": True})))
        data = json.loads(Path(get_json_path(image)).read_text())[image]
        self.assertEqual(data["mangat_page_context"][0]["translation"], "Nhóc trông khỏe đấy.")
        records, _ = _load_resume_pages([image], {image}, 2)
        self.assertEqual(records[0][2], data["mangat_page_context"])
        data['regions'][0]['translation_pre_layout'] = 'Trông em khỏe đấy.'
        Path(get_json_path(image)).write_text(json.dumps({image: data}))
        edited, _ = _load_resume_pages([image], {image}, 2)
        self.assertNotIn('address_decision', edited[0][2][0])

    def test_scene_review_repairs_only_conflicting_bubble(self):
        from manga_translator import reader_address
        from manga_translator.manga_translator import MangaTranslator
        from manga_translator.utils import Context

        rule = dict(speaker='An', listener='Hạ', scene='family bedside', self='anh', address='em')
        reverse = dict(rule, speaker='Hạ', listener='An', self='em', address='anh')
        another_scene = dict(rule, scene='public meeting', self='tôi', address='cô')
        wrong = dict(rule, self='tôi', address='cô')
        ctx = Context(mangat_address_enabled=True, mangat_address_history=[rule], mangat_address_reply={})
        source = ['Stay calm.', 'I will.', 'Please continue.', 'May she be safe.']
        initial = ['Tôi ở đây với cô.', 'Em biết rồi, anh.', 'Tôi xin mời cô.', 'Mong mọi chuyện bình an.']
        decisions = [dict(note, id=index) for index, note in enumerate((wrong, reverse, another_scene), 1)]
        decisions.append(dict(rule, id=4, address='mẹ'))
        reader_address.remember_response(ctx, json.dumps({'address_decisions': decisions}), initial)
        self.assertEqual(set(ctx.mangat_address_reply), {1, 2, 3})

        async def review(*_):
            self.assertEqual(set(ctx.mangat_address_review), {1})
            response = ['Anh ở đây với em.', 'Em Changed.', 'Unrelated change.', 'Unrelated change.']
            reader_address.remember_response(ctx, json.dumps({'address_decisions': [dict(rule, id=1)]}), response)
            return response

        provider = Mock(_translate=AsyncMock(side_effect=review))
        regions = [SimpleNamespace(text=text) for text in source]
        result = asyncio.run(MangaTranslator._review_reader_address(
            Mock(), provider, ('ENG', 'VIN', source, ctx), initial, regions,
        ))
        self.assertEqual(result, ['Anh ở đây với em.', 'Em biết rồi, anh.', 'Tôi xin mời cô.',
                                  'Mong mọi chuyện bình an.'])
        self.assertEqual(regions[0].mangat_address_decision, rule)
        self.assertEqual(regions[1].mangat_address_decision, reverse)
        self.assertFalse(hasattr(regions[3], 'mangat_address_decision'))

    def test_default_reader_request_carries_address_observations(self):
        from manga_translator.config import Config
        from manga_translator.manga_translator import MangaTranslator
        from manga_translator.translators.none import NoneTranslator
        from manga_translator.utils import Context

        engine = MangaTranslator(params={'use_gpu': False, 'context_size': 2})
        note = dict(speaker='An', listener='Hạ', scene='family bedside', self='anh', address='em')
        engine.all_page_translations = [[dict(text='I am here.', translation='Anh ở đây với em.',
                                              address_decision=note)]]
        config = Config(translator={'translator': 'openai_hq', 'target_lang': 'VIN',
                                    'mangat_page_continuity': True, 'mangat_scene_translation': False})
        ctx = Context(from_lang='ENG', text_regions=[SimpleNamespace(text='Are you okay?')])
        provider = Mock(_translate=AsyncMock(return_value=['Em có sao không?']))
        with patch('manga_translator.manga_translator.get_configured_translator', return_value=provider):
            result = asyncio.run(engine._batch_translate_texts(['Are you okay?'], config, ctx, page_index=1))
        self.assertEqual(result, ['Em có sao không?'])
        self.assertEqual(ctx.mangat_address_history, [note])
        prompt = NoneTranslator()._build_user_prompt_for_texts(['Are you okay?'], ctx)
        self.assertIn('family bedside', prompt)
        self.assertIn('Preserve explicit kinship', prompt)
        provider._translate.assert_awaited_once()

    def test_parent_title_review_does_not_change_the_explicit_address(self):
        from manga_translator.manga_translator import MangaTranslator
        from manga_translator.utils import Context

        source = ['Mom...', 'Please be safe.', 'Thank you.']
        ctx = Context(mangat_address_reply={}, mangat_address_history=[])

        async def review(*_):
            self.assertEqual(ctx.mangat_parent_title_review, [2])
            return ['Má...', 'Mong mọi chuyện bình an.', 'Cảm ơn mọi người.']

        provider = Mock(_translate=AsyncMock(side_effect=review))
        result = asyncio.run(MangaTranslator._review_reader_address(
            Mock(), provider, ('ENG', 'VIN', source, ctx),
            ['Mẹ...', 'Mong mẹ bình an.', 'Cảm ơn.'], [SimpleNamespace() for _ in source],
        ))
        self.assertEqual(result, ['Mẹ...', 'Mong mọi chuyện bình an.', 'Cảm ơn.'])

    def test_a_child_being_asked_about_does_not_supply_an_address_rule(self):
        from manga_translator.reader_address import remember_response
        from manga_translator.utils import Context

        ctx = Context(mangat_address_enabled=True, mangat_address_reply={},
                      mangat_address_source=['Is the child healthy?', 'Are you warm enough, sweetheart?'])
        note = dict(speaker='An', listener='Minh', scene='home', self='', address='con')
        remember_response(ctx, json.dumps({'address_decisions': [dict(note, id=1), dict(note, id=2)]}),
                          ['Con khỏe mạnh chứ?', 'Con đủ ấm chưa?'])
        self.assertEqual(ctx.mangat_address_reply, {2: note})

    def test_visual_review_flags_untracked_replies_and_alternating_forms(self):
        from manga_translator.reader_address import confirmed_pronoun_edits, untracked_pronouns

        source = ['Hey!', 'I did not...', 'You are right.', 'Do as you please.']
        before = ['Này!', 'Tôi đâu có...', 'Cậu nói đúng.', 'Cứ làm theo ý anh.']
        candidates = untracked_pronouns(source, before, {}, [2, 2])
        self.assertEqual(set(candidates), {2, 3, 4})
        first = dict(speaker='Linh', listener='Quân', scene='home', self='em', address='', evidence_id=1)
        peer = dict(speaker='Nam', listener='Việt', scene='meeting', self='', address='cậu')
        self.assertEqual(confirmed_pronoun_edits(candidates, {2: first, 3: peer, 4: peer}, before),
                         {2: 'Em đâu có...', 4: 'Cứ làm theo ý cậu.'})
        wrong_anchor = dict(first, evidence_id=3)
        different_listener = dict(peer, listener='Hoàng')
        self.assertEqual(confirmed_pronoun_edits(
            candidates, {2: wrong_anchor, 3: peer, 4: different_listener}, before), {})
        doubled = [*before[:3], 'Anh cứ làm theo ý anh.']
        self.assertEqual(confirmed_pronoun_edits(candidates, {3: peer, 4: peer}, doubled), {})

    def test_visual_review_calls_once_and_preserves_other_bubbles(self):
        from manga_translator.manga_translator import MangaTranslator
        from manga_translator.utils import Context

        source = ['Hey!', 'I did not...', 'Is he here?']
        before = ['Này!', 'Tôi đâu có...', 'Anh ấy có ở đây không?']
        note = dict(speaker='Linh', listener='Quân', scene='home', self='em', address='', evidence_id=1)
        ctx = Context(mangat_address_reply={}, mangat_address_history=[],
                      high_quality_batch_data=[{'original_texts': source}], mangat_address_page_sizes=[3])

        async def review(*_):
            self.assertEqual(ctx.mangat_untracked_pronoun_review[2]['draft'], 'Tôi đâu có...')
            ctx.mangat_address_reply = {2: note}
            return ['Ê!', 'Em đâu có...', 'Sếp đã về chưa?']

        provider = Mock(_translate=AsyncMock(side_effect=review))
        args = ('ENG', 'VIN', source, ctx)
        regions = [SimpleNamespace() for _ in source]
        legacy = asyncio.run(MangaTranslator._review_reader_address(
            Mock(), provider, args, list(before), regions, include_untracked=False))
        self.assertEqual(legacy, before)
        provider._translate.assert_not_awaited()
        edited = asyncio.run(MangaTranslator._review_reader_address(
            Mock(), provider, args, list(before), regions, include_untracked=True))
        self.assertEqual(edited, ['Này!', 'Em đâu có...', 'Anh ấy có ở đây không?'])
        provider._translate.assert_awaited_once()
        self.assertFalse(hasattr(regions[1], 'mangat_address_decision'))

    def test_untracked_detector_ignores_separate_pages_and_third_person_terms(self):
        from manga_translator.reader_address import untracked_pronouns

        self.assertEqual(untracked_pronouns(['You are right.', 'Your idea.'],
                                            ['Anh nói đúng.', 'Ý của cậu.'], {}, [1, 1]), {})
        self.assertEqual(untracked_pronouns(['You know him.', 'You are right.'],
                                            ['Anh biết cậu ấy.', 'Anh nói đúng.'], {}, [2]), {})

    def test_reader_uses_only_requested_crops_and_applies_role_repair(self):
        from PIL import Image
        from manga_translator import reader_address
        from manga_translator.config import Config
        from manga_translator.manga_translator import MangaTranslator
        from manga_translator.translators.none import NoneTranslator
        from manga_translator.utils import Context

        previous = store.ROOT / 'previous.png'
        Image.new('RGB', (200, 300), 'blue').save(previous)
        source = ['I am glad you came.', 'We can begin.']
        original = ['Ta mừng vì cậu đã đến.', 'Chúng ta bắt đầu thôi.']
        regions = [SimpleNamespace(text=text, xyxy=(110, 40, 173, 80), panel_bounds=(90, 15, 195, 110))
                   for text in source]
        image = Image.new('RGB', (200, 300), 'white')
        batch = [{'image': image, 'text_order': [1, 2], 'original_texts': source, 'text_regions': regions,
                  'previous_source': str(previous)}]
        ctx = Context(mangat_address_enabled=True, mangat_address_visual=True, mangat_address_source=source,
                      mangat_address_history=[], mangat_address_reply={}, high_quality_batch_data=batch,
                      config=Config(translator={'mangat_page_continuity': True}))
        requests = [{'id': 1, 'view': 'previous', 'path': '/ignored'},
                    {'id': 2, 'view': 'outside'}, {'id': 6, 'view': 'panel'}]
        reader_address.remember_response(ctx, json.dumps({'address_image_requests': requests}), original)
        self.assertEqual(ctx.mangat_address_requests, {1: 'previous'})
        draft_note = dict(id=1, speaker='Phụ tá', listener='Lãnh chúa', scene='meeting',
                          self='tôi', address='ngài', edits=[{'from': 'ta', 'to': 'tôi'},
                                                           {'from': 'cậu', 'to': 'ngài'}])

        async def review(*_):
            crops = ctx.mangat_address_evidence
            self.assertEqual(len(crops), 2)
            self.assertLess(crops[0]['image'].height, image.height)
            self.assertEqual(crops[1]['image'].getpixel((0, 0)), (0, 0, 255))
            prompt = NoneTranslator()._build_user_prompt_for_hq(batch, ctx)
            self.assertIn('previous source page ending, for bubble 1', prompt)
            self.assertNotIn(str(previous), prompt)
            response = ['Rewrite everything.', 'Change an unrelated bubble.']
            reader_address.remember_response(ctx, json.dumps({'address_repairs': [
                draft_note, dict(draft_note, id=2)
            ]}), [])
            ctx.mangat_address_image_sent = True
            return response

        provider = Mock(_translate=AsyncMock(side_effect=review))
        result = asyncio.run(MangaTranslator._review_reader_address(
            Mock(), provider, ('ENG', 'VIN', source, ctx), list(original), regions))
        self.assertEqual(result, ['Tôi mừng vì ngài đã đến.', original[1]])
        self.assertEqual(regions[0].mangat_address_decision['speaker'], 'Phụ tá')
        self.assertEqual(ctx.mangat_address_evidence, [])
        provider._translate.assert_awaited_once()

    def test_reader_prioritizes_gratitude_reply_and_applies_two_role_swaps(self):
        from PIL import Image
        from manga_translator import reader_address
        from manga_translator.config import Config
        from manga_translator.manga_translator import MangaTranslator
        from manga_translator.translators.none import NoneTranslator
        from manga_translator.utils import Context

        source = ['This gift is for you.', 'How did you bring it here?',
                  'T-THANK YOU, IM SO HAPPY...', 'There is another gift.']
        draft = ['Quà này em tặng anh.', 'Em mang đến đây thế nào?',
                 'C-Cảm ơn anh, em vui lắm...', 'Còn một món nữa.']
        regions = [SimpleNamespace(xyxy=(110, 40, 170, 75)) for _ in source]
        batch = [{'image': Image.new('RGB', (200, 300)), 'original_texts': source,
                  'text_order': [1, 2, 3, 4], 'text_regions': regions}]
        wrong = dict(speaker='Hoa', listener='An', scene='gift', self='em', address='anh')
        ctx = Context(mangat_address_enabled=True, mangat_address_visual=True,
                      mangat_address_history=[], mangat_address_reply={1: wrong, 3: wrong},
                      mangat_address_requests={1: 'panel', 2: 'panel', 4: 'panel'},
                      high_quality_batch_data=batch,
                      config=Config(translator={'mangat_page_continuity': True}))

        async def review(*_):
            self.assertIn('bubble 3 at', ctx.mangat_address_evidence[0]['description'])
            self.assertIn('preceding bubble 2', ctx.mangat_address_evidence[-1]['description'])
            provider = NoneTranslator()
            self.assertNotIn('All texts to translate', provider._build_user_prompt_for_hq(batch, ctx))
            self.assertIn('Return only the review object.', provider._build_system_prompt('ENG', 'VIN', ctx=ctx))
            reader_address.remember_response(ctx, json.dumps({'address_repairs': [
                dict(id=3, speaker='An', listener='Hoa', scene='gift', self='anh', address='em',
                     edits=[{'from': 'anh', 'to': 'em'}, {'from': 'em', 'to': 'anh'}]),
            ]}), [])
            ctx.mangat_address_image_sent = True
            return []

        provider = Mock(_translate=AsyncMock(side_effect=review))
        result = asyncio.run(MangaTranslator._review_reader_address(
            Mock(), provider, ('ENG', 'VIN', source, ctx), list(draft), regions))
        self.assertEqual(result, [*draft[:2], 'C-Cảm ơn em, anh vui lắm...', draft[3]])
        self.assertEqual(regions[2].mangat_address_decision['speaker'], 'An')
        self.assertEqual(regions[2].mangat_address_decision['listener'], 'Hoa')
        provider._translate.assert_awaited_once()

    def test_reader_checks_unlabelled_exchange_without_experimental_setting(self):
        from PIL import Image
        from manga_translator import reader_address
        from manga_translator.config import Config
        from manga_translator.manga_translator import MangaTranslator
        from manga_translator.translators.none import NoneTranslator
        from manga_translator.utils import Context

        source = ['Are you awake?', 'I heard you earlier.', 'Perhaps you already know?', 'Huh?',
                  'IVE KEPT A SECRET.', '“If you find it...”', 'What?', 'Later, I went home.']
        draft = ['Em tỉnh rồi à?', 'Em nghe anh nói lúc nãy.', 'Có lẽ em biết rồi nhỉ?', 'Hả?',
                 'Tôi có một bí mật.', '“Nếu cậu tìm thấy nó…”', 'Gì cơ?', 'Sau đó, tôi về nhà.']
        regions = [SimpleNamespace(xyxy=(30, 40 + 20 * i, 95, 55 + 20 * i)) for i in range(len(source))]
        batch = [
            {'image': Image.new('RGB', (200, 300)), 'original_texts': source[start:end],
             'text_order': list(range(start + 1, end + 1)), 'text_regions': regions[start:end]}
            for start, end in ((0, 2), (2, len(source)))
        ]
        scene = 'private conversation'
        an = dict(speaker='An', listener='Hoa', scene=scene, self='', address='em')
        hoa = dict(speaker='Hoa', listener='An', scene=scene, self='em', address='anh')
        history = dict(hoa, kind='recent_address', known_from='3')
        ctx = Context(mangat_address_enabled=True, mangat_address_visual=True,
                      mangat_address_history=[], mangat_address_reply={1: an, 2: hoa},
                      high_quality_batch_data=batch,
                      config=Config(translator={'mangat_page_continuity': True, 'mangat_context': [history]}))
        self.assertFalse(ctx.config.translator.mangat_review_untracked_pronouns)
        self.assertEqual(reader_address.unlabelled_exchange_candidates(batch, {1: an}, draft), {})

        async def review(*_):
            self.assertEqual(set(ctx.mangat_address_review_drafts), {3, 5})
            provider = NoneTranslator()
            prompt = provider._build_user_prompt_for_hq(batch, ctx)
            self.assertIn('Recent chapter address history', prompt)
            self.assertIn('balloon tail', provider._build_system_prompt('ENG', 'VIN', ctx=ctx))
            reader_address.remember_response(ctx, json.dumps({'address_repairs': [
                dict(hoa, id=3, self='', edits=[{'from': 'em', 'to': 'anh'}]),
                dict(hoa, id=5, address='', edits=[{'from': 'tôi', 'to': 'em'}]),
            ]}), [])
            ctx.mangat_address_image_sent = True

        provider = Mock(_translate=AsyncMock(side_effect=review))
        result = asyncio.run(MangaTranslator._review_reader_address(
            Mock(), provider, ('ENG', 'VIN', source, ctx), list(draft), regions))
        self.assertEqual(result, [*draft[:2], 'Có lẽ anh biết rồi nhỉ?', draft[3],
                                  'Em có một bí mật.', *draft[5:]])
        self.assertEqual(regions[2].mangat_address_decision['speaker'], 'Hoa')
        provider._translate.assert_awaited_once()

    def test_reader_rechecks_wrong_roles_and_missing_roles_without_widening_edits(self):
        from PIL import Image
        from manga_translator import reader_address
        from manga_translator.config import Config
        from manga_translator.manga_translator import MangaTranslator
        from manga_translator.utils import Context

        source = ['You asked to take Kato back.', 'I will go with you.',
                  'You should stay here.', 'You need to tell them.']
        draft = ['Cô đã đòi đưa Kato về.', 'Tôi sẽ đi cùng cô.',
                 'Anh nên ở lại đây.', '“Cô cần bảo họ.”']
        scene = 'preparing to leave'
        wrong = dict(speaker='Mai', listener='Katou', scene=scene, self='', address='cô')
        regions = [SimpleNamespace(text=text, translation=translated, xyxy=(18, 24 + i * 30, 75, 40 + i * 30))
                   for i, (text, translated) in enumerate(zip(source, draft))]
        batch = [{'image': Image.new('RGB', (180, 250)), 'original_texts': source[:3],
                  'text_order': [1, 2, 3], 'text_regions': regions[:3]},
                 {'image': Image.new('RGB', (180, 250)), 'original_texts': ['“You need to tell them.”'],
                  'text_order': [4], 'text_regions': regions[3:]}]
        ctx = Context(mangat_address_enabled=True, mangat_address_visual=True,
                      mangat_address_history=[], mangat_address_reply={1: wrong},
                      high_quality_batch_data=batch,
                      config=Config(translator={'mangat_page_continuity': True}))
        self.assertFalse(ctx.config.translator.mangat_review_untracked_pronouns)

        async def review(*_):
            self.assertEqual(set(ctx.mangat_address_review_drafts), {1, 2, 3})
            reader_address.remember_response(ctx, json.dumps({'address_repairs': [
                dict(wrong, id=1, listener='Hoa', edits=[]),
                dict(wrong, id=2, listener='An', self='tôi', address='anh',
                     edits=[{'from': 'cô', 'to': 'anh'}]),
                dict(wrong, id=4, listener='Hoa', edits=[{'from': 'cô', 'to': 'em'}]),
            ]}), [])
            ctx.mangat_address_image_sent = True

        provider = Mock(_translate=AsyncMock(side_effect=review))
        result = asyncio.run(MangaTranslator._review_reader_address(
            Mock(), provider, ('ENG', 'VIN', source, ctx), list(draft), regions))
        self.assertEqual(result, [draft[0], 'Tôi sẽ đi cùng anh.', *draft[2:]])
        self.assertEqual(regions[0].mangat_address_decision['listener'], 'Hoa')
        self.assertTrue(regions[1].mangat_address_decision['image_reviewed'])
        self.assertFalse(hasattr(regions[3], 'mangat_address_decision'))
        provider._translate.assert_awaited_once()
        worker = object.__new__(MangaTranslator)
        history = worker._build_page_context_entries(Context(text_regions=regions))
        self.assertTrue(history[0]['address_decision']['image_reviewed'])
        later = dict(translation="Cậu đi được rồi.", address_decision=dict(
            wrong, listener="Hoa", address="cậu",
        ))
        self.assertEqual(reader_address.recent_decisions([[history[0]], [later]])[0]['address'], 'cô')

    def test_address_image_repair_rejects_ambiguous_and_non_address_edits(self):
        from manga_translator.reader_address import checked_image_repairs, visual_review_candidates

        note = dict(id=1, speaker='An', listener='Hoa', scene='home', self='tôi', address='em')
        for draft, edit in (('Ta đi cùng ta.', {'from': 'ta', 'to': 'tôi'}),
                            ('Ta đã đi.', {'from': 'ta', 'to': 'họ'}),
                            ('Ta gọi em.', {'from': 'gọi', 'to': 'tôi'})):
            self.assertEqual(checked_image_repairs([dict(note, edits=[edit])], {1}, [draft]), {})
        self.assertEqual(visual_review_candidates(
            [{'original_texts': ['IM GLAD YOURE READY.', 'I can do it.'], 'text_order': [1, 2]}],
            {}, ['Mừng là cậu đã sẵn sàng.', 'Ta làm được.']), {1: 'previous'})

    def test_visual_parent_title_signal_cannot_remove_a_valid_family_address(self):
        from PIL import Image
        from manga_translator.manga_translator import MangaTranslator
        from manga_translator.utils import Context

        source = ['Tell me if he makes you cry.', 'Mom...']
        draft = ['Nếu con khóc thì nói với mẹ.', 'Mẹ...']
        regions = [SimpleNamespace(xyxy=(20, 30, 60, 55)) for _ in source]
        batch = [{'image': Image.new('RGB', (100, 140)), 'text_regions': regions,
                  'text_order': [1, 2], 'original_texts': source}]
        ctx = Context(mangat_address_enabled=True, mangat_address_visual=True,
                      mangat_address_history=[], mangat_address_reply={}, high_quality_batch_data=batch)

        async def review(*_):
            self.assertEqual(ctx.mangat_parent_title_review, [])
            self.assertTrue(ctx.mangat_address_evidence)
            ctx.mangat_address_image_sent = True
            return ['Nếu khóc thì nói với tôi.', 'Mẹ...']

        provider = Mock(_translate=AsyncMock(side_effect=review))
        result = asyncio.run(MangaTranslator._review_reader_address(
            Mock(), provider, ('ENG', 'VIN', source, ctx), list(draft), regions))
        self.assertEqual(result, draft)
        provider._translate.assert_awaited_once()

    def test_summary_publishes_once_and_retains_source_evidence(self):
        from manga_translator.utils.path_manager import get_json_path

        image = store.ROOT / "test.png"
        image.touch()
        sidecar = Path(get_json_path(str(image)))
        sidecar.write_text(json.dumps({"test.png": {"regions": [
            {"text": "I will return before sunset.", "translation": "Anh sẽ về trước hoàng hôn."}
        ]}}))
        with patch.object(continuation, "ask_gemini", return_value=({
            "summary": "Anh hứa về trước hoàng hôn.",
            "notes": [dict(kind="long", subject="Lời hứa", value="Về trước hoàng hôn",
                           page=1, quote="I will return before sunset.")],
        }, "stub")) as model:
            self.assertTrue(continuation.publish_chapter("en7", "VIN", [str(image)], "new"))
            self.assertTrue(continuation.publish_chapter("en7", "VIN", [str(image)], "new"))
            model.assert_called_once()
            self.assertIn("Anh sẽ về trước hoàng hôn.", model.call_args.args[0])
        with store.database() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM memory_sources").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM chapter_summaries").fetchone()[0], 1)

    def _pages(self, chapter, count, seed=0):
        import numpy as np
        from PIL import Image

        paths = []
        for index in range(count):
            blocks = np.random.default_rng(seed + index).integers(0, 255, (24, 16), dtype=np.uint8)
            path = store.ROOT / f"{chapter}-{index}.png"
            Image.fromarray(np.kron(blocks, np.ones((10, 10), dtype=np.uint8))).save(path)
            paths.append(str(path))
        with store.database() as db:
            db.execute("UPDATE chapters SET pages=? WHERE id=?", (json.dumps(paths), chapter))
        return paths

    def test_quote_is_checked_against_source_text_only(self):
        from manga_translator.utils.path_manager import get_json_path

        image = store.ROOT / "quote.png"
        image.touch()
        Path(get_json_path(str(image))).write_text(json.dumps({"quote.png": {"regions": [
            {"text": "I will return before sunset.", "translation": "Anh sẽ về trước hoàng hôn."}
        ]}}))
        reply = ({"summary": "Anh hứa về.", "notes": [
            dict(kind="long", subject="Chỉ có trong bản dịch", value="x", page=1,
                 quote="Anh sẽ về trước hoàng hôn"),
            dict(kind="long", subject="Có trong nguồn", value="y", page=1,
                 quote="I will return before sunset"),
        ]}, "stub")
        with patch.object(continuation, "ask_gemini", return_value=reply):
            self.assertTrue(continuation.publish_chapter("en7", "VIN", [str(image)], "rev"))
        with store.database() as db:
            rows = db.execute("SELECT subject,origin FROM memory").fetchall()
            self.assertEqual([tuple(row) for row in rows], [("Có trong nguồn", "machine_generated")])
            self.assertEqual(db.execute("SELECT count(*) FROM chapter_summaries").fetchone()[0], 1)

    def test_only_earlier_durable_rules_survive_outside_the_chapter_window(self):
        from manga_translator.config import TranslatorConfig

        rows = [("long", "9"), ("address", "9"), ("term", "10"), ("style", "8"), ("long", "2")]
        with store.database() as db:
            for index, (kind, known) in enumerate(rows):
                db.execute("""INSERT INTO memory(work,kind,subject,value,known_from,evidence,target_language)
                              VALUES ('work',?,?,?,?,'e','VIN')""",
                           (kind, f"A{index} → B" if kind == "address" else f"S{index}", "CANARY", known))
            db.execute("""INSERT INTO memory(work,kind,subject,value,known_from,evidence,target_language,origin)
                          VALUES ('work','long','Allowed','in window','7','e','VIN','human_reference')""")
            db.execute("""INSERT INTO memory(work,kind,subject,value,known_from,evidence,target_language,origin)
                          VALUES ('work','term','Undated','no chapter','','e','VIN','human_reference')""")
            db.execute("""INSERT INTO memory(work,kind,subject,value,known_from,evidence,target_language,origin)
                          VALUES ('work','style','Machine','guess','6','e','VIN','machine_generated')""")
            db.executemany("""INSERT INTO memory(work,kind,subject,value,known_from,evidence,target_language,origin)
                              VALUES ('work','term','Lord Aegir',?,?,'e','VIN','machine_generated')""",
                           [("Ngài Aegir", "1"), ("Đại nhân Aegir", "7")])
        context = continuation.continuation_context("en8", "VIN")
        self.assertNotIn("CANARY", json.dumps(context, ensure_ascii=False))
        by_subject = {row["subject"]: row for row in context}
        self.assertEqual(set(by_subject), {"Allowed", "Undated", "Machine", "Lord Aegir"})
        self.assertEqual(by_subject["Lord Aegir"]["value"], "Ngài Aegir")
        self.assertNotIn("confidence", by_subject["Allowed"])
        self.assertEqual(by_subject["Machine"]["confidence"], "low")
        self.assertEqual(by_subject["Machine"]["origin"], "machine_generated")
        self.assertTrue(all(isinstance(value, str) for row in context for value in row.values()))
        self.assertEqual(TranslatorConfig(mangat_context=context).mangat_context, context)

    def test_linked_rules_keep_direction_provenance_and_chronology(self):
        from contextlib import closing
        from desktop_qt_ui.mangat_context import linked_memory, save_context_note

        source = store.ROOT / "linked.sqlite3"
        with store.database() as local, closing(sqlite3.connect(source)) as linked:
            local.backup(linked)
            with linked:
                linked.executemany("""INSERT INTO memory(work,kind,subject,value,known_from,evidence,target_language,origin)
                                      VALUES (?,'address',?,?,?,'e',?,?)""", [
                    ("work", "Carla → Aegir", "em / ngài", "1", "VIN", "ocr_verified"),
                    ("work", "Aegir → Carla", "tôi / cô · ở nơi công cộng", "1", "VIN", "ocr_verified"),
                    ("work", "Aegir->Carla", "anh / em · nói riêng", "2", "VIN", "machine_generated"),
                    ("work", "Aegir → Carla", "FUTURE", "8", "VIN", "ocr_verified"),
                    ("work", "Aegir → Carla", "LANGUAGE", "2", "ENG", "ocr_verified"),
                    ("other", "Aegir → Carla", "OTHER", "2", "VIN", "ocr_verified"),
                ])
        public = next(entry for entry in linked_memory(source, "work") if "công cộng" in entry.content)
        with store.database() as db:
            save_context_note(db, "work", ("address", "Aegir → Carla", "ta / cô · ở nơi công cộng",
                                          "1", "e", "VIN"), linked_entry=public)
        self.assertEqual(continuation.continuation_context("en1", "VIN", source), [])
        records = continuation.continuation_context("en8", "VIN", source)
        self.assertEqual([(r["value"], r["collection"], r.get("confidence")) for r in records], [
            ("ta / cô · ở nơi công cộng", "local", None),
            ("em / ngài", "linked", None),
            ("anh / em · nói riêng", "linked", "low"),
        ])
        self.assertEqual(continuation.continuation_context("en8", "VIN", source.with_suffix(".gone")), records[:1])

    def test_openai_hq_publishes_memory_for_the_next_chapter(self):
        from manga_translator.config import Config, Translator
        from manga_translator.utils.path_manager import get_json_path

        image = store.ROOT / "dialogue.png"
        image.touch()
        Path(get_json_path(str(image))).write_text(json.dumps({"regions": [
            {"text": "Lord Aegir, the troops are ready.", "translation_pre_layout": "Ngài Aegir, quân đã sẵn sàng."}
        ]}))
        payload = {"summary": "Quân báo đã sẵn sàng.", "notes": [
            dict(kind="term", subject="Lord Aegir", value="Ngài Aegir", page=1,
                 quote="Lord Aegir, the troops are ready."),
        ]}
        create = AsyncMock(return_value=SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(content="```json\n" + json.dumps(payload) + "\n```"))]))
        translator = Mock(model="configured-test", _close_current_client=AsyncMock())
        translator.client.chat.completions.create = create

        async def rotate(operation, _name):
            return await operation()

        translator._run_with_api_rotation = rotate
        config = Config(translator={"translator": "openai_hq"})
        with patch("manga_translator.translators.get_translator", return_value=translator) as get:
            result = continuation.publish_chapter("en7", "VIN", [str(image)], "rev",
                                                  provider="openai_hq", config=config)
        self.assertTrue(result)
        get.assert_called_once_with(Translator.openai_hq)
        translator.parse_args.assert_called_once_with(config)
        translator._close_current_client.assert_awaited_once()
        self.assertIn("Ngài Aegir", create.call_args.kwargs["messages"][1]["content"])
        with store.database() as db:
            self.assertEqual(tuple(db.execute("SELECT provider,model FROM memory_sources").fetchone()),
                             ("openai_hq", "configured-test"))
        self.assertEqual(continuation.continuation_context("en7", "VIN"), [])
        self.assertEqual(continuation.continuation_context("en8", "VIN")[0]["value"], "Ngài Aegir")

    def test_generated_chapter_summaries_are_marked_low_confidence(self):
        with store.database() as db:
            db.execute("INSERT INTO chapter_summaries VALUES ('en7','VIN','rev','Summary')")
        record = continuation.continuation_context("en8", "VIN")[0]
        self.assertEqual((record["origin"], record["confidence"]), ("machine_generated", "low"))

    def test_match_pages_pairs_identical_art_and_leaves_ambiguous_art_unmatched(self):
        from PIL import Image

        source, reference = self._pages("en7", 3), self._pages("vi7", 3)
        self.assertEqual(continuation.match_pages(source, reference), [(1, 1), (2, 2), (3, 3)])
        blank = []
        for index in range(3):
            path = store.ROOT / f"blank{index}.png"
            Image.new("L", (160, 240), 128).save(path)
            blank.append(str(path))
        self.assertEqual(continuation.match_pages(blank, blank), [])
        self.assertEqual(continuation.match_pages([], reference), [])

    def test_compare_marks_only_ocr_confirmed_quotes_and_caches_the_result(self):
        from desktop_qt_ui import mangat_memory

        self._pages("en7", 1)
        self._pages("vi7", 1)
        with self.assertRaises(ValueError):
            continuation.compare("en7", "vi7", [(1, 1)])
        with store.database() as db:
            db.execute("INSERT INTO edition_pairs VALUES ('en7','vi7')")
        reply = ({"same_scene": True, "notes": [
            dict(kind="address", subject="Lan → Minh", value="em gọi anh", quote="Anh đi đâu về đấy hả em"),
            dict(kind="style", subject="Giọng", value="thân mật", quote="Câu này không có trong trang OCR"),
            dict(kind="address", subject="Người nói → Minh", value="x", quote="Anh đi đâu về đấy hả em"),
            dict(kind="fact", subject="Ngắn", value="x", quote="quá ngắn"),
        ]}, "fake")
        with (patch.object(continuation, "ask_gemini", return_value=reply) as model,
              patch.object(continuation, "research_path", return_value=store.ROOT / "absent.sqlite3"),
              patch.object(mangat_memory, "read_pages", return_value={1: "Anh đi đâu về đấy hả em?"})):
            notes = continuation.compare("en7", "vi7", [(1, 1)])
            self.assertEqual([(n["subject"], n["evidence"]) for n in notes],
                             [("Lan → Minh", "image_ocr"), ("Giọng", "image_candidate")])
            self.assertEqual(continuation.compare("en7", "vi7", [(1, 1)]), notes)
            model.assert_called_once()

    def test_snapshot_resumes_a_partial_run_only(self):
        self._pages("en7", 3)
        context = [dict(kind="long", subject="s", value="v", known_from="1", evidence_id="1")]
        first = continuation.snapshot("en7", "VIN", context)
        folder = store.ROOT / "translations" / "en7" / "VIN" / first
        folder.mkdir(parents=True)

        def finish(page):
            path = folder / f"{page + 1:04d}.png"
            path.touch()
            with store.database() as db:
                db.execute("INSERT OR REPLACE INTO translations VALUES ('en7','VIN',?,?)", (page, str(path)))

        finish(0)
        self.assertEqual(continuation.snapshot("en7", "VIN", context), first)
        scene_run = continuation.snapshot("en7", "VIN", context, scene_translation=True)
        self.assertNotEqual(scene_run, first)
        scene_folder = folder.parent / scene_run
        scene_folder.mkdir()
        scene_page = scene_folder / "0002.png"
        scene_page.touch()
        with store.database() as db:
            db.execute("INSERT INTO translations VALUES ('en7','VIN',1,?)", (str(scene_page),))
        self.assertEqual(continuation.snapshot("en7", "VIN", context, scene_translation=True), scene_run)
        self.assertEqual(continuation.snapshot("en7", "VIN", context), first)
        self.assertNotEqual(continuation.snapshot("en7", "VIN", []), first)
        with store.database() as db:
            same = db.execute("SELECT count(*) FROM continuation_snapshots WHERE context=?",
                              (json.dumps(context, ensure_ascii=False),)).fetchone()[0]
        self.assertEqual(same, 1)
        finish(1)
        finish(2)
        self.assertNotEqual(continuation.snapshot("en7", "VIN", context), first)

    def test_scene_workflow_replaces_literal_only_when_enabled_for_vietnamese(self):
        import logging

        from manga_translator.config import Config
        from manga_translator.translators.gemini import GeminiTranslator
        from manga_translator.translators.gemini_hq import GeminiHighQualityTranslator
        from manga_translator.translators.openai import OpenAITranslator
        from manga_translator.translators.openai_hq import OpenAIHighQualityTranslator
        from manga_translator.utils import Context

        custom = {"glossary": {"Person": ["Sample Name"]}}
        for cls, method in (
            (GeminiTranslator, "_get_system_instruction"),
            (GeminiHighQualityTranslator, "_get_system_instruction"),
            (OpenAITranslator, "_get_system_prompt"),
            (OpenAIHighQualityTranslator, "_get_system_prompt"),
        ):
            translator = object.__new__(cls)
            translator.client = None
            translator.logger = logging.getLogger(__name__)
            build = getattr(translator, method)
            scene = Context(config=Config(translator={"mangat_scene_translation": True}))
            default_context = Context(config=Config())
            with self.subTest(translator=cls.__name__):
                baseline = build("JPN", "VIN", custom_prompt_json=custom)
                self.assertEqual(baseline, build("JPN", "VIN", custom_prompt_json=custom, ctx=default_context))
                self.assertIn("LITERAL STAGE", baseline)
                self.assertNotIn("UNDERSTAND THE SCENE", baseline)
                enabled = build("JPN", "VIN", custom_prompt_json=custom, ctx=scene)
                self.assertIn("UNDERSTAND THE SCENE", enabled)
                self.assertNotIn("LITERAL STAGE", enabled)
                self.assertIn("Sample Name", enabled)
                self.assertIn("ONE-TO-ONE MAPPING", enabled)
                self.assertEqual(build("JPN", "ENG"), build("JPN", "ENG", ctx=scene))


    def test_scene_retrieval_uses_other_works_and_reaches_the_prompt(self):
        import logging
        import sqlite3

        import numpy as np

        from manga_translator import mangat_rag
        from manga_translator.config import Config
        from manga_translator.translators.gemini_hq import GeminiHighQualityTranslator
        from manga_translator.utils import Context

        path = store.ROOT / "research.sqlite3"
        direction = np.zeros((1, 512), dtype="<f4")
        direction[0, 0] = 1
        with sqlite3.connect(path) as db:
            db.executescript("""
                CREATE TABLE vec_turn_map(vec_rowid, turn_id, work_id, language, pronoun_pair, tone);
                CREATE TABLE vec_turns_rowids(chunk_id, chunk_offset);
                CREATE TABLE vec_turns_vector_chunks00(vectors);
                CREATE TABLE dialogue_turns(turn_id, text, is_noise, char_len);
                INSERT INTO vec_turn_map VALUES
                    (1,'same','mangadex:work','vi','ta-ngươi','formal'),
                    (2,'other','other','vi','anh-em','casual_daily');
                INSERT INTO vec_turns_rowids VALUES (1,0), (1,1);
                INSERT INTO dialogue_turns VALUES
                    ('same','Không được lấy lời thoại cùng bộ.',0,34),
                    ('other','Hôm nay mình đi thật sớm nhé.',0,29);
            """)
            db.execute("INSERT INTO vec_turns_vector_chunks00 VALUES (?)", (direction.repeat(2, axis=0).tobytes(),))

        with patch.dict("os.environ", {"MANGAT_RAG_DB": str(path),
                                       "MANGAT_EMBEDDING_PROVIDER": "cloudflare",
                                       "CLOUDFLARE_ACCOUNT_ID": "a" * 32,
                                       "CLOUDFLARE_API_TOKEN": "fixture"}), \
             patch.object(mangat_rag, "_embed", return_value=direction) as embed:
            records = mangat_rag.style_examples("work", ["This is a source bubble long enough to retrieve examples."])
        embed.assert_called_once()
        self.assertEqual([r["evidence_id"] for r in records], ["2"])

        translator = object.__new__(GeminiHighQualityTranslator)
        translator.logger = logging.getLogger(__name__)
        cfg = Config(translator={"mangat_scene_translation": True,
                                 "mangat_rag_work": "work",
                                 "mangat_context": [{"kind": "external_style_example", "value": "old seed"}]})
        ctx = Context(config=cfg, mangat_rag_examples=records)
        prompt = translator._build_user_prompt_for_texts(["One"], ctx)
        self.assertIn("Hôm nay mình đi thật sớm nhé.", prompt)
        self.assertNotIn("old seed", prompt)
        self.assertNotIn("Không được lấy lời thoại cùng bộ.", prompt)
        self.assertIn("UNDERSTAND THE SCENE", translator._get_system_instruction("ENG", "VIN", ctx=ctx))
        ctx.mangat_rag_examples = []
        self.assertIn("old seed", translator._build_user_prompt_for_texts(["One"], ctx))

    def test_reader_worker_attaches_style_examples_to_the_translation_request(self):
        import asyncio
        import logging
        from unittest.mock import AsyncMock, Mock

        from manga_translator import mangat_rag
        from manga_translator.config import Config
        from manga_translator.manga_translator import MangaTranslator
        from manga_translator.translators import gemini_hq
        from manga_translator.utils import Context

        worker = object.__new__(MangaTranslator)
        worker.context_size = 2
        worker.all_page_translations = []
        worker._cancel_check_callback = None
        worker._build_prev_context = Mock(return_value="")
        translator = object.__new__(gemini_hq.GeminiHighQualityTranslator)
        translator.logger = logging.getLogger(__name__)
        translator.parse_args = Mock()
        translator.set_prev_context = Mock()

        async def translate(_source, _target, texts, ctx):
            request = translator._build_user_prompt_for_texts(texts, ctx)
            self.assertIn("Ví dụ giọng thoại", request)
            self.assertIn("Vietnamese dialogue continuity", request)
            return ["Đã dịch"]

        translator._translate = AsyncMock(side_effect=translate)
        config = Config(translator={"translator": "gemini_hq", "target_lang": "VIN",
                                    "mangat_scene_translation": True, "mangat_page_continuity": True,
                                    "mangat_rag_work": "work"})
        hints = [{"kind": "external_style_example", "value": "Ví dụ giọng thoại"}]
        with (patch.object(mangat_rag, "style_examples", return_value=hints) as retrieve,
              patch("manga_translator.manga_translator.get_configured_translator", return_value=translator)):
            translated = asyncio.run(worker._batch_translate_texts(
                ["Source bubble"], config, Context(from_lang="ENG"),
            ))
        self.assertEqual(translated, ["Đã dịch"])
        retrieve.assert_called_once_with("work", ["Source bubble"])

    def test_openai_compatible_embedding_uses_qwen_and_preserves_query_order(self):
        from manga_translator import mangat_rag

        connection = mangat_rag.EmbeddingConnection.from_env({
            "MANGAT_EMBEDDING_PROVIDER": "openai_compatible",
            "MANGAT_EMBEDDING_API_BASE": "https://example.test/v1/",
            "MANGAT_EMBEDDING_API_KEY": "embedding-fixture",
        })
        first = [2.0, 0.0] + [0.0] * 510 + [10.0]
        second = [0.0, 3.0] + [0.0] * 511
        body = {"data": [{"index": 1, "embedding": second}, {"index": 0, "embedding": first}]}
        response = Mock(status_code=200, **{"json.return_value": body})
        with patch.object(mangat_rag.requests, "post", return_value=response) as post:
            vectors = connection.embed(["first", "second"])
            self.assertEqual(vectors.shape, (2, 512))
            self.assertEqual(vectors[:, :2].tolist(), [[1.0, 0.0], [0.0, 1.0]])
            self.assertEqual(post.call_args.args, ("https://example.test/v1/embeddings",))
            self.assertEqual(post.call_args.kwargs["json"]["model"], mangat_rag.QWEN_MODEL)
            self.assertFalse(post.call_args.kwargs["allow_redirects"])
            body["data"][0]["index"] = 0
            with self.assertRaises(ValueError):
                connection.embed(["first", "second"])

    def test_embedding_presets_use_documented_routes_and_separate_keys(self):
        from manga_translator import mangat_rag

        routes = {
            "siliconflow": ("https://api.siliconflow.com/v1", mangat_rag.QWEN_MODEL),
            "ollama": ("http://127.0.0.1:11434/v1", "qwen3-embedding:0.6b-fp16"),
            "lm_studio": ("http://127.0.0.1:1234/v1", mangat_rag.QWEN_MODEL),
            "vllm": ("http://127.0.0.1:8000/v1", mangat_rag.QWEN_MODEL),
            "hugging_face_tei": ("http://127.0.0.1:8080/v1", "text-embeddings-inference"),
        }
        env = {
            "CLOUDFLARE_API_TOKEN": "cloudflare-fixture",
            "MANGAT_EMBEDDING_API_KEY": "custom-fixture",
        }
        response = Mock(status_code=200, **{
            "json.return_value": {"data": [{"index": 0, "embedding": [1.0] * 1024}]},
        })
        for provider, (base, model) in routes.items():
            with self.subTest(provider=provider), patch.object(mangat_rag.requests, "post", return_value=response) as post:
                env["MANGAT_EMBEDDING_PROVIDER"] = provider
                connection = mangat_rag.EmbeddingConnection.from_env(env)
                headers = {}
                if provider == "siliconflow":
                    self.assertFalse(connection.is_configured())
                    env["MANGAT_EMBEDDING_SILICONFLOW_API_KEY"] = "siliconflow-fixture"
                    connection = mangat_rag.EmbeddingConnection.from_env(env)
                    headers["Authorization"] = "Bearer siliconflow-fixture"
                self.assertEqual(connection.embed(["fixture"]).shape, (1, 512))
                post.assert_called_once_with(base + "/embeddings", headers=headers,
                                             json={"model": model, "input": ["fixture"], "encoding_format": "float"},
                                             timeout=8, allow_redirects=False)


if __name__ == "__main__":
    unittest.main()
