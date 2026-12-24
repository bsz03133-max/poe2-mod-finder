import json
import os
import re
import sys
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

SKIP_SLUGS_KNOWN = {
    "quality",
    "liquid_emotions",
    "expedition_logbook",
    "corrupted",
    "strongbox",
    "strongboxes",
    "relics",
    "waystones",
    "tablets",
}

SKIP_ROW_KEYWORDS = (
    ("퀄리티", "프로스페로의 동전"),
    ("단지 유물", "향 유물"),
    ("균열 서판", "사원 서판"),
    ("경로석(Low)", "경로석(Top)"),
)

META_EXACT_RE = re.compile(
    r"^(cookie|privacy|terms|copyright|poe2db\.tw|release version|patch notes)$",
    re.I,
)
TAB_COUNT_RE = re.compile(r"^.{1,50}\s*/\s*\d+$")
NON_MOD_NARRATIVE_RE = re.compile(
    r"(사용 횟수\s*\d+\s*회\s*남음|지도 보스들이|발견하는 아이템이\s*\d+\s*%\s*의\s*확률로|Summary\s*/\d+)",
    re.I,
)
TITLE_SUFFIX_RE = re.compile(r"\s*-\s*PoE2DB.*$", re.I)

# 수집 상한 유지
MAX_URLS_PER_SEED = 25
MAX_TOTAL_ROWS = 1500
MAX_MOD_LEN = 300
MAX_DIAG_LOGS = 5


def clean_text(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip()


def extract_slug(url: str) -> str:
    parsed = urlparse(url)
    if not parsed.path.startswith("/kr/"):
        return ""
    return parsed.path[4:].strip("/")


def fetch_soup(url: str) -> tuple[BeautifulSoup | None, int, int, str]:
    try:
        resp = requests.get(url, headers=HEADERS, timeout=20)
        status = resp.status_code
        html_len = len(resp.text or "")
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        title_tag = clean_text(soup.title.get_text(" ") if soup.title else "")
        for tag in soup(["script", "style", "noscript", "header", "footer", "nav"]):
            tag.decompose()
        return soup, status, html_len, title_tag
    except Exception as exc:
        print(f"[SKIP] {url}: {exc}", flush=True)
        return None, 0, 0, ""


def is_skip_target(label: str, slug: str, dynamic_skip_slugs: set[str]) -> bool:
    slug_low = slug.lower()
    if slug_low in SKIP_SLUGS_KNOWN or slug_low in dynamic_skip_slugs:
        return True
    if label in SKIP_MODIFIER_LABELS or label.startswith("경로석"):
        return True
    return False


def collect_modifier_skip_slugs(soup: BeautifulSoup, seed: str) -> set[str]:
    skip_slugs = set()

    for block in soup.select("div, p, li, tr"):
        txt = clean_text(block.get_text(" "))
        if not txt or len(txt) > 350:
            continue
        if any(all(k in txt for k in pair) for pair in SKIP_ROW_KEYWORDS):
            for a in block.select("a[href]"):
                href = (a.get("href") or "").strip()
                if not href or href.startswith("#") or href.startswith("javascript:"):
                    continue
                full = urljoin(seed, href).split("#")[0].split("?")[0]
                slug = extract_slug(full)
                if slug and "/" not in slug:
                    skip_slugs.add(slug.lower())

    for a in soup.select("a[href]"):
        label = clean_text(a.get_text(" "))
        if label in SKIP_MODIFIER_LABELS or label.startswith("경로석"):
            href = (a.get("href") or "").strip()
            if not href or href.startswith("#") or href.startswith("javascript:"):
                continue
            full = urljoin(seed, href).split("#")[0].split("?")[0]
            slug = extract_slug(full)
            if slug and "/" not in slug:
                skip_slugs.add(slug.lower())

    return skip_slugs


def collect_urls() -> tuple[list[str], set[str]]:
    urls = []
    seen = set()
    dynamic_skip_slugs = set()

    modifiers_soup, _, _, _ = fetch_soup("https://poe2db.tw/kr/Modifiers")
    if modifiers_soup:
        dynamic_skip_slugs = collect_modifier_skip_slugs(
            modifiers_soup, "https://poe2db.tw/kr/Modifiers"
        )
        print(
            f"[SKIP_SLUGS] 동적 수집 {len(dynamic_skip_slugs)}개: {sorted(dynamic_skip_slugs)}",
            flush=True,
        )

    for seed in SEED_URLS:
        soup = modifiers_soup if "Modifiers" in seed and modifiers_soup else fetch_soup(seed)[0]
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

            slug = extract_slug(full)
            if not slug or "/" in slug:
                continue

            label = clean_text(a.get_text(" "))
            if is_skip_target(label, slug, dynamic_skip_slugs):
                continue

            if full not in seen:
                seen.add(full)
                urls.append(full)
                count += 1
                if count >= MAX_URLS_PER_SEED:
                    break
        time.sleep(0.5)

    return urls, dynamic_skip_slugs


def extract_title(soup: BeautifulSoup, title_tag: str, url: str) -> str:
    for sel in ("h1", "h2", ".page-title", ".item-name"):
        el = soup
