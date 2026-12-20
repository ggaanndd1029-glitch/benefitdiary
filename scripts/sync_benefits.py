import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, unquote, urlparse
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

# 1순위: 혜택명/제도 키워드별 전용 공식 사이트
KEYWORD_URLS = [
    (("k-패스", "대중교통", "알뜰교통"), "https://korea-pass.kr"),
    (("근로장려금", "자녀장려금", "홈택스", "세금환급"), "https://www.hometax.go.kr"),
    (("복지로", "생계급여", "의료급여", "주거급여", "기초생활"), "https://www.bokjiro.go.kr"),
    (("고용24", "구직급여", "국민취업지원", "실업급여"), "https://www.work24.go.kr"),
    (("기업마당", "소상공인", "창업지원"), "https://www.bizinfo.go.kr"),
    (("소상공인24", "정책자금"), "https://www.sbiz24.kr"),
    (("천일염", "어업", "수산", "양식", "염전"), "https://www.mof.go.kr"),
    (("청약", "전세", "임대", "디딤돌", "버팀목"), "https://apply.lh.or.kr"),
    (("정부24", "주민등록", "등본"), "https://www.gov.kr"),
]

# 2순위: 소관기관별 공식 누리집
AGENCY_URLS = {
    "해양수산부": "https://www.mof.go.kr",
    "국세청": "https://www.hometax.go.kr",
    "고용노동부": "https://www.work24.go.kr",
    "중소벤처기업부": "https://www.bizinfo.go.kr",
    "보건복지부": "https://www.bokjiro.go.kr",
    "국토교통부": "https://www.molit.go.kr",
    "행정안전부": "https://www.mois.go.kr",
    "교육부": "https://www.moe.go.kr",
    "농림축산식품부": "https://www.mafra.go.kr",
    "금융위원회": "https://www.fsc.go.kr",
}

# 3순위: 최후 폴백
DEFAULT_PORTAL_URL = "https://www.gov.kr/portal/rcvfvrSvc/main"

URL_FIELD_CANDIDATES = (
    "apply_url",
    "applyUrl",
    "온라인신청사이트URL",
    "aplyUrlAddr",
    "url",
    "link",
    "homepage",
)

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


def is_valid_http_url(url: str) -> bool:
    try:
        p = urlparse(url)
        return p.scheme in ("http", "https") and bool(p.netloc) and "." in p.netloc
    except Exception:
        return False


def is_generic_portal_url(url: str) -> bool:
    u = (url or "").strip().rstrip("/").lower()
    return u in {
        "https://www.gov.kr/portal/rcvfvrsvc/main",
        "http://www.gov.kr/portal/rcvfvrsvc/main",
        "https://www.gov.kr",
        "https://gov.kr",
    }


def clean_raw_url(raw_url: str) -> str:
    u = str(raw_url or "").strip()
    if not u:
        return ""
    if u.lower().startswith(("javascript:", "data:", "vbscript:", "mailto:", "tel:")):
        return ""
    # 여러 URL이 공백/쉼표로 붙어 있으면 첫 번째만 추출
    u = re.split(r"[\s,;]+", u)[0].strip()
    if not u.startswith(("http://", "https://")):
        u = "https://" + u.lstrip("/")
    return u if is_valid_http_url(u) else ""


def infer_specific_url(agency: str = "", title: str = "") -> str:
    haystack = f"{title} {agency}".lower()
    for keywords, url in KEYWORD_URLS:
        if any(kw.lower() in haystack for kw in keywords):
            return url
    agency_text = str(agency or "")
    for key, url in AGENCY_URLS.items():
        if key in agency_text:
            return url
    return DEFAULT_PORTAL_URL


def resolve_apply_url(raw_url: str, agency: str = "", title: str = "", existing_url: str = "") -> str:
    cleaned_new = clean_raw_url(raw_url)
    cleaned_existing = clean_raw_url(existing_url)

    # 1) 새로 들어온 유효한 개별 링크가 있고 범용 정부24 메인보다 구체적이면 채택
    if cleaned_new and not is_generic_portal_url(cleaned_new):
        return cleaned_new

    # 2) 기존에 저장된 구체적 링크가 있으면 보존
    if cleaned_existing and not is_generic_portal_url(cleaned_existing):
        return cleaned_existing

    # 3) 혜택/기관 전용 공식 누리집 추론
    inferred = infer_specific_url(agency=agency, title=title)
    if inferred != DEFAULT_PORTAL_URL:
        return inferred

    # 4) 그 외 유효한 URL 또는 정부24 폴백
    return cleaned_new or cleaned_existing or DEFAULT_PORTAL_URL


def parse_end_date(value: str) -> str:
    if not value:
        return "상시"
    s = str(value).strip()
    if any(k in s for k in ("상시", "연중", "수시")):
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
        "User-Agent": "BenefitDiaryAutoSync/4.0 (+https://benefitdiary.site)",
    }
    decoded = unquote(raw_key.strip())
    encoded = quote(decoded, safe="")
    query_str = "&".join(f"{k}={quote(str(v), safe='')}" for k, v in params.items())

    for full_url in (
        f"{url}?{query_str}&serviceKey={encoded}",
        f"{url}?{query_str}&serviceKey={decoded}",
    ):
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


def extract_row_url(row: dict) -> str:
    for key in URL_FIELD_CANDIDATES:
        val = row.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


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
    raw_url = extract_row_url(row)
    apply_url = resolve_apply_url(raw_url, agency=agency, title=title)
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


def enrich_details(api_key: str, targets: list[dict], limit: int = 120) -> None:
    if not targets or not api_key:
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
        detail_url_val = extract_row_url(d)
        if detail_url_val:
            item["apply_url"] = resolve_apply_url(
                detail_url_val,
                agency=item.get("agency", ""),
                title=item.get("title", ""),
                existing_url=item.get("apply_url", ""),
            )
        time.sleep(0.06)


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
        if not key:
            continue
        fixed = dict(item)
        fixed["apply_url"] = resolve_apply_url(
            extract_row_url(fixed),
            agency=fixed.get("agency", ""),
            title=fixed.get("title", ""),
            existing_url=fixed.get("apply_url", ""),
        )
        by_id[key] = fixed

    prev_count = len(by_id)
    api_key = os.environ.get("PUBLIC_DATA_API_KEY", "").strip()
    custom_url = os.environ.get("PUBLIC_DATA_API_URL", "").strip()

    fetched_items = fetch_service_list(api_key, custom_url, today) if api_key else []
    fetched_count = len(fetched_items)

    added_or_url_missing: list[dict] = []
    changed_count = 0

    suspicious_drop = prev_count >= 20 and fetched_count < max(1, prev_count // 10)
    if fetched_items and not suspicious_drop:
        for item in fetched_items:
            key = item["id"]
            prev = by_id.get(key)
            if not prev:
                by_id[key] = item
                added_or_url_missing.append(item)
                changed_count += 1
            else:
                merged = dict(prev)
                updated_fields = False
                for field in ("title", "category", "agency", "amount", "summary", "target", "how_to_apply"):
                    val = item.get(field, "")
                    if val and val != prev.get(field, ""):
                        merged[field] = val
                        updated_fields = True

                resolved_url = resolve_apply_url(
                    item.get("apply_url", ""),
                    agency=merged.get("agency", ""),
                    title=merged.get("title", ""),
                    existing_url=prev.get("apply_url", ""),
                )
                if resolved_url != prev.get("apply_url", ""):
                    merged["apply_url"] = resolved_url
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

        # 정부24 폴백으로 남은 항목은 상세 API에서 실제 신청 URL 보강 시도
        fallback_targets = [
            it for it in by_id.values()
            if is_generic_portal_url(it.get("apply_url", ""))
        ]
        targets = added_or_url_missing + [t for t in fallback_targets if t not in added_or_url_missing]
        if targets:
            enrich_details(api_key, targets, limit=120)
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
        f"신규/보강 {len(added_or_url_missing)}, 변경 {changed_count}, 기준 {effective_updated} KST)"
    )


if __name__ == "__main__":
    main()
