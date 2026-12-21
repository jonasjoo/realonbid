#!/usr/bin/env python3
"""
리얼공매 - 온비드 지분물건 / 소액토지 수집기

공공데이터포털 '한국자산관리공사_차세대 온비드 부동산 물건목록 조회서비스'를
불러서 지분물건과 소액토지만 골라 data/items.json 으로 저장합니다.

필요한 환경변수
  ONBID_API_KEY     공공데이터포털 인증키 (GitHub Secrets 에 넣기)
선택 환경변수
  PRICE_MAX     최저입찰가 상한 (원, 기본 100000000 = 1억) - 지분·소액토지 공통
  DAYS_AHEAD    오늘부터 며칠 안의 입찰 회차까지 볼지 (기본 45)

이 기간 안의 어느 회차든 최저가가 PRICE_MAX 이하로 내려오면 모읍니다.
(지금은 1억이 넘어도, 2주 뒤 회차에 1억 이하가 되면 미리 잡힘)

표준 라이브러리만 사용하므로 따로 설치할 것이 없습니다.
"""
import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

BASE_URL = "https://apis.data.go.kr/B010003/OnbidRlstListSrvc2/getRlstCltrList2"
# 재산유형: 압류재산, 기타일반재산, 공유재산, 국유재산, 수탁재산
PRPT_CODES = "0007,0005,0002,0010,0008"
PAGE_SIZE = 1000
KST = timezone(timedelta(hours=9))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT, "data")
ITEMS_PATH = os.path.join(DATA_DIR, "items.json")
SEEN_PATH = os.path.join(DATA_DIR, "seen.json")

ONBID_DETAIL = (
    "https://www.onbid.co.kr/op/cltrpbancinf/cltrdtl/CltrDtlController/mvmnCltrDtl.do"
)


class ApiError(Exception):
    pass


# ---------------------------------------------------------------- API 호출
def call_api(key, params, retries=5):
    q = dict(params)
    q["serviceKey"] = key
    url = BASE_URL + "?" + urllib.parse.urlencode(q)
    last = None
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(url, timeout=150) as r:
                raw = r.read().decode("utf-8", "replace")
            return parse_response(raw)
        except ApiError:
            raise
        except (urllib.error.URLError, http.client.HTTPException, ConnectionError, TimeoutError, OSError, json.JSONDecodeError) as e:
            last = e
            print(f"  접속 재시도 {attempt + 1}/{retries}: {e}")
            time.sleep(10 * (attempt + 1))
    raise ApiError(f"API 연결 실패: {last}")


def parse_response(raw):
    """응답 JSON 에서 (아이템 목록, 전체 건수) 를 꺼낸다. 오류면 ApiError."""
    raw = raw.strip()
    if raw.startswith("<"):
        # 게이트웨이 오류는 XML 로 오는 경우가 있다
        msg = re.search(r"<returnAuthMsg>(.*?)</returnAuthMsg>", raw) or re.search(
            r"<errMsg>(.*?)</errMsg>", raw
        )
        code = re.search(r"<returnReasonCode>(.*?)</returnReasonCode>", raw)
        raise ApiError(
            f"게이트웨이 오류 {code.group(1) if code else ''}: "
            f"{msg.group(1) if msg else raw[:200]}"
        )
    js = json.loads(raw)
    if "OpenAPI_ServiceResponse" in js:
        h = js["OpenAPI_ServiceResponse"].get("cmmMsgHeader", {})
        raise ApiError(
            f"게이트웨이 오류 {h.get('returnReasonCode')}: {h.get('returnAuthMsg') or h.get('errMsg')}"
        )
    resp = js.get("response", js)
    header = resp.get("header", {}) or {}
    code = str(header.get("resultCode", "00"))
    if code not in ("00", "0", "000"):
        raise ApiError(f"API 오류 {code}: {header.get('resultMsg')}")
    body = resp.get("body", {}) or {}
    items = body.get("items")
    if isinstance(items, dict):
        items = items.get("item", [])
    if isinstance(items, dict):
        items = [items]
    if not isinstance(items, list):
        items = []
    total = to_int(body.get("totalCount"))
    if total is None:
        total = len(items)
    return items, total


def fetch_all(key, extra):
    """조건 하나에 대해 수의계약 N/Y 를 모두 끝 페이지까지 받는다."""
    out = []
    calls = 0
    for pvct in ("N", "Y"):
        page = 1
        while True:
            params = {
                "pageNo": page,
                "numOfRows": PAGE_SIZE,
                "resultType": "json",
                "prptDivCd": PRPT_CODES,
                "pvctTrgtYn": pvct,
                "dspsMthodCd": "0001",  # 매각 (임대 제외)
            }
            params.update(extra)
            items, total = call_api(key, params)
            calls += 1
            for it in items:
                it["_pvct"] = pvct  # 어떤 조건으로 받았는지 기록 (응답 값이 비어 오는 경우 대비)
            out.extend(items)
            print(f"  수의계약={pvct} {page}쪽: {len(items)}건 / 전체 {total}건")
            if not items or page * PAGE_SIZE >= total:
                break
            page += 1
            time.sleep(0.3)
    return out, calls


# ---------------------------------------------------------------- 정리
def to_int(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return int(v)
    digits = re.sub(r"[^\d]", "", str(v))
    return int(digits) if digits else None


def to_float(v):
    try:
        f = float(str(v).replace(",", ""))
        return f if f > 0 else None
    except (TypeError, ValueError):
        return None


def parse_dt(v):
    """yyyyMMddHHmm -> 'yyyy-MM-dd HH:mm'. 2999 로 시작하면 미정(None)."""
    s = re.sub(r"[^\d]", "", str(v or ""))
    if len(s) < 8 or s.startswith("2999"):
        return None
    s = (s + "0000")[:12]
    return f"{s[0:4]}-{s[4:6]}-{s[6:8]} {s[8:10]}:{s[10:12]}"


def is_land(it):
    return str(it.get("cltrUsgMclsCtgrId", "")) == "10100" or str(
        it.get("cltrUsgMclsCtgrNm", "")
    ).strip() == "토지"


def is_share(it):
    if str(it.get("alcYn", "")).upper() == "Y":
        return True
    # alcYn 이 비어 있는 경우를 대비해 물건명도 본다
    return "지분" in str(it.get("onbidCltrNm", ""))


def detail_link(it):
    keys = ["onbidCltrno", "onbidPbancNo", "pbctNo", "pbctCdtnNo"]
    vals = {k: it.get(k) for k in keys}
    if not all(vals.values()):
        return None
    return ONBID_DETAIL + "?" + urllib.parse.urlencode(vals)


def build_items(raw_items, price_max, days_ahead, now):
    now_s = now.strftime("%Y-%m-%d %H:%M")
    limit_s = (now + timedelta(days=days_ahead)).strftime("%Y-%m-%d 23:59")
    groups = {}
    for it in raw_items:
        mng = it.get("cltrMngNo")
        if not mng:
            continue
        groups.setdefault(mng, []).append(it)

    result = []
    for mng, rows in groups.items():
        # 같은 물건의 회차(공매조건번호)별 행을 정리
        uniq = {}
        for r in rows:
            uniq[r.get("pbctCdtnNo") or id(r)] = r
        rows = sorted(uniq.values(), key=lambda r: parse_dt(r.get("cltrBidBgngDt")) or "9999")
        rounds = []
        for r in rows:
            low = to_int(r.get("lowstBidPrcIndctCont"))
            rounds.append(
                {
                    "nsq": str(to_int(r.get("pbctNsq"))) if to_int(r.get("pbctNsq")) is not None else None,
                    "start": parse_dt(r.get("cltrBidBgngDt")),
                    "end": parse_dt(r.get("cltrBidEndDt")),
                    "lowest": low,
                    "lowestText": None if low else (r.get("lowstBidPrcIndctCont") or None),
                    "link": detail_link(r),
                }
            )
        # 현재 회차 = 아직 마감 전인 첫 회차 (없으면 마지막)
        cur_idx = next(
            (i for i, rd in enumerate(rounds) if (rd["end"] or "9999") >= now_s),
            len(rounds) - 1,
        )
        base = rows[cur_idx]
        cur = rounds[cur_idx]

        # 기간 안의 회차: 아직 안 끝났고, 오늘부터 days_ahead 일 안에 시작(또는 진행 중)
        def in_window(rd):
            return rd["end"] and rd["end"] >= now_s and rd["start"] and rd["start"] <= limit_s

        pvct = any(r.get("_pvct") == "Y" or str(r.get("pvctTrgtYn", "")).upper() == "Y" for r in rows)
        # 수의계약 물건은 입찰기간이 없거나(미정) 기간과 상관없이 살 수 있어 날짜 조건을 적용하지 않음
        if pvct:
            target = cur if (cur["lowest"] is not None and cur["lowest"] <= price_max) else None
        else:
            if not in_window(cur):
                continue
            # 가격: 기간 안 회차 중 처음으로 상한 이하가 되는 회차 (비공개 가격은 제외)
            target = next(
                (rd for rd in rounds[cur_idx:] if in_window(rd) and rd["lowest"] is not None and rd["lowest"] <= price_max),
                None,
            )
        if target is None:
            continue
        lowest = cur["lowest"]
        reach = None
        if target is not cur:
            reach = {"nsq": target["nsq"], "start": target["start"], "lowest": target["lowest"]}
        share = is_share(base)
        small_land = is_land(base)
        if not (share or small_land):
            continue

        appraisal = to_int(base.get("apslEvlAmt"))
        ratio = round(lowest / appraisal * 100, 1) if (lowest and appraisal) else None
        land_sqm = to_float(base.get("landSqms"))
        bld_sqm = to_float(base.get("bldSqms"))
        result.append(
            {
                "id": mng,
                "name": (base.get("onbidCltrNm") or "").strip(),
                "share": share,
                "smallLand": small_land,
                "useM": base.get("cltrUsgMclsCtgrNm") or "",
                "useS": base.get("cltrUsgSclsCtgrNm") or "",
                "sido": base.get("lctnSdnm") or "",
                "sgg": base.get("lctnSggnm") or "",
                "emd": base.get("lctnEmdNm") or "",
                "landSqm": land_sqm,
                "bldSqm": bld_sqm,
                "appraisal": appraisal,
                "lowest": lowest,
                "lowestText": cur["lowestText"],
                "ratio": ratio,
                # 온비드 유찰횟수가 늦게 갱신되는 경우가 있어, 이미 끝난 회차 수와 비교해 큰 값을 씀
                "fails": max(
                    to_int(base.get("usbdNft")) or 0,
                    sum(1 for rd in rounds[:cur_idx] if rd["end"] and rd["end"] < now_s),
                ),
                "start": cur["start"],
                "end": cur["end"],
                "nsq": cur["nsq"],
                "prpt": base.get("prptDivNm") or "",
                "org": base.get("orgNm") or base.get("rqstOrgNm") or "",
                "pvct": pvct,
                "batch": str(base.get("batcBidYn", "")).upper() == "Y",
                "status": base.get("pbctStatNm") or "",
                "thumb": base.get("thnlImgUrlAdr") or None,
                "link": cur["link"],
                "reach": reach,
                "rounds": rounds,
            }
        )
    return result


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return default


def main():
    key = os.environ.get("ONBID_API_KEY", "").strip()
    if not key:
        sys.exit("ONBID_API_KEY 환경변수가 없습니다. GitHub Secrets 에 인증키를 넣어 주세요.")
    key = urllib.parse.unquote(key)  # Encoding 키를 넣어도 동작하도록
    price_max = int(os.environ.get("PRICE_MAX") or 100_000_000)
    days_ahead = int(os.environ.get("DAYS_AHEAD") or 45)
    now = datetime.now(KST)

    raw, calls = [], 0
    print("[1/2] 지분물건 수집")
    # 가격은 회차마다 달라서 API 에서는 거르지 않고 받아온 뒤 회차별로 판단
    got, c = fetch_all(key, {"alcYn": "Y"})
    raw += got
    calls += c
    print("[2/2] 소액토지 수집")
    got, c = fetch_all(key, {"cltrUsgMclsCtgrId": "10100"})
    raw += got
    calls += c

    items = build_items(raw, price_max, days_ahead, now)

    # 처음 본 날짜 기록 -> 화면에서 '신규' 표시
    first_run = not os.path.exists(SEEN_PATH)
    seen = load_json(SEEN_PATH, {})
    today = now.strftime("%Y-%m-%d")
    # 첫 수집 때는 전부 '신규'가 되지 않도록 예전 날짜로 기록
    first_day = (now - timedelta(days=30)).strftime("%Y-%m-%d") if first_run else today
    for it in items:
        seen.setdefault(it["id"], first_day)
        it["firstSeen"] = seen[it["id"]]
    # 90일 넘게 안 보인 기록은 정리
    live = {it["id"] for it in items}
    cutoff = (now - timedelta(days=90)).strftime("%Y-%m-%d")
    seen = {k: v for k, v in seen.items() if k in live or v >= cutoff}

    items.sort(key=lambda x: (x["end"] or "9999", x["lowest"] or 0))
    os.makedirs(DATA_DIR, exist_ok=True)
    payload = {
        "updatedAt": now.strftime("%Y-%m-%d %H:%M"),
        "priceMax": price_max,
        "daysAhead": days_ahead,
        "rangeEnd": (now + timedelta(days=days_ahead)).strftime("%Y-%m-%d"),
        "apiCalls": calls,
        "count": len(items),
        "items": items,
    }
    with open(ITEMS_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
    with open(SEEN_PATH, "w", encoding="utf-8") as f:
        json.dump(seen, f, ensure_ascii=False, separators=(",", ":"))
    n_share = sum(1 for i in items if i["share"])
    n_land = sum(1 for i in items if i["smallLand"])
    n_reach = sum(1 for i in items if i["reach"])
    print(f"완료: {len(items)}건 저장 (지분 {n_share}, 소액토지 {n_land}, 앞으로 기준 이하로 내려올 물건 {n_reach}), API {calls}회 호출")


if __name__ == "__main__":
    try:
        main()
    except ApiError as e:
        sys.exit(f"[오류] {e}")
