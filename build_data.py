import json
import os
import re
import time
import requests
from bs4 import BeautifulSoup

TARGETS = [
    ("https://poe2db.tw/kr/Unique_item", "고유", "무기/방어구"),
    ("https://poe2db.tw/kr/Body_Armours", "고유", "갑옷"),
    ("https://poe2db.tw/kr/Jewels", "고유", "주얼"),
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8",
}

NOISE_WORDS = (
    "요구 사항", "레벨 요구", "힘 ", "민첩 ", "지능 ", "Cookie", "Privacy",
    "GitHub", "poe2db", "홈", "검색", "필터", "패치", "목록", "슬롯"
)

def clean(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()

def is_noise(line: str) -> bool:
    if len(line) < 3 or len(line) > 120:
        return True
    return any(w in line for w in NOISE_WORDS)

def looks_like_mod(line: str) -> bool:
    if is_noise(line):
        return False
    return bool(re.search(r"[+\-]?\d|저항|생명력|마나|치명타|속도|피해|회피|방어도|에너지 보호막|이동", line))

def extract_name(container) -> str:
    # 중첩된 큰 래퍼는 배제하고 내부 제목/링크 우선 탐색
    for sel in ("a.item_合力, a.name, .itemName, h1, h2, h3, h4, strong, b, a"):
        el = container.select_one(sel)
        if el:
            txt = clean(el.get_text(" "))
            if 2 <= len(txt) <= 50 and not is_noise(txt) and not looks_like_mod(txt):
                return txt
    return ""

def scrape_one(url: str, item_type: str, slot: str) -> list[dict]:
    rows = []
    try:
        r = requests.get(url, headers=HEADERS, timeout=20)
        r.raise_for_status()
    except Exception as e:
        print(f"[SKIP] {url}: {e}")
        return rows

    soup = BeautifulSoup(r.text, "html.parser")
    # 바깥 컨테이너보다 상대적으로 작은 카드/행 단위만 사용
    candidates = soup.select("tr, .itemBox, .card")
    for el in candidates:
        # 내부에 또 다른 카드/행이 중첩돼 있으면 스킵
        if el.find(["tr", "table"]):
            continue
        name = extract_name(el)
        if not name:
            continue

        lines = [clean(x) for x in el.get_text("\n").splitlines() if clean(x)]
        mods = []
        for ln in lines:
            if ln == name:
                continue
            if looks_like_mod(ln) and ln not in mods:
                mods.append(ln)

        for mod in mods[:12]:
            rows.append({
                "mod": mod,
                "name": name,
                "type": item_type,
                "slot": slot,
            })
    return rows

def main():
    collected = []
    seen = set()
    for url, item_type, slot in TARGETS:
        for row in scrape_one(url, item_type, slot):
            key = (row["name"], row["mod"], row["slot"])
            if key not in seen:
                seen.add(key)
                collected.append(row)
        time.sleep(1.0)

    if len(collected) < 10:
        print(f"[WARN] 수집량 부족({len(collected)}개). 기존 data.json 보호.")
        if not os.path.exists("data.json"):
            with open("data.json", "w", encoding="utf-8") as f:
                json.dump([], f, ensure_ascii=False, indent=2)
        return

    with open("data.json", "w", encoding="utf-8") as f:
        json.dump(collected, f, ensure_ascii=False, indent=2)
    print(f"[OK] data.json 갱신 완료: {len(collected)}개")

if __name__ == "__main__":
    main()
