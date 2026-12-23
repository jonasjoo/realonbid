"""건축물대장 표제부 수집 (공공데이터포털 건축HUB, 키는 ONBID_API_KEY 와 같은 계정 키)

물건 필지(PNU)마다 표제부를 받아 data/buildings.json 에 모아 두고 items.json 각 물건에 "bld" 로 요약을 붙인다.
- 건물 물건: 용도·구조·층수·사용승인 연도
- 토지만 물건: 그 땅에 건축물대장이 있으면 '건물 있음' (법정지상권 확인용)
- 대장 없음도 기록 (무허가·미등재 가능성)
한 번 받은 필지는 60일 동안 다시 받지 않음. 실패해도 다른 수집에는 영향 없음.
"""
import json, os, sys, time, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone

DATA = os.path.join(os.path.dirname(__file__), "..", "data")
ITEMS = os.path.join(DATA, "items.json")
CACHE = os.path.join(DATA, "buildings.json")
URL = "https://apis.data.go.kr/1613000/BldRgstHubService/getBrTitleInfo"
REFRESH_DAYS = 60
RUN_CAP = int(os.environ.get("BLD_MAX", "240"))  # 하루 4번 × 240 = 하루 한도(약 1,000) 안쪽
TIME_BUDGET = 8 * 60
KST = timezone(timedelta(hours=9))


def std_pnu(p):
    if p and len(p) == 19 and p.isdigit() and p[10] in "01":
        return p[:10] + str(int(p[10]) + 1) + p[11:]
    return p


def fetch(key, pnu):
    q = {"serviceKey": key, "sigunguCd": pnu[:5], "bjdongCd": pnu[5:10], "platGbCd": "1" if pnu[10] == "2" else "0",
         "bun": pnu[11:15], "ji": pnu[15:19], "numOfRows": "50", "pageNo": "1", "_type": "json"}
    with urllib.request.urlopen(URL + "?" + urllib.parse.urlencode(q, safe="%"), timeout=25) as r:
        d = json.loads(r.read().decode("utf-8", "replace"))
    head = d.get("response", {}).get("header", {})
    if head.get("resultCode") not in ("00", "0", None):
        raise RuntimeError(f"{head.get('resultCode')} {head.get('resultMsg')}")
    items = ((d.get("response", {}).get("body", {}).get("items") or {}) or {}).get("item") or []
    if isinstance(items, dict):
        items = [items]
    out = []
    for it in items:
        s = lambda k: (str(it.get(k) or "")).strip()
        out.append({
            "nm": s("bldNm"), "dong": s("dongNm"), "main": s("mainAtchGbCd") in ("0", ""),
            "kind": s("regstrGbCdNm"),                       # 일반 / 집합
            "use": s("mainPurpsCdNm"), "etc": s("etcPurps"),
            "st": s("strctCdNm"), "up": int(it.get("grndFlrCnt") or 0), "dn": int(it.get("ugrndFlrCnt") or 0),
            "yr": s("useAprDay")[:4] if s("useAprDay")[:4].isdigit() else "",
            "area": float(it.get("totArea") or 0), "hh": int(it.get("hhldCnt") or 0),
        })
    return out


def summarize(it, rows):
    """물건에 붙일 요약: 대장 여러 동이면 물건명에 있는 동 이름과 맞는 것, 없으면 주건축물 중 연면적 큰 것"""
    if rows is None:
        return None
    if not rows:
        return {"none": 1}
    name = it.get("name") or ""
    main = [r for r in rows if r["main"]] or rows
    pick = next((r for r in main if r["dong"] and len(r["dong"]) >= 2 and r["dong"] in name), None)
    if not pick:
        pick = max(main, key=lambda r: r["area"])
    return {"use": pick["use"] or pick["etc"][:20], "st": pick["st"].replace("구조", "조") if pick["st"].endswith("구조") else pick["st"],
            "up": pick["up"], "dn": pick["dn"], "yr": pick["yr"], "kind": pick["kind"], "nm": pick["nm"],
            "n": len(main)}


def main():
    key = os.environ.get("ONBID_API_KEY", "").strip()
    data = json.load(open(ITEMS, encoding="utf-8"))
    items = data["items"]
    cache = json.load(open(CACHE, encoding="utf-8")) if os.path.exists(CACHE) else {}
    now = datetime.now(KST)
    t_end = time.time() + TIME_BUDGET
    calls = fails = 0
    if key:
        # 건물 있는 물건 먼저, 그다음 토지(지분 우선)
        order = sorted((it for it in items if it.get("pnu")),
                       key=lambda it: (0 if (it.get("bldSqm") or 0) > 0 else 1, 0 if it.get("share") else 1))
        want = []
        for it in order:
            p = std_pnu(it["pnu"])
            c = cache.get(p)
            if c and (now - datetime.fromisoformat(c["at"])).days < REFRESH_DAYS:
                continue
            if p not in want:
                want.append(p)
        for p in want:
            if calls >= RUN_CAP or time.time() > t_end or fails >= 8:
                break
            try:
                cache[p] = {"at": now.isoformat(timespec="seconds"), "r": fetch(key, p)}
                fails = 0
            except Exception as e:
                fails += 1
                print("  건축물대장 오류", p, str(e)[:120])
                if "SERVICE" in str(e).upper() and ("KEY" in str(e).upper() or "ACCESS" in str(e).upper()):
                    print("  권한 없음 → 건너뜀")
                    break
            calls += 1
            time.sleep(0.05)
        print(f"  건축물대장 호출 {calls}회 (남은 필지 {max(0, len(want) - calls)}개는 다음 실행에)")
    n = 0
    for it in items:
        c = cache.get(std_pnu(it.get("pnu"))) if it.get("pnu") else None
        s = summarize(it, c["r"]) if c else None
        if s:
            it["bld"] = s
            n += 1
        else:
            it.pop("bld", None)
    live = {std_pnu(it.get("pnu")) for it in items if it.get("pnu")}
    for p in list(cache):
        if p not in live and (now - datetime.fromisoformat(cache[p]["at"])).days > 365:
            del cache[p]
    json.dump(cache, open(CACHE, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    json.dump(data, open(ITEMS, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print(f"  건축물대장 붙은 물건 {n}/{len(items)}건")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print("  건축물대장 단계 오류:", e)
        sys.exit(0)
