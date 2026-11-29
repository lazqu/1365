"""Persist collection counters and write a GitHub Actions job summary."""

import json
import os
from pathlib import Path


def counter_path(source):
    directory = os.environ.get("RUNNER_TEMP")
    return Path(directory) / f"volunteer-{source}-counters.json" if directory else None


def save_counters(source, counters):
    path = counter_path(source)
    if path:
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(counters), encoding="utf-8")
        os.replace(temporary, path)


def write_summary(source, data_path, cache_path=None, status="unknown"):
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary_path:
        return
    counter_file = counter_path(source)
    counters = {}
    if counter_file and counter_file.exists():
        counters = json.loads(counter_file.read_text(encoding="utf-8"))
    rows = [("수집 단계 결과", status)]
    try:
        data = json.loads(Path(data_path).read_text(encoding="utf-8"))
        items = data["items"]
        if source == "1365":
            cache = json.loads(Path(cache_path).read_text(encoding="utf-8")) if Path(cache_path).exists() else {}
            completed = sum(bool(cache.get(str(item.get("progrmRegistNo") or ""), {}).get("detail")) for item in items)
        else:
            completed = sum(bool(item.get("detailCheckedAt")) for item in items)
        rows.extend([("목록 전체", len(items)), ("상세 수집 완료", completed),
                     ("상세 미수집", len(items) - completed)])
    except (OSError, ValueError, KeyError, TypeError):
        rows.append(("데이터 현황", "확인 불가"))
    for key, label in (("pending", "실행 시작 시 처리 대기"),
                       ("new_remaining", "신규 미수집 남은 건수"),
                       ("stale_remaining", "재확인 대기 남은 건수"), ("attempted", "상세 시도"),
                       ("succeeded", "상세 성공"), ("failed", "상세 실패"),
                       ("api_requests", "목록 API 요청"), ("detail_requests", "상세 페이지 요청")):
        if key in counters:
            rows.append((label, counters[key]))
    rows.append(("기준", "저장된 목록과 상세 캐시 기준. 요청 횟수에는 재시도가 포함됩니다."))
    with open(summary_path, "a", encoding="utf-8") as output:
        output.write(f"## {source} 수집 현황\n\n| 항목 | 값 |\n|---|---:|\n")
        for label, value in rows:
            output.write(f"| {label} | {value} |\n")
        output.write("\n")
