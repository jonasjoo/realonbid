"""국토교통부 실거래가 → 물건별 주변 시세 요약

- 시·군·구(5자리 지역코드)와 계약 월 단위로 실거래를 받아 .rtms/ 폴더에 저장 (GitHub 캐시로 유지)
- 물건마다 같은 리·동 → 같은 읍·면 → 시·군·구 순으로 비슷한 거래를 찾아
  평당 중앙값, 건수, 최근 거래 3건을 it["trade"] 로 붙인다.
- 하루 호출 한도를 넘지 않도록 자료(API)별 하루 호출 수를 세어 둔다.
"""
import json
import os
import statistics
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import timedelta

BASE = "https://apis.data.go.kr/1613000/"
APIS = {
    "land": "RTMSDataSvcLandTrade/getRTMSDataSvcLandTrade",
    "apt": "RTMSDataSvcAptTrade/getRTMSDataSvcAptTrade",
    "rh": "RTMSDataSvcRHTrade/getRTMSDataSvcRHTrade",
    "sh": "RTMSDataSvcSHTrade/getRTMSDataSvcSHTrade",
    "offi": "RTMSDataSvcOffiTrade/getRTMSDataSvcOffiTrade",
    "nrg": "RTMSDataSvcNrgTrade/getRTMSDataSvcNrgTrade",
    "indu": "RTMSDataSvcInduTrade/getRTMSDataSvcInduTrade",
}
KIND_NAME = {"land": "토지", "apt": "아파트", "rh": "연립·다세대", "sh": "단독·다가구", "offi": "오피스텔", "nrg": "상가·업무", "indu": "공장·창고"}
DAILY_CAP = 900          # 자료별 하루 최대 호출
TIME_BUDGET = 12 * 60    # 실거래 단계 전체 시간 상한(초): 넘으면 다음 수집에 이어서
RUN_CAP = 450            # 한 번 수집에서 자료별 최대 호출 (하루 2번 이상 돌아도 한도 안쪽)
MONTHS = 24  # 지금 달 포함 25달(2년): 1년 안에 거래가 3건이 안 되는 곳만 2년치까지 씀
REFRESH_DAYS = 6         # 최근 2개월은 6일마다 다시 받음 (늦게 신고되는 거래 반영)
PY = 3.3058

CACHE = os.environ.get("RTMS_CACHE") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".rtms")


def category(it):
    """물건 → 비교할 실거래 자료 종류"""
    u = it.get("useS") or ""
    land, bld = (it.get("landSqm") or 0) > 0, (it.get("bldSqm") or 0) > 0
    if it.get("smallLand") and not bld:
        return "land"
    if u == "아파트":
        return "apt"
    if u in ("다세대주택", "연립주택", "도시형생활주택"):
        return "rh"
    if u in ("단독주택", "다가구주택", "기타주거용건물"):
        return "sh"
    if u == "오피스텔":
        return "offi"
    if u in ("공장시설", "창고시설", "공장용지", "창고용지"):
        return "indu"
    if it.get("smallLand"):
        return "land"
    return "nrg"


def _num(v):
    try:
        return float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def _txt(el, tag):
    x = el.find(tag)
    return (x.text or "").strip() if x is not None and x.text else ""


def parse(kind, xml_text):
    root = ET.fromstring(xml_text)
    code = root.findtext(".//resultCode") or ""
    if code not in ("000", "00", ""):
        raise RuntimeError(f"{code} {root.findtext('.//resultMsg')}")
    total = int(root.findtext(".//totalCount") or 0)
    rows = []
    for it in root.iter("item"):
        if _txt(it, "cdealType"):                 # 해제(취소)된 거래 제외
            continue
        amt = _num(_txt(it, "dealAmount"))
        if not amt:
            continue
        r = {"y": int(_txt(it, "dealYear") or 0), "m": int(_txt(it, "dealMonth") or 0), "d": int(_txt(it, "dealDay") or 0),
             "amt": amt, "umd": _txt(it, "umdNm"), "direct": _txt(it, "dealingGbn") == "직거래",
             "share": _txt(it, "shareDealingType") == "지분", "jb": _txt(it, "jibun")}
        if kind == "land":
            r.update(area=_num(_txt(it, "dealArea")), jimok=_txt(it, "jimok"), use=_txt(it, "landUse"))
        elif kind in ("apt", "rh", "offi"):
            r.update(area=_num(_txt(it, "excluUseAr")), name=_txt(it, "aptNm") or _txt(it, "mhouseNm") or _txt(it, "offiNm"),
                     floor=_txt(it, "floor"), year=_txt(it, "buildYear"))
        elif kind == "sh":
            r.update(area=_num(_txt(it, "plottageAr")), barea=_num(_txt(it, "totalFloorAr")), htype=_txt(it, "houseType"), year=_txt(it, "buildYear"))
        else:  # nrg, indu
            r.update(area=_num(_txt(it, "buildingAr")), parea=_num(_txt(it, "plottageAr")), use=_txt(it, "buildingUse"),
                     btype=_txt(it, "buildingType"), year=_txt(it, "buildYear"))
        if r.get("area"):
            rows.append(r)
    return rows, total


def _get(url, timeout=20):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def fetch_month(key, kind, lawd, ym):
    rows, page = [], 1
    while True:
        q = urllib.parse.urlencode({"serviceKey": key, "LAWD_CD": lawd, "DEAL_YMD": ym, "pageNo": page, "numOfRows": 1000}, safe="%")
        t = _get(BASE + APIS[kind] + "?" + q)
        got, total = parse(kind, t)
        rows += got
        if page * 1000 >= total or not got:
            return rows, page
        page += 1


def months(now):
    first = now.replace(day=1)
    out = []
    for i in range(MONTHS + 1):
        y, m = first.year, first.month - i
        while m <= 0:
            m += 12
            y -= 1
        out.append(f"{y}{m:02d}")
    return out  # 이번 달부터 거꾸로


def _path(*p):
    os.makedirs(CACHE, exist_ok=True)
    return os.path.join(CACHE, *p)


def load_counter(today):
    p = _path(f"calls_{today}.json")
    try:
        return json.load(open(p)), p
    except Exception:
        return {}, p


def sgg_codes(items, code_path):
    """(시도, 시군구) → 5자리 코드. 상세 정보의 PNU 앞 5자리로 배워서 파일에 쌓아 둔다."""
    try:
        codes = json.load(open(code_path, encoding="utf-8"))
    except Exception:
        codes = {}
    for it in items:
        pnu = it.get("pnu") or ""
        if len(pnu) >= 5 and it.get("sido") and it.get("sgg"):
            codes.setdefault(f"{it['sido']}|{it['sgg']}", pnu[:5])
    with open(code_path, "w", encoding="utf-8") as f:
        json.dump(codes, f, ensure_ascii=False, indent=0, sort_keys=True)
    return codes


def collect(key, items, now, code_path):
    """필요한 (자료, 지역, 월) 을 받아 캐시에 저장. 호출 수 반환."""
    codes = sgg_codes(items, code_path)
    today = now.strftime("%Y-%m-%d")
    counter, cpath = load_counter(today)
    need = {}
    for it in items:
        c = codes.get(f"{it.get('sido')}|{it.get('sgg')}")
        if c:
            need.setdefault(category(it), set()).add(c)
    yms = months(now)
    calls_total = 0
    t_end = time.time() + TIME_BUDGET
    for kind, lawds in need.items():
        run_calls, fails = 0, 0
        # 처음 받는 월부터, 최근 월 우선
        todo = []
        for ym_i, ym in enumerate(yms):
            for lawd in sorted(lawds):
                p = _path(f"{kind}_{lawd}_{ym}.json")
                if os.path.exists(p):
                    age = (time.time() - os.path.getmtime(p)) / 86400
                    if ym_i >= 2 or age < REFRESH_DAYS:
                        continue
                todo.append((ym_i, lawd, ym, p))
        todo.sort()
        for _, lawd, ym, p in todo:
            if run_calls >= RUN_CAP or counter.get(kind, 0) >= DAILY_CAP or fails >= 8 or time.time() > t_end:
                break
            try:
                rows, n = fetch_month(key, kind, lawd, ym)
                with open(p, "w", encoding="utf-8") as f:
                    json.dump(rows, f, ensure_ascii=False, separators=(",", ":"))
                counter[kind] = counter.get(kind, 0) + n
                run_calls += n
            except (urllib.error.URLError, OSError, ET.ParseError, RuntimeError) as e:
                fails += 1
                counter[kind] = counter.get(kind, 0) + 1
                run_calls += 1
                if "403" in str(e) or "SERVICE_KEY" in str(e) or "등록되지" in str(e):
                    print(f"  실거래 {KIND_NAME[kind]}: 권한 없음({e}) → 건너뜀", flush=True)
                    break
        left = sum(1 for t in todo) - run_calls
        print(f"  실거래 {KIND_NAME[kind]}: 지역 {len(lawds)}곳, 이번 {run_calls}회 호출, 남은 {max(left, 0)}건", flush=True)
        calls_total += run_calls
    with open(cpath, "w") as f:
        json.dump(counter, f)
    return calls_total, codes


# ───────── 물건별 요약 ─────────
JIMOK = {"대지": "대", "공장용지": "공장용지", "학교용지": "학교용지", "주차장": "주차장", "주유소용지": "주유소용지", "창고용지": "창고용지",
         "도로": "도로", "철도용지": "철도용지", "하천": "하천", "제방": "제방", "구거": "구거", "유지": "유지", "양어장": "양어장",
         "수도용지": "수도용지", "공원": "공원", "체육용지": "체육용지", "유원지": "유원지", "종교용지": "종교용지", "사적지": "사적지",
         "묘지": "묘지", "잡종지": "잡종지", "전": "전", "답": "답", "과수원": "과수원", "목장용지": "목장용지", "임야": "임야"}


def _ratio(r):
    try:
        a, b = str(r).split("/")
        return float(a) / float(b)
    except Exception:
        return None


def share_area(d, fallback):
    d = d or {}
    area = d.get("area") or fallback
    f = _ratio(d.get("ratio")) if d.get("ratio") else None
    if area and f and f < 1 and d.get("total") and abs(area - d["total"]) < 0.01:
        return d["total"] * f
    return area


def item_basis(it, kind):
    """이 물건의 평당 계산 면적"""
    q = it.get("sqms") or {}
    land = share_area(q.get("land"), it.get("landSqm"))
    bld = share_area(q.get("bld"), it.get("bldSqm"))
    if kind in ("apt", "rh", "offi", "nrg", "indu"):
        return bld or land
    return land or bld


def summarize(it, codes, now):
    kind = category(it)
    lawd = codes.get(f"{it.get('sido')}|{it.get('sgg')}")
    if not lawd:
        return None
    def last(u):
        return (u or "").split()[-1] if u else ""
    rows_all = []
    for ym in months(now):
        p = _path(f"{kind}_{lawd}_{ym}.json")
        if os.path.exists(p):
            try:
                rows_all += json.load(open(p, encoding="utf-8"))
            except Exception:
                pass
    def pick_for(days):
        cutoff = (now - timedelta(days=days)).strftime("%Y%m%d")
        rs = [r for r in rows_all if f"{r['y']}{r['m']:02d}{r['d']:02d}" >= cutoff and not r.get("direct")]
        if not rs:
            return None
        name = it.get("name") or ""
        if kind == "land":
            jm = JIMOK.get(it.get("useS") or "", it.get("useS") or "")
            rs = [r for r in rs if r.get("jimok") == jm]
            label = it.get("useS") or "토지"
        elif kind in ("apt", "rh", "offi"):
            named = [r for r in rs if r.get("name") and len(r["name"]) >= 2 and r["name"] in name]
            if len(named) >= 3:
                rs = named
            label = KIND_NAME[kind]
        else:
            label = KIND_NAME[kind]
        if not rs:
            return None
        # 지역 좁히기: 리·동 → 읍·면 → 시·군·구
        toks = name.split()
        levels = []
        dong = [r for r in rs if last(r["umd"]) and last(r["umd"]) in toks]
        if dong:
            levels.append((last(dong[0]["umd"]), dong))
        emd = it.get("emd") or ""
        if emd:
            em = [r for r in rs if r["umd"].startswith(emd) or r["umd"] == emd]
            if em:
                levels.append((emd, em))
        levels.append((it.get("sgg") or "", rs))
        area_name, pick = next(((n, x) for n, x in levels if sum(1 for r in x if not r.get("share")) >= 3), levels[-1])
        # 시세 기준은 땅 전체를 산 거래(일반거래)만: 지분거래는 할인된 값이라 섞으면 시세가 낮게 나옴
        # 지분거래는 따로 모아 참고로만 (지분 물건의 할인 정도는 '낙찰' 줄의 낙찰가율로 봄)
        full = [r for r in pick if not r.get("share")]
        shares = [r for r in pick if r.get("share")]
        if not full:
            return None
        # 땅은 면적이 비슷한 거래(0.3~3배)가 3건 이상이면 그것만: 작은 땅과 큰 땅은 평당가가 크게 다름
        whole = ((it.get("sqms") or {}).get("land") or {}).get("total") or it.get("landSqm")
        simok = None  # 땅만: True=면적 비슷한 거래로 계산, False=비슷한 거래가 모자라 면적이 다른 거래까지 씀(화면에서 흐리게)
        if kind == "land" and whole:
            sim = [r for r in full if r["area"] and 0.3 <= r["area"] / whole <= 3]
            if len(sim) >= 3:
                full, simok = sim, True
            else:
                simok = False
        return area_name, full, label, shares, simok

    # 1년 안에 3건이 안 되면 2년까지 넓혀서
    yr = 1
    got = pick_for(366)
    if not got or len(got[1]) < 3:
        g2 = pick_for(731)
        if g2 and len(g2[1]) > (len(got[1]) if got else 0):
            got, yr = g2, 2
    if not got:
        return None
    area_name, pick, label, shares, simok = got
    sper = sorted(r["amt"] * 1e4 / (r["area"] / PY) for r in shares if r["area"])
    per = sorted(r["amt"] * 1e4 / (r["area"] / PY) for r in pick if r["area"])
    if not per:
        return None
    med = statistics.median(per)
    # 가운데 50% 범위(하위 25%~상위 25%): 편차가 크면 화면에서 흐리게 표시
    q = lambda f: per[min(len(per) - 1, int(f * len(per)))]
    lo, hi = (q(0.25), q(0.75)) if len(per) >= 4 else (per[0], per[-1])
    recent = sorted(pick, key=lambda r: (r["y"], r["m"], r["d"]), reverse=True)[:3]
    basis = item_basis(it, kind)
    mine = it["lowest"] / (basis / PY) if it.get("lowest") and basis else None
    return {
        "k": kind, "area": area_name, "lbl": label, "n": len(pick), "yr": yr, "med": round(med), "lo": round(lo), "hi": round(hi), "sim": simok,
        "mine": round(mine) if mine else None,
        # 건물만 파는 물건: 거래가에는 땅값이 들어 있어 비교는 참고만
        "ref": (it.get("landSqm") or 0) == 0 and (it.get("bldSqm") or 0) > 0,
        # 같은 지역 지분거래 (참고): 건수·평당 가운데값
        "sn": len(sper), "smed": round(statistics.median(sper)) if sper else None,
        # 거래 내역: 동 이름·지번(앞자리만 공개)·평당가 — 거래가 적을 때(1~2건) 카드에 그대로 보여줌
        "recent": [{"ym": f"{r['y'] % 100:02d}.{r['m']:02d}", "amt": int(r["amt"]), "a": round(r["area"], 1), "s": bool(r.get("share")),
                    "u": last(r.get("umd")), "jb": r.get("jb") or "", "pp": round(r["amt"] * 1e4 / (r["area"] / PY)) if r["area"] else None}
                   for r in recent],
    }


def attach(items, codes, now):
    n = 0
    for it in items:
        try:
            s = summarize(it, codes, now)
        except Exception:
            s = None
        if s:
            it["trade"] = s
            n += 1
    return n
