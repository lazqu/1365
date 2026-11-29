import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import collect_1365_details as collector
import update_data


class DetailTests(unittest.TestCase):
    def test_new_and_stale_records_both_make_progress(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            listings = root / "list.json"
            cache = root / "cache.json"
            listings.write_text(json.dumps({"items": [
                {"progrmRegistNo": "1"}, {"progrmRegistNo": "2"}, {"progrmRegistNo": "3"}
            ]}), encoding="utf-8")
            cache.write_text(json.dumps({"3": {"checkedAt": "2020-01-01T00:00:00+00:00",
                                                      "detail": {"progrmCn": "old"}}}), encoding="utf-8")
            with patch.object(collector, "fetch_detail", side_effect=lambda number: {"progrmRegistNo": number}) as fetch:
                collector.collect(listings, cache, 2, 7, 0)
            self.assertEqual([call.args[0] for call in fetch.call_args_list], ["1", "3"])

    def test_empty_and_mismatched_responses_are_rejected(self):
        for item in ("", "<item><progrmRegistNo>other</progrmRegistNo></item>"):
            response = ("<response><header><resultCode>00</resultCode></header>"
                        f"<body><items>{item}</items></body></response>").encode()
            with self.subTest(item=item), patch.object(collector, "SERVICE_KEY", "key"), \
                    patch("urllib.request.urlopen", return_value=io.BytesIO(response)):
                with self.assertRaises(RuntimeError):
                    collector.fetch_detail("123")

    def test_resume_preserves_previous_detail_on_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            listings = root / "list.json"
            cache = root / "cache.json"
            listings.write_text(json.dumps({"items": [
                {"progrmRegistNo": "1"}, {"progrmRegistNo": "2"}
            ]}), encoding="utf-8")
            cache.write_text(json.dumps({"1": {"detail": {"progrmCn": "old"}}}), encoding="utf-8")
            with patch.object(collector, "fetch_detail", side_effect=RuntimeError("failure")):
                self.assertEqual(collector.collect(listings, cache, 2, 7, 0), 2)
            saved = json.loads(cache.read_text(encoding="utf-8"))
            self.assertEqual(saved["1"]["detail"]["progrmCn"], "old")
            self.assertIn("attemptedAt", saved["2"])

    def test_successful_detail_is_published_and_reused_on_next_list(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            listings = root / "data.json"
            cache = root / "1365-details.json"
            listings.write_text(json.dumps({"items": [{"progrmRegistNo": "1", "progrmSj": "list"}]}), encoding="utf-8")
            detail = {"progrmRegistNo": "1", "progrmSj": "detail", "progrmCn": "content"}
            with patch.object(collector, "ROOT", root), \
                    patch.object(update_data, "__file__", str(root / "update_data.py")), \
                    patch.object(collector, "fetch_detail", return_value=detail):
                self.assertEqual(collector.collect(listings, cache, 1, 7, 0), 0)
                published = json.loads(listings.read_text(encoding="utf-8"))
                self.assertEqual(published["items"][0]["progrmCn"], "content")
                self.assertTrue((root / "data.js").read_text(encoding="utf-8").startswith("window.STATIC_1365_DATA = "))
                fresh = {"items": [{"progrmRegistNo": "1", "progrmSj": "new list"}]}
                update_data.merge_cached_details(fresh)
                self.assertEqual(fresh["items"][0]["progrmSj"], "new list")
                self.assertEqual(fresh["items"][0]["progrmCn"], "content")


if __name__ == "__main__":
    unittest.main()
