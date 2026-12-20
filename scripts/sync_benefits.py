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

LIST_ENDPOINTS = [
    "https://api.odcloud.kr/api/gov24/v3/serviceList",
    "https://api.odcloud.kr/api/gov24/v1/serviceList",
]
DETAIL_ENDPOINTS = [
    "https://api.odcloud.kr/api/gov24/v3/serviceDetail",
    "https://api.odcloud.kr/api/gov24/v1/serviceDetail",
]

ALLOWED_FALLBACK_URLS = {
    "해양수산부": "https://www.mof.go.kr",
    "국세청": "https://www.hometax.go.kr",
    "고용노동부": "https://www.work24.go.kr",
    "중소벤처기업부": "https://www.bizinfo.go.kr",
    "보건복지부": "https://www.bokjiro.go.kr",
    "국토교통부": "https://www.molit.go.kr",
    "행정안전부": "https://www.mois.go.kr",
}
DEFAULT_PORTAL_URL = "https://www.gov.kr/portal/rcvfvrSvc/main"

BOOTSTRAP_SEED = [
    {
        "id": "k-pass",
        "title": "K-패스 대중교통비 환급",
        "category": "교통·환급",
        "agency": "국토교통부 대도시권광역교통위원회",
        "amount": "월 이용액의 20~53% 환급",
        "summary": "월 15회 이상 정기적으로 대중교통을 이용할 경우 다음 달 이용 금액의 일정 비율을 환급받는 제도입니다.",
        "target": "만 19세 이상 국민",
        "how_to_apply": "K-패스 앱·누리집 회원가입 및 카드번호 등록",
        "end_date": "상시",
        "deadline": "상시",
        "apply_url": "https://korea-pass.kr",
        "updated_at": "2026-12-20",
        "status": "active",
    },
    {
        "id": "eitc",
        "title": "근로·자녀장려금",
        "category": "세금·환급",
        "agency": "국세청 홈택스",
        "amount": "가구 유형별 차등 현금 지급",
        "summary": "소득·재산 요건을 충족하는 근로·사업·종교인 가구에 실질소득을 지원하는 제도입니다.",
        "target": "단독·홑벌이·맞벌이 가구",
        "how_to_apply": "국세청 홈택스·손택스 신청",
        "end_date": "2026-12-31",
        "deadline": "2026-12-31",
        "apply_url": "https://www.hometax.go.kr",
        "updated_at": "2026-12-20",
        "status": "active",
    },
]


def today_kst() -> str:
    return datetime.now(KST).strftime("%Y-%m-%d")


def now_kst_label() -> str:
    return datetime.now(KST).strftime("%Y-%m-%d %H:%M")


def parse_end_date(value: str) -> str:
    if not value:
        return "상시"
    s = str(value).strip()
    if "상시" in s or "연중" in s or "수시" in s:
        return "상시"
    matches = re.findall(r"(20\d{2})[.\-/년\s]*(\d{1,2})[.\-/월\s]*(\d{1,2})", s)
    if matches:
        y, m, d = matches[-1]
        cand = f"{int(y):04d}-{int(m):02d}-{int(d):02d}"
        try:
            datetime.strptime(cand, "%Y-%m-%d")
            return cand
        except ValueError:
            return "상시"
    return "상시"


def normalize_apply_url(raw_url: str, agency: str = "", title: str = "") -> str:
    u = str(raw_url or "").strip()
    if u.lower().startswith(("javascript:", "data:", "vbscript:", "mailto:", "tel:")):
        u = ""
    elif u and not u.startswith(("http://", "https://")):
        u = "https://" + u.lstrip("/")

    if u:
        return u

    agency_text = str(agency or "")
    for key, fallback in ALLOWED_FALLBACK_URLS.items():
        if key in agency_text:
            return fallback

    title_text = str(title or "")
    if "보조금" in title_text or "혜택" in title_text:
        return DEFAULT_PORTAL_URL
    return DEFAULT_PORTAL_URL


def load_items(path: str) -> tuple[list[dict], str]:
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
        print(f"[경고] {path} 파싱 실패: {exc}")
    return [], ""


def call_odcloud(url: str, raw_key: str, params: dict) -> dict | None:
    headers = {
        "Accept": "application/json",
        "User-Agent": "BenefitDiaryAutoSync/3.1 (+https://benefitdiary.site)",
    }
    decoded = unquote(raw_key.strip())
    encoded = quote(decoded, safe="")

    query_parts = [f"{k}={quote(str(v), safe='')}" for k, v in params.items()]
    query_str = "&".join(query_parts)

    candidates = [
        f"{url}?{query_str}&serviceKey={encoded}",
        f"{url}?{query_str}&serviceKey={decoded}",
    ]
    for full_url in candidates:
        for attempt in range(1, 3):
            try:
                resp = requests.get(full_url, headers=headers, timeout=25)
                if resp.status_code in (429, 500, 502, 503, 504):
                    raise requests.HTTPError(f"HTTP {resp.status_code}")
                resp.raise_for_status()
                data = resp.json()
                if isinstance(data, dict) and isinstance(data.get("data"), list):
                    return data
            except Exception as exc:
                print(f"[재시도 {attempt}/2] {url} -> {exc}")
                time.sleep(1.5 * attempt)
    return None


def normalize_row(row: dict, today: str) -> dict | None:
    svc_id = str(
        row.get("서비스ID") or row.get("svcId") or row.get("SVC_ID") or row.get("id") or ""
    ).strip()
    title = str(
        row.get("서비스명") or row.get("svcNm") or row.get("SVC_NM") or row.get("title") or ""
    ).strip()
    if not svc_id or not title:
        return None

    agency = str(row.get("소관기관명") or row.get("jurMnofNm") or row.get("agency") or "공식 기관").strip()
    category = str(row.get("서비스분야") or row.get("srvTarNm") or row.get("category") or "공공혜택").strip()
    amount = str(row.get("지원내용") or row.get("alwServCn") or row.get("amount") or "공식 안내 기준 지원").strip()
    summary = str(row.get("서비스목적요약") or row.get("svcDtlCn") or row.get("summary") or amount).strip()
    target = str(row.get("지원대상") or row.get("tgtrDtlCn") or row.get("target") or "").strip()
    how_to_apply = str(row.get("신청방법") or row.get("aplyMtdCn") or row.get("how_to_apply") or "").strip()
    raw_apply_url = str(row.get("온라인신청사이트URL") or row.get("aplyUrlAddr") or row.get("apply_url") or "").strip()
    apply_url = normalize_apply_url(raw_apply_url, agency=agency, title=title)
    deadline_raw = str(row.get("신청기한") or row.get("end_date") or row.get("deadline") or "상시").strip()
    end_date = parse_end_date(deadline_raw)

    return {
        "id": svc_id,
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


def fetch_service_list(api_key: str, custom_url: str, today: str) -> list[dict]:
    urls = [custom_url] if custom_url else []
    for u in LIST_ENDPOINTS:
        if u not in urls:
            urls.append(u)

    for url in urls:
        items: list[dict] = []
        per_page = 500
        for page in range(1, 6):
            payload = call_odcloud(url, api_key, {"page": page, "perPage": per_page, "returnType": "JSON"})
            if not payload:
                break
            rows = payload.get("data") or []
            if not rows:
                break
            for r in rows:
                if isinstance(r, dict):
                    norm = normalize_row(r, today)
                    if norm:
                        items.append(norm)
            total = int(payload.get("totalCount") or 0)
            if total and page * per_page >= total:
                break
            if len(rows) < per_page:
                break
        if items:
            print(f"[목록 수집 성공] {url} -> {len(items)}건")
            return items
    return []


def enrich_details_for_new_items(api_key: str, targets: list[dict], limit: int = 80) -> None:
    if not targets:
        return
    detail_url = None
    for url in DETAIL_ENDPOINTS:
        test = call_odcloud(
            url,
            api_key,
            {"page": 1, "perPage": 1, "returnType": "JSON", "cond[SVC_ID::EQ]": targets[0]["id"]},
        )
        if test is not None:
            detail_url = url
            break
    if not detail_url:
        return

    for item in targets[:limit]:
        svc_id = item["id"]
        payload = call_odcloud(
            detail_url,
            api_key,
            {"page": 1, "perPage": 1, "returnType": "JSON", "cond[SVC_ID::EQ]": svc_id},
        )
        rows = (payload or {}).get("data") or []
        if not rows or not isinstance(rows[0], dict):
            continue
        d = rows[0]
        deadline_raw = str(d.get("신청기한") or d.get("aplyPrdCn") or "").strip()
        if deadline_raw:
            parsed = parse_end_date(deadline_raw)
            item["end_date"] = parsed
            item["deadline"] = parsed
        how = str(d.get("신청방법") or d.get("aplyMtdCn") or "").strip()
        if how and not item.get("how_to_apply"):
            item["how_to_apply"] = how
        url_val = str(d.get("온라인신청사이트URL") or d.get("aplyUrlAddr") or "").strip()
        if url_val:
            item["apply_url"] = normalize_apply_url(
                url_val,
                agency=item.get("agency", ""),
                title=item.get("title", ""),
            )
        time.sleep(0.08)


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

    existing_items, prev_updated = load_items(DATA_PATH)
    if not existing_items:
        backup_items, prev_updated = load_items(BACKUP_PATH)
        if backup_items:
            print(f"[복구] 백업에서 {len(backup_items)}건 복원")
            existing_items = backup_items
        else:
            print("[초기화] 기존 데이터 없음 -> 기본 시드 사용")
            existing_items = [dict(x) for x in BOOTSTRAP_SEED]

    by_id: dict[str, dict] = {}
    for item in existing_items:
        key = str(item.get("id", "")).strip()
        if key:
            fixed = dict(item)
            fixed["apply_url"] = normalize_apply_url(
                fixed.get("apply_url") or fixed.get("applyUrl") or "",
                agency=fixed.get("agency", ""),
                title=fixed.get("title", ""),
            )
            by_id[key] = fixed

    prev_count = len(by_id)
    api_key = os.environ.get("PUBLIC_DATA_API_KEY", "").strip()
    custom_url = os.environ.get("PUBLIC_DATA_API_URL", "").strip()

    fetched_items = fetch_service_list(api_key, custom_url, today) if api_key else []
    fetched_count = len(fetched_items)

    added_items: list[dict] = []
    changed_count = 0

    suspicious_drop = prev_count >= 20 and fetched_count < max(1, prev_count // 10)
    if fetched_items and not suspicious_drop:
        for item in fetched_items:
            key = item["id"]
            prev = by_id.get(key)
            if not prev:
                by_id[key] = item
                added_items.append(item)
                changed_count += 1
            else:
                merged = dict(prev)
                updated_fields = False
                for field in ("title", "category", "agency", "amount", "summary", "target", "how_to_apply", "apply_url"):
                    val = item.get(field, "")
                    if val and val != prev.get(field, ""):
                        merged[field] = val
                        updated_fields = True
                new_end = item.get("end_date") or "상시"
                if new_end != "상시" and new_end != prev.get("end_date"):
                    merged["end_date"] = new_end
                    merged["deadline"] = new_end
                    updated_fields = True
                elif not merged.get("end_date"):
                    merged["end_date"] = "상시"
                    merged["deadline"] = "상시"
                if updated_fields:
                    merged["updated_at"] = today
                    changed_count += 1
                by_id[key] = merged

        if added_items:
            enrich_details_for_new_items(api_key, added_items, limit=80)
    else:
        print(f"[보호] API={fetched_count}건, 기존={prev_count}건 -> 기존 데이터 유지")

    active_count = 0
    archived_count = 0
    active_items: list[dict] = []
    archived_items: list[dict] = []

    for item in by_id.values():
        if is_expired(item, today):
            if item.get("status") != "archived":
                changed_count += 1
            item["status"] = "archived"
            archived_count += 1
            archived_items.append(item)
        else:
            if item.get("status") == "archived":
                changed_count += 1
            item["status"] = "active"
            active_count += 1
            active_items.append(item)

    active_items.sort(key=lambda x: str(x.get("updated_at", "")), reverse=True)
    archived_items.sort(key=lambda x: str(x.get("updated_at", "")), reverse=True)
    merged_list = active_items + archived_items

    effective_updated = now_label if (changed_count > 0 or not prev_updated) else prev_updated

    os.makedirs(os.path.dirname(DATA_PATH), exist_ok=True)
    payload = {
        "updated_at": effective_updated,
        "count": len(merged_list),
        "active_count": active_count,
        "archived_count": archived_count,
        "items": merged_list,
    }

    tmp_path = DATA_PATH + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, DATA_PATH)

    with open(BACKUP_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    update_sitemap_lastmod(today)
    print(
        f"[완료] 총 {len(merged_list)}건 (진행 {active_count}, 만료보관 {archived_count}, "
        f"신규 {len(added_items)}, 변경 {changed_count}, 기준 {effective_updated} KST)"
    )


if __name__ == "__main__":
    main()
