"""Collect VMS recruitment listings and their publicly displayed schedules."""

import argparse
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import deque
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path

from . import ROOT
from .update_data import INVALID_XML_CHARS, load_env
from .collection_summary import save_counters


KST = timezone(timedelta(hours=9))
API_URL = "https://apis.data.go.kr/B460014/vmsdataview/getVollcolectionList"
DETAIL_URL = "https://www.vms.or.kr/partspace/recruitView.do?seq="
ACTIVITY_CATEGORY_PATH = ROOT / "data" / "vms-activity-categories.json"
request_counters = {}


class DetailRateLimited(RuntimeError):
    """The detail site declined further requests."""


class DetailConnectionFailed(RuntimeError):
    """A detail request failed at the network layer."""


def request(url, *, record_counters=True):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    detail_number = url.removeprefix(DETAIL_URL)
    is_detail = url.startswith(DETAIL_URL) and detail_number.isdigit()
    for attempt in range(3):
        started = time.monotonic()
        phase = "response headers"
        try:
            if record_counters:
                if url.startswith(API_URL):
                    request_counters["api_requests"] = request_counters.get("api_requests", 0) + 1
                elif url.startswith(DETAIL_URL):
                    request_counters["detail_requests"] = request_counters.get("detail_requests", 0) + 1
                save_counters("vms", request_counters)
            with urllib.request.urlopen(req, timeout=30) as response:
                phase = "response body"
                return response.read()
        except OSError as error:
            if is_detail:
                if isinstance(error, urllib.error.HTTPError):
                    failure = f"HTTP {error.code}"
                else:
                    cause = error.reason if isinstance(error, urllib.error.URLError) else error
                    failure = type(cause).__name__ if isinstance(cause, BaseException) else type(error).__name__
                elapsed = time.monotonic() - started
                print(f"[WARN] VMS {detail_number} 요청 {attempt + 1}/3 실패 "
                      f"({elapsed:.2f}초, {phase}): {failure}", file=sys.stderr, flush=True)
                if isinstance(error, urllib.error.HTTPError) and error.code in (403, 429, 503):
                    raise DetailRateLimited(f"VMS 상세 HTTP {error.code}") from None
            if attempt == 2:
                if is_detail and not isinstance(error, urllib.error.HTTPError):
                    raise DetailConnectionFailed(f"VMS 상세 연결 실패 ({failure})") from None
                raise RuntimeError("VMS 요청 실패") from None
            time.sleep(2 ** attempt)


def get_page(key, area, start, end, page):
    params = {"serviceKey": urllib.parse.unquote(key), "areaCode": area,
              "strDate": start, "endDate": end, "status": "1",
              "pageNo": page, "numOfRows": 100}
    raw = request(API_URL + "?" + urllib.parse.urlencode(params))
    root = ET.fromstring(INVALID_XML_CHARS.sub(" ", raw.decode("utf-8-sig")))
    code = root.findtext(".//resultCode")
    if code != "00":
        raise RuntimeError(f"VMS API 오류: {code or '응답 코드 없음'}")
    total = root.findtext(".//totalCount")
    if total is None:
        raise RuntimeError("VMS API 전체 건수 누락")
    items = [{child.tag: child.text or "" for child in item}
             for item in root.findall(".//item")]
    return items, int(total)


class ScheduleParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tag = None
        self.parts = []
        self.last_header = ""
        self.periods = {}
        self.content_depth = 0
        self.content_parts = []
        self.content_found = False
        self.ignored_content = 0

    def handle_starttag(self, tag, attrs):
        if tag == "div" and (self.content_depth or "board-content" in dict(attrs).get("class", "").split()):
            self.content_depth += 1
            self.content_found = True
        if self.content_depth:
            if tag in ("script", "style"):
                self.ignored_content += 1
            if tag in ("br", "p", "li"):
                self.content_parts.append("\n")
        if tag in ("th", "td"):
            self.tag = tag
            self.parts = []

    def handle_data(self, data):
        if self.content_depth and not self.ignored_content:
            self.content_parts.append(data)
        if self.tag:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if self.content_depth:
            if tag in ("script", "style") and self.ignored_content:
                self.ignored_content -= 1
            if tag == "div":
                self.content_depth -= 1
        if tag != self.tag:
            return
        value = " ".join(" ".join(self.parts).split())
        if tag == "th":
            self.last_header = value
        elif self.last_header in ("활동기간", "모집기간", "봉사지역"):
            self.periods[self.last_header] = value
            self.last_header = ""
        self.tag = None


def get_schedule(seq, *, record_counters=True):
    if not str(seq).isdigit():
        raise ValueError("VMS 공고 번호가 숫자가 아닙니다")
    parser = ScheduleParser()
    parser.feed(request(DETAIL_URL + str(seq), record_counters=record_counters).decode("utf-8"))
    if not parser.content_found or parser.content_depth:
        raise ValueError("VMS 본문 파싱 실패")
    result = {}
    for label, prefix in (("활동기간", "activity"), ("모집기간", "recruitment")):
        value = parser.periods.get(label)
        if value is None:
            raise ValueError(f"VMS {label} 파싱 실패")
        result[prefix + "PeriodRaw"] = value
        parts = value.split("~")
        if len(parts) != 2:
            parts = ("", "")
        for suffix, part in zip(("Start", "End"), parts):
            date = part.strip()
            if date:
                try:
                    date = datetime.strptime(date, "%Y-%m-%d").date().isoformat()
                except ValueError:
                    date = ""
            result[prefix + suffix] = date
    lines = [" ".join(line.split()) for line in "".join(parser.content_parts).splitlines()]
    result["description"] = "\n".join(line for line in lines if line)
    result["detailRegion"] = parser.periods.get("봉사지역", "")
    result["detailCheckedAt"] = datetime.now(KST).isoformat()
    return result


def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    js_path = path.with_suffix(".js")
    temporary_files = []
    try:
        for content in (payload, "window.STATIC_VMS_DATA = " + payload + ";\n"):
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
                temporary_files.append(stream.name)
                stream.write(content)
        for source, destination in zip(temporary_files, (path, js_path)):
            for attempt in range(5):
                try:
                    os.replace(source, destination)
                    break
                except PermissionError:
                    if attempt == 4:
                        raise
                    time.sleep(0.2 * (2 ** attempt))
    finally:
        for temporary in temporary_files:
            if os.path.exists(temporary):
                os.unlink(temporary)


def probe_schedules(numbers):
    failures = 0
    for number in numbers:
        started = time.monotonic()
        try:
            get_schedule(number, record_counters=False)
        except (RuntimeError, ValueError) as error:
            failures += 1
            elapsed = time.monotonic() - started
            print(f"[WARN] VMS {number} 상세 진단 실패 ({elapsed:.2f}초): "
                  f"{type(error).__name__}", file=sys.stderr, flush=True)
        else:
            elapsed = time.monotonic() - started
            print(f"VMS {number} 상세 진단 성공 ({elapsed:.2f}초)", flush=True)
    return 1 if failures else 0


def apply_activity_category(item, previous, taxonomy):
    """Keep confirmed categories for unchanged activity types and infer unique candidates."""
    label = item.get("actTypeName")
    previous_code = previous.get("activityMajorCode")
    for field in ("activityMajorCode", "activityMajorSource"):
        item.pop(field, None)
    if (previous.get("actTypeName") == label
            and previous.get("activityMajorSource") == "official"
            and any(group["code"] == previous_code for group in taxonomy["groups"])):
        item["activityMajorCode"] = previous_code
        item["activityMajorSource"] = "official"
        return
    candidates = taxonomy["bySubcategory"].get(label, ())
    if len(candidates) == 1:
        item["activityMajorCode"] = candidates[0]
        item["activityMajorSource"] = "mapping"


def collect_listings(areas, start, end, old):
    load_env()
    key = os.environ.get("VMS_SERVICE_KEY")
    if not key:
        raise RuntimeError("VMS_SERVICE_KEY가 설정되지 않았습니다")
    previous = {str(item["seq"]): item for item in old.get("items", [])}
    taxonomy = json.loads(ACTIVITY_CATEGORY_PATH.read_text(encoding="utf-8"))
    records = {}
    for area in areas:
        page = 1
        received = 0
        while True:
            items, total = get_page(key, area, start, end, page)
            if not items and received < total:
                raise RuntimeError(f"지역 {area}의 목록 수집이 중단되었습니다")
            for item in items:
                seq = item.get("seq", "")
                if not seq.isdigit():
                    raise RuntimeError(f"지역 {area}의 공고 번호가 누락되었습니다")
                old_item = previous.get(seq, {})
                merged = {**old_item, **item, "url": DETAIL_URL + seq}
                apply_activity_category(merged, old_item, taxonomy)
                if old_item.get("detailCheckedAt") and any(old_item.get(k) != v for k, v in item.items()):
                    merged["listingChanged"] = True
                records[seq] = merged
            received += len(items)
            if received >= total:
                break
            page += 1
        print(f"지역 {area}: {received}건")
    return {"updatedAt": datetime.now(KST).isoformat(), "totalCount": len(records),
            "query": {"areas": areas, "start": start, "end": end},
            "activityCategories": taxonomy, "items": list(records.values())}


def main():
    parser = argparse.ArgumentParser(description="VMS 모집 목록 및 일정 수집")
    parser.add_argument("--probe", action="append", metavar="공고번호",
                        help="상세 페이지만 진단합니다. 공고별로 반복 지정할 수 있습니다.")
    parser.add_argument("--areas", help="조회할 지역코드 목록, 쉼표 구분")
    parser.add_argument("--start", help="조회 시작일 YYYY-MM-DD")
    parser.add_argument("--end", help="조회 종료일 YYYY-MM-DD")
    parser.add_argument("--detail-limit", type=int, default=100)
    parser.add_argument("--refresh-days", type=int, default=7)
    parser.add_argument("--delay", type=float, default=1.0)
    parser.add_argument("--output", type=Path, default=ROOT / "data" / "vms.json")
    args = parser.parse_args()
    if args.probe:
        if not all(re.fullmatch(r"[0-9]+", number) for number in args.probe):
            parser.error("진단할 VMS 공고 번호는 숫자로 입력하세요")
        return probe_schedules(args.probe)
    if args.areas is None or args.start is None or args.end is None:
        parser.error("--areas, --start, --end가 필요합니다")
    request_counters.clear()
    request_counters.update({"api_requests": 0, "detail_requests": 0,
                             "attempted": 0, "succeeded": 0, "failed": 0})
    save_counters("vms", request_counters)
    start = datetime.strptime(args.start, "%Y-%m-%d")
    end = datetime.strptime(args.end, "%Y-%m-%d")
    areas = [area.strip() for area in args.areas.split(",") if area.strip()]
    if start > end or not areas or not all(re.fullmatch(r"\d{4}", a) for a in areas):
        parser.error("날짜 범위 또는 지역코드를 확인하세요")
    if args.detail_limit < 0 or args.refresh_days < 1 or args.delay < 0:
        parser.error("상세 조회 설정을 확인하세요")
    old = json.loads(args.output.read_text(encoding="utf-8")) if args.output.exists() else {}
    data = collect_listings(areas, args.start, args.end, old)
    save_json(args.output, data)
    if args.detail_limit == 0:
        print(f"목록 {data['totalCount']}건, 상세 조회 0건")
        return 0
    cutoff = datetime.now(KST) - timedelta(days=args.refresh_days)
    pending = []
    for item in data["items"]:
        try:
            checked = datetime.fromisoformat(item.get("detailCheckedAt", ""))
            if checked.tzinfo is None or checked <= cutoff:
                pending.append(item)
        except ValueError:
            pending.append(item)
    new = [item for item in pending if not item.get("detailCheckedAt")]
    stale = [item for item in pending if item.get("detailCheckedAt")]
    for queue in (new, stale):
        queue.sort(key=lambda item: item.get("detailAttemptedAt") or item.get("detailCheckedAt", ""))
    new, stale = deque(new), deque(stale)
    pending = []
    while new or stale:
        if new:
            pending.append(new.popleft())
        if stale:
            pending.append(stale.popleft())
    request_counters["pending"] = len(pending)
    save_counters("vms", request_counters)
    failures = 0
    for item in pending[:args.detail_limit]:
        request_counters["attempted"] += 1
        save_counters("vms", request_counters)
        try:
            item.update(get_schedule(item["seq"]))
            item.pop("detailAttemptedAt", None)
            item.pop("listingChanged", None)
            request_counters["succeeded"] += 1
        except (RuntimeError, ValueError) as error:
            failures += 1
            request_counters["failed"] = failures
            item["detailAttemptedAt"] = datetime.now(KST).isoformat()
            print(f"상세 조회 실패: {item['seq']} ({type(error).__name__})", file=sys.stderr)
        save_json(args.output, data)
        save_counters("vms", request_counters)
        time.sleep(args.delay)
    print(f"목록 {data['totalCount']}건, 상세 대상 {len(pending)}건, 실패 {failures}건")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
