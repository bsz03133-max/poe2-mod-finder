import json
import re
import time
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup

TARGETS = [
    ("https://poe2db.tw/kr/Unique_item", "Unique", "Weapon"),
    ("https://poe2db.tw/kr/Body_Armours", "Unique", "Body Armour"),
    ("https://poe2db.tw/kr/Jewels", "Unique", "Jewel"),
]

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; PoE2ModFinder/1.0)"}

def clean_text(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()

def is_mod_line(line: str) -> bool:
    if len(line) < 3 or len(line) > 160:
        return False
    if line.startswith(("요구 사항:", "스킬 부여:", "퀄리티:", "Unique ")):
        return False
    return bool(re.search(r"[+\-]?\d|증가|감소|추가|저항|생명력|마나|치명타|속도|획득|부여", line))

def scrape_category(url: str, item_type: str, slot: str) -> list[dict]:
    records = []
    try:
        res = requests.get(url, headers=HEADERS, timeout=20)
        res.raise_for_status()
    except Exception as e:
        print(f"[WARN] {url} 실패: {e}")
        return records

    soup = BeautifulSoup(res.text, "html.parser")
    # 카드/리스트 형태의 고유 아이템 블록 파싱
    for card in soup.select("div.card, li, tr"):
        text = clean_text(card.get_text(" | "))
        if not text:
            continue
        lines = [clean_text(x) for x in card.get_text("\n").splitlines() if clean_text(x)]
        if len(lines) < 2:
            continue
        name = lines[0][:80]
        mods = [ln for ln in lines[1:] if is_mod_line(ln)]
        for mod in mods[:25]:
            records.append({
                "mod": mod,
                "name": name,
                "type": item_type,
                "slot": slot,
                "source_url": url,
            })
    return records

def main():
    all_rows = []
    seen = set()
    for url, item_type, slot in TARGETS:
        rows = scrape_category(url, item_type, slot)
        for r in rows:
            key = (r["mod"], r["name"], r["slot"])
            if key not in seen:
                seen.add(key)
                all_rows.append(r)
        time.sleep(1.2)

    with open("data.json", "w", encoding="utf-8") as f:
        json.dump(all_rows, f, ensure_ascii=False, indent=2)
    print(f"저장 완료: {len(all_rows)}개 항목 -> data.json")

if __name__ == "__main__":
    main()
