import json
import os
import re
import time
import requests
from bs4 import BeautifulSoup

TARGETS = [
    ("https://poe2db.tw/kr/Unique_item", "고유", "무기"),
    ("https://poe2db.tw/kr/Body_Armours", "고유", "갑옷"),
    ("https://poe2db.tw/kr/Jewels", "고유", "주얼"),
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8",
}

def clean(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()

def looks_like_mod(line: str) -> bool:
    if len(line) < 3 or len(line) > 120:
        return False
    if any(skip in line for skip in ("요구 사항", "Cookie", "Privacy", "GitHub", "poe2db")):
        return False
    return bool(re.search(r"[+\-]?\d|저항|생명력|마나|치명타|속도|피해|회피|방어도|에너지 보호막|이동", line))

def scrape_one(url: str, item_type: str, slot: str) -> list[dict]:
    rows = []
    try:
        r = requests.get(url, headers=HEADERS, timeout=20)
        r.raise_for_status()
    except Exception as e:
        print(f"[SKIP] {url}: {e}")
        return rows

    soup = BeautifulSoup(r.text, "html.parser")
    for el in soup.select("tr, .card, .itemBox, li"):
        lines = [clean(x) for x in el.get_text("\n").splitlines() if clean(x)]
        if len(lines) < 2:
            continue
        name = lines[0][:60]
        for mod in lines[1:20]:
            if looks_like_mod(mod):
                rows.append({"mod": mod, "name": name, "type": item_type, "slot": slot})
    return rows

def main():
    collected = []
    seen = set()
    for url, item_type, slot in TARGETS:
        for row in scrape_one(url, item_type, slot):
            key = (row["mod"], row["name"], row["slot"])
            if key not in seen:
                seen.add(key)
                collected.append(row)
        time.sleep(1.0)

    if len(collected) < 10:
        print(f"[WARN] 수집량 부족({len(collected)}개). 기존 data.json을 보호합니다.")
        if not os.path.exists("data.json"):
            with open("data.json", "w", encoding="utf-8") as f:
                json.dump([], f, ensure_ascii=False, indent=2)
        return

    with open("data.json", "w", encoding="utf-8") as f:
        json.dump(collected, f, ensure_ascii=False, indent=2)
    print(f"[OK] data.json 갱신 완료: {len(collected)}개")

if __name__ == "__main__":
    main()
