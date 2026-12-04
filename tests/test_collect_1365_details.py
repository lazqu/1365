import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from collectors import collect_1365_details as collector
from collectors import update_data
from collectors.collection_summary import write_summary


class DetailTests(unittest.TestCase):
    def test_listing_and_detail_retry_share_request_budget(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.dict("os.environ", {"RUNNER_TEMP": directory, "V1365_HTTP_REQUEST_BUDGET": "2"}), \
                patch.object(update_data, "SERVICE_KEY", "test"), \
                patch.object(collector, "SERVICE_KEY", "test"), \
                patch("urllib.request.urlopen", side_effect=[
                    io.BytesIO(b"<response><header><resultCode>00</resultCode></header>"
                               b"<body><totalCount>0</totalCount><items/></body></response>"),
                    urllib.error.URLError("timeout"),
                ]) as urlopen, patch("time.sleep"):
            update_data.fetch_page()
            with self.assertRaisesRegex(collector.RequestBudgetExhausted, "예산 소진") as exhausted:
                collector.fetch_detail("1")
            self.assertTrue(exhausted.exception.retry_blocked)
            self.assertEqual(urlopen.call_count, 2)
            stop = Path(directory) / "volunteer-1365-stop-counters.json"
            self.assertIn("예산 소진", json.loads(stop.read_text(encoding="utf-8"))["reason"])

    def test_local_budget_stop_does_not_count_unsent_detail_as_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            listings, cache = root / "data.json", root / "cache.json"
            listings.write_text(json.dumps({"items": [{"progrmRegistNo": "1"},
                                                       {"progrmRegistNo": "2"}]}), encoding="utf-8")
            response = (b"<response><header><resultCode>00</resultCode></header><body><items>"
                        b"<item><progrmRegistNo>1</progrmRegistNo></item></items></body></response>")
            with patch.dict("os.environ", {"RUNNER_TEMP": directory, "V1365_HTTP_REQUEST_BUDGET": "1"}), \
                    patch.object(collector, "SERVICE_KEY", "test"), \
                    patch("urllib.request.urlopen", return_value=io.BytesIO(response)) as urlopen:
                self.assertEqual(collector.collect(listings, cache, 2, 7, 0), 0)
            self.assertEqual(urlopen.call_count, 1)
            counters = json.loads((root / "volunteer-1365-counters.json").read_text(encoding="utf-8"))
            self.assertEqual((counters["attempted"], counters["succeeded"], counters["failed"]), (1, 1, 0))
            self.assertEqual(counters["new_remaining"], 1)

    def test_summary_reports_actual_results_after_quota_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            listings, cache, summary = root / "data.json", root / "cache.json", root / "summary.md"
            listings.write_text(json.dumps({"items": [{"progrmRegistNo": "1"},
                                                       {"progrmRegistNo": "2"}]}), encoding="utf-8")
            with patch.dict("os.environ", {"RUNNER_TEMP": directory, "GITHUB_STEP_SUMMARY": str(summary)}), \
                    patch.object(collector, "fetch_detail", side_effect=[
                        {"progrmRegistNo": "1"}, collector.DailyLimitExceeded("limit")]):
                self.assertEqual(collector.collect(listings, cache, 2, 7, 0), 1)
                write_summary("1365", listings, cache, "failure")
            report = summary.read_text(encoding="utf-8")
            for row in ("| 목록 전체 | 2 |", "| 상세 수집 완료 | 1 |", "| 상세 미수집 | 1 |",
                        "| 신규 미수집 남은 건수 | 1 |", "| 재확인 대기 남은 건수 | 0 |",
                        "| 상세 시도 | 2 |", "| 상세 성공 | 1 |", "| 상세 실패 | 1 |"):
                self.assertIn(row, report)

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
            (root / "data").mkdir()
            listings, cache = root / "data" / "1365.json", root / "cache.json"
            listings.write_text(json.dumps({"items": [
                {"progrmRegistNo": "1"}, {"progrmRegistNo": "2"}, {"progrmRegistNo": "3"}
            ]}), encoding="utf-8")
            with patch.object(collector, "ROOT", root), \
                    patch.object(update_data, "ROOT", root), \
                    patch.object(collector, "fetch_detail", side_effect=[
                        {"progrmRegistNo": "1", "progrmCn": "saved"},
                        collector.DailyLimitExceeded("limit")
                    ]) as fetch:
                self.assertEqual(collector.collect(listings, cache, 3, 7, 0), 1)
            self.assertEqual(fetch.call_count, 2)
            self.assertIn("1", json.loads(cache.read_text(encoding="utf-8")))
            self.assertEqual(json.loads(listings.read_text(encoding="utf-8"))["items"][0]["progrmCn"], "saved")
            self.assertTrue((root / "data" / "1365.js").exists())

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
                {"progrmRegistNo": "1", "progrmSttusSe": "2"}, {"progrmRegistNo": "2"}
            ]}), encoding="utf-8")
            cache.write_text(json.dumps({"1": {"listingChanged": True, "detail": {"progrmCn": "old"}}}), encoding="utf-8")
            with patch.object(collector, "fetch_detail", side_effect=RuntimeError("failure")):
                self.assertEqual(collector.collect(listings, cache, 2, 7, 0), 2)
            saved = json.loads(cache.read_text(encoding="utf-8"))
            self.assertEqual(saved["1"]["detail"]["progrmCn"], "old")
            self.assertIn("attemptedAt", saved["2"])

    def test_priorities_and_web_content_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            listings, cache = root / "list.json", root / "cache.json"
            listings.write_text(json.dumps({"items": [
                {"progrmRegistNo": "1", "progrmSttusSe": "2"},
                {"progrmRegistNo": "2"}, {"progrmRegistNo": "3"},
                {"progrmRegistNo": "4", "progrmSttusSe": "2"}]}), encoding="utf-8")
            cache.write_text(json.dumps({
                "1": {"source": "web", "listingChanged": True, "detail": {"progrmCn": "old"}},
                "2": {"source": "web", "detail": {"progrmCn": "web text"}},
                "4": {"source": "api", "detail": {"progrmCn": "current"}}}), encoding="utf-8")
            with patch.object(collector, "fetch_detail", side_effect=lambda n: {"progrmRegistNo": n, "progrmCn": ""}) as fetch:
                collector.collect(listings, cache, 4, 7, 0)
            self.assertEqual([c.args[0] for c in fetch.call_args_list], ["3", "1"])
            saved = json.loads(cache.read_text(encoding="utf-8"))
            self.assertEqual(saved["2"]["detail"]["progrmCn"], "web text")
            self.assertNotIn("listingChanged", saved["1"])

    def test_listing_change_tracking_initializes_then_detects(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory) / "cache.json"
            cache.write_text(json.dumps({"1": {"detail": {"progrmCn": "x"}}}), encoding="utf-8")
            first = [{"progrmRegistNo": "1", "progrmSj": "before"}]
            update_data.track_listing_changes(first, str(cache))
            self.assertNotIn("listingChanged", json.loads(cache.read_text(encoding="utf-8"))["1"])
            update_data.track_listing_changes([{"progrmRegistNo": "1", "progrmSj": "after"}], str(cache))
            self.assertTrue(json.loads(cache.read_text(encoding="utf-8"))["1"]["listingChanged"])

    def test_http_request_counter_includes_retries(self):
        response = (b"<response><header><resultCode>00</resultCode></header>"
                    b"<body><items><item><progrmRegistNo>1</progrmRegistNo></item></items></body></response>")
        with tempfile.TemporaryDirectory() as directory, \
                patch.dict("os.environ", {"RUNNER_TEMP": directory}), \
                patch.object(collector, "SERVICE_KEY", "key"), \
                patch.object(collector.time, "sleep"), \
                patch("urllib.request.urlopen", side_effect=[urllib.error.URLError("timeout"), io.BytesIO(response)]):
            collector.fetch_detail("1")
            counters = json.loads((Path(directory) / "volunteer-1365-detail-http-counters.json").read_text(encoding="utf-8"))
            self.assertEqual(counters["requests"], 2)

    def test_successful_detail_is_published_and_reused_on_next_list(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "data").mkdir()
            listings = root / "data" / "1365.json"
            cache = root / "data" / "1365-details.json"
            listings.write_text(json.dumps({"items": [{"progrmRegistNo": "1", "progrmSj": "list"}]}), encoding="utf-8")
            detail = {"progrmRegistNo": "1", "progrmSj": "detail", "progrmCn": "content"}
            with patch.object(collector, "ROOT", root), \
                    patch.object(update_data, "ROOT", root), \
                    patch.object(collector, "fetch_detail", return_value=detail):
                self.assertEqual(collector.collect(listings, cache, 1, 7, 0), 0)
                published = json.loads(listings.read_text(encoding="utf-8"))
                self.assertEqual(published["items"][0]["progrmCn"], "content")
                self.assertTrue((root / "data" / "1365.js").read_text(encoding="utf-8").startswith("window.STATIC_1365_DATA = "))
                fresh = {"items": [{"progrmRegistNo": "1", "progrmSj": "new list"}]}
                update_data.merge_cached_details(fresh)
                self.assertEqual(fresh["items"][0]["progrmSj"], "new list")
                self.assertEqual(fresh["items"][0]["progrmCn"], "content")


if __name__ == "__main__":
    unittest.main()
