import json
import os
import re
import time
from collections import Counter
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

# (시드 URL, 기본 type, 기본 slot)
SEED_SOURCES = [
    ("https://poe2db.tw/kr/Unique_item", "고유", "아이템"),
    ("https://poe2db.tw/kr/Body_Armours", "고유", "갑옷"),
    ("https://poe2db.tw/kr/Jewels", "고유", "주얼"),
    ("https://poe2db.tw/kr/Modifiers", "모드", "장비"),
    ("https://poe2db.tw/kr/Support_Gems", "보조젬", "보조 젬"),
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
    "Act",
    "Acts",
    "Waystone",
    "Waystones",
    "Area",
    "Areas",
    "Monster",
    "Monsters",
    "NPC",
    "NPCs",
}

HUB_NOISE_RE = re.compile(
    r"(Summary\s*/\d+|/\d+$|^poe2db\.tw$|알 수 없음\s+(Support|Active)|"
    r"Characters start with|Skill gems have their own|Jeweller's Orb\s*:|"
    r"Uncut Skill Gem|Gemcutting\s*/|GemTags\s*/|Ref\s*/|"
    r"^Act\s+\d+\s*:|Tribe\)|희귀 몬스터|몬스터의\s|지역에서 발견하는|경로석)",
    re.I,
)

NOISE_RE = re.compile(
    r"(요구 사항|퀄리티:|방어도:|회피:|에너지 보호막:|Base Movement Speed|"
    r"Stats\s*\||Family\s*\||Domains\s*\||Craft Tags|룬벼림|바알 오브|"
    r"아이템 레벨|Dropped by|Release Version|BaseType|cookie|privacy)",
    re.I,
)

TAG_KEYWORDS = (
    ("저항", "저항"),
    ("생명력", "생명력"),
    ("마나", "마나"),
    ("치명타", "치명타"),
    ("이동 속도", "이속"),
    ("공격 속도", "공속"),
    ("시전 속도", "시속"),
    ("피해", "피해"),
    ("회피", "회피"),
    ("방어도", "방어도"),
    ("보호막", "보호막"),
    ("호신부", "호신부"),
    ("증폭", "증폭"),
    ("추가", "추가"),
)

# 사용자 요청에 따라 아이템/URL 수집 상한 유지 (마지막에 직접 해제)
MAX_URLS_PER_SEED = 25
MAX_TOTAL_ROWS = 1500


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


def detect_slot(title: str, text: str, fallback: str) -> str:
    for slot in (
        "갑옷", "투구", "장갑", "장화", "방패", "반지", "목걸이",
        "허리띠", "주얼", "지팡이", "활", "검", "도끼", "철퇴", "보조 젬",
    ):
        if slot in title or f"\n{slot}\n" in text:
            return slot
    return fallback


def detect_affix_type(text: str) -> str:
    has_prefix = ("접두어" in text) or ("Prefix" in text)
    has_suffix = ("접미어" in text) or ("Suffix" in text)
    if has_suffix and not has_prefix:
        return "접미어"
    return "접두어"


def build_tags(row_type: str, slot: str, mod: str, mods: list[str], tiers: list[dict]) -> list[str]:
    tags = [row_type]
    if slot and slot != "아이템":
        tags.append(slot)
    if tiers:
        tags.append("티어표기")
    corpus = " ".join([mod] + mods[:5])
    for needle, label in TAG_KEYWORDS:
        if needle in corpus and label not in tags:
            tags.append(label)
    # 중복 제거 및 순서 유지
    return list(dict.fromkeys(tags))


def extract_tiers(soup: BeautifulSoup) -> list[dict]:
    tiers = []
    seen = set()
    for tr in soup.select("table tr"):
        cols = [clean(td.get_text(" ")) for td in tr.select("th, td")]
        if len(cols) < 2:
            continue
        joined = " ".join(cols)
        if HUB_NOISE_RE.search(joined):
            continue
        m_tier = re.search(r"\b(T\d+|P\d+|S\d+|티어\s*\d+)\b", joined, re.I)
        m_range = re.search(
            r"[+\-]?\(?\d+(?:\.\d+)?\s*-\s*\d+(?:\.\d+)?\)?\s*%?",
            joined,
        )
        if m_tier and m_range:
            tier_label = m_tier.group(1).upper()
            rng = m_range.group(0)
            key = (tier_label, rng)
            if key not in seen:
                seen.add(key)
                tiers.append({
                    "tier": tier_label,
                    "range": rng,
                    "detail": " | ".join(cols[:4]),
                })
        if len(tiers) >= 12:
            break
    return tiers


def extract_mods(soup: BeautifulSoup, raw_title: str) -> list[str]:
    mods = []
    seen = set()
    for el in soup.select("li, p, div.explicitMod, .item-box li, .unique-mods li, td"):
        if el.find(["table", "ul", "ol"]):
            continue
        line = clean(el.get_text(" "))
        if not (4 <= len(line) <= 110) or line == raw_title:
            continue
        if NOISE_RE.search(line) or HUB_NOISE_RE.search(line):
            continue
        if re.search(
            r"[+\-]?\(?\d|저항|생명력|마나|치명타|속도|피해|회피|방어도|보호막|호신부|강화|증폭|보조",
            line,
        ):
            if line not in seen:
                seen.add(line)
                mods.append(line)
        if len(mods) >= 12:
            break
    return mods


def collect_seed_targets() -> list[tuple[str, str, str]]:
    targets = []
    seen_urls = set()

    for seed_url, kind, default_slot in SEED_SOURCES:
        soup = fetch_soup(seed_url)
        if not soup:
            continue

        if kind in ("모드", "보조젬") and seed_url not in seen_urls:
            seen_urls.add(seed_url)
            targets.append((seed_url, kind, default_slot))

        for tag in soup.select("header, nav, footer, .navbar, .sidebar"):
            tag.decompose()

        container = soup.select_one("main, #content, .content, article") or soup
        count = 0
        for a in container.select("a[href]"):
            full = urljoin(seed_url, a.get("href", "")).split("#")[0]
            parsed = urlparse(full)
            if "poe2db.tw" not in parsed.netloc or "/kr/" not in parsed.path:
                continue
            slug = parsed.path.split("/kr/", 1)[1].strip("/")
            if "/" in slug or slug in SKIP_SLUGS or HUB_NOISE_RE.search(slug):
                continue
            if full not in seen_urls:
                seen_urls.add(full)
                targets.append((full, kind, default_slot))
                count += 1
                if count >= MAX_URLS_PER_SEED:
                    break
        time.sleep(0.5)

    return targets


def parse_target(url: str, kind: str, default_slot: str) -> list[dict]:
    soup = fetch_soup(url)
    if not soup:
        return []

    h1 = soup.select_one("h1")
    raw_title = clean(h1.get_text(" ") if h1 else "")
    raw_title = re.sub(r"\s*-\s*PoE2DB.*$", "", raw_title)
    if not raw_title or len(raw_title) > 70 or HUB_NOISE_RE.search(raw_title):
        return []

    page_text = soup.get_text("\n")
    slot = detect_slot(raw_title, page_text, default_slot)
    mods = extract_mods(soup, raw_title)
    if not mods:
        return []

    if kind == "보조젬" or "보조 젬" in raw_title or "Support_Gems" in url:
        rows = []
        for m in mods[:8]:
            tags = build_tags("보조젬", "보조 젬", m, mods, [])
            rows.append({
                "mod": m,
                "name": raw_title,
                "type": "보조젬",
                "slot": "보조 젬",
                "tags": tags,
                "mods": mods,
                "tiers": [],
                "source": url,
            })
        return rows

    if kind == "모드" or "Modifiers" in url:
        affix_type = detect_affix_type(page_text[:5000])
        tiers = extract_tiers(soup)
        label = f"{affix_type} ({slot})"
        rows = []
        for m in mods[:10]:
            tags = build_tags(affix_type, slot, m, mods, tiers)
            rows.append({
                "mod": m,
                "name": label,
                "type": affix_type,
                "slot": slot,
                "tags": tags,
                "mods": [],
                "tiers": tiers,
                "source": url,
            })
        return rows

    name = raw_title.split(" ")[0]
    rows = []
    for m in mods[:10]:
        tags = build_tags("고유", slot, m, mods, [])
        rows.append({
            "mod": m,
            "name": name,
            "type": "고유",
            "slot": slot,
            "tags": tags,
            "mods": mods,
            "tiers": [],
            "source": url,
        })
    return rows


def validate_rows(rows: list[dict]) -> tuple[bool, str, dict]:
    total = len(rows)
    if total < 15:
        return False, f"행 수 부족({total}개)", {}

    bad = sum(
        1
        for r in rows
        if not r.get("name")
        or NOISE_RE.search(r["name"])
        or HUB_NOISE_RE.search(r["name"])
        or HUB_NOISE_RE.search(r.get("mod", ""))
    )
    if bad / total > 0.15:
        return False, f"노이즈 비율 과다({bad}/{total})", {}

    empty_tags = sum(1 for r in rows if not isinstance(r.get("tags"), list) or len(r["tags"]) == 0)
    missing_type_tag = sum(
        1 for r in rows
        if not isinstance(r.get("tags"), list) or r.get("type") not in r["tags"]
    )
    if empty_tags / total > 0.05 or missing_type_tag / total > 0.05:
        return False, f"태그 누락/불일치(빈태그={empty_tags}, 타입미포함={missing_type_tag})", {}

    types = Counter(r.get("type") for r in rows)
    affix_rows = [r for r in rows if r.get("type") in ("접두어", "접미어")]
    tier_filled = sum(1 for r in affix_rows if r.get("tiers"))
    tag_hist = Counter(t for r in rows for t in (r.get("tags") or []))

    report = {
        "types": dict(types),
        "slots": dict(Counter(r.get("slot") for r in rows)),
        "affix_tier_filled": f"{tier_filled}/{len(affix_rows)}",
        "top_tags": dict(tag_hist.most_common(10)),
    }
    return True, f"정상({total}행, {dict(types)})", report


def main():
    targets = collect_seed_targets()
    print(f"[TARGETS] {len(targets)}개 (상한 유지: seed={MAX_URLS_PER_SEED}, rows={MAX_TOTAL_ROWS})")

    rows = []
    seen = set()

    for url, kind, slot in targets:
        for item in parse_target(url, kind, slot):
            key = (item["type"], item["name"], item["mod"])
            if key not in seen:
                seen.add(key)
                rows.append(item)
                if len(rows) >= MAX_TOTAL_ROWS:
                    break
        if len(rows) >= MAX_TOTAL_ROWS:
            break
        time.sleep(0.35)

    ok, reason, report = validate_rows(rows)
    print(f"[CHECK] {reason}")
    if report:
        print(f"[TAG_AUDIT] {json.dumps(report, ensure_ascii=False)}")

    if not ok:
        print("[ABORT] 기존 data.json을 보호하기 위해 저장하지 않습니다.")
        if not os.path.exists("data.json"):
            with open("data.json", "w", encoding="utf-8") as f:
                json.dump([], f, ensure_ascii=False, indent=2)
        return

    with open("data.json", "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=2)

    print(f"[OK] data.json 저장 완료: {len(rows)}행")


if __name__ == "__main__":
    main()
