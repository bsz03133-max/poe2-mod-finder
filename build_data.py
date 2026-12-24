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
TAB_COUNT_RE = re.compile(r"^.{1,40}\s*/\s*\d+$")

# 마지막에 직접 해제할 수집 상한 유지
MAX_URLS_PER_SEED = 25
MAX_TOTAL_ROWS = 1500
MAX_MOD_LEN = 300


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
            if "poe2db.tw" not in parsed.netloc or not parsed.path.startswith("/kr/"):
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


def extract_card_lines(soup: BeautifulSoup, title: str) -> list[str]:
    lines = []
    seen = set()

    roots = soup.select(".item-box, .unique-mods, main, article, #content, .content") or [soup]
    for root in roots:
        for el in root.select("li, p, tr, .explicitMod"):
            if el.find(["ul", "ol", "table"]):
                continue
            if el.find_parent(["ul", "ol"]) is None and el.name in ("h1", "h2", "h3", "h4"):
                continue
            if el.name == "tr":
                cells = [c for c in (clean_text(td.get_text(" ")) for td in el.select("th, td")) if c]
                line = " | ".join(cells)
            else:
                line = clean_text(el.get_text(" "))

            if not line or line == title or TAB_COUNT_RE.match(line) or RAW_META_RE.match(line):
                continue
            if len(line) > MAX_MOD_LEN:
                line = line[:MAX_MOD_LEN]
            if line not in seen:
                seen.add(line)
                lines.append(line)
    return lines


def detect_type_slot_tags(title: str, lines: list[str], url: str) -> tuple[str, str, list[str]]:
    head = " ".join([title] + lines[:3])
    row_type = ""
    for candidate in ("고유", "접두어", "접미어", "보조젬", "보조 젬"):
        if candidate in head or candidate.replace(" ", "") in url:
            row_type = "보조젬" if "보조" in candidate else candidate
            break

    slot = ""
    for line in lines[:8]:
        m = re.search(r"(?:슬롯|분류|유형|부위)\s*[:：]\s*([^\s|]+)", line)
        if m:
            slot = m.group(1).strip()
            break

    tags = [t for t in (row_type, slot) if t]
    return row_type, slot, list(dict.fromkeys(tags))


def parse_page(url: str, skip_stats: Counter) -> list[dict]:
    soup = fetch_soup(url)
    if not soup:
        skip_stats["fetch_fail"] += 1
        return []

    h1 = soup.select_one("h1")
    title = clean_text(h1.get_text(" ") if h1 else "")
    if not title or RAW_META_RE.match(title):
        skip_stats["no_title"] += 1
        return []

    lines = extract_card_lines(soup, title)
    if not lines:
        skip_stats["no_lines"] += 1
        return []

    row_type, slot, tags = detect_type_slot_tags(title, lines, url)
    return [
        {
            "name": title,
            "slot": slot,
            "mod": line,
            "type": row_type,
            "tags": tags,
            "source": url,
        }
        for line in lines
    ]


def main():
    urls = collect_urls()
    print(f"[URLS] {len(urls)}개 (상한 유지: seed={MAX_URLS_PER_SEED}, rows={MAX_TOTAL_ROWS})")

    rows = []
    seen = set()
    skip_stats = Counter()

    for url in urls:
        for item in parse_page(url, skip_stats):
            key = (item["source"], item["mod"])
            if key in seen:
                skip_stats["duplicate"] += 1
                continue
            seen.add(key)
            rows.append(item)
            if len(rows) >= MAX_TOTAL_ROWS:
                break
        if len(rows) >= MAX_TOTAL_ROWS:
            break
        time.sleep(0.35)

    print(f"[SKIP_AUDIT] {dict(skip_stats)}")
    for r in rows[:30]:
        print(f"{r['name']} - {r['slot']} - {r['mod']}")

    if not rows:
        print("[ABORT] 저장할 데이터가 없습니다.")
        if not os.path.exists("data.json"):
            with open("data.json", "w", encoding="utf-8") as f:
                json.dump([], f, ensure_ascii=False, indent=2)
        return

    with open("data.json", "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=2)

    size_mb = os.path.getsize("data.json") / (1024 * 1024)
    print(f"[OK] data.json 저장 완료: {len(rows)}행 ({size_mb:.2f}MB)")


if __name__ == "__main__":
    main()
