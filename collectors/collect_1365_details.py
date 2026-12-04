"""Incrementally collect 1365 detail records for the current listing."""

import argparse
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

from . import ROOT
from .update_data import BASE_URL, INVALID_XML_CHARS, LISTING_FIELDS, SERVICE_KEY, write_data, xml_to_dict, listing_snapshot
from .collection_summary import (
    DailyLimitExceeded, RequestBudgetExhausted, save_counters, count_request, stop_1365_requests,
)


def fetch_detail(registration_number, *, probe=False):
    if not SERVICE_KEY:
        raise RuntimeError("V1365_SERVICE_KEY가 설정되지 않았습니다.")
    query = urllib.parse.urlencode({
        "serviceKey": SERVICE_KEY,
        "progrmRegistNo": registration_number,
    })
    request = urllib.request.Request(
        f"{BASE_URL}/getVltrPartcptnItem?{query}",
        headers={"User-Agent": "Mozilla/5.0"},
    )
    attempts = 1 if probe else 3
    for attempt in range(attempts):
        try:
            if not probe:
                count_request("1365-detail-http")
            with urllib.request.urlopen(request, timeout=45) as response:
                raw = response.read().decode("utf-8")
            root = ET.fromstring(INVALID_XML_CHARS.sub(" ", raw))
            code = root.findtext("header/resultCode") or root.findtext(".//returnReasonCode")
            if probe:
                code_label = code if code and code.isascii() and code.isdigit() and len(code) <= 8 else "unknown"
                print(f"1365 API result code: {code_label}")
            if code == "22":
                stop_1365_requests("1365 API 일일 호출 한도 초과")
            if code != "00":
                raise RuntimeError(f"1365 상세 API 오류 ({code or '코드 없음'})")
            item = root.find("body/items/item")
            if item is None:
                raise RuntimeError("상세정보가 비어 있습니다")
            detail = xml_to_dict(item)
            if str(detail.get("progrmRegistNo")) != str(registration_number):
                raise RuntimeError("상세정보의 공고 번호가 일치하지 않습니다")
            return detail
        except RequestBudgetExhausted as error:
            error.retry_blocked = attempt > 0
            raise
        except urllib.error.HTTPError as error:
            if probe:
                print(f"1365 API HTTP status: {error.code}")
            if error.code == 429:
                stop_1365_requests("1365 API 호출 한도 초과 (HTTP 429)")
            if attempt == attempts - 1:
                raise RuntimeError(f"상세정보 HTTP 오류 ({error.code})") from None
            time.sleep(2 ** attempt)
        except (urllib.error.URLError, OSError, UnicodeError, ET.ParseError) as error:
            if attempt == attempts - 1:
                raise RuntimeError("상세정보 요청 실패") from error
            time.sleep(2 ** attempt)


def save_cache(path, cache):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as output:
            temporary = output.name
            json.dump(cache, output, ensure_ascii=False)
        for attempt in range(5):
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.2 * (attempt + 1))
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)


def collect(list_path, cache_path, limit, refresh_days, delay):
    with list_path.open(encoding="utf-8") as source:
        listings = json.load(source)["items"]
    if cache_path.exists():
        with cache_path.open(encoding="utf-8") as source:
            cache = json.load(source)
    else:
        cache = {}

    queues = [[], []]
    items_by_number = {}
    for item in listings:
        number = str(item.get("progrmRegistNo") or "")
        if not number or number in items_by_number:
            continue
        items_by_number[number] = item
        saved = cache.get(number, {})
        if not saved.get("detail"):
            queues[0].append(number)
        elif saved.get("listingChanged"):
            queues[1].append(number)

    for queue in queues:
        queue.sort(key=lambda number: cache.get(number, {}).get("attemptedAt")
                   or cache.get(number, {}).get("checkedAt", ""))
    pending = [number for queue in queues for number in queue]
    new_numbers = set(queues[0])
    counters = {"pending": len(pending), "new_remaining": len(queues[0]),
                "stale_remaining": sum(map(len, queues[1:])), "attempted": 0,
                "succeeded": 0, "failed": 0}
    save_counters("1365", counters)
    failed = 0
    updated = {}
    attempted = 0
    for number in pending[:limit]:
        attempted += 1
        counters["attempted"] = attempted
        save_counters("1365", counters)
        try:
            fetched = fetch_detail(number)
            saved = cache.get(number, {})
            detail = dict(saved.get("detail") or {})
            detail.update({key: value for key, value in fetched.items() if value is not None and value != ""})
            cache[number] = {"checkedAt": datetime.now(timezone.utc).isoformat(), "source": "api", "detail": detail,
                             "listingSnapshot": saved.get("listingSnapshot", listing_snapshot(items_by_number[number]))}
            updated[number] = detail
            save_cache(cache_path, cache)
            counters["succeeded"] += 1
            if number in new_numbers:
                counters["new_remaining"] -= 1
            else:
                counters["stale_remaining"] -= 1
            save_counters("1365", counters)
        except RequestBudgetExhausted as error:
            if error.retry_blocked:
                failed += 1
            else:
                attempted -= 1
            counters.update(attempted=attempted, failed=failed)
            save_counters("1365", counters)
            print(f"[INFO] {error}; 수집을 종료합니다.")
            break
        except DailyLimitExceeded as error:
            failed += 1
            counters["failed"] = failed
            save_counters("1365", counters)
            print(f"[WARN] {error}; 수집을 중단합니다.", file=sys.stderr)
            break
        except RuntimeError as error:
            failed += 1
            cache.setdefault(number, {})["attemptedAt"] = datetime.now(timezone.utc).isoformat()
            cache[number]["lastError"] = str(error)
            save_cache(cache_path, cache)
            print(f"[WARN] {number}: {error}", file=sys.stderr)
            counters["failed"] = failed
            save_counters("1365", counters)
        if delay:
            time.sleep(delay)
    if updated and list_path.resolve() == (ROOT / "data" / "1365.json").resolve():
        with list_path.open(encoding="utf-8") as source:
            output = json.load(source)
        for item in output["items"]:
            detail = updated.get(str(item.get("progrmRegistNo")), {})
            item.update({key: value for key, value in detail.items() if key not in LISTING_FIELDS or not item.get(key)})
        write_data(output)
    print(f"1365 상세: 대상 {len(pending)}건, 시도 {attempted}건, 실패 {failed}건")
    return failed


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--probe", metavar="ID", help="Read one detail record without saving data")
    parser.add_argument("--list", type=Path, default=ROOT / "data" / "1365.json")
    parser.add_argument("--cache", type=Path, default=ROOT / "data" / "1365-details.json")
    parser.add_argument("--limit", type=int, default=100)
    # Accepted for compatibility with existing scripts; selection no longer uses a fixed interval.
    parser.add_argument("--refresh-days", type=int, default=7, help=argparse.SUPPRESS)
    parser.add_argument("--delay", type=float, default=0.2)
    args = parser.parse_args()
    if args.limit < 1 or args.refresh_days < 1 or args.delay < 0:
        parser.error("limit과 refresh-days는 양수, delay는 0 이상이어야 합니다")
    if not SERVICE_KEY:
        parser.error("V1365_SERVICE_KEY가 설정되지 않았습니다")
    if args.probe is not None:
        if not args.probe.isascii() or not args.probe.isdigit() or len(args.probe) > 12:
            parser.error("--probe requires a numeric ID of at most 12 digits")
        started = time.monotonic()
        try:
            fetch_detail(args.probe, probe=True)
        except RuntimeError as error:
            cause = error.__cause__ or error
            if isinstance(cause, urllib.error.URLError) and isinstance(cause.reason, BaseException):
                cause = cause.reason
            print(f"1365 API {args.probe}: failed ({type(cause).__name__}, {time.monotonic() - started:.2f}s)")
            return 1
        print(f"1365 API {args.probe}: success ({time.monotonic() - started:.2f}s)")
        return 0
    return 1 if collect(args.list, args.cache, args.limit, args.refresh_days, args.delay) else 0


if __name__ == "__main__":
    sys.exit(main())
