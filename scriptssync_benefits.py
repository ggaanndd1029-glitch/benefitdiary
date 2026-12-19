import json
import os
from datetime import datetime, timezone, timedelta

KST = timezone(timedelta(hours=9))
TODAY = datetime.now(KST).strftime("%Y-%m-%d")
DATA_PATH = "data/benefits.json"

def load_items():
    if not os.path.exists(DATA_PATH):
        return []
    with open(DATA_PATH, "r", encoding="utf-8") as f:
        return json.load(f)

def fetch_new_items():
    # 추후 공공데이터포털 / 보조금24 API / RSS 주소를 연결하는 자리
    # 현재는 에러 없이 기존 데이터 만료 처리만 안전하게 동작하도록 빈 리스트 반환
    return []

def main():
    items = load_items()
    existing_ids = {item["id"] for item in items}

    # 1. 신규 공고 자동 등록
    for new_item in fetch_new_items():
        if new_item.get("id") not in existing_ids:
            new_item.setdefault("status", "active")
            new_item["updated_at"] = TODAY
            items.insert(0, new_item)
            existing_ids.add(new_item["id"])

    # 2. 기간 지난 글 자동 정리 (active -> archived)
    for item in items:
        end_date = item.get("end_date")
        if end_date and end_date < TODAY and item.get("status") == "active":
            item["status"] = "archived"
            item["updated_at"] = TODAY

    os.makedirs(os.path.dirname(DATA_PATH), exist_ok=True)
    with open(DATA_PATH, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)

if __name__ == "__main__":
    main()