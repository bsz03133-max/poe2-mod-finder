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
    "https://poe2db.tw/kr/Body_Armours",
]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8",
}

SKIP_SLUGS = {
    "",
    "Unique_item",
    "Body_Armours",
    "Jewels",
    "Modifiers",
    "Support_Gems",
    "Items",
    "Uniques",
    "Keywords",
    "Crafting",
    "Gem",
    "Gems",
    "Spirit_Gems",
    "Lineage_Supports",
    "Desecrated_Modifiers",
    "Liquid_Emotions",
    "Quest",
    "Ascendancy_class",
    "Ascendancy",
    "Atlas",
    "Passive_Skill_Tree",
}

HUB_NOISE_RE = re.compile(
    r"(Summary\s*/\d+|/\d+$|^poe2db\.tw$|알 수 없음\s+(Support|Active)|"
    r"Characters start with|Skill gems have their own|Jeweller's Orb\s*:|"
    r"Uncut Skill Gem|Gemcutting\s*/|GemTags\s*/|Ref\s*/)",
    re.I,
)

NOISE_RE = re.compile(
    r"(요구 사항|퀄리티:|방어도:|회피:|에너지 보호막:|Base Movement Speed|"
    r"Stats\s*\||Family\s*\||Domains\s*\||Craft Tags|룬벼림|바알 오브|"
    r"아이템 레벨|Dropped by|Release Version|BaseType|cookie|privacy)",
    re.I,
)

MAX_ITEMS = 30


def clean(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("—", "-")).strip()


def fetch_soup(url: str):
    try:
        resp = requests.get(url, headers=HEADERS, timeout=20)
        resp.raise_for_status()
        return BeautifulSoup(resp.text, "html.parser")
    except Exception as exc:
        print(f"[SKIP] {url}: {exc}")
        return None


def collect_candidate_urls() -> list[str]:
    urls = []
    seen = set()
    for seed in SEED_URLS:
        soup = fetch_soup(seed)
        if not soup:
            continue
        for a in soup.select("a[href]"):
            full = urljoin(seed, a.get("href", "")).split("#")[0]
            parsed = urlparse(full)
            if "poe2db.tw" not in parsed.netloc or "/kr/" not in parsed.path:
                continue
            slug = parsed.path.split("/kr/", 1)[1].strip("/")
            if "/" in slug or slug in SKIP_SLUGS or HUB_NOISE_RE.search(slug):
                continue
            if full not in seen:
                seen.add(full)
                urls.append(full)
                if len(urls) >= MAX_ITEMS:
                    return urls
        time.sleep(0.6)
    return urls


def detect_slot(title: str, text: str) -> str:
    for slot in ("갑옷", "투구", "장갑", "장화", "방패", "반지", "목걸이", "허리띠", "주얼"):
        if slot in title or f"\n{slot}\n" in text:
            return slot
    return "아이템"


def parse_item_page(url: str) -> list[dict]:
    soup = fetch_soup(url)
    if not soup:
        return []

    h1 = soup.select_one("h1")
    raw_title = clean(h1.get_text(" ") if h1 else "")
    raw_title = re.sub(r"\s*-\s*PoE2DB.*$", "", raw_title)
    if not raw_title or len(raw_title) > 60 or HUB_NOISE_RE.search(raw_title):
        return []

    name = raw_title.split(" ")[0]
    page_text = soup.get_text("\n")
    slot = detect_slot(raw_title, page_text)

    mods = []
    seen_mods = set()
    for el in soup.select("li, p, div.explicitMod, .item-box li, .unique-mods li"):
        if el.find(["table", "ul", "ol"]):
            continue
        line = clean(el.get_text(" "))
        if not (4 <= len(line) <= 100) or line == raw_title:
            continue
        if NOISE_RE.search(line) or HUB_NOISE_RE.search(line):
            continue
        if re.search(r"[+\-]?\(?\d|저항|생명력|마나|치명타|속도|피해|회피|방어도|보호막|호신부|강화", line):
            if line not in seen_mods:
                seen_mods.add(line)
                mods.append(line)
        if len(mods) >= 10:
            break

    if not mods:
        return []

    return [
        {
            "mod": m,
            "name": name,
            "type": "고유",
            "slot": slot,
            "mods": mods,
            "tiers": [],
            "source": url,
        }
        for m in mods
    ]


def validate_rows(rows: list[dict]) -> tuple[bool, str]:
    if len(rows) < 10:
        return False, f"행 수 부족({len(rows)}개)"
    bad_names = sum(
        1 for r in rows
        if not r.get("name") or NOISE_RE.search(r["name"]) or HUB_NOISE_RE.search(r["name"])
    )
    if bad_names / len(rows) > 0.2:
        return False, f"이름 노이즈 비율 과다({bad_names}/{len(rows)})"
    unique_items = {r["name"] for r in rows}
    if len(unique_items) < 3:
        return False, f"고유 아이템 종류 부족({len(unique_items)}종)"
    return True, f"정상({len(rows)}행, {len(unique_items)}종)"


def main():
    urls = collect_candidate_urls()
    rows = []
    seen = set()

    for url in urls:
        for item in parse_item_page(url):
            key = (item["name"], item["mod"])
            if key not in seen:
                seen.add(key)
                rows.append(item)
        time.sleep(0.35)

    ok, reason = validate_rows(rows)
    print(f"[CHECK] {reason}")
    if not ok:
        print("[ABORT] 기존 data.json을 보호하기 위해 저장하지 않습니다.")
        if not os.path.exists("data.json"):
            with open("data.json", "w", encoding="utf-8") as f:
                json.dump([], f, ensure_ascii=False, indent=2)
        return

    with open("data.json", "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=2)

    slot_counts = Counter(r["slot"] for r in rows)
    print(f"[OK] data.json 저장 완료: {dict(slot_counts)}")


if __name__ == "__main__":
    main()
