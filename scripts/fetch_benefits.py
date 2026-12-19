import datetime
import json
import os
import re
import time
import urllib.parse
import urllib.request

KST = datetime.timezone(datetime.timedelta(hours=9))
TODAY_KST = datetime.datetime.now(KST).strftime("%Y-%m-%d")
API_KEY = os.environ.get("DATA_GO_KR_KEY", "").strip()

LIST_URL = "https://api.odcloud.kr/api/gov24/v3/serviceList"
DETAIL_URL = "https://api.odcloud.kr/api/gov24/v3/serviceDetail"
DATA_PATH = "data/benefits.json"


def fetch_json(url: str, params: dict, retries: int = 2) -> dict:
    query = urllib.parse.urlencode(params)
    full_url = f"{url}?{query}"
    last_err = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(full_url, headers={"User-Agent": "BenefitDiaryBot/1.0"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            last_err = exc
            if attempt < retries:
                time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"API 요청 실패: {last_err}")


def clean_text(val) -> str:
    if val is None:
        return ""
    text = re.sub(r"<[^>]+>", " ", str(val))
    return re.sub(r"\s+", " ", text).strip()


def normalize_date(raw) -> str:
    text = clean_text(raw)
    if not text or "상시" in text:
        return ""
    m = re.search(r"(20\d{2})[-./]?\s*(\d{1,2})[-./]?\s*(\d{1,2})", text)
    if not m:
        return ""
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    try:
        return datetime.date(y, mo, d).isoformat()
    except ValueError:
        return ""


def load_existing_map(path: str) -> dict:
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            rows = json.load(f)
        if not isinstance(rows, list):
            return {}
        return {str(r.get("id", "")).strip(): r for r in rows if r.get("id")}
    except Exception:
        return {}


def build_fallback_details(title: str, agency: str, summary: str) -> dict:
    blob = f"{title} {agency} {summary}".lower()
    if any(k in blob for k in ("장려금", "국세청", "환급", "세액")):
        return {
            "target": "소득·재산 요건을 충족하는 근로자·사업자·종교인 가구 등 공고 기준 대상자",
            "excluded": "국적·소득·재산 기준 초과자, 전문직 사업자 등 기관 제외 기준 해당자",
            "docs": "본인인증 수단(또는 개별인증번호), 환급 계좌번호, 소득·재산 증빙(필요 시)",
            "how_to_apply": "1) 국세청 홈택스·손택스 또는 공식 누리집 접속 → 2) 자격·안내문 확인 → 3) 계좌 등록 후 신청 제출",
        }
    if any(k in blob for k in ("월세", "주거", "보증", "주택금융", "전세")):
        return {
            "target": "무주택 세대주·청년·임차인 중 보증금·월세 및 소득 기준 충족자",
            "excluded": "주택 소유자, 중복 주거지원 수혜자, 연체·보증한도 초과자",
            "docs": "임대차계약서, 월세/보증금 이체내역, 주민등록등본, 가족관계증명서, 소득증빙",
            "how_to_apply": "1) 취급 은행·공식 누리집에서 한도 조회 → 2) 계약·소득 서류 제출 → 3) 심사 후 보증·지원 실행",
        }
    if any(k in blob for k in ("어업", "수산", "해양", "선박")):
        return {
            "target": "어업경영체 등록 어업인·어선 소유자 등 해당 사업 공고 요건 충족자",
            "excluded": "허가·영업 정지 처분 중인 자, 세금 체납자, 동일 장비 중복 보조 수혜자",
            "docs": "어업경영체 등록확인서, 어선/허가 증빙, 견적서, 통장사본, 완납증명서",
            "how_to_apply": "1) 관할 시·군·구 또는 수협 공고 확인 → 2) 서류·견적서 접수 → 3) 선정 후 이행 정산",
        }
    return {
        "target": f"{agency or '소관 기관'} 공고의 지원 요건을 충족하는 대상자",
        "excluded": "중복 수혜 제한, 자격 미달, 예산 소진 이후 접수 건",
        "docs": "본인인증 수단, 신분증, 신청서 및 사업별 증빙 서류",
        "how_to_apply": "1) 공식 누리집에서 공고·기한 확인 → 2) 온라인 또는 관할 기관 접수 → 3) 심사 후 지급",
    }


def pick_first(detail: dict, row: dict, keys: list) -> str:
    for src in (detail, row):
        if not isinstance(src, dict):
            continue
        for k in keys:
            val = clean_text(src.get(k))
            if val:
                return val
    return ""


def main():
    if not API_KEY:
        raise RuntimeError("DATA_GO_KR_KEY 시크릿이 설정되지 않았습니다.")

    existing_map = load_existing_map(DATA_PATH)
    list_res = fetch_json(
        LIST_URL,
        {"serviceKey": API_KEY, "page": 1, "perPage": 300, "returnType": "JSON"},
    )
    rows = list_res.get("data") or []
    merged_out = []

    for row in rows:
        svc_id = pick_first({}, row, ["서비스ID", "sprtId", "id"])
        if not svc_id:
            continue

        prev = existing_map.get(svc_id, {})
        detail = {}
        try:
            d_res = fetch_json(DETAIL_URL, {"serviceKey": API_KEY, "sprtId": svc_id, "returnType": "JSON"})
            if isinstance(d_res.get("data"), dict):
                detail = d_res["data"]
            elif isinstance(d_res.get("data"), list) and d_res["data"]:
                detail = d_res["data"][0]
        except Exception:
            detail = {}
        time.sleep(0.15)

        title = pick_first(detail, row, ["서비스명", "title"]) or clean_text(prev.get("title"))
        agency = pick_first(detail, row, ["소관기관명", "agency"]) or clean_text(prev.get("agency")) or "공식 기관"
        category = pick_first(detail, row, ["서비스분야", "소관기관명", "category"]) or clean_text(prev.get("category")) or agency
        summary = pick_first(detail, row, ["서비스목적요약", "summary"]) or clean_text(prev.get("summary"))
        amount = pick_first(detail, row, ["지원내용", "amount"]) or clean_text(prev.get("amount")) or "공식 안내 기준"

        raw_end = pick_first(detail, row, ["신청기한종료일", "신청기한", "end_date"])
        end_date = normalize_date(raw_end) or clean_text(prev.get("end_date"))
        status = "expired" if (end_date and end_date < TODAY_KST) else "active"

        fallback = build_fallback_details(title, agency, summary)
        target = pick_first(detail, row, ["지원대상", "target"]) or clean_text(prev.get("target")) or fallback["target"]
        excluded = pick_first(detail, row, ["선정기준", "excluded"]) or clean_text(prev.get("excluded")) or fallback["excluded"]
        docs = pick_first(detail, row, ["구비서류", "docs"]) or clean_text(prev.get("docs")) or fallback["docs"]
        how_to_apply = (
            pick_first(detail, row, ["신청방법", "how_to_apply"])
            or clean_text(prev.get("how_to_apply"))
            or fallback["how_to_apply"]
        )
        apply_url = (
            pick_first(detail, row, ["온라인신청사이트URL", "상세조회URL", "apply_url"])
            or clean_text(prev.get("apply_url"))
        )

        merged_out.append({
            "id": svc_id,
            "title": title,
            "category": category,
            "agency": agency,
            "amount": amount,
            "summary": summary,
            "target": target,
            "excluded": excluded,
            "docs": docs,
            "how_to_apply": how_to_apply,
            "apply_url": apply_url,
            "end_date": end_date,
            "status": status,
            "updated_at": TODAY_KST,
        })

    # 만료 항목을 JSON 파일 자체에서 빼고 싶다면 아래 주석을 해제하세요.
    # merged_out = [item for item in merged_out if item["status"] != "expired"]

    os.makedirs(os.path.dirname(DATA_PATH), exist_ok=True)
    with open(DATA_PATH, "w", encoding="utf-8") as f:
        json.dump(merged_out, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
