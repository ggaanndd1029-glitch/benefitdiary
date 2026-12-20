import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import quote_plus
import requests

KST = timezone(timedelta(hours=9))
DATA_PATH = "data/benefits.json"
SITEMAP_PATH = "sitemap.xml"

# 기본 공공데이터포털 엔드포인트 (필요 시 Secrets의 PUBLIC_DATA_API_URL로 오버라이드)
DEFAULT_API_URL = "https://api.odcloud.kr/api/gov24/v3/serviceList"


def today_kst() -> str:
    return datetime.now(KST).strftime("%Y-%m-%d")


def now_kst_label() -> str:
    return datetime.now(KST).strftime("%Y-%m-%d %H:%M")


def parse_ymd(value: str) -> str:
    if not value:
        return ""
    digits = re.sub(r"[^\d]", "", str(value))
    if len(digits) >= 8:
        cand = f"{digits[0:4]}-{digits[4:6]}-{digits[6:8]}"
        try:
            datetime.strptime(cand, "%Y-%m-%d")
            return cand
        except ValueError:
            return ""
    return ""


def load_existing() -> tuple[list[dict], str]:
    if not os.path.exists(DATA_PATH):
        return [], ""
    try:
        with open(DATA_PATH, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, list):
            return [x for x in raw if isinstance(x, dict)], ""
        if isinstance(raw, dict):
            prev_updated = str(raw.get("updated_at") or "").strip()
            items = raw.get("items")
            if isinstance(items, list):
                return [x for x in items if isinstance(x, dict)], prev_updated
    except Exception as exc:
        print(f"[경고] 기존 benefits.json 로드 실패: {exc}")
    return [], ""


def request_with_retry(url: str, params: dict, timeout: int = 20, retries: int = 3) -> dict | None:
    headers = {
        "Accept": "application/json",
        "User-Agent": "BenefitDiaryBot/1.0 (+https://benefitdiary.site)",
    }
    for attempt in range(1, retries + 1):
        try:
            resp = requests.get(url, params=params, headers=headers, timeout=timeout)
            if resp.status_code in (429, 500, 502, 503, 504):
                raise requests.HTTPError(f"HTTP {resp.status_code}", response=resp)
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, dict):
                return data
        except Exception as exc:
            print(f"[재시도 {attempt}/{retries}] API 요청 실패: {exc}")
            if attempt < retries:
                time.sleep(2 ** attempt)
    return None


def normalize_api_row(row: dict, today: str) -> dict | None:
    raw_id = str(
        row.get("서비스ID")
        or row.get("svcId")
        or row.get("id")
        or ""
    ).strip()
    title = str(
        row.get("서비스명")
        or row.get("svcNm")
        or row.get("title")
        or ""
    ).strip()
    if not raw_id or not title:
        return None

    agency = str(row.get("소관기관명") or row.get("jurMnofNm") or row.get("agency") or "공식 기관").strip()
    category = str(row.get("서비스분야") or row.get("srvTarNm") or row.get("category") or "공공혜택").strip()
    amount = str(row.get("지원내용") or row.get("alwServCn") or row.get("amount") or "공식 안내 기준 지원").strip()
    summary = str(row.get("서비스목적요약") or row.get("svcDtlCn") or row.get("summary") or amount).strip()
    target = str(row.get("지원대상") or row.get("tgtrDtlCn") or row.get("target") or "").strip()
    how_to_apply = str(row.get("신청방법") or row.get("aplyMtdCn") or row.get("how_to_apply") or "").strip()
    apply_url = str(row.get("온라인신청사이트URL") or row.get("aplyUrlAddr") or row.get("apply_url") or "").strip()
    deadline_raw = str(row.get("신청기한") or row.get("end_date") or row.get("deadline") or "상시").strip()
    end_date = parse_ymd(deadline_raw) or ("상시" if "상시" in deadline_raw or not deadline_raw else deadline_raw)

    return {
        "id": raw_id,
        "title": title,
        "category": category,
        "agency": agency,
        "amount": amount,
        "summary": summary,
        "target": target,
        "how_to_apply": how_to_apply,
        "end_date": end_date,
        "deadline": end_date,
        "apply_url": apply_url,
        "updated_at": today,
        "status": "active",
    }


def fetch_latest_from_api(today: str) -> list[dict]:
    api_key = os.environ.get("PUBLIC_DATA_API_KEY", "").strip()
    api_url = os.environ.get("PUBLIC_DATA_API_URL", DEFAULT_API_URL).strip() or DEFAULT_API_URL
    if not api_key:
        print("[경고] PUBLIC_DATA_API_KEY 시크릿이 비어 있습니다.")
        return []

    collected: list[dict] = []
    per_page = 500
    max_pages = 5

    for page in range(1, max_pages + 1):
        params = {
            "serviceKey": api_key,
            "page": page,
            "perPage": per_page,
            "returnType": "JSON",
        }
        payload = request_with_retry(api_url, params=params)
        if not payload:
            # 1페이지부터 실패한 경우 재시도용 인코딩 키 폴백
            if page == 1 and "%" not in api_key:
                fallback_url = f"{api_url}?page=1&perPage={per_page}&returnType=JSON&serviceKey={quote_plus(api_key)}"
                try:
                    r = requests.get(fallback_url, timeout=20)
                    r.raise_for_status()
                    payload = r.json()
                except Exception as exc:
                    print(f"[경고] 폴백 호출 실패: {exc}")
                    break
            else:
                break

        rows = payload.get("data") if isinstance(payload.get("data"), list) else []
        if not rows:
            break

        for row in rows:
            if isinstance(row, dict):
                norm = normalize_api_row(row, today)
                if norm:
                    collected.append(norm)

        total_count = int(payload.get("totalCount") or 0)
        if total_count and page * per_page >= total_count:
            break
        if len(rows) < per_page:
            break

    return collected


def is_expired(item: dict, today: str) -> bool:
    end_date = str(item.get("end_date") or item.get("deadline") or "").strip()
    if not end_date or end_date == "상시":
        return False
    if re.match(r"^\d{4}-\d{2}-\d{2}$", end_date):
        return end_date < today
    return False


def update_sitemap_lastmod(today: str) -> None:
    if not os.path.exists(SITEMAP_PATH):
        return
    with open(SITEMAP_PATH, "r", encoding="utf-8") as f:
        xml = f.read()
    updated = re.sub(r"<lastmod>\d{4}-\d{2}-\d{2}</lastmod>", f"<lastmod>{today}</lastmod>", xml)
    if updated != xml:
        with open(SITEMAP_PATH, "w", encoding="utf-8") as f:
            f.write(updated)


def main() -> None:
    today = today_kst()
    now_label = now_kst_label()

    existing_items, prev_updated = load_existing()
    fetched_items = fetch_latest_from_api(today)

    by_id: dict[str, dict] = {}
    for item in existing_items:
        key = str(item.get("id", "")).strip()
        if key:
            by_id[key] = item

    existing_count = len(by_id)
    fetched_count = len(fetched_items)
    merged_new_count = 0

    # 비정상 급락 가드: 기존 데이터가 20건 이상인데 새 응답이 0건이거나 10% 미만이면 병합 스킵
    suspicious_drop = existing_count >= 20 and fetched_count < max(1, existing_count // 10)
    if fetched_items and not suspicious_drop:
        for item in fetched_items:
            key = item["id"]
            prev = by_id.get(key)
            if prev:
                # 기존 수동/보강 필드는 보존하면서 최신 API 값 반영
                merged = dict(prev)
                merged.update({k: v for k, v in item.items() if v not in ("", None)})
                merged["updated_at"] = today
                by_id[key] = merged
            else:
                by_id[key] = item
                merged_new_count += 1
    else:
        print(f"[보호] API 응답={fetched_count}건, 기존={existing_count}건 -> 기존 데이터 유지")

    if not by_id:
        print("[중단] 저장할 데이터가 0건이라 기존 data/benefits.json을 덮어쓰지 않습니다.")
        raise SystemExit(0)

    merged_list = list(by_id.values())
    for item in merged_list:
        if is_expired(item, today):
            item["status"] = "archived"
        elif item.get("status") != "archived":
            item["status"] = "active"

    merged_list.sort(key=lambda x: str(x.get("updated_at", "")), reverse=True)

    # 실제 변경이 없거나 API 실패 시 불필요한 타임스탬프 변경 억제 여부 판단
    data_changed = (merged_list != existing_items)
    effective_updated = now_label if (data_changed or fetched_count > 0) else (prev_updated or now_label)

    os.makedirs(os.path.dirname(DATA_PATH), exist_ok=True)
    payload = {
        "updated_at": effective_updated,
        "count": len(merged_list),
        "items": merged_list,
    }
    with open(DATA_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    update_sitemap_lastmod(today)
    print(f"[완료] 총 {len(merged_list)}건 (신규 {merged_new_count}건, 기준 {effective_updated} KST)")


if __name__ == "__main__":
    main()
