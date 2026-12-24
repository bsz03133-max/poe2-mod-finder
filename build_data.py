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
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8",
}

SKIP_SLUGS = {
    "Unique_item", "Body_Armours", "Jewels", "Items", "Uniques",
    "Keywords", "Modifiers", "Crafting", "Atlas", "Passive_Skill_Tree"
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

def collect_unique_urls() -> list[tuple[str, str, str]]:
    found = []
    seen_urls = set()
    for seed_url, item_type, default_slot in SEED_PAGES:
        soup = fetch_soup(seed_url)
        if not soup:
            continue
        for a in soup.select("a[href]"):
            href = a.get("href", "")
            full = urljoin(seed_url, href)
            parsed = urlparse(full)
            if "poe2db.tw" not in parsed.netloc or "/kr/" not in parsed.path:
                continue
            slug = parsed.path.split("/kr/", 1)[1].strip("/")
            if not slug or "/" in slug or slug in SKIP_SLUGS:
                continue
            # 고유 아이템 상세 페이지 후보만 필터
            if re.search(r"(Charm|Flask|Jewel|Ring|Belt|Boots|Gloves|Helmet|Shield|Bow|Wand|Staff|Sword|Axe|Mace|Sceptre|Dagger|Claw|Quiver|Armour)s?$", slug, re.I):
                continue
            if full not in seen_urls:
                seen_urls.add(full)
                found.append((full, item_type, default_slot))
        time.sleep(0.8)
    return found[:250]  # Actions 시간 초과 방지용 상한

def parse_unique_page(url: str, item_type: str, default_slot: str) -> list[dict]:
    soup = fetch_soup(url)
    if not soup:
        return []

    # 페이지 상단 제목에서 한글 아이템명 추출
    title_el = soup.select_one("h1, .page-title, title")
    raw_title = clean(title_el.get_text(" ") if title_el else "")
    raw_title = re.sub(r"\s*-\s*PoE2DB.*$", "", raw_title)
    # "실용주의 마지 판금 갑옷" 형태에서 앞부분 이름 분리
    parts = raw_title.split(" ")
    name = parts[0] if parts else ""
    if not name or len(name) > 30:
        return []

    slot = default_slot
    page_text = soup.get_text("\n")
    for candidate_slot in ("갑옷", "투구", "장갑", "장화", "방패", "반지", "목걸이", "허리띠", "주얼", "지팡이", "활", "검", "도끼", "철퇴"):
        if re.search(rf"\b{candidate_slot}\b", raw_title) or f"\n{candidate_slot}\n" in page_text:
            slot = candidate_slot
            break

    # 고유 옵션 블록 후보 찾기 (명칭/요구사항 아래 ~ 설명/룬벼림 전)
    mods = []
    seen_mods = set()
    for el in soup.select(".unique-mods, .item-box, .itemInfo, .mods, .explicitMod, li, p, div"):
        # 너무 큰 래퍼는 제외
        if len(el.find_all(["table", "ul", "ol"])) > 0:
            continue
        txt = clean(el.get_text(" "))
        if not txt or len(txt) < 4 or len(txt) > 95:
            continue
        if txt.startswith(NOISE_PREFIXES):
            continue
        if "호신부" in txt and ("동결 지속시간" in txt or "출혈 지속시간" in txt or "중독 상태에서" in txt or "점화 지대" in txt):
            continue
        if re.search(r"(요구 사항|방어도:|회피:|퀄리티:|Stats\s*\|)", txt):
            continue
        if re.search(r"(슬롯|사용 불가|강화 부여|저항|생명력|마나|치명타|속도|피해|회피|방어도|보호막|획득|부여)", txt):
            if txt not in seen_mods and txt != raw_title:
                seen_mods.add(txt)
                mods.append(txt)
        if len(mods) >= 10:
            break

    return [
        {"mod": m, "name": name, "type": item_type, "slot": slot}
        for m in mods
    ]

def main():
    targets = collect_unique_urls()
    all_rows = []
    seen = set()
    for url, item_type, slot in targets:
        rows = parse_unique_page(url, item_type, slot)
        for r in rows:
            key = (r["name"], r["mod"])
            if key not in seen:
                seen.add(key)
                all_rows.append(r)
        time.sleep(0.4)

    if len(all_rows) < 10:
        print(f"[WARN] 수집량 부족({len(all_rows)}개). 기존 data.json 보호.")
        if not os.path.exists("data.json"):
            with open("data.json", "w", encoding="utf-8") as f:
                json.dump([], f, ensure_ascii=False, indent=2)
        return

    with open("data.json", "w", encoding="utf-8") as f:
        json.dump(all_rows, f, ensure_ascii=False, indent=2)
    print(f"[OK] data.json 갱신 완료: {len(all_rows)}개 (아이템 {len({r['name'] for r in all_rows})}종)")

if __name__ == "__main__":
    main()
