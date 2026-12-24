import json
import os
import re
import time
from collections import Counter
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

SEED_URLS = [
    "https://poe2db.tw/kr/Unique_item",
    "https://poe2db.tw/kr/Modifiers",
    "https://poe2db.tw/kr/Support_Gems",
]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8",
}

RAW_META_RE = re.compile(
    r"^(cookie|privacy|terms|copyright|poe2db\.tw|release version|patch notes)$",
    re.I,
)

# 사용자 요청에 따라 아이템/URL 수집 상한 유지 (마지막에 직접 해제)
MAX_URLS_PER_SEED = 25
MAX_TOTAL_ROWS = 1500
MAX_MOD_LEN = 400
MAX_TIERS_PER_SOURCE = 200


def clean_text(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip()


def fetch_soup(url: str):
    try:
        resp = requests.get(url, headers=HEADERS, timeout=20)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        for tag in soup(["script", "style", "noscript", "header", "footer", "nav"]):
            tag.decompose()
        return soup
    except Exception as exc:
        print(f"[SKIP] {url}: {exc}")
        return None


def collect_urls() -> list[str]:
    urls = []
    seen = set()

    for seed in SEED_URLS:
        if seed not in seen:
            seen.add(seed)
            urls.append(seed)

        soup = fetch_soup(seed)
        if not soup:
            continue

        count = 0
        for a in soup.select("a[href]"):
            href = (a.get("href") or "").strip()
            if not href or href.startswith("#") or href.startswith("javascript:"):
                continue
            full = urljoin(seed, href).split("#")[0].split("?")[0]
            parsed = urlparse(full)
            if "poe2db.tw" not in parsed.netloc:
                continue
            if not parsed.path.startswith("/kr/"):
                continue
            slug = parsed.path[4:].strip("/")
            if not slug or "/" in slug:
                continue
            if full not in seen:
                seen.add(full)
                urls.append(full)
                count += 1
                if count >= MAX_URLS_PER_SEED:
                    break
        time.sleep(0.5)

    return urls


def extract_raw_lines(soup: BeautifulSoup, title: str) -> list[str]:
    lines = []
    seen = set()

    containers = soup.select(".item-box, .unique-mods, main, article, #content, .content")
    roots = containers if containers else [soup]

    for root in roots:
        for el in root.select("li, p, tr, .explicitMod"):
            if el.find(["ul", "ol", "table"]):
                continue
            if el.name == "tr":
                cells = [clean_text(c.get_text(" ")) for c in el.select("th, td")]
                cells = [c for c in cells if c]
                line = " | ".join(cells)
            else:
                line = clean_text(el.get_text(" "))

            if not line or line == title:
                continue
            if len(line) > MAX_MOD_LEN:
                line = line[:MAX_MOD_LEN]
            if RAW_META_RE.match(line):
                continue
            if line not in seen:
                seen.add(line)
                lines.append(line)
    return lines


def extract_raw_tiers(soup: BeautifulSoup) -> list[str]:
    tiers = []
    seen = set()
    for tr in soup.select("table tr"):
        cells = [clean_text(c.get_text(" ")) for c in tr.select("th, td")]
        cells = [c for c in cells if c]
        if len(cells) < 2:
            continue
        joined = " | ".join(cells)
        if len(joined) > MAX_MOD_LEN:
            joined = joined[:MAX_MOD_LEN]
        if joined not in seen:
            seen.add(joined)
            tiers.append(joined)
            if len(tiers) >= MAX_TIERS_PER_SOURCE:
                break
    return tiers


def detect_raw_type_and_slot(title: str, lines: list[str], url: str) -> tuple[str, str, list[str]]:
    head_text = " ".join([title] + lines[:10])
    tags = []

    row_type = ""
    for candidate in ("고유", "접두어", "접미어", "보조젬", "보조 젬"):
        if candidate in head_text or candidate.replace(" ", "") in url:
            row_type = "보조젬" if "보조" in candidate else candidate
            tags.append(row_type)
            break

    slot = ""
    for line in lines[:8]:
        m = re.search(r"(?:슬롯|분류|유형|부위)\s*[:：]\s*([^\s|]+)", line)
        if m:
            slot = m.group(1).strip()
            tags.append(slot)
            break

    return row_type, slot, list(dict.fromkeys(tags))


def parse_page(url: str, skip_stats: Counter) -> tuple[list[dict], dict]:
    soup = fetch_soup(url)
    if not soup:
        skip_stats["fetch_fail"] += 1
        return [], {}

    h1 = soup.select_one("h1")
    title = clean_text(h1.get_text(" ") if h1 else "")
    if not title or RAW_META_RE.match(title):
        skip_stats["no_title"] += 1
        return [], {}

    lines = extract_raw_lines(soup, title)
    if not lines:
        skip_stats["no_lines"] += 1
        return [], {}

    tiers = extract_raw_tiers(soup)
    row_type, slot, tags = detect_raw_type_and_slot(title, lines, url)

    rows = [
        {
            "mod": line,
            "name": title,
            "type": row_type,
            "slot": slot,
            "tags": tags,
            "source": url,
        }
        for line in lines
    ]
    meta = {
        "name": title,
        "type": row_type,
        "slot": slot,
        "tags": tags,
        "mods": lines,
        "tiers": tiers,
    }
    return rows, meta


def validate_rows(rows: list[dict]) -> tuple[bool, str, dict]:
    if not rows:
        return False, "행 없음(0개)", {}

    report = {
        "total_rows": len(rows),
        "types": dict(Counter(r.get("type") or "(empty)" for r in rows)),
        "slots": dict(Counter(r.get("slot") or "(empty)" for r in rows)),
        "empty_tags_rows": sum(1 for r in rows if not r.get("tags")),
    }
    return True, f"raw({len(rows)}행)", report


def main():
    urls = collect_urls()
    print(f"[URLS] {len(urls)}개 (상한 유지: seed={MAX_URLS_PER_SEED}, rows={MAX_TOTAL_ROWS})")

    rows = []
    sources_meta = {}
    seen = set()
    skip_stats = Counter()

    for url in urls:
        page_rows, meta = parse_page(url, skip_stats)
        if meta and url not in sources_meta:
            sources_meta[url] = meta
        for item in page_rows:
            key = (item["source"], item["mod"])
            if key not in seen:
                seen.add(key)
                rows.append(item)
                if len(rows) >= MAX_TOTAL_ROWS:
                    break
            else:
                skip_stats["duplicate"] += 1
        if len(rows) >= MAX_TOTAL_ROWS:
            break
        time.sleep(0.35)

    print(f"[SKIP_AUDIT] {dict(skip_stats)}")
    ok, reason, report = validate_rows(rows)
    print(f"[CHECK] {reason}")
    print(f"[RAW_AUDIT] {json.dumps(report, ensure_ascii=False)}")

    if not ok:
        print("[ABORT] 저장할 로우데이터가 없습니다.")
        if not os.path.exists("data.json"):
            with open("data.json", "w", encoding="utf-8") as f:
                json.dump([], f, ensure_ascii=False, indent=2)
        return

    with open("data.json", "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=2)

    with open("sources_meta.json", "w", encoding="utf-8") as f:
        json.dump(sources_meta, f, ensure_ascii=False, indent=2)

    size_mb = os.path.getsize("data.json") / (1024 * 1024)
    meta_mb = os.path.getsize("sources_meta.json") / (1024 * 1024)
    print(f"[OK] 저장 완료: data.json={size_mb:.2f}MB, sources_meta.json={meta_mb:.2f}MB")


if __name__ == "__main__":
    main()
