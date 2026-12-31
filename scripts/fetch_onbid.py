#!/usr/bin/env python3
"""
리얼공매 - 온비드 지분물건 / 소액토지 수집기

공공데이터포털 '한국자산관리공사_차세대 온비드 부동산 물건목록 조회서비스'를
불러서 지분물건과 소액토지만 골라 data/items.json 으로 저장합니다.

필요한 환경변수
  ONBID_API_KEY     공공데이터포털 인증키 (GitHub Secrets 에 넣기)
선택 환경변수
  PRICE_MAX     최저입찰가 상한 (원, 기본 0 = 제한 없음). 가격은 보통 페이지에서 거름
  DAYS_AHEAD    오늘부터 며칠 안의 입찰 회차까지 볼지 (기본 90)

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
DETAIL_URL = "https://apis.data.go.kr/B010003/OnbidRlstDtlSrvc2/getRlstDtlInf2"
DETAIL_MAX = int(os.environ.get("DETAIL_MAX") or 240)  # 한 번 수집에 상세 조회 최대 건수 (하루 4번 × 240 < 하루 한도 1,000회)
DETAIL_TTL_DAYS = 30
DETAIL_BUDGET_SEC = 600
DETAIL_WORKERS = 4
# 재산유형: 압류재산, 기타일반재산, 공유재산, 국유재산, 수탁재산
PRPT_CODES = "0007,0005,0002,0010,0008"
PAGE_SIZE = 1000
KST = timezone(timedelta(hours=9))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT, "data")
ITEMS_PATH = os.path.join(DATA_DIR, "items.json")
SEEN_PATH = os.path.join(DATA_DIR, "seen.json")
DETAILS_PATH = os.path.join(DATA_DIR, "details.json")
RESULTS_PATH = os.path.join(DATA_DIR, "results.json")
BIDINFO_PATH = os.path.join(DATA_DIR, "bidinfo.json")
BIDINFO_URL = "https://apis.data.go.kr/B010003/OnbidCltrBidDtlSrvc2/getCltrBidInf2"       # 물건상세 입찰정보(지난 회차·전체 일정)
RESULT_DTL_URL = "https://apis.data.go.kr/B010003/OnbidCltrBidRsltDtlSrvc2/getCltrBidRsltDtl2"  # 입찰결과상세(입찰자별 금액)
BIDINFO_MAX = 220       # 한 번 수집에 입찰정보 조회 최대 건수 (하루 4번 × 220 < 1,000)
BIDINFO_TTL_DAYS = 3    # 회차가 끝나면 결과가 바뀌므로 3일마다 새로
BIDAMT_MAX = 200        # 한 번 수집에 낙찰 입찰금액 조회 최대 건수
RESULT_URL = "https://apis.data.go.kr/B010003/OnbidCltrBidRsltListSrvc2/getCltrBidRsltList2"
RESULT_KEEP_DAYS = 365      # 낙찰 결과는 1년치 보관
RESULT_FIRST_DAYS = 92      # 처음에는 최근 3개월을 받아 옴

ONBID_DETAIL = (
    "https://www.onbid.co.kr/op/cltrpbancinf/cltrdtl/CltrDtlController/mvmnCltrDtl.do"
)


class ApiError(Exception):
    pass


# ---------------------------------------------------------------- API 호출
def call_api(key, params, retries=4, base=BASE_URL, timeout=60):
    q = dict(params)
    q["serviceKey"] = key
    url = base + "?" + urllib.parse.urlencode(q)
    last = None
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as r:
                raw = r.read().decode("utf-8", "replace")
            return parse_response(raw)
        except ApiError:
            raise
        except (urllib.error.URLError, http.client.HTTPException, ConnectionError, TimeoutError, OSError, json.JSONDecodeError) as e:
            last = e
            print(f"  접속 재시도 {attempt + 1}/{retries}: {e}", flush=True)
            time.sleep(5 * (attempt + 1))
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
PERMIT_RX = re.compile(r"전기차|충전시설|충전소|사용허가|사용·수익허가|운영\s*사업자|운영권|자판기|노상\s*주차장|관리\s*수탁|수탁자|위탁\s*(관리|운영)|구간\)")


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


def build_items(raw_items, price_max, days_ahead, now, prev_rounds=None):
    prev_rounds = prev_rounds or {}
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
        # 온비드는 끝난 회차를 목록에서 빼므로, 지난번에 저장한 끝난 회차를 앞에 붙여 둠
        seen_keys = {(rd["nsq"], rd["start"]) for rd in rounds}
        old = [rd for rd in prev_rounds.get(mng, [])
               if (rd.get("nsq"), rd.get("start")) not in seen_keys and rd.get("end") and rd["end"] < now_s]
        if old:
            rounds = sorted(old + rounds, key=lambda rd: rd.get("start") or "9999")
            rows = [None] * len(old) + rows  # 인덱스 맞추기용 (예전 회차는 원본 행 없음)
        # 현재 회차 = 아직 마감 전인 첫 회차 (없으면 마지막)
        cur_idx = next(
            (i for i, rd in enumerate(rounds) if (rd["end"] or "9999") >= now_s),
            len(rounds) - 1,
        )
        base = rows[cur_idx] or next(r for r in rows if r)
        cur = rounds[cur_idx]
        # 매각 조건으로 받아도 '사용허가(임대)' 공고가 섞여 오는 경우가 있음 (예: 학교·경찰서 안 전기차 충전시설 운영 사업자 선정)
        if PERMIT_RX.search(base.get("onbidCltrNm") or ""):
            continue

        # 기간 안의 회차: 아직 안 끝났고, 오늘부터 days_ahead 일 안에 시작(또는 진행 중)
        def in_window(rd):
            return rd["end"] and rd["end"] >= now_s and rd["start"] and rd["start"] <= limit_s

        pvct = any(r.get("_pvct") == "Y" or str(r.get("pvctTrgtYn", "")).upper() == "Y" for r in rows if r)
        # 수의계약 물건은 입찰기간이 없거나(미정) 기간과 상관없이 살 수 있어 날짜 조건을 적용하지 않음
        if pvct:
            target = cur if (not price_max or (cur["lowest"] is not None and cur["lowest"] <= price_max)) else None
        else:
            if not in_window(cur):
                continue
            # 가격: 기간 안 회차 중 처음으로 상한 이하가 되는 회차 (비공개 가격은 제외)
            target = next(
                (rd for rd in rounds[cur_idx:] if in_window(rd) and (not price_max or (rd["lowest"] is not None and rd["lowest"] <= price_max))),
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
                **dict(zip(("sido", "sgg", "emd"), addr_parts(base.get("onbidCltrNm"), base.get("lctnSdnm"), base.get("lctnSggnm"), base.get("lctnEmdNm")))),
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
                    # 압류재산이 아니면 회차 번호가 물건별 순번이라 '2회차 = 최소 1번 유찰'
                    0 if base.get("prptDivNm") == "압류재산" else max(0, (to_int(cur["nsq"]) or 1) - 1),
                    # 압류재산은 감정가의 10%씩 내려가므로 최저가율로 유찰 횟수 추정
                    (round((1 - lowest / appraisal) * 10) if (base.get("prptDivNm") == "압류재산" and lowest and appraisal and lowest <= appraisal) else 0),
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
                "cdtn": base.get("pbctCdtnNo"),
            }
        )
    return result


AREA_RE = re.compile(r"([\d,]+(?:\.\d+)?)\s*(?:㎡|m²|m2|평방미터)")
TOTAL_RE = re.compile(r"총\s*면적\s*([\d,]+(?:\.\d+)?)")
FRAC_KO = re.compile(r"(\d+(?:\.\d+)?)\s*분의\s*(\d+(?:\.\d+)?)")
FRAC_SL = re.compile(r"(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)")


def _num(x):
    try:
        return float(str(x).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _fmt(x):
    return str(int(x)) if x is not None and float(x).is_integer() else (f"{x:g}" if x is not None else "")


JIBUN_RX = re.compile(r"(?:^|\s)[가-힣0-9]+(?:동|리|가)\s+(산\s*)?(\d+)(?:-(\d+))?(?=$|[\s,번(])")


def fix_pnu(pnu, name):
    """온비드가 지번 자리를 0000으로 보낸 PNU는 물건명 첫 지번으로 다시 만듦 (예: 채산리 504-1 → ...1 0504 0001)"""
    if not pnu or len(pnu) != 19 or pnu[11:15] != "0000":
        return pnu
    m = JIBUN_RX.search(str(name or "").split(",")[0])
    if not m:
        return pnu
    return pnu[:10] + ("2" if m.group(1) else "1") + m.group(2).zfill(4)[-4:] + (m.group(3) or "0").zfill(4)[-4:]


def parse_sqms(rows):
    """면적상세 목록 -> {'land': {...}, 'bld': {...}}  (area 지분/해당면적, total 전체, ratio '1/3')"""
    out = {}
    seen = set()
    for r in rows or []:
        # 온비드가 같은 면적 행을 두 번 보내는 경우가 있어 같은 행은 한 번만 셈
        sig = (r.get("clandCont"), r.get("sqmsCont"), r.get("dtlCltrNm"), r.get("pursAlcCont"))
        if sig in seen:
            continue
        seen.add(sig)
        kind = "bld" if str(r.get("clandCont", "")).startswith("건물") else "land"
        m = AREA_RE.search(str(r.get("sqmsCont") or ""))
        area = _num(m.group(1)) if m else _num(r.get("sqmsCont"))
        dtl = str(r.get("dtlCltrNm") or "") + " " + str(r.get("pursAlcCont") or "")
        tot = TOTAL_RE.search(dtl)
        total = _num(tot.group(1)) if tot else None
        ratio = None
        fk = FRAC_KO.search(dtl)
        if fk:
            ratio = f"{_fmt(_num(fk.group(2)))}/{_fmt(_num(fk.group(1)))}"   # 3분의1 -> 1/3
        else:
            fs = FRAC_SL.search(dtl)
            if fs:
                ratio = f"{_fmt(_num(fs.group(1)))}/{_fmt(_num(fs.group(2)))}"
        cur = out.setdefault(kind, {"area": 0.0, "total": 0.0, "ratio": None, "note": None})
        cur["area"] += area or 0
        if total:
            cur["total"] += total
        if ratio and not cur["ratio"]:
            cur["ratio"] = ratio
        if dtl.strip() and not cur["note"]:
            cur["note"] = dtl.strip()[:60]
    for v in out.values():
        v["area"] = round(v["area"], 4) or None
        v["total"] = round(v["total"], 4) or None
    return out


def _detail_one(key, cid):
    rows, _ = call_api(key, {"pageNo": 1, "numOfRows": 10, "resultType": "json", "cltrMngNo": cid}, retries=2, base=DETAIL_URL, timeout=20)
    return rows


DETAIL_VER = 4   # 상세에서 뽑는 항목이 늘면 올림 → 예전에 받은 물건도 차례로 다시 받음


def _lst(v):
    return v if isinstance(v, list) else ([v] if isinstance(v, dict) else [])


def _ymd(v):
    v = str(v or "").strip()
    return f"{v[:4]}-{v[4:6]}-{v[6:8]}" if len(v) >= 8 and v[:8].isdigit() else ""


# 온비드가 시·도/시·군·구 칸을 비워 보낼 때 물건명 주소에서 채움 (시·도 이름은 온비드 표기에 맞춤)
SIDO_ALIAS = {
    "서울": "서울특별시", "서울특별시": "서울특별시", "부산": "부산광역시", "부산광역시": "부산광역시",
    "대구": "대구광역시", "대구광역시": "대구광역시", "인천": "인천광역시", "인천광역시": "인천광역시",
    "광주": "전남광주통합특별시", "광주광역시": "전남광주통합특별시", "전남": "전남광주통합특별시", "전라남도": "전남광주통합특별시",
    "전남광주통합특별시": "전남광주통합특별시", "대전": "대전광역시", "대전광역시": "대전광역시",
    "울산": "울산광역시", "울산광역시": "울산광역시", "세종": "세종특별자치시", "세종특별자치시": "세종특별자치시",
    "경기": "경기도", "경기도": "경기도", "강원": "강원특별자치도", "강원도": "강원특별자치도", "강원특별자치도": "강원특별자치도",
    "충북": "충청북도", "충청북도": "충청북도", "충남": "충청남도", "충청남도": "충청남도",
    "전북": "전북특별자치도", "전라북도": "전북특별자치도", "전북특별자치도": "전북특별자치도",
    "경북": "경상북도", "경상북도": "경상북도", "경남": "경상남도", "경상남도": "경상남도",
    "제주": "제주특별자치도", "제주도": "제주특별자치도", "제주특별자치도": "제주특별자치도",
}


def addr_parts(name, sido, sgg, emd):
    sido, sgg, emd = (sido or "").strip(), (sgg or "").strip(), (emd or "").strip()
    if sido:
        return sido, sgg, emd
    t = (name or "").split()
    if not t or t[0] not in SIDO_ALIAS:
        return sido, sgg, emd
    sido, rest = SIDO_ALIAS[t[0]], t[1:]
    if sido != "세종특별자치시" and rest and re.search(r"[시군구]$", rest[0]):
        sgg, rest = rest[0], rest[1:]
        if sgg.endswith("시") and rest and rest[0].endswith("구"):
            sgg, rest = sgg + " " + rest[0], rest[1:]
    if rest and re.search(r"[읍면동가로]$", rest[0]) and not re.match(r"^산?\d", rest[0]):
        emd = rest[0]
    return sido, sgg, emd



def _masked_name(x):
    """등기 권리 한 줄에서 권리자 이름 칸을 찾아 '권○○' 꼴로. 이름 칸 키가 정해져 있지 않아 값 모양으로 찾음."""
    for k, v in x.items():
        if k == "irstDivNm" or not isinstance(v, str):
            continue
        v = v.strip()
        if "*" in v and re.match(r"^[가-힣A-Za-z(]", v):
            head = v.split("*")[0].strip()
            if head:
                return head[:1] + "○○"
    return None


def parse_extra(r):
    """상세의 등기 권리·임대차·감정평가서·현황·사진"""
    out = {"v": DETAIL_VER}
    # 감정평가서: 가장 최근 것 (파일 주소)
    ap = sorted(_lst(r.get("apslEvlClgList")), key=lambda x: str(x.get("apslEvlYmd") or ""), reverse=True)
    if ap and ap[0].get("urlAdr"):
        out["apsl"] = {"d": _ymd(ap[0].get("apslEvlYmd")), "org": (ap[0].get("apslEvlOrgNm") or "").strip(), "url": ap[0]["urlAdr"]}
    # 등기 권리: 종류별 개수 (위임기관은 빼고)
    cnt = {}
    for x in _lst(r.get("rgstPrmrInfList")):
        t = (x.get("irstDivNm") or "").strip()
        if t and t != "위임기관":
            cnt[t] = cnt.get(t, 0) + 1
    if cnt:
        out["rgst"] = sorted(cnt.items(), key=lambda kv: -kv[1])
    # 공유자 이름: 온비드가 이미 성만 남기고 가려서 줌(권**) → 성 + ○○ 로만 저장
    own = []
    for x in _lst(r.get("rgstPrmrInfList")):
        if (x.get("irstDivNm") or "").strip() != "공유자":
            continue
        nm = _masked_name(x)
        if nm and nm not in own:
            own.append(nm)
    if own:
        out["coown"] = own[:20]
    # 임대차·전입: 종류와 전입일
    lease = [{"t": (x.get("irstDivNm") or "").strip(), "mv": _ymd(x.get("mvinYmd"))} for x in _lst(r.get("leasInfList")) if x.get("irstDivNm")]
    if lease:
        out["lease"] = lease[:8]
    for k, src, n in (("loc", "locVntyPscdCont", 400), ("usep", "utlzPscdCont", 200), ("dtbt", "dtbtRqrEdtmCont", 40)):
        v = str(r.get(src) or "").strip()
        if v:
            out[k] = v[:n]
    ph = [x.get("urlAdr") for x in _lst(r.get("potoUrlList")) if x.get("urlAdr")]
    if ph:
        out["photos"] = ph[:10]
    return out


def parse_batch(lst):
    """일괄입찰로 묶인 물건 목록 → 필지 수·토지/건물 면적 합계·용도별 개수"""
    if not lst:
        return None
    if isinstance(lst, dict):
        lst = [lst]
    land = sum(_num(x.get("landSqms")) or 0 for x in lst)
    bld = sum(_num(x.get("bldSqms")) or 0 for x in lst)
    uses = {}
    for x in lst:
        u = x.get("cltrUsgSclsCtgrNm") or x.get("cltrUsgMclsCtgrNm") or ""
        if u:
            uses[u] = uses.get(u, 0) + 1
    rows = [{"nm": (x.get("onbidCltrNm") or "").strip()[:60], "u": x.get("cltrUsgSclsCtgrNm") or "",
             "a": _num(x.get("landSqms")), "b": _num(x.get("bldSqms")), "ap": _num(x.get("apslEvlAmt"))} for x in lst[:40]]
    return {"n": len(lst), "land": round(land, 2), "bld": round(bld, 2),
            "uses": sorted(uses.items(), key=lambda kv: -kv[1])[:4], "rows": rows}


def fetch_details(key, items, cache, now):
    """상세(면적상세, PNU, 유의사항)를 새 물건 위주로 4건씩 동시에 받아 cache 에 저장. 호출 수 반환."""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    today = now.strftime("%Y-%m-%d")
    stale = (now - timedelta(days=DETAIL_TTL_DAYS)).strftime("%Y-%m-%d")
    # 일괄입찰인데 묶인 물건 목록(bat)을 아직 안 받은 것도 다시 받음
    need_bat = lambda it: it.get("batch") and "bat" not in cache.get(it["id"], {})
    old_ver = lambda it: cache.get(it["id"], {}).get("v", 0) < DETAIL_VER
    todo = [it for it in items if cache.get(it["id"], {}).get("at", "") < stale or need_bat(it) or old_ver(it)]
    # 일괄 목록 없는 것 → 지분물건 → 농지(전·답·과수원, 농취증 확인용) → 나머지, 같은 묶음 안에서는 마감 빠른 것 먼저
    todo.sort(key=lambda it: (not need_bat(it), not it["share"], (it.get("useS") or "") not in ("전", "답", "과수원"), it["end"] or "9999"))
    todo = todo[:DETAIL_MAX]
    started = time.time()
    calls, fails, got = 0, 0, 0
    with ThreadPoolExecutor(max_workers=DETAIL_WORKERS) as ex:
        pending = {}
        queue = list(todo)

        def submit_next():
            if queue and time.time() - started < DETAIL_BUDGET_SEC:
                it = queue.pop(0)
                pending[ex.submit(_detail_one, key, it["id"])] = it

        for _ in range(DETAIL_WORKERS):
            submit_next()
        while pending:
            fut = next(as_completed(list(pending)))
            it = pending.pop(fut)
            calls += 1
            try:
                rows = fut.result()
            except ApiError as e:
                fails += 1
                print(f"  상세 실패 {it['id']}: {e}", flush=True)
                rows = None
            if rows is not None:
                got += 1
                if not rows:
                    cache[it["id"]] = {"at": today}
                else:
                    r = rows[0]
                    cache[it["id"]] = {
                        "at": today,
                        "pnu": r.get("ltnoPnu") or None,
                        "sqms": parse_sqms(r.get("sqmsList")),
                        "farm": "농지취득자격증명" in str(r.get("purrQlfcCont") or ""),
                        "evict": r.get("evcRsbyTrgtCont") or None,
                        "caution": (r.get("pytnMtrsCont") or "").strip()[:600] or None,
                        "bat": parse_batch(r.get("batcBidCltrClgList")),
                        **parse_extra(r),
                    }
            if calls % 50 == 0:
                print(f"  상세 {calls}건 진행", flush=True)
            if fails >= 15 and got == 0:
                print("  상세 조회가 계속 실패해서 이번엔 멈춤", flush=True)
                queue.clear()
            submit_next()
    if time.time() - started >= DETAIL_BUDGET_SEC:
        print("  상세 조회 시간 제한(10분) 도달, 나머지는 다음 수집 때", flush=True)
    remaining = sum(1 for it in items if cache.get(it["id"], {}).get("at", "") < stale)
    print(f"  상세 조회 {calls}회, 이번에 받은 물건 {got}건, 남은 대상 {remaining}건", flush=True)
    return calls


def _parallel(key, todo, fn, budget, label):
    """todo 를 4개씩 동시에 fn(key, x) 로 처리. (x, 결과 또는 None) 목록과 호출 수 반환."""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    out, calls, fails, got, started = [], 0, 0, 0, time.time()
    queue = list(todo)
    with ThreadPoolExecutor(max_workers=4) as ex:
        pending = {}

        def nxt():
            if queue and time.time() - started < budget:
                x = queue.pop(0)
                pending[ex.submit(fn, key, x)] = x

        for _ in range(4):
            nxt()
        while pending:
            fut = next(as_completed(list(pending)))
            x = pending.pop(fut)
            calls += 1
            try:
                out.append((x, fut.result()))
                got += 1
            except ApiError as e:
                fails += 1
                out.append((x, None))
            if fails >= 12 and got == 0:
                print(f"  {label}: 계속 실패해서 이번엔 멈춤", flush=True)
                queue.clear()
            nxt()
    print(f"  {label}: {calls}회 호출, 성공 {got}건, 남은 {len(queue)}건", flush=True)
    return out, calls


def _bidinfo_one(key, it):
    rows, _ = call_api(key, {"pageNo": 1, "numOfRows": 10, "resultType": "json", "cltrMngNo": it["id"],
                             "pbctCdtnNo": it["cdtn"]}, retries=2, base=BIDINFO_URL, timeout=25)
    return rows


def fetch_bidinfo(key, items, cache, now):
    """지난 회차 결과(진짜 유찰 횟수)와 전체 회차 일정, 보증금·잔금기한 등."""
    today = now.strftime("%Y-%m-%d")
    stale = (now - timedelta(days=BIDINFO_TTL_DAYS)).strftime("%Y-%m-%d")
    todo = [it for it in items if it.get("cdtn") and (cache.get(it["id"], {}).get("at", "") < stale
                                                      or cache.get(it["id"], {}).get("cdtn") != it["cdtn"])]
    todo.sort(key=lambda it: (not it["share"], it["end"] or "9999"))
    res, calls = _parallel(key, todo[:BIDINFO_MAX], _bidinfo_one, 300, "입찰정보")
    for it, rows in res:
        if rows is None:
            continue
        r = rows[0] if rows else {}
        hist = [{"nsq": str(to_int(h.get("pbctNsq")) or h.get("pbctNsq") or ""), "d": parse_dt(h.get("cltrOpbdDt")),
                 "st": h.get("pbctStatNm") or "", "lo": to_int(h.get("lowstBidPrcIndctCont")), "sold": to_int(h.get("scfbAmt"))}
                for h in (r.get("prcnBidClgList") or [])]
        sched = [{"nsq": str(to_int(c.get("pbctNsq")) or c.get("pbctNsq") or ""), "start": parse_dt(c.get("cltrBidBgngDt")),
                  "end": parse_dt(c.get("cltrBidEndDt")), "lowest": to_int(c.get("lowstBidPrcIndctCont"))}
                 for c in (r.get("cseqBidInfClgList") or [])]
        cache[it["id"]] = {
            "at": today, "cdtn": it["cdtn"], "hist": hist, "sched": sched,
            "dep": (r.get("pbctTdpsCont") or "").strip() or None,
            "pay": " ".join(v for v in [(r.get("pcmtPayMtdCont") or "").strip(), (r.get("pcmtPayTermCont") or "").strip()] if v) or None,
            "nrnk": r.get("nrnkAplyPsblYn"), "collb": r.get("collbBidPsblYn"), "subt": r.get("subtBidPsblYn"),
            "qual": (r.get("qlfcLmtCdtnCont") or "").strip() or None,
        }
    return calls


def apply_bidinfo(it, b, now_s):
    """입찰정보를 물건에 붙임: 진짜 유찰 횟수, 지난 결과, 앞으로 회차 일정."""
    if not b or "hist" not in b:
        return
    hist = b.get("hist") or []
    it["hist"] = hist
    real = sum(1 for h in hist if h.get("st") == "유찰")
    it["failsReal"] = real
    it["fails"] = max(it.get("fails") or 0, real)
    for k in ("dep", "pay", "nrnk", "collb", "subt", "qual"):
        if b.get(k):
            it[k] = b[k]
    have = {(rd.get("nsq"), rd.get("start")) for rd in it["rounds"]}
    extra = [dict(s, lowestText=None, link=it.get("link")) for s in (b.get("sched") or [])
             if (s.get("nsq"), s.get("start")) not in have and s.get("start")]
    if extra:
        it["rounds"] = sorted(it["rounds"] + extra, key=lambda rd: rd.get("start") or "9999")


def _bidamt_one(key, x):
    rows, _ = call_api(key, {"pageNo": 1, "numOfRows": 5, "resultType": "json", "cltrMngNo": x["id"]},
                       retries=2, base=RESULT_DTL_URL, timeout=25)
    return rows


def fetch_bid_amounts(key, now):
    """낙찰된 지분 물건의 입찰자별 금액(2등 가격)을 results.json 에 채움."""
    data = load_json(RESULTS_PATH, {})
    rows = data.get("items", [])
    todo = [x for x in rows if x.get("sh") and "bids" not in x]
    res, calls = _parallel(key, todo[:BIDAMT_MAX], _bidamt_one, 240, "낙찰 입찰금액")
    for x, got in res:
        if got is None:
            continue
        hit = next((g for g in got if str(g.get("cltrOpbdDt") or "")[:8] == x["d"].replace("-", "")), got[0] if got else None)
        txt = str((hit or {}).get("bidAmtClgCont") or "")
        amts = sorted((int(v) for v in re.findall(r"\d+", txt)), reverse=True) if re.search(r"\d", txt) else []
        x["bids"] = amts[:10]
        if hit and hit.get("usbdNft") is not None:
            x["fails"] = hit.get("usbdNft")
    with open(RESULTS_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    return calls


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return default


def _num(v):
    try:
        return float(str(v).replace(",", "")) if v not in (None, "") else None
    except ValueError:
        return None


def fetch_results(key, now):
    """최근 개찰된 매각 낙찰 결과(지분 전체 + 토지)를 data/results.json 에 쌓는다."""
    old = load_json(RESULTS_PATH, {})
    rows = {r["id"] + "|" + r["d"]: r for r in old.get("items", [])}
    days = 10 if rows else RESULT_FIRST_DAYS
    windows = [((now - timedelta(days=days)).strftime("%Y%m%d"), (now - timedelta(days=1)).strftime("%Y%m%d"))]  # 종료일은 오늘 이전만 가능
    # 1년치가 다 차기 전까지는 가장 오래된 기록 앞쪽 한 달씩 거슬러 받음 (낙찰 통계에서 6개월·1년 기간을 쓰기 위해)
    if rows:
        oldest = datetime.strptime(min(r["d"] for r in rows.values()), "%Y-%m-%d").replace(tzinfo=now.tzinfo)
        limit = now - timedelta(days=RESULT_KEEP_DAYS)
        if oldest > limit + timedelta(days=2):
            bs = max(oldest - timedelta(days=30), limit)
            windows.append((bs.strftime("%Y%m%d"), (oldest - timedelta(days=1)).strftime("%Y%m%d")))
            print(f"  지난 낙찰결과 채우기: {windows[-1][0]} ~ {windows[-1][1]}")
    calls = 0
    for (start, end), (label, extra) in [(w, l) for w in windows for l in (("지분", {"alcYn": "Y"}), ("토지", {"cltrUsgMclsCtgrId": "10100"}))]:
        page = 1
        while True:
            params = {"pageNo": page, "numOfRows": 100, "resultType": "json", "cltrTypeCd": "0001",
                      "prptDivCd": PRPT_CODES, "dspsMthodCd": "0001", "pbctStatCd": "0010",
                      "opbdDtStart": start, "opbdDtEnd": end}
            params.update(extra)
            got, total = call_api(key, params, retries=3, base=RESULT_URL, timeout=40)
            calls += 1
            for x in got:
                nm = str(x.get("onbidCltrNm") or "").strip()
                d = str(x.get("cltrOpbdDt") or "")
                if not x.get("cltrMngNo") or len(d) < 8:
                    continue
                ap, lo, sold = _num(x.get("apslEvlAmt")), _num(x.get("lowstBidPrcIndctCont")), _num(x.get("scfbAmt"))
                toks = nm.split()
                day = f"{d[:4]}-{d[4:6]}-{d[6:8]}"
                k = x["cltrMngNo"] + "|" + day
                prev = rows.get(k, {})
                new = {
                    "id": x["cltrMngNo"], "d": day, "nm": nm,
                    "sd": toks[0] if toks else "", "sg": toks[1] if len(toks) > 1 else "",
                    "use": x.get("cltrUsgSclsCtgrNm") or x.get("cltrUsgMclsCtgrNm") or "",
                    "land": _num(x.get("landSqms")), "bld": _num(x.get("bldSqms")),
                    "nsq": x.get("pbctNsq"), "pr": x.get("prptDivNm") or "",
                    "ap": ap, "lo": lo, "sold": sold,
                    "ra": round(sold / ap * 100, 1) if sold and ap else None,
                    "rl": round(sold / lo * 100, 1) if sold and lo else _num(x.get("lowstBidCtrsScfbPrcRto")),
                    "n": x.get("vldBddrNope"),
                    "nf": x.get("nfctBddrNope"),   # 무효 입찰자 (기록장은 유효+무효 = 전체 인원)
                    "sh": bool(prev.get("sh")) or label == "지분" or "지분" in nm,
                    "ld": bool(prev.get("ld")) or label == "토지",
                }
                # 두 조회(지분·토지)에 같은 물건이 나오면 빈 값은 앞에서 받은 값으로 채움
                merged = dict(prev)   # 앞서 채운 입찰금액(bids) 등은 그대로 유지
                merged.update({f: (v if v not in (None, "") else prev.get(f)) for f, v in new.items()})
                rows[k] = merged
            if page * 100 >= (total or 0) or not got:
                break
            page += 1
        print(f"  낙찰결과 {label}: {total}건", flush=True)
    cutoff = (now - timedelta(days=RESULT_KEEP_DAYS)).strftime("%Y-%m-%d")
    items = sorted((r for r in rows.values() if r["d"] >= cutoff), key=lambda r: r["d"], reverse=True)
    with open(RESULTS_PATH, "w", encoding="utf-8") as f:
        json.dump({"updatedAt": now.strftime("%Y-%m-%d %H:%M"), "items": items}, f, ensure_ascii=False, separators=(",", ":"))
    print(f"  낙찰결과 저장 {len(items)}건", flush=True)
    return calls


def main():
    key = os.environ.get("ONBID_API_KEY", "").strip()
    if not key:
        sys.exit("ONBID_API_KEY 환경변수가 없습니다. GitHub Secrets 에 인증키를 넣어 주세요.")
    key = urllib.parse.unquote(key)  # Encoding 키를 넣어도 동작하도록
    price_max = int(os.environ.get("PRICE_MAX") or 0)
    days_ahead = int(os.environ.get("DAYS_AHEAD") or 90)
    now = datetime.now(KST)

    raw, calls = [], 0
    # 서버가 아예 응답하지 않으면 오래 붙잡지 말고 바로 끝냄 (워크플로가 10분 뒤 다시 시도)
    print("[0] 공공데이터포털 접속 확인")
    try:
        call_api(key, {"pageNo": 1, "numOfRows": 1, "resultType": "json", "prptDivCd": PRPT_CODES,
                       "dspsMthodCd": "0001", "alcYn": "Y"}, retries=2, timeout=25)
    except ApiError as e:
        print(f"  접속 안 됨: {e}", flush=True)
        sys.exit(75)
    print("[1/2] 지분물건 수집")
    # 가격은 회차마다 달라서 API 에서는 거르지 않고 받아온 뒤 회차별로 판단
    got, c = fetch_all(key, {"alcYn": "Y"})
    raw += got
    calls += c
    print("[2/2] 소액토지 수집")
    got, c = fetch_all(key, {"cltrUsgMclsCtgrId": "10100"})
    raw += got
    calls += c

    prev = load_json(ITEMS_PATH, {}).get("items", [])
    prev_rounds = {it["id"]: it.get("rounds", []) for it in prev}
    items = build_items(raw, price_max, days_ahead, now, prev_rounds)

    print("[상세] 면적상세·지번 조회")
    details = load_json(DETAILS_PATH, {})
    calls += fetch_details(key, items, details, now)
    live_ids = {it["id"] for it in items}
    details = {k: v for k, v in details.items() if k in live_ids}
    for it in items:
        d = details.get(it["id"]) or {}
        it["pnu"] = fix_pnu(d.get("pnu"), it.get("name"))
        it["sqms"] = d.get("sqms")
        it["farm"] = d.get("farm", False)
        it["evict"] = d.get("evict")
        it["caution"] = d.get("caution")
        if d.get("bat"):
            it["bat"] = d["bat"]
        for k in ("apsl", "rgst", "coown", "lease", "loc", "usep", "dtbt", "photos"):
            if d.get(k):
                it[k] = d[k]

    print("[입찰정보] 지난 회차 결과·전체 일정 조회")
    bidinfo = load_json(BIDINFO_PATH, {})
    try:
        calls += fetch_bidinfo(key, items, bidinfo, now)
    except Exception as e:
        print(f"  입찰정보 실패(다음에 다시): {e}", flush=True)
    bidinfo = {k: v for k, v in bidinfo.items() if k in live_ids}
    now_s = now.strftime("%Y-%m-%d %H:%M")
    for it in items:
        apply_bidinfo(it, bidinfo.get(it["id"]), now_s)
    with open(BIDINFO_PATH, "w", encoding="utf-8") as f:
        json.dump(bidinfo, f, ensure_ascii=False, separators=(",", ":"))

    # 실거래가: 물건 주변 최근 1년 시세 (자료별 하루 호출 한도 안에서 나눠 받음)
    print("[실거래] 주변 실거래 시세")
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import trades
        tcalls, codes = trades.collect(key, items, now, os.path.join(DATA_DIR, "sggcodes.json"))
        calls += tcalls
        print(f"  실거래 요약 붙은 물건 {trades.attach(items, codes, now)}건", flush=True)
    except Exception as e:
        print(f"  실거래 실패(다음에 다시): {e}", flush=True)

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
    # 회차별 온비드 링크는 화면에서 쓰지 않는데 파일의 1/3을 차지해서 뺌 (물건 링크는 it["link"]에 그대로)
    for it in items:
        for r in it.get("rounds") or []:
            r.pop("link", None)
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
    with open(DETAILS_PATH, "w", encoding="utf-8") as f:
        json.dump(details, f, ensure_ascii=False, separators=(",", ":"))
    # 낙찰 결과: 실패해도 물건 목록은 그대로 저장
    print("[결과] 최근 낙찰 결과 수집")
    try:
        calls += fetch_results(key, now)
        calls += fetch_bid_amounts(key, now)
    except Exception as e:
        print(f"  낙찰결과 수집 실패(다음 수집 때 다시 시도): {e}", flush=True)
    n_share = sum(1 for i in items if i["share"])
    n_land = sum(1 for i in items if i["smallLand"])
    n_reach = sum(1 for i in items if i["reach"])
    print(f"완료: {len(items)}건 저장 (지분 {n_share}, 소액토지 {n_land}, 앞으로 기준 이하로 내려올 물건 {n_reach}), API {calls}회 호출")


if __name__ == "__main__":
    try:
        main()
    except ApiError as e:
        sys.exit(f"[오류] {e}")
