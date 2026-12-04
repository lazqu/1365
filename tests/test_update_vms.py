import json
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from collectors import update_vms
from collectors.collection_summary import write_summary


class VmsCollectionTests(unittest.TestCase):
    def test_request_counts_retries_separately_by_endpoint(self):
        with patch.dict("os.environ", {"RUNNER_TEMP": self.directory.name}), \
                patch.object(update_vms.time, "sleep"), \
                patch.object(update_vms.urllib.request, "urlopen", side_effect=[
                    OSError("retry"), io.BytesIO(b"ok"), io.BytesIO(b"detail")]):
            update_vms.request_counters.clear()
            self.assertEqual(update_vms.request(update_vms.API_URL), b"ok")
            self.assertEqual(update_vms.request(update_vms.DETAIL_URL + "1"), b"detail")
        self.assertEqual(update_vms.request_counters["api_requests"], 2)
        self.assertEqual(update_vms.request_counters["detail_requests"], 1)

    def test_summary_reports_collection_and_request_counts_on_partial_failure(self):
        output = Path(self.directory.name) / "report.md"
        pages = lambda *args: ([{"seq": "1"}, {"seq": "2"}], 2) if args[1] == "0101" else ([], 0)
        with patch.dict("os.environ", {"RUNNER_TEMP": self.directory.name, "GITHUB_STEP_SUMMARY": str(output)}), \
                patch("sys.argv", self.args), patch.object(update_vms, "get_page", side_effect=pages), \
                patch.object(update_vms, "get_schedule", side_effect=RuntimeError("failure")):
            self.assertEqual(update_vms.main(), 1)
            write_summary("vms", self.output, status="failure")
        report = output.read_text(encoding="utf-8")
        for row in ("| 목록 전체 | 2 |", "| 상세 미수집 | 2 |", "| 상세 시도 | 1 |",
                    "| 상세 성공 | 0 |", "| 상세 실패 | 1 |", "| 목록 API 요청 | 0 |"):
            self.assertIn(row, report)

    def test_save_retries_transient_permission_error(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "vms-data.json"
            original_replace = update_vms.os.replace
            attempts = []

            def locked_once(source, target):
                attempts.append(target)
                if len(attempts) == 1:
                    raise PermissionError("temporarily locked")
                original_replace(source, target)

            with patch.object(update_vms.os, "replace", side_effect=locked_once), \
                    patch.object(update_vms.time, "sleep") as sleep:
                update_vms.save_json(path, {"items": [{"seq": "1"}]})
            self.assertEqual(len(attempts), 3)
            sleep.assert_called_once_with(0.2)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["items"][0]["seq"], "1")
            self.assertTrue(path.with_suffix(".js").exists())

    def test_save_gives_up_after_persistent_lock_without_losing_previous_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "vms-data.json"
            old = {"items": [{"seq": "1"}]}
            update_vms.save_json(path, old)
            with patch.object(update_vms.os, "replace", side_effect=PermissionError("locked")) as replace, \
                    patch.object(update_vms.time, "sleep"):
                with self.assertRaises(PermissionError):
                    update_vms.save_json(path, {"items": [{"seq": "2"}]})
            self.assertEqual(replace.call_count, 5)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), old)
            self.assertEqual(sorted(p.name for p in Path(directory).iterdir()), ["vms-data.js", "vms-data.json"])

    def test_json_and_script_contain_same_data_and_recover_after_interruption(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "vms-data.json"
            old = {"items": [{"seq": "1"}]}
            new = {"items": [{"seq": "2", "title": "봉사"}]}
            update_vms.save_json(path, old)
            original_replace = update_vms.os.replace
            calls = []

            def interrupted_replace(source, target):
                calls.append(target)
                if len(calls) == 2:
                    raise OSError("interrupted")
                original_replace(source, target)

            with patch.object(update_vms.os, "replace", side_effect=interrupted_replace):
                with self.assertRaises(OSError):
                    update_vms.save_json(path, new)
            recovered = json.loads(path.read_text(encoding="utf-8"))
            update_vms.save_json(path, recovered)
            script = path.with_suffix(".js").read_text(encoding="utf-8")
            self.assertEqual(json.loads(script.removeprefix("window.STATIC_VMS_DATA = ").removesuffix(";\n")), recovered)
            self.assertEqual(recovered, new)
            self.assertEqual(sorted(p.name for p in Path(directory).iterdir()), ["vms-data.js", "vms-data.json"])

    def test_detail_extracts_plain_text_from_content_container(self):
        html = '''<table><tr><th>활동기간</th><td>2026-12-28 ~ 2026-12-30</td></tr>
        <tr><th>모집기간</th><td>2026-11-01 ~ 2026-12-20</td></tr>
        <tr><th>봉사지역</th><td><span>[전남광주] 전남광주통합특별시 해남군</span></td></tr></table>
        <div class="board-content"><p>봉사 &amp; 활동<br>안내</p><div>추가</div>
        <script>unwanted()</script></div><div>참여자 정보</div>'''
        with patch.object(update_vms, "request", return_value=html.encode()):
            result = update_vms.get_schedule("123")
        self.assertEqual(result["description"], "봉사 & 활동\n안내추가")
        self.assertEqual(result["activityEnd"], "2026-12-30")
        self.assertEqual(result["detailRegion"], "[전남광주] 전남광주통합특별시 해남군")

    def test_detail_region_is_optional(self):
        html = '''<table><tr><th>활동기간</th><td>2026-12-28 ~ 2026-12-30</td></tr>
        <tr><th>모집기간</th><td>2026-11-01 ~ 2026-12-20</td></tr></table>
        <div class="board-content">봉사 안내</div>'''
        with patch.object(update_vms, "request", return_value=html.encode()):
            result = update_vms.get_schedule("123")
        self.assertEqual(result["detailRegion"], "")

    def test_missing_dates_preserve_other_schedule_and_description(self):
        html = '''<table><tr><th>활동기간</th><td>2026-12-28 ~ 2026-12-30</td></tr>
        <tr><th>모집기간</th><td> ~ </td></tr></table>
        <div class="board-content">봉사 안내</div>'''
        with patch.object(update_vms, "request", return_value=html.encode()):
            result = update_vms.get_schedule("123")
        self.assertEqual(result["activityStart"], "2026-12-28")
        self.assertEqual(result["recruitmentStart"], "")
        self.assertEqual(result["recruitmentEnd"], "")
        self.assertEqual(result["description"], "봉사 안내")

    def test_one_missing_date_is_not_assigned_to_wrong_boundary(self):
        html = '''<table><tr><th>활동기간</th><td> ~ 2026-12-30</td></tr>
        <tr><th>모집기간</th><td>2026-11-01 ~ </td></tr></table>
        <div class="board-content">봉사 안내</div>'''
        with patch.object(update_vms, "request", return_value=html.encode()):
            result = update_vms.get_schedule("123")
        self.assertEqual(result["activityStart"], "")
        self.assertEqual(result["activityEnd"], "2026-12-30")
        self.assertEqual(result["recruitmentStart"], "2026-11-01")
        self.assertEqual(result["recruitmentEnd"], "")

    def test_invalid_date_preserves_valid_dates_description_and_original_period(self):
        html = '''<table><tr><th>활동기간</th><td>2026-06-1_ ~ 2027-05-31</td></tr>
        <tr><th>모집기간</th><td>2026-06-01 ~ 2027-05-30</td></tr></table>
        <div class="board-content">봉사 안내</div>'''
        with patch.object(update_vms, "request", return_value=html.encode()):
            result = update_vms.get_schedule("479724")
        self.assertEqual(result["activityStart"], "")
        self.assertEqual(result["activityEnd"], "2027-05-31")
        self.assertEqual(result["activityPeriodRaw"], "2026-06-1_ ~ 2027-05-31")
        self.assertEqual(result["recruitmentStart"], "2026-06-01")
        self.assertEqual(result["description"], "봉사 안내")

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.output = Path(self.directory.name) / "data.json"
        self.args = ["update_vms.py", "--areas", "0101,0102", "--start", "2025-01-01",
                     "--end", "2030-12-31", "--detail-limit", "1", "--delay", "0",
                     "--output", str(self.output)]
        self.env = patch.dict("os.environ", {"VMS_SERVICE_KEY": "test-key"})
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_failed_region_preserves_existing_output(self):
        original = '{"items":[{"seq":"99"}]}'
        self.output.write_text(original, encoding="utf-8")
        responses = [([{"seq": "1"}], 1), RuntimeError("failure")]
        with patch("sys.argv", self.args), patch.object(update_vms, "get_page", side_effect=responses):
            with self.assertRaises(RuntimeError):
                update_vms.main()
        self.assertEqual(self.output.read_text(encoding="utf-8"), original)

    def test_failed_detail_preserves_prior_schedule_and_resumes(self):
        old = {"items": [{"seq": "1", "activityStart": "2026-12-28",
                          "activityEnd": "2026-12-29", "detailCheckedAt": "2020-01-01T00:00:00+09:00"}]}
        self.output.write_text(json.dumps(old), encoding="utf-8")
        pages = lambda *args: ([{"seq": "1"}, {"seq": "2"}], 2) if args[1] == "0101" else ([], 0)
        schedule = {"activityStart": "2026-12-28", "activityEnd": "2026-12-29",
                    "detailCheckedAt": "2026-11-29T12:00:00+09:00"}
        with patch("sys.argv", self.args), patch.object(update_vms, "get_page", side_effect=pages), \
                patch.object(update_vms, "get_schedule", side_effect=RuntimeError("failure")):
            update_vms.main()
        failed = json.loads(self.output.read_text(encoding="utf-8"))
        self.assertEqual(failed["items"][0]["activityStart"], "2026-12-28")
        with patch("sys.argv", self.args), patch.object(update_vms, "get_page", side_effect=pages), \
                patch.object(update_vms, "get_schedule", return_value=schedule) as detail:
            update_vms.main()
        detail.assert_called_once_with("2")
        resumed = json.loads(self.output.read_text(encoding="utf-8"))
        self.assertEqual(resumed["items"][1]["activityStart"], "2026-12-28")

    def test_list_only_preserves_details_without_web_requests(self):
        detail = {"seq": "1", "description": "old", "activityStart": "2026-12-28",
                  "detailCheckedAt": "2026-11-29T12:00:00+09:00"}
        self.output.write_text(json.dumps({"items": [detail]}), encoding="utf-8")
        args = self.args.copy()
        args[args.index("--detail-limit") + 1] = "0"
        pages = [([{"seq": "1", "title": "new title"}, {"seq": "2"}], 2), ([], 0)]
        with patch("sys.argv", args), patch.object(update_vms, "get_page", side_effect=pages), \
                patch.object(update_vms, "get_schedule") as fetch:
            self.assertEqual(update_vms.main(), 0)
        fetch.assert_not_called()
        saved = json.loads(self.output.read_text(encoding="utf-8"))
        self.assertEqual(saved["items"][0]["title"], "new title")
        self.assertEqual({key: saved["items"][0][key] for key in detail}, detail)
        self.assertNotIn("detailCheckedAt", saved["items"][1])

    def test_list_refresh_preserves_confirmed_categories_and_maps_new_items_offline(self):
        life_support = "생활지원(식사,목욕,세탁,간병,이미용 등)"
        old = {
            "items": [
                {"seq": seq, "actTypeName": life_support,
                 "activityMajorCode": "02", "activityMajorSource": "official"}
                for seq in ("1", "2")
            ]
        }
        records = [
            {"seq": "1", "actTypeName": life_support},
            {"seq": "2", "actTypeName": "업무보조"},
            {"seq": "3", "actTypeName": "환경보호(동식물보호,쓰레기분리수거 등)"},
            {"seq": "4", "actTypeName": life_support},
            {"seq": "5", "actTypeName": "미분류 활동"},
        ]
        with patch.object(update_vms, "get_page", return_value=(records, len(records))), \
                patch.object(update_vms, "get_schedule") as fetch:
            output = update_vms.collect_listings(["0101"], "2000-01-01", "2099-12-31", old)
        fetch.assert_not_called()
        self.assertEqual(output["activityCategories"]["bySubcategory"][life_support], ["01", "02"])
        self.assertEqual(
            [(item["actTypeName"], item.get("activityMajorCode"), item.get("activityMajorSource"))
             for item in output["items"]],
            [(records[0]["actTypeName"], "02", "official"),
             (records[1]["actTypeName"], "01", "mapping"),
             (records[2]["actTypeName"], "04", "mapping"),
             (records[3]["actTypeName"], None, None),
             (records[4]["actTypeName"], None, None)],
        )

    def test_failed_new_detail_does_not_block_next_new_record(self):
        pages = lambda *args: ([{"seq": "1"}, {"seq": "2"}], 2) if args[1] == "0101" else ([], 0)
        with patch("sys.argv", self.args), patch.object(update_vms, "get_page", side_effect=pages), \
                patch.object(update_vms, "get_schedule", side_effect=RuntimeError("failure")) as detail:
            self.assertEqual(update_vms.main(), 1)
            detail.assert_called_once_with("1")
        with patch("sys.argv", self.args), patch.object(update_vms, "get_page", side_effect=pages), \
                patch.object(update_vms, "get_schedule", return_value={"detailCheckedAt": "2026-11-29T12:00:00+09:00"}) as detail:
            self.assertEqual(update_vms.main(), 0)
            detail.assert_called_once_with("2")


if __name__ == "__main__":
    unittest.main()
