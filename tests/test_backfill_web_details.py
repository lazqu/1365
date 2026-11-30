import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from collectors import backfill_web_details as backfill


class BackfillTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.data = root / "data"
        self.data.mkdir()
        for target, value in ((backfill, self.data), (backfill.update_data, root)):
            attribute = "DATA" if target is backfill else "ROOT"
            mocked = patch.object(target, attribute, value)
            mocked.start()
            self.addCleanup(mocked.stop)
        for target in ("collectors.backfill_web_details.time.sleep", "collectors.backfill_web_details.update_data.fetch_page",
                       "collectors.backfill_web_details.update_vms.get_page"):
            mocked = patch(target)
            self.addCleanup(mocked.stop)
            started = mocked.start()
            if target.endswith("fetch_page"):
                self.list_1365 = started
            if target.endswith("get_page"):
                self.list_vms = started

    def write(self, name, data):
        (self.data / name).write_text(json.dumps(data), encoding="utf-8")

    def read(self, name):
        return json.loads((self.data / name).read_text(encoding="utf-8"))

    def test_fill_uses_saved_lists_without_api_calls_or_default_cap(self):
        self.write("1365.json", {"updatedAt": "old-list", "items": [
            {"progrmRegistNo": str(number)} for number in range(1, 103)
        ]})
        self.write("1365-details.json", {"1": {"detail": {"progrmCn": "old body"}}})
        self.write("vms.json", {"updatedAt": "old-vms", "items": [
            {"seq": "1", "detailCheckedAt": "old", "description": "old body"}, {"seq": "2"}
        ]})
        with patch.object(backfill.web1365, "fetch_web_detail",
                          side_effect=lambda number: {"progrmCn": "body " + number}) as web, \
                patch.object(backfill.update_vms, "get_schedule", return_value={
                    "description": "new body", "detailCheckedAt": "2026-11-30T12:00:00+09:00"
                }) as schedule, redirect_stdout(io.StringIO()):
            self.assertFalse(backfill.backfill_1365(1))
            self.assertFalse(backfill.backfill_vms(1))
            self.assertFalse(backfill.backfill_1365(1))
            self.assertFalse(backfill.backfill_vms(1))
        self.assertEqual(web.call_count, 101)
        schedule.assert_called_once_with("2")
        self.list_1365.assert_not_called()
        self.list_vms.assert_not_called()
        self.assertEqual(self.read("1365.json")["updatedAt"], "old-list")
        self.assertEqual(self.read("vms.json")["updatedAt"], "old-vms")
        self.assertEqual(self.read("1365-details.json")["1"]["detail"]["progrmCn"], "old body")

    def test_audit_skips_inactive_and_preserves_api_fields(self):
        self.write("1365.json", {"items": [
            {"progrmRegistNo": "1", "progrmSttusSe": "2"},
            {"progrmRegistNo": "2", "progrmSttusSe": "3"},
            {"progrmRegistNo": "3", "progrmSttusSe": "2"},
        ]})
        self.write("1365-details.json", {"1": {"source": "api", "detail": {
            "progrmCn": "same", "actPlace": "retained"
        }}})
        output = io.StringIO()
        with patch.object(backfill.web1365, "fetch_web_detail", return_value={"progrmCn": "same"}) as fetch, \
                redirect_stdout(output):
            self.assertFalse(backfill.backfill_1365(2))
        self.assertEqual([call.args[0] for call in fetch.call_args_list], ["3", "1"])
        self.assertIn("변경 없음 1건", output.getvalue())
        saved = self.read("1365-details.json")["1"]
        self.assertEqual(saved["source"], "api")
        self.assertEqual(saved["detail"]["actPlace"], "retained")
        self.assertTrue(saved["checkedAt"])

    def test_vms_changed_listing_is_retried_after_failure(self):
        self.write("vms.json", {"items": [
            {"seq": "1", "title": "before", "description": "old", "detailCheckedAt": "old"},
            {"seq": "2", "title": "same", "detailCheckedAt": "old"},
        ]})
        self.list_vms.side_effect = lambda key, area, *_: (
            ([{"seq": "1", "title": "after"}, {"seq": "2", "title": "same"}], 2)
            if area == "0101" else ([], 0)
        )
        with patch.dict("os.environ", {"VMS_SERVICE_KEY": "test"}), \
                patch.object(backfill.update_vms, "get_schedule",
                             side_effect=backfill.update_vms.DetailRateLimited("limit")) as fetch, \
                redirect_stdout(io.StringIO()):
            self.assertTrue(backfill.backfill_vms(3))
        fetch.assert_called_once_with("1")
        old = self.read("vms.json")["items"][0]
        self.assertTrue(old["listingChanged"])
        self.assertEqual(old["description"], "old")
        with patch.dict("os.environ", {"VMS_SERVICE_KEY": "test"}), \
                patch.object(backfill.update_vms, "get_schedule", return_value={
                    "description": "after", "detailCheckedAt": "new"
                }) as fetch, redirect_stdout(io.StringIO()):
            self.assertFalse(backfill.backfill_vms(3))
        fetch.assert_called_once_with("1")
        self.assertNotIn("listingChanged", self.read("vms.json")["items"][0])

    def test_1365_list_failure_blocks_web_and_preserves_outputs(self):
        original = {"updatedAt": "before", "items": [{"progrmRegistNo": "1"}]}
        self.write("1365.json", original)
        self.list_1365.side_effect = RuntimeError("list unavailable")
        with patch.object(backfill.web1365, "fetch_web_detail") as fetch:
            with self.assertRaisesRegex(RuntimeError, "list unavailable"):
                backfill.backfill_1365(3)
        fetch.assert_not_called()
        self.assertEqual(self.read("1365.json"), original)

    def test_1365_full_refresh_compares_previous_list_and_keeps_api_refresh_pending(self):
        self.write("1365.json", {"items": [{"progrmRegistNo": "1", "progrmSj": "before"}]})
        self.write("1365-details.json", {"1": {"source": "api", "detail": {"progrmCn": "old"}}})
        self.list_1365.return_value = ([{"progrmRegistNo": "1", "progrmSj": "after"}], 1)
        with patch.object(backfill.web1365, "fetch_web_detail", return_value={"progrmCn": "new"}) as fetch, \
                redirect_stdout(io.StringIO()):
            self.assertFalse(backfill.backfill_1365(3))
            self.assertFalse(backfill.backfill_1365(3))
        fetch.assert_called_once_with("1")
        saved = self.read("1365-details.json")["1"]
        self.assertTrue(saved["listingChanged"])
        self.assertFalse(saved["webListingChanged"])
        self.assertEqual(self.read("1365.json")["items"][0]["progrmCn"], "new")
