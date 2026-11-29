import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

import collect_1365_details as collector
import update_data


class DetailTests(unittest.TestCase):
    def test_uncollected_records_are_processed_before_stale_records(self):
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
            self.assertEqual([call.args[0] for call in fetch.call_args_list], ["1", "2"])

    def test_daily_limit_stops_collection_and_preserves_results(self):
        response = b"<OpenAPI_ServiceResponse><cmmMsgHeader><returnReasonCode>22</returnReasonCode></cmmMsgHeader></OpenAPI_ServiceResponse>"
        with patch.object(collector, "SERVICE_KEY", "key"), \
                patch("urllib.request.urlopen", return_value=io.BytesIO(response)):
            with self.assertRaises(collector.DailyLimitExceeded):
                collector.fetch_detail("1")
        http_error = urllib.error.HTTPError("https://example.invalid", 429, "limit", {}, None)
        with patch.object(collector, "SERVICE_KEY", "key"), \
                patch("urllib.request.urlopen", side_effect=http_error) as request:
            with self.assertRaises(collector.DailyLimitExceeded):
                collector.fetch_detail("1")
            self.assertEqual(request.call_count, 1)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            listings, cache = root / "data.json", root / "cache.json"
            listings.write_text(json.dumps({"items": [
                {"progrmRegistNo": "1"}, {"progrmRegistNo": "2"}, {"progrmRegistNo": "3"}
            ]}), encoding="utf-8")
            with patch.object(collector, "ROOT", root), \
                    patch.object(update_data, "__file__", str(root / "update_data.py")), \
                    patch.object(collector, "fetch_detail", side_effect=[
                        {"progrmRegistNo": "1", "progrmCn": "saved"},
                        collector.DailyLimitExceeded("limit")
                    ]) as fetch:
                self.assertEqual(collector.collect(listings, cache, 3, 7, 0), 1)
            self.assertEqual(fetch.call_count, 2)
            self.assertIn("1", json.loads(cache.read_text(encoding="utf-8")))
            self.assertEqual(json.loads(listings.read_text(encoding="utf-8"))["items"][0]["progrmCn"], "saved")
            self.assertTrue((root / "data.js").exists())

    def test_main_reports_collection_failure(self):
        with patch.object(collector, "SERVICE_KEY", "key"), \
                patch.object(collector, "collect", return_value=1), \
                patch("sys.argv", ["collect_1365_details.py"]):
            self.assertEqual(collector.main(), 1)

    def test_empty_and_mismatched_responses_are_rejected(self):
        for item in ("", "<item><progrmRegistNo>other</progrmRegistNo></item>"):
            response = ("<response><header><resultCode>00</resultCode></header>"
                        f"<body><items>{item}</items></body></response>").encode()
            with self.subTest(item=item), patch.object(collector, "SERVICE_KEY", "key"), \
                    patch("urllib.request.urlopen", return_value=io.BytesIO(response)):
                with self.assertRaises(RuntimeError):
                    collector.fetch_detail("123")

    def test_cache_save_retries_temporary_windows_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cache.json"
            real_replace = collector.os.replace
            attempts = []
            def retry_replace(source, destination):
                attempts.append(1)
                if len(attempts) == 1:
                    raise PermissionError()
                return real_replace(source, destination)
            with patch.object(collector.os, "replace", side_effect=retry_replace), \
                    patch.object(collector.time, "sleep"):
                collector.save_cache(path, {"1": {"detail": {}}})
            self.assertTrue(path.exists())
            self.assertEqual(len(attempts), 2)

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
