"""Persist collection counters and write a GitHub Actions job summary."""

import json
import os
from pathlib import Path


class DailyLimitExceeded(RuntimeError):
    """The request budget or the provider's quota was exhausted."""


class RequestBudgetExhausted(DailyLimitExceeded):
    """The local request budget stopped a request before it was sent."""

    retry_blocked = False


def stop_1365_requests(reason, error_type=DailyLimitExceeded):
    save_counters("1365-stop", {"reason": reason})
    raise error_type(reason)


def counter_path(source):
    directory = os.environ.get("RUNNER_TEMP")
    return Path(directory) / f"volunteer-{source}-counters.json" if directory else None


def save_counters(source, counters):
    path = counter_path(source)
    if path:
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(counters), encoding="utf-8")
        os.replace(temporary, path)


def count_request(source):
    path = counter_path(source)
    budget = os.environ.get("V1365_HTTP_REQUEST_BUDGET")
    sources = ("1365-list-http", "1365-detail-http")
    if budget and source in sources:
        if path is None:
            raise DailyLimitExceeded("1365 요청 예산 기록 경로 없음")
        counts = {}
        for name in sources:
            counter = counter_path(name)
            try:
                counts[name] = json.loads(counter.read_text(encoding="utf-8"))["requests"]
            except FileNotFoundError:
                counts[name] = 0
        if sum(counts.values()) >= int(budget):
            stop_1365_requests("1365 실행 HTTP 요청 예산 소진", RequestBudgetExhausted)
        save_counters(source, {"requests": counts[source] + 1})
        return
    if path:
        try:
            counters = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            counters = {}
        counters["requests"] = counters.get("requests", 0) + 1
        save_counters(source, counters)


def write_summary(source, data_path, cache_path=None, status="unknown", list_status=None, web_status=None):
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary_path:
        return
    counter_file = counter_path(source)
    counters = {}
    if counter_file and counter_file.exists():
        counters = json.loads(counter_file.read_text(encoding="utf-8"))
    if source == "1365":
        web_file = counter_path("1365-web")
        if web_file and web_file.exists():
            counters.update(json.loads(web_file.read_text(encoding="utf-8")))
        for suffix, key in (("list-http", "list_http"), ("detail-http", "detail_http")):
            path = counter_path("1365-" + suffix)
            if path and path.exists():
                counters[key] = json.loads(path.read_text(encoding="utf-8")).get("requests", 0)
    rows = [("수집 단계 결과", status)]
    if list_status is not None:
        rows.append(("목록 API 결과", list_status))
    if web_status is not None:
        rows.append(("웹 보완 결과", web_status))
    if source == "1365":
        rows.append(("1365 전체 HTTP 요청", counters.get("list_http", 0) + counters.get("detail_http", 0)))
        stop_path = counter_path("1365-stop")
        if stop_path and stop_path.exists():
            rows.append(("1365 API 중단 이유", json.loads(stop_path.read_text(encoding="utf-8"))["reason"]))
    elif source == "vms":
        rows.append(("갱신 방식", "목록 자동 갱신"))
    try:
        data = json.loads(Path(data_path).read_text(encoding="utf-8"))
        items = data["items"]
        if source == "1365":
            cache = json.loads(Path(cache_path).read_text(encoding="utf-8")) if Path(cache_path).exists() else {}
            completed = sum(bool(cache.get(str(item.get("progrmRegistNo") or ""), {}).get("detail")) for item in items)
            web_count = sum(cache.get(str(item.get("progrmRegistNo") or ""), {}).get("source") == "web" and bool(cache.get(str(item.get("progrmRegistNo") or ""), {}).get("detail")) for item in items)
        else:
            completed = sum(bool(item.get("detailCheckedAt")) for item in items)
        rows.extend([("목록 전체", len(items)), ("상세 수집 완료", completed),
                     ("상세 미수집", len(items) - completed)])
        if source == "1365":
            api_count = sum(cache.get(str(item.get("progrmRegistNo") or ""), {}).get("source") == "api" and bool(cache.get(str(item.get("progrmRegistNo") or ""), {}).get("detail")) for item in items)
            rows.extend([("API 상세 보유", api_count), ("출처 미표기 상세 보유", completed - web_count - api_count), ("웹 본문 보유", web_count)])
            if "new_remaining" in counters:
                counters["new_remaining"] = len(items) - completed
    except (OSError, ValueError, KeyError, TypeError):
        rows.append(("데이터 현황", "확인 불가"))
    for key, label in (("pending", "실행 시작 시 처리 대기"),
                       ("new_remaining", "신규 미수집 남은 건수"),
                       ("stale_remaining", "재확인 대기 남은 건수"), ("attempted", "상세 시도"),
                       ("succeeded", "상세 성공"), ("failed", "상세 실패"),
                       ("api_requests", "목록 API 요청"), ("detail_requests", "상세 페이지 요청")):
        if key in counters:
            rows.append((label, counters[key]))
    for key, label in (("list_http", "1365 목록 API HTTP 요청"), ("detail_http", "1365 상세 API HTTP 요청")):
        if key in counters:
            rows.append((label, counters[key]))
    for key, label in (("web_pending", "웹 수집 시작 시 대기"), ("web_attempted", "웹 상세 시도"),
                       ("web_succeeded", "웹 상세 성공"), ("web_failed", "웹 상세 실패")):
        if key in counters:
            rows.append((label, counters[key]))
    rows.append(("기준", "저장된 목록과 상세 캐시 기준. 요청 횟수에는 재시도가 포함됩니다."))
    summary = f"## {source} 수집 현황\n\n| 항목 | 값 |\n|---|---:|\n"
    summary += "".join(f"| {label} | {value} |\n" for label, value in rows) + "\n"
    with open(summary_path, "a", encoding="utf-8") as output:
        output.write(summary)
    print(summary, end="")
