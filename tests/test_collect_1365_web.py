import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from collectors import collect_1365_web as web
from collectors import merge_1365_web
from collectors import update_data
from collectors.collection_summary import write_summary


class Response(io.BytesIO):
    url = "https://www.1365.go.kr/vols/P9210/partcptn/timeCptn.do"


class WebDetailTests(unittest.TestCase):
    def test_merge_uses_latest_api_and_current_listing(self):
        listing = {"items": [{"progrmRegistNo": "1"}, {"progrmRegistNo": "2"}, {"progrmRegistNo": "3"}]}
        cache = {"1": {"source": "api", "detail": {"progrmCn": "current API"}}}
        staged = {
            "1": {"source": "web", "detail": {"progrmRegistNo": "1", "progrmCn": "old web"}},
            "2": {"source": "web", "detail": {"progrmRegistNo": "2", "progrmCn": "new web"}},
            "3": {"source": "web", "detail": {"progrmRegistNo": "wrong", "progrmCn": "bad"}},
            "4": {"source": "web", "detail": {"progrmRegistNo": "4", "progrmCn": "missing listing"}}}
        self.assertEqual(merge_1365_web.merge(listing, cache, staged), 1)
        self.assertEqual(cache["1"]["detail"]["progrmCn"], "current API")
        self.assertEqual(listing["items"][1]["progrmCn"], "new web")
        self.assertNotIn("3", cache)
        self.assertNotIn("4", cache)

    def test_recovers_journal_without_overwriting_existing_api_detail(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            listing, cache = root / "list.json", root / "cache.json"
            listing.write_text(json.dumps({"items": [{"progrmRegistNo": "1"}, {"progrmRegistNo": "2"}]}), encoding="utf-8")
            cache.write_text(json.dumps({"1": {"source": "api", "detail": {"progrmCn": "api"}}}), encoding="utf-8")
            journal = cache.with_name(cache.name + ".web-journal")
            journal.write_text(json.dumps({"number": "2", "entry": {"source": "web", "detail": {"progrmCn": "saved"}}}) + "\n", encoding="utf-8")
            with patch.object(web, "fetch_web_detail") as fetch:
                self.assertEqual(web.collect(listing, cache, 10, 0, workers=2), 0)
                fetch.assert_not_called()
            saved = json.loads(cache.read_text(encoding="utf-8"))
            self.assertEqual(saved["1"]["detail"]["progrmCn"], "api")
            self.assertEqual(saved["2"]["detail"]["progrmCn"], "saved")
            self.assertFalse(journal.exists())

    def test_rate_limit_stops_before_remaining_requests(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            listing, cache = root / "list.json", root / "cache.json"
            listing.write_text(json.dumps({"items": [{"progrmRegistNo": str(i)} for i in range(10)]}), encoding="utf-8")
            with patch.object(web, "fetch_web_detail", side_effect=web.WebRateLimited("429")) as fetch:
                self.assertEqual(web.collect(listing, cache, 10, 0, workers=1), 1)
                self.assertEqual(fetch.call_count, 1)
            self.assertTrue(json.loads(cache.read_text(encoding="utf-8"))["0"].get("webAttemptedAt"))

    def test_saved_listing_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "1365.json"
            self.assertFalse(web.valid_listing(path))
            for content in ('{', '{}', '{"items": {}}', '[]'):
                path.write_text(content, encoding="utf-8")
                self.assertFalse(web.valid_listing(path))
            path.write_text('{"items": []}', encoding="utf-8")
            self.assertTrue(web.valid_listing(path))

    def test_extracts_only_matching_public_detail(self):
        page = ('<input name="progrmRegistNo" value="123">'
                '<div class="board_body"><div class="bb_txt"><pre>봉사<br>안내</pre></div></div>')
        with patch("urllib.request.urlopen", return_value=Response(page.encode())):
            self.assertEqual(web.fetch_web_detail("123")["progrmCn"], "봉사\n안내")
        for page in ('<script>alert("closed")</script>',
                     '<input name="progrmRegistNo" value="999"><div class="bb_txt"><pre>내용</pre></div>',
                     '<input name="progrmRegistNo" value="123"><div class="bb_txt"><pre></pre></div>'):
            with self.subTest(page=page), patch("urllib.request.urlopen", return_value=Response(page.encode())):
                with self.assertRaises(RuntimeError):
                    web.fetch_web_detail("123")

    def test_only_missing_details_are_collected_and_resume(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "data").mkdir()
            listing, cache = root / "data/1365.json", root / "data/1365-details.json"
            listing.write_text(json.dumps({"items": [{"progrmRegistNo": "1", "progrmSj": "title"},
                                                    {"progrmRegistNo": "2"}, {"progrmRegistNo": "3"}]}), encoding="utf-8")
            cache.write_text(json.dumps({"1": {"checkedAt": "2020-01-01T00:00:00+00:00",
                                               "detail": {"progrmCn": "old"}}}), encoding="utf-8")
            with patch.object(web, "ROOT", root), patch.object(update_data, "ROOT", root), \
                    patch.object(web, "fetch_web_detail", side_effect=[{"progrmRegistNo": "2", "progrmCn": "web"}, RuntimeError("closed")]) as fetch:
                self.assertEqual(web.collect(listing, cache, 10, 0), 1)
            self.assertEqual([c.args[0] for c in fetch.call_args_list], ["2", "3"])
            saved = json.loads(cache.read_text(encoding="utf-8"))
            self.assertEqual(saved["1"]["detail"]["progrmCn"], "old")
            self.assertEqual(saved["2"]["source"], "web")
            self.assertIn("webAttemptedAt", saved["3"])
            published = json.loads(listing.read_text(encoding="utf-8"))
            self.assertEqual(published["items"][1]["progrmCn"], "web")
            self.assertEqual(published["items"][0]["progrmSj"], "title")
            with patch.object(web, "ROOT", root), patch.object(update_data, "ROOT", root), \
                    patch.object(web, "fetch_web_detail", return_value={"progrmRegistNo": "3", "progrmCn": "later"}) as fetch:
                self.assertEqual(web.collect(listing, cache, 10, 0), 0)
            self.assertEqual([c.args[0] for c in fetch.call_args_list], ["3"])

    def test_summary_accounts_for_web_backfill(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            listing, cache, summary = root / "list.json", root / "cache.json", root / "summary.md"
            listing.write_text(json.dumps({"items": [{"progrmRegistNo": "1"}, {"progrmRegistNo": "2"}]}), encoding="utf-8")
            cache.write_text(json.dumps({"1": {"detail": {"progrmCn": "legacy"}},
                                         "2": {"source": "web", "detail": {"progrmCn": "web"}}}), encoding="utf-8")
            with patch.dict(os.environ, {"RUNNER_TEMP": directory, "GITHUB_STEP_SUMMARY": str(summary)}):
                web.save_counters("1365", {"new_remaining": 1})
                web.save_counters("1365-web", {"web_succeeded": 1})
                write_summary("1365", listing, cache, "skipped", "failure", "success")
            result = summary.read_text(encoding="utf-8")
            for row in ("| 목록 API 결과 | failure |", "| 웹 보완 결과 | success |", "| API 상세 보유 | 0 |", "| 출처 미표기 상세 보유 | 1 |", "| 웹 본문 보유 | 1 |", "| 신규 미수집 남은 건수 | 0 |", "| 웹 상세 성공 | 1 |"):
                self.assertIn(row, result)


if __name__ == "__main__":
    unittest.main()
