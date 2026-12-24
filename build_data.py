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

# Modifiers 첫 줄 제외 구간(퀄리티~프로스페로의 동전) + 요청한 유물~경로석 구간
SKIP_MODIFIER_LABELS = {
    "퀄리티",
    "액체 감정",
    "탐험 일지",
    "타락",
    "금고",
    "유물",
    "경로석",
    "새겨진 결전",
    "훼손된 속성",
    "프로스페로의 동전",
    "단지 유물",
    "손잡이 항아리 유물",
    "화병 유물",
    "인장 유물",
    "궤짝 유물",
    "융단 유물",
    "향 유물",
    "서판",
    "균열 서판",
    "탐험 서판",
    "환영 서판",
    "의식 서판",
    "방사능 노출 서판",
    "감독관 서판",
    "심연 서판",
    "사원 서판",
    "경로석(Low)",
    "경로석(Mid)",
    "경로석(Top)",
}

META_EXACT_RE = re.compile(
    r"^(cookie|privacy|terms|copyright|poe2db\.tw|release version|patch notes)$",
    re.I,
)
TAB_COUNT_RE = re.compile(r"^.{1,50}\s*/\s*\d+$")
NON_MOD_NARRATIVE_RE = re.compile(
    r"(사용 횟수\s*\d+\s*회\s*남음|지도 보스들이|발견하는 아이템이\s*\d+\s*%\s*의\s*확률로|Summary\s*/\d+)",
    re.I,
)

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


def collect_modifier_skip_urls(soup: BeautifulSoup, seed: str) -> set[str]:
    """Modifiers 페이지에서 제외 대상 라벨에 매칭되는 링크 URL 수집"""
    skip_urls = set()
    for a in soup.select("a[href]"):
        label = clean_text(a.get_text(" "))
        if label in SKIP_MODIFIER_LABELS or label.startswith("경로석"):
            href = (a.get("href") or "").strip()
            if not href or href.startswith("#") or href.startswith("javascript:"):
                continue
            full = urljoin(seed, href).split("#")[0].split("?")[0]
            skip_urls.add(full)
    return skip_urls


def collect_urls() -> list[str]:
    urls = []
    seen = set()

    for seed in SEED_URLS:
        soup = fetch_soup(seed)
        if not soup:
            continue

        skip_urls = collect_modifier_skip_urls(soup, seed) if "Modifiers" in seed else set()
        count = 0

        for a in soup.select("a[href]"):
            label = clean_text(a.get_text(" "))
            if "Modifiers" in seed and (label in SKIP_MODIFIER_LABELS or label.startswith("경로석")):
                continue

            href = (a.get("href") or "").strip()
            if not href or href.startswith("#") or href.startswith("javascript:"):
                continue
            full = urljoin(seed, href).split("#")[0].split("?")[0]
            if full in skip_urls:
                continue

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


def extract_card_lines(soup: BeautifulSoup, title: str) -> tuple[str, list[str]]:
    slot = ""
    card_roots = soup.select(".item-box, .unique-mods")
    for card in card_roots:
        for el in card.select(".item-class, .type, .base-type, .badge, span, div"):
            txt = clean_text(el.get_text(" "))
            if not txt or txt == title or len(txt) > 30:
                continue
            if "/" in txt or ":" in txt:
                continue
            if not el.find(["ul", "ol", "table", "p"]):
                slot = txt
                break
        if slot:
            break

    lines = []
    seen = set()
    roots = card_roots or soup.select("main, article, #content, .content") or [soup]

    for root in roots:
        for el in root.select(".explicitMod, li, p"):
            if el.find(["ul", "ol", "table"]):
                continue
            if el.find_parent(["ul", "ol"]) is None and el.name in ("h1", "h2", "h3", "h4"):
                continue
            line = clean_text(el.get_text(" "))
            if not line or line == title or line == slot:
                continue
            if TAB_COUNT_RE.match(line) or META_EXACT_RE.match(line) or NON_MOD_NARRATIVE_RE.search(line):
                continue
            if len(line) > MAX_MOD_LEN:
                line = line[:MAX_MOD_LEN]
            if line not in seen:
                seen.add(line)
                lines.append(line)

    return slot, lines


def detect_explicit_type(title: str, slot: str, url: str) -> str:
    if "Support_Gems" in url or "보조 젬" in title or "보조 젬" in slot:
        return "보조젬"
    if "Modifiers" in url:
        return "모드"
    if "고유" in title:
        return "고유"
    return ""


def parse_page(url: str, skip_stats: Counter) -> list[dict]:
    soup = fetch_soup(url)
    if not soup:
        skip_stats["fetch_fail"] += 1
        return []

    h1 = soup.select_one("h1")
    title = clean_text(h1.get_text(" ") if h1 else "")
    if not title or META_EXACT_RE.match(title):
        skip_stats["no_title"] += 1
        return []

    slot, lines = extract_card_lines(soup, title)
    if not lines:
        skip_stats["no_lines"] += 1
        return []

    row_type = detect_explicit_type(title, slot, url)
    tags = [t for t in (row_type, slot) if t]

    return [
        {
            "name": title,
            "slot": slot,
            "mod": line,
            "type": row_type,
            "tags": list(dict.fromkeys(tags)),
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
