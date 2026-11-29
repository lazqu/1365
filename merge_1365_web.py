"""Merge staged web details into a fresh 1365 snapshot without replacing details."""

import argparse
import json
from pathlib import Path


def merge(listing, cache, staged):
    added = 0
    for item in listing["items"]:
        number = str(item.get("progrmRegistNo") or "")
        existing = cache.get(number, {})
        candidate = staged.get(number, {})
        if existing.get("detail") or candidate.get("source") != "web" or not candidate.get("detail"):
            continue
        detail = candidate["detail"]
        if str(detail.get("progrmRegistNo") or "") != number:
            continue
        cache[number] = candidate
        for key, value in detail.items():
            if not item.get(key) and value is not None and value != "":
                item[key] = value
        added += 1
    return added


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--staged-cache", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    listing = json.loads(args.list.read_text(encoding="utf-8"))
    cache = json.loads(args.cache.read_text(encoding="utf-8"))
    staged = json.loads(args.staged_cache.read_text(encoding="utf-8"))
    added = merge(listing, cache, staged)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / "1365-details.json").write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    text = json.dumps(listing, ensure_ascii=False, indent=2)
    (args.output_dir / "1365.json").write_text(text, encoding="utf-8")
    (args.output_dir / "1365.js").write_text("window.STATIC_1365_DATA = " + text + ";\n", encoding="utf-8")
    print(f"현재 목록에 웹 상세 {added}건 병합")


if __name__ == "__main__":
    main()
