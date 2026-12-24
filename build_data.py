import json
import os
import re
import time
from urllib.parse import urljoin, urlparse
import requests
from bs4 import BeautifulSoup

SEED_PAGES = [
    ("https://poe2db.tw/kr/Unique_item", "고유", "아이템"),
    ("https://poe2db.tw/kr/Body_Armours", "고유", "갑옷"),
    ("https://poe2db.tw/kr/Jewels", "고유", "주얼"),
    ("https://poe2db.tw/kr/Modifiers", "모드", "장비"),
    ("https://poe2db.tw/kr/Support_Gems", "보조젬", "젬"),
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8",
}

SKIP_SLUGS = {
    "Unique_item", "Body_Armours", "Jewels", "Modifiers", "Support_Gems",
    "Items", "Uniques", "Keywords", "Crafting", "Atlas", "Passive_Skill_Tree"
}

NOISE_PREFIXES = (
    "요구 사항:", "레벨:", "퀄리티:", "방어도:", "회피:", "에너지 보호막:",
    "Base Movement Speed", "Stats |", "Family |", "Domains |", "GenerationType",
    "Craft Tags", "룬벼림:", "바알 오브", "아이템 레벨", "지역", "Weight",
    "Dropped by", "Acronym", "Icon", "Release Version", "BaseType", "편집", "Wikis"
)

def clean(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("—", "—")).strip()

def fetch_soup(url: str):
    try:
        r = requests.get(url, headers=HEADERS, timeout=20)
        r.raise_for_status()
        return BeautifulSoup(r.text, "html.parser")
    except Exception as e:
        print(f"[SKIP] {url}: {e}")
        return None

def detect_mod_affix_type(text: str, fallback: str = "접두어") -> str:
    if any(k in text for k in ("접미어", "Suffix", "저항", "속도", "치명타 배율", "생명력 재생")):
        if "접두어" not in text and "Prefix" not in text:
            return "접미어" if "접미" in text or "Suffix" in text else fallback
    if "접두어" in text or "Prefix" in text:
        return "접두어"
    return fallback

def extract_tiers_from_tables(soup: BeautifulSoup) -> list[dict]:
    tiers = []
    for tr in soup.select("table tr"):
        cols = [clean(td.get_text(" ")) for td in tr.select("th, td")]
        if len(cols) < 2:
            continue
        joined = " ".join(cols)
        m_tier = re.search(r"\b(T\d+|P\d+|S\d+|티어\s*\d+)\b", joined, re.I)
        m_range = re.search(r"[+\-]?\(?\d+(?:\.\d+)?\s*[—–\-~]\s*\d+(?:\.\d+)?\)?\s*%?", joined)
        if m_tier and m_range:
            tiers.append({
                "tier": m_tier.group(1).upper(),
                "range": m_range.group(0),
                "detail": " | ".join(cols[:4])
            })
    # 중복 티어 제거
    uniq = []
    seen = set()
    for t in tiers:
        k = (t["tier"], t["range"])
        if k not in seen:
            seen.add(k)
            uniq.append(t)
    return uniq[:12]

def collect_targets() -> list[tuple[str, str, str]]:
    found = []
    seen_urls = set()
    for seed_url, kind, default_slot in SEED_PAGES:
        soup = fetch_soup(seed_url)
        if not soup:
            continue
        for a in soup.select("a[href]"):
            full = urljoin(seed_url, a.get("href", ""))
            parsed = urlparse(full)
            if "poe2db.tw" not in parsed.netloc or "/kr/" not in parsed.path:
                continue
            slug = parsed.path.split("/kr/", 1)[1].strip("/")
            if not slug or "/" in slug or slug in SKIP_SLUGS:
                continue
            if full not in seen_urls:
                seen_urls.add(full)
                found.append((full, kind, default_slot))
        time.sleep(0.6)
    return found[:300]

def parse_page(url: str, kind: str, default_slot: str) -> list[dict]:
    soup = fetch_soup(url)
    if not soup:
        return []

    title_el = soup.select_one("h1, .page-title, title")
    raw_title = clean(title_el.get_text(" ") if title_el else "")
    raw_title = re.sub(r"\s*-\s*PoE2DB.*$", "", raw_title)
    name = raw_title.split(" ")[0] if raw_title else ""
    if not name or len(name) > 40:
        return []

    slot = default_slot
    page_text = soup.get_text("\n")
    for s in ("갑옷", "투구", "장갑", "장화", "방패", "반지", "목걸이", "허리띠", "주얼", "지팡이", "활", "검", "도끼", "철퇴", "보조 젬", "젬"):
        if s in raw_title or f"\n{s}\n" in page_text:
            slot = "보조 젬" if s == "젬" else s
            break

    # 보조 젬 페이지 판별
    is_support = (kind == "보조젬") or ("보조 젬" in raw_title) or ("Support" in url)

    mods = []
    seen_mods = set()
    for el in soup.select(".unique-mods, .item-box, .mods, .explicitMod, li, p, div"):
        if len(el.find_all(["table", "ul", "ol"])) > 0:
            continue
        txt = clean(el.get_text(" "))
        if not txt or len(txt) < 4 or len(txt) > 120 or txt == raw_title:
            continue
        if txt.startswith(NOISE_PREFIXES):
            continue
        if "호신부" in txt and ("동결 지속시간" in txt or "출혈 지속시간" in txt or "점화 지대" in txt):
            continue
        if re.search(r"(슬롯|사용 불가|강화 부여|저항|생명력|마나|치명타|속도|피해|회피|방어도|보호막|획득|부여|보조|증폭|추가)", txt):
            if txt not in seen_mods:
                seen_mods.add(txt)
                mods.append(txt)
        if len(mods) >= 12:
            break

    if not mods:
        return []

    tiers = extract_tiers_from_tables(soup)
    rows = []

    if is_support:
        for m in mods[:6]:
            rows.append({
                "mod": m,
                "name": raw_title,
                "type": "보조젬",
                "slot": "보조 젬",
                "mods": mods[:12],
                "tiers": []
            })
        return rows

    if kind == "모드":
        # 접두어 / 접미어 구분 및 티어 정보 부착
        affix_type = detect_mod_affix_type(page_text[:4000], "접두어")
        for m in mods[:8]:
            rows.append({
                "mod": m,
                "name": f"{affix_type} ({slot})",
                "type": affix_type,
                "slot": slot,
                "mods": [],
                "tiers": tiers
            })
        return rows

    # 고유 아이템: 전체 옵션 배열(mods)을 함께 저장해 호버 시 노출
    for m in mods[:10]:
        rows.append({
            "mod": m,
            "name": name,
            "type": "고유",
            "slot": slot,
            "mods": mods[:12],
            "tiers": []
        })
    return rows

def main():
    targets = collect_targets()
    all_rows = []
    seen = set()
    for url, kind, slot in targets:
        for r in parse_page(url, kind, slot):
            key = (r["type"], r["name"], r["mod"])
            if key not in seen:
                seen.add(key)
                all_rows.append(r)
        time.sleep(0.35)

    if len(all_rows) < 10:
        print(f"[WARN] 수집량 부족({len(all_rows)}개). 기존 data.json 보호.")
        if not os.path.exists("data.json"):
            with open("data.json", "w", encoding="utf-8") as f:
                json.dump([], f, ensure_ascii=False, indent=2)
        return

    with open("data.json", "w", encoding="utf-8") as f:
        json.dump(all_rows, f, ensure_ascii=False, indent=2)
    print(f"[OK] data.json 갱신 완료: {len(all_rows)}개")

if __name__ == "__main__":
    main()
