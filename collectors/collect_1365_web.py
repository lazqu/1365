"""Fill missing 1365 detail text from public recruitment pages."""

import argparse
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

from .collection_summary import save_counters
from .collect_1365_details import ROOT, save_cache
from .update_data import write_data

DETAIL_URL = "https://www.1365.go.kr/vols/P9210/partcptn/timeCptn.do"


class WebRateLimited(RuntimeError):
    """The source asked us to stop sending requests."""


class WebRequestCancelled(Exception):
    """A pending request was cancelled after a stop signal."""


def valid_listing(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return isinstance(data, dict) and isinstance(data.get("items"), list)
    except (OSError, UnicodeError, ValueError):
        return False


class DetailParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.ids = set()
        self.in_body = False
        self.body_depth = 0
        self.in_pre = False
        self.parts = []
        self.found = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "input" and attrs.get("name") == "progrmRegistNo":
            self.ids.add(attrs.get("value", ""))
        if tag == "div":
            if self.in_body:
                self.body_depth += 1
            elif "bb_txt" in attrs.get("class", "").split():
                self.in_body = True
                self.body_depth = 1
        elif tag == "pre" and self.in_body:
            self.in_pre = True
            self.found = True
        elif tag == "br" and self.in_pre:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == "pre" and self.in_pre:
            self.in_pre = False
        elif tag == "div" and self.in_body:
            self.body_depth -= 1
            if self.body_depth == 0:
                self.in_body = False

    def handle_data(self, data):
        if self.in_pre:
            self.parts.append(data)


class WebRequestFailed(RuntimeError):
    """A detail request failed before the HTML could be parsed."""


def fetch_web_detail(number):
    if not str(number).isdigit():
        raise ValueError("잘못된 공고 번호")
    query = urllib.parse.urlencode({"type": "show", "progrmRegistNo": number})
    request = urllib.request.Request(
        f"{DETAIL_URL}?{query}", headers={"User-Agent": "Mozilla/5.0"}
    )
    phase = "response headers"
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            if urllib.parse.urlparse(response.url).hostname != "www.1365.go.kr":
                raise RuntimeError("예상하지 않은 상세 페이지 주소")
            phase = "response body"
            body = response.read()
            phase = "UTF-8 decoding"
            page = body.decode("utf-8")
    except urllib.error.HTTPError as error:
        if error.code in (403, 429, 503):
            raise WebRateLimited(f"상세 페이지 HTTP {error.code}") from error
        raise RuntimeError(f"상세 페이지 HTTP {error.code}") from error
    except (OSError, UnicodeError) as error:
        raise WebRequestFailed(f"상세 페이지 요청 실패 ({phase})") from error
    parser = DetailParser()
    parser.feed(page)
    content = "".join(parser.parts).strip()
    if str(number) not in parser.ids or not parser.found or not content:
        raise RuntimeError("유효한 상세 본문이 없는 응답")
    return {"progrmRegistNo": str(number), "progrmCn": content}


def describe_web_error(error):
    cause = error.__cause__
    if isinstance(cause, urllib.error.URLError) and not isinstance(cause, urllib.error.HTTPError):
        reason = cause.reason
        if isinstance(reason, BaseException):
            return f"{error} ({type(cause).__name__}: {type(reason).__name__})"
    return f"{error} ({type(cause or error).__name__})"


def probe_web_details(numbers, delay):
    failures = 0
    for index, number in enumerate(numbers):
        if index:
            time.sleep(delay)
        started = time.monotonic()
        try:
            fetch_web_detail(number)
        except (RuntimeError, ValueError) as error:
            failures += 1
            elapsed = time.monotonic() - started
            print(f"[WARN] 1365 웹 진단 {number}: {describe_web_error(error)}, {elapsed:.2f}s", flush=True)
            if isinstance(error, WebRateLimited):
                break
        else:
            elapsed = time.monotonic() - started
            print(f"1365 웹 진단 {number}: 성공, {elapsed:.2f}s", flush=True)
    return 1 if failures else 0


def collect(list_path, cache_path, limit, delay, workers=1, checkpoint=20):
    data = json.loads(list_path.read_text(encoding="utf-8"))
    cache = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
    recovered = {}
    journal = cache_path.with_name(cache_path.name + ".web-journal")
    if journal.exists():
        with journal.open(encoding="utf-8") as source:
            for line in source:
                try:
                    record = json.loads(line)
                    existing = cache.get(record["number"], {})
                    entry = record["entry"]
                    if not existing.get("detail") or (existing.get("source") == "web" and entry.get("checkedAt", "") > existing.get("checkedAt", "")):
                        cache[record["number"]] = record["entry"]
                        if entry.get("source") == "web" and entry.get("detail"):
                            recovered[record["number"]] = entry["detail"]
                except (ValueError, KeyError):
                    continue
        save_cache(cache_path, cache)
        journal.unlink()
    pending = []
    seen = set()
    for item in data["items"]:
        number = str(item.get("progrmRegistNo") or "")
        if number and number not in seen and not cache.get(number, {}).get("detail"):
            pending.append(number)
            seen.add(number)
    pending.sort(key=lambda n: cache.get(n, {}).get("webAttemptedAt", ""))
    counters = {"web_pending": len(pending), "web_attempted": 0,
                "web_succeeded": 0, "web_failed": 0}
    save_counters("1365-web", counters)
    updated = recovered
    lock = threading.Lock()
    stop_event = threading.Event()
    next_request = 0.0
    started = time.monotonic()
    stopped = False
    transport_failures = 0
    last_report = started

    def request(number):
        nonlocal next_request
        with lock:
            remaining = next_request - time.monotonic()
            if remaining > 0:
                time.sleep(remaining)
            if stop_event.is_set():
                raise WebRequestCancelled()
            next_request = time.monotonic() + delay
        return fetch_web_detail(number)

    def report():
        elapsed = max(time.monotonic() - started, 0.001)
        print(f"1365 웹 진행: {counters['web_attempted']}/{min(limit, len(pending))} "
              f"성공 {counters['web_succeeded']} 실패 {counters['web_failed']} "
              f"남음 {max(len(pending) - counters['web_attempted'], 0)} "
              f"속도 {counters['web_attempted'] / elapsed:.2f}건/초", flush=True)

    def persist():
        save_cache(cache_path, cache)
        if journal.exists():
            journal.unlink()
        save_counters("1365-web", counters)

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    iterator = iter(pending[:limit])
    try:
        with ThreadPoolExecutor(max_workers=workers) as executor:
            running = {}
            def submit_one():
                number = next(iterator, None)
                if number is not None:
                    running[executor.submit(request, number)] = number
            for _ in range(workers):
                submit_one()
            while running:
                finished, _ = wait(running, return_when=FIRST_COMPLETED)
                for future in finished:
                    number = running.pop(future)
                    if isinstance(future.exception(), WebRequestCancelled):
                        continue
                    counters["web_attempted"] += 1
                    try:
                        detail = future.result()
                        transport_failures = 0
                        cache[number] = {"checkedAt": datetime.now(timezone.utc).isoformat(),
                                         "source": "web", "detail": detail}
                        updated[number] = detail
                        counters["web_succeeded"] += 1
                    except (RuntimeError, ValueError) as error:
                        cache.setdefault(number, {})["webAttemptedAt"] = datetime.now(timezone.utc).isoformat()
                        counters["web_failed"] += 1
                        if isinstance(error, WebRateLimited):
                            stopped = True
                            stop_event.set()
                        if isinstance(error, WebRequestFailed):
                            transport_failures += 1
                            if transport_failures >= 5:
                                stopped = True
                                stop_event.set()
                        else:
                            transport_failures = 0
                        print(f"[WARN] {number}: {describe_web_error(error)}", flush=True)
                    with journal.open("a", encoding="utf-8") as output:
                        output.write(json.dumps({"number": number, "entry": cache[number]}, ensure_ascii=False) + "\n")
                        output.flush()
                        os.fsync(output.fileno())
                    if counters["web_attempted"] % checkpoint == 0:
                        persist()
                    if counters["web_attempted"] % 50 == 0 or time.monotonic() - last_report >= 60:
                        report()
                        last_report = time.monotonic()
                    if not stopped:
                        submit_one()
    finally:
        persist()
    if updated and list_path.resolve() == (ROOT / "data" / "1365.json").resolve():
        for item in data["items"]:
            item.update(updated.get(str(item.get("progrmRegistNo")), {}))
        write_data(data)
    print(f"1365 웹 상세: 대상 {len(pending)}건, 시도 {counters['web_attempted']}건, 성공 {counters['web_succeeded']}건, 실패 {counters['web_failed']}건")
    if stopped:
        print("[WARN] 서버 요청 제한 또는 연속 접속 오류로 수집을 중단했습니다.", flush=True)
    return counters["web_failed"]


def main():
    parser = argparse.ArgumentParser(description="1365 상세 미수집 공고의 공개 페이지 수집")
    parser.add_argument("--list", type=Path, default=ROOT / "data" / "1365.json")
    parser.add_argument("--cache", type=Path, default=ROOT / "data" / "1365-details.json")
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--delay", type=float, default=1.0)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--checkpoint", type=int, default=20)
    parser.add_argument("--probe", action="append", metavar="ID",
                        help="공고 상세 페이지를 조회하고 데이터는 저장하지 않습니다 (최대 5건)")
    args = parser.parse_args()
    if args.limit < 0 or args.delay < 0 or not 1 <= args.workers <= 8 or args.checkpoint < 1:
        parser.error("limit과 delay는 0 이상, workers는 1~8, checkpoint는 양수여야 합니다")
    if args.probe:
        if len(args.probe) > 5 or any(not (number.isascii() and number.isdecimal()) for number in args.probe):
            parser.error("--probe에는 숫자 공고 번호를 최대 5건 지정하세요")
        return probe_web_details(args.probe, args.delay)
    return 1 if collect(args.list, args.cache, args.limit, args.delay, args.workers, args.checkpoint) else 0


if __name__ == "__main__":
    raise SystemExit(main())
