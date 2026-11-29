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
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path

from update_data import BASE_URL, INVALID_XML_CHARS, SERVICE_KEY, write_data, xml_to_dict

KST = timezone(timedelta(hours=9))
ROOT = Path(__file__).resolve().parent


def fetch_detail(registration_number):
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
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=45) as response:
                raw = response.read().decode("utf-8")
            root = ET.fromstring(INVALID_XML_CHARS.sub(" ", raw))
            if root.findtext("header/resultCode") != "00":
                raise RuntimeError("1365 상세 API 오류")
            item = root.find("body/items/item")
            if item is None:
                raise RuntimeError("상세정보가 비어 있습니다")
            detail = xml_to_dict(item)
            if str(detail.get("progrmRegistNo")) != str(registration_number):
                raise RuntimeError("상세정보의 공고 번호가 일치하지 않습니다")
            return detail
        except (urllib.error.URLError, OSError, UnicodeError, ET.ParseError) as error:
            if attempt == 2:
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
        os.replace(temporary, path)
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

    now = datetime.now(timezone.utc)
    pending = []
    for item in listings:
        number = str(item.get("progrmRegistNo") or "")
        if not number:
            continue
        saved = cache.get(number, {})
        try:
            checked_at = datetime.fromisoformat(saved.get("checkedAt", ""))
            if checked_at.tzinfo is None:
                raise ValueError("시간대 없음")
        except ValueError:
            checked_at = datetime.min.replace(tzinfo=timezone.utc)
        if not saved.get("detail") or now - checked_at >= timedelta(days=refresh_days):
            pending.append(number)

    # Rotate between new and stale records so neither queue blocks the other.
    new = [number for number in pending if not cache.get(number, {}).get("detail")]
    stale = [number for number in pending if cache.get(number, {}).get("detail")]
    for queue in (new, stale):
        queue.sort(key=lambda number: cache.get(number, {}).get("attemptedAt")
                   or cache.get(number, {}).get("checkedAt", ""))
    new, stale = deque(new), deque(stale)
    pending = []
    while new or stale:
        if new:
            pending.append(new.popleft())
        if stale:
            pending.append(stale.popleft())
    failed = 0
    updated = {}
    for number in pending[:limit]:
        try:
            detail = fetch_detail(number)
            cache[number] = {"checkedAt": datetime.now(timezone.utc).isoformat(), "detail": detail}
            updated[number] = detail
            save_cache(cache_path, cache)
        except RuntimeError as error:
            failed += 1
            cache.setdefault(number, {})["attemptedAt"] = datetime.now(timezone.utc).isoformat()
            save_cache(cache_path, cache)
            print(f"[WARN] {number}: {error}", file=sys.stderr)
        if delay:
            time.sleep(delay)
    if updated and list_path.resolve() == (ROOT / "data.json").resolve():
        with list_path.open(encoding="utf-8") as source:
            output = json.load(source)
        for item in output["items"]:
            item.update(updated.get(str(item.get("progrmRegistNo")), {}))
        write_data(output)
    print(f"1365 상세: 대상 {len(pending)}건, 시도 {min(limit, len(pending))}건, 실패 {failed}건")
    return failed


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--list", type=Path, default=ROOT / "data.json")
    parser.add_argument("--cache", type=Path, default=ROOT / "1365-details.json")
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--refresh-days", type=int, default=7)
    parser.add_argument("--delay", type=float, default=0.2)
    args = parser.parse_args()
    if args.limit < 1 or args.refresh_days < 1 or args.delay < 0:
        parser.error("limit과 refresh-days는 양수, delay는 0 이상이어야 합니다")
    if not SERVICE_KEY:
        parser.error("V1365_SERVICE_KEY가 설정되지 않았습니다")
    return 1 if collect(args.list, args.cache, args.limit, args.refresh_days, args.delay) else 0


if __name__ == "__main__":
    sys.exit(main())
