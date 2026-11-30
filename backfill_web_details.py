"""Refresh public volunteer details from a local checkout."""

import argparse
import json
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from xml.etree.ElementTree import ParseError

import collect_1365_web as web1365
import update_data
import update_vms
from collect_1365_details import save_cache


DATA = Path(__file__).resolve().parent / "data"
MODES = ("상세 채우기", "모집 중 상세 점검", "목록·상세 갱신")


def read_object(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path.name}: 데이터 형식 오류")
    return data


def read_list(path, key, *, allow_missing=False):
    if allow_missing and not path.exists():
        return {"items": []}
    data = read_object(path)
    items = data.get("items")
    if not isinstance(items, list) or any(
        not isinstance(item, dict) or not str(item.get(key, "")).isascii()
        or not str(item.get(key, "")).isdecimal() for item in items
    ):
        raise ValueError(f"{path.name}: 공고 목록 또는 공고 번호 형식 오류")
    return data


def priority_rows(rows, mode):
    eligible = (row for row in rows if (
        row["active"] if mode == 2 else row["missing"] or (mode == 3 and row["changed"])
    ))
    return sorted(eligible, key=lambda row: (not row["missing"], row["checked"] or ""))


def crawl(label, rows, fetch, apply, persist, rate_limit, connection_error):
    counts = Counter()
    consecutive = 0
    checkpoint = 0
    try:
        for index, row in enumerate(rows):
            if index:
                time.sleep(1)
            try:
                result = fetch(row["number"])
            except (RuntimeError, ValueError) as error:
                counts["failed"] += 1
                consecutive = consecutive + 1 if isinstance(error, connection_error) else 0
                print(f"[WARN] {label} {row['number']}: {error}", file=sys.stderr)
                if isinstance(error, rate_limit) or consecutive >= 5:
                    print(f"[WARN] {label}: 요청 제한 또는 연속 연결 오류로 중단합니다.", file=sys.stderr)
                    break
                continue
            consecutive = 0
            changed = apply(row, result)
            counts["filled" if row["missing"] else "changed" if changed else "unchanged"] += 1
            checkpoint += 1
            if checkpoint == 20:
                persist()
                checkpoint = 0
                print(f"{label} · {index + 1}/{len(rows)}건 처리", flush=True)
    finally:
        if checkpoint:
            persist()
    unattempted = len(rows) - sum(counts.values())
    print(f"{label} · 대상 {len(rows)}건 · 신규 채움 {counts['filled']}건 · 변경 {counts['changed']}건"
          f" · 변경 없음 {counts['unchanged']}건 · 실패 {counts['failed']}건 · 미시도 {unattempted}건")
    return bool(counts["failed"] or unattempted)


def backfill_1365(mode):
    path, cache_path = DATA / "1365.json", DATA / "1365-details.json"
    data = read_list(path, "progrmRegistNo", allow_missing=mode == 3)
    if mode == 3:
        update_data.run_update(previous_items=data["items"])
        data = read_list(path, "progrmRegistNo")
    cache = read_object(cache_path) if cache_path.exists() else {}
    rows = {}
    for item in data["items"]:
        number = str(item["progrmRegistNo"])
        saved = cache.get(number, {})
        detail = saved.get("detail") or {}
        body = detail.get("progrmCn") or item.get("progrmCn") or ""
        rows.setdefault(number, {
            "number": number, "item": item, "body": body,
            "missing": not body.strip(),
            "changed": saved.get("webListingChanged", saved.get("listingChanged")),
            "active": str(item.get("progrmSttusSe")) == "2", "checked": saved.get("checkedAt"),
        })

    def apply(row, result):
        saved = cache.setdefault(row["number"], {})
        saved["detail"] = {**(saved.get("detail") or {}), **result}
        saved.setdefault("source", "web")
        saved.setdefault("listingSnapshot", update_data.listing_snapshot(row["item"]))
        saved["checkedAt"] = datetime.now(timezone.utc).isoformat()
        if saved.get("listingChanged"):
            saved["webListingChanged"] = False
        saved.pop("webAttemptedAt", None)
        row["item"]["progrmCn"] = result["progrmCn"]
        return row["body"] != result["progrmCn"]

    def persist():
        save_cache(cache_path, cache)
        update_data.write_data(data)

    return crawl("1365", priority_rows(rows.values(), mode), web1365.fetch_web_detail, apply, persist,
                 web1365.WebRateLimited, web1365.WebRequestFailed)


def backfill_vms(mode):
    path = DATA / "vms.json"
    data = read_list(path, "seq", allow_missing=mode == 3)
    if mode == 3:
        data = update_vms.collect_listings([f"{code:04d}" for code in range(101, 119)],
                                          "2000-01-01", "2099-12-31", data)
        update_vms.save_json(path, data)
    rows = {}
    for item in data["items"]:
        number = str(item["seq"])
        rows.setdefault(number, {
            "number": number, "item": item, "missing": not item.get("detailCheckedAt"),
            "changed": item.get("listingChanged"), "active": str(item.get("status")) == "1",
            "checked": item.get("detailCheckedAt"),
        })

    def apply(row, result):
        item = row["item"]
        changed = any(item.get(key) != value for key, value in result.items() if key != "detailCheckedAt")
        item.update(result)
        item.pop("detailAttemptedAt", None)
        item.pop("listingChanged", None)
        return changed

    return crawl("VMS", priority_rows(rows.values(), mode), update_vms.get_schedule, apply,
                 lambda: update_vms.save_json(path, data),
                 update_vms.DetailRateLimited, update_vms.DetailConnectionFailed)


def main():
    parser = argparse.ArgumentParser(description="1365·VMS 로컬 웹 상세 갱신")
    parser.add_argument("--mode", type=int, choices=range(1, 4), help="대화형 메뉴 대신 모드 번호 지정")
    args = parser.parse_args()
    mode = args.mode
    if mode is None:
        for number, title in enumerate(MODES, 1):
            print(f"{number}. {title}")
        try:
            selected = input("모드 [1]: ").strip()
        except EOFError:
            parser.error("입력을 읽을 수 없습니다. --mode를 지정하세요.")
        if selected not in ("", "1", "2", "3"):
            parser.error("1, 2, 3 중 하나를 선택하세요.")
        mode = int(selected or "1")
    failed = False
    for label, backfill in (("1365", backfill_1365), ("VMS", backfill_vms)):
        try:
            failed |= backfill(mode)
        except (OSError, RuntimeError, ValueError, ParseError) as error:
            print(f"[WARN] {label}: {error}", file=sys.stderr)
            failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
