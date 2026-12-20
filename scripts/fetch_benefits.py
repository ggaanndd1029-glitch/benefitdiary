import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, unquote
import requests

KST = timezone(timedelta(hours=9))
DATA_PATH = "data/benefits.json"
BACKUP_PATH = "data/benefits.backup.json"
SITEMAP_PATH = "sitemap.xml"

API_CANDIDATES = [
    "https://api.odcloud.kr/api/gov24/v3/serviceList",
    "https://api.odcloud.kr/api/gov24/v1/serviceList",
]


def today_kst() -> str:
    return datetime.now(KST).strftime("%Y-%m-%d")


def now_kst_label() -> str:
    return datetime.now(KST).strftime("%Y-%m-%d %H:%M")


def parse_ymd(value: str) -> str:
    if not value:
        return ""
    s = str(value).strip()
    if "상시" in s:
        return "상시"
    # 범위 문자열(예: 2026-01-01 ~ 2026-12-31)이면 끝 날짜 우선 추출
    dates = re.findall(r"(20\d{2})[.\-/]?(\d{2})[.\-/]?(\d{2})", s)
    if dates:
        y, m, d = dates[-1]
        cand = f"{y}-{m}-{d}"
        try:
            datetime.strptime(cand, "%Y-%m-%d")
            return cand
        except ValueError:
            return ""
    return ""


def load_json_items(path: str) -> tuple[list[dict], str]:
    if not os.path.exists(path):
        return [], ""
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, list):
            return [x for x in raw if isinstance(x, dict)], ""
        if isinstance(raw, dict):
            updated = str(raw.get("updated_at") or "").strip()
            items = raw.get("items")
            if isinstance(items, list):
                return [x for x in items if isinstance(x, dict)], updated
    except Exception as exc:
        print(f"[경고] {path} 읽기 실패: {exc}")
    return [], ""


def normalize_row(row: dict, today: str) -> dict | None:
    raw_id = str(
        row.get("서비스ID")
        or row.get("svcId")
        or row.get("SVC_ID")
        or row.get("id")
        or ""
    ).strip()
    title = str(
        row.get("서비스명")
        or row.get("svcNm")
        or row.get("SVC_NM")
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
    end_date = parse_ymd(deadline_raw) or "상시"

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


def fetch_page(url: str, raw_key: str, page: int, per_page: int = 500) -> dict | None:
    headers = {
        "Accept": "application/json",
        "User-Agent": "BenefitDiarySync/2.0 (+https://benefitdiary.site)",
    }
    decoded_key = unquote(raw_key)
    encoded_key = quote(decoded_key, safe="")

    attempts = [
        ({"serviceKey": decoded_key, "page": page, "perPage": per_page, "returnType": "JSON"}, None),
        (None, f"{url}?page={page}&perPage={per_page}&returnType=JSON&serviceKey={encoded_key}"),
    ]

    for params, full_url in attempts:
        for retry in range(1, 3):
            try:
                if full_url:
                    resp = requests.get(full_url, headers=headers, timeout=25)
                else:
                    resp = requests.get(url, params=params, headers=headers, timeout=25)
                if resp.status_code in (429, 500, 502, 503, 504):
                    raise requests.HTTPError(f"HTTP {resp.status_code}")
                resp.raise_for_status()
                data = resp.json()
                if isinstance(data, dict) and isinstance(data.get("data"), list):
                    return data
            except Exception as exc:
                print(f"[재시도 {retry}/2] page={page} 호출 실패: {exc}")
                time.sleep(2 * retry)
    return None


def fetch_all_benefits(today: str) -> list[dict]:
    api_key = os.environ.get("PUBLIC_DATA_API_KEY", "").strip()
    custom_url = os.environ.get("PUBLIC_DATA_API_URL", "").strip()
    if not api_key:
        print("[경고] PUBLIC_DATA_API_KEY가 비어 있습니다.")
        return []

    urls = [custom_url] if custom_url else []
    for u in API_CANDIDATES:
        if u not in urls:
            urls.append(u)

    for url in urls:
        collected: list[dict] = []
        per_page = 500
        for page in range(1, 6):
            payload = fetch_page(url, api_key, page, per_page)
            if not payload:
                break
            rows = payload.get("data") or []
            if not rows:
                break
            for row in rows:
                if isinstance(row, dict):
                    norm = normalize_row(row, today)
                    if norm:
                        collected.append(norm)
            total_count = int(payload.get("totalCount") or 0)
            if total_count and page * per_page >= total_count:
                break
            if len(rows) < per_page:
                break
        if collected:
            print(f"[수집 성공] {url} -> {len(collected)}건")
            return collected

    return []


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

    existing_items, prev_updated = load_json_items(DATA_PATH)
    if not existing_items:
        backup_items, prev_updated = load_json_items(BACKUP_PATH)
        if backup_items:
            print(f"[복구] data/benefits.json이 비어 있어 백업 {len(backup_items)}건을 복원합니다.")
            existing_items = backup_items

    by_id: dict[str, dict] = {}
    for item in existing_items:
        key = str(item.get("id", "")).strip()
        if key:
            by_id[key] = item

    prev_count = len(by_id)
    fetched_items = fetch_all_benefits(today)
    fetched_count = len(fetched_items)
    added_count = 0
    changed_count = 0

    # 급락/빈 응답 방어: 기존 20건 이상인데 새 응답이 0건이거나 10% 미만이면 병합 건너뜀
    suspicious_drop = prev_count >= 20 and fetched_count < max(1, prev_count // 10)
    if fetched_items and not suspicious_drop:
        for item in fetched_items:
            key = item["id"]
            prev = by_id.get(key)
            if not prev:
                by_id[key] = item
                added_count += 1
                changed_count += 1
            else:
                merged = dict(prev)
                content_changed = False
                for k in ("title", "category", "agency", "amount", "summary", "target", "how_to_apply", "end_date", "apply_url"):
                    new_val = item.get(k, "")
                    if new_val and new_val != prev.get(k, ""):
                        merged[k] = new_val
                        content_changed = True
                merged["deadline"] = merged.get("end_date") or "상시"
                if content_changed:
                    merged["updated_at"] = today
                    changed_count += 1
                by_id[key] = merged
    else:
        print(f"[보호] API={fetched_count}건, 기존={prev_count}건 -> 기존 데이터 유지")

    if not by_id:
        print("[중단] 저장할 데이터가 0건이라 기존 파일을 덮어쓰지 않습니다.")
        return

    active_count = 0
    archived_count = 0
    merged_list = list(by_id.values())
    for item in merged_list:
        if is_expired(item, today):
            if item.get("status") != "archived":
                changed_count += 1
            item["status"] = "archived"
            archived_count += 1
        else:
            if item.get("status") == "archived":
                changed_count += 1
            item["status"] = "active"
            active_count += 1

    merged_list.sort(key=lambda x: (x.get("status") == "archived", str(x.get("updated_at", ""))), reverse=False)
    merged_list.sort(key=lambda x: str(x.get("updated_at", "")), reverse=True)

    effective_updated = now_label if (changed_count > 0 or not prev_updated) else prev_updated

    os.makedirs(os.path.dirname(DATA_PATH), exist_ok=True)
    payload = {
        "updated_at": effective_updated,
        "count": len(merged_list),
        "active_count": active_count,
        "archived_count": archived_count,
        "items": merged_list,
    }

    temp_path = DATA_PATH + ".tmp"
    with open(temp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.replace(temp_path, DATA_PATH)

    # 정상 데이터가 1건 이상일 때만 백업 스냅샷 갱신
    with open(BACKUP_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    update_sitemap_lastmod(today)
    print(
        f"[완료] 총 {len(merged_list)}건 (진행 {active_count}, 만료보관 {archived_count}, "
        f"신규 {added_count}, 변경 {changed_count}, 기준 {effective_updated} KST)"
    )


if __name__ == "__main__":
    main()
