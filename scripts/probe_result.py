"""입찰결과 API 시험 호출 (임시) 2차"""
import json, os, urllib.request, urllib.parse, datetime
KEY = os.environ["ONBID_API_KEY"]
def get(url, params):
    q = urllib.parse.urlencode(dict(params, serviceKey=KEY), safe="%")
    try:
        with urllib.request.urlopen(url + "?" + q, timeout=40) as r: return r.read().decode("utf-8", "replace")
    except Exception as e: return f"ERR {type(e).__name__}: {getattr(e,'code','')}"
def items(t):
    try:
        d = json.loads(t); b = d.get("body") or {}; it = b.get("items") or {}; it = it.get("item") if isinstance(it, dict) else it
        return (it if isinstance(it, list) else [it] if it else []), b.get("totalCount")
    except Exception: return [], None
L = "https://apis.data.go.kr/B010003/OnbidCltrBidRsltListSrvc2/getCltrBidRsltList2"
today = datetime.date.today()
for days in (31, 92):
    s = (today - datetime.timedelta(days=days)).strftime("%Y%m%d"); e = (today - datetime.timedelta(days=1)).strftime("%Y%m%d")
    for stat in ("0010", ""):
        p = {"pageNo": 1, "numOfRows": 100, "resultType": "json", "cltrTypeCd": "0001", "prptDivCd": "0007,0005,0002,0010,0008",
             "dspsMthodCd": "0001", "cltrUsgMclsCtgrId": "10100", "opbdDtStart": s, "opbdDtEnd": e}
        if stat: p["pbctStatCd"] = stat
        t = get(L, p); its, tc = items(t)
        print(f"== {days}일 토지 매각 stat={stat or '전체'}: total={tc} got={len(its)} head={t[:200] if not its else ''}")
        if its and stat:
            for x in its[:6]: print("  ", {k: x.get(k) for k in ["cltrMngNo","prptDivNm","cltrUsgSclsCtgrNm","onbidCltrNm","landSqms","pbctNsq","apslEvlAmt","lowstBidPrcIndctCont","scfbAmt","apslPrcCtrsScfbPrcRto","lowstBidCtrsScfbPrcRto","vldBddrNope","cltrOpbdDt","pbctStatNm"]})
            jibun = [x for x in its if "지분" in (x.get("onbidCltrNm") or "")]; print("   이름에 '지분' 들어간 것:", len(jibun), "/", len(its))
# 진행 중 물건: 물건상세 입찰정보
it = json.load(open("data/items.json"))["items"]
B = "https://apis.data.go.kr/B010003/OnbidCltrBidDtlSrvc2/getCltrBidInf2"
for x in [i for i in it if i.get("prpt") == "압류재산"][:1] + [i for i in it if "신탁" in (i.get("org") or "")][:1]:
    # pbctCdtnNo 찾기: 목록 API로
    t = get("https://apis.data.go.kr/B010003/OnbidRlstListSrvc2/getRlstCltrList2", {"pageNo":1,"numOfRows":5,"resultType":"json","cltrMngNo":x["id"],"prptDivCd":"0007,0005,0002,0010,0008"})
    rows, _ = items(t); cno = rows[0].get("pbctCdtnNo") if rows else None
    t2 = get(B, {"pageNo":1,"numOfRows":10,"resultType":"json","cltrMngNo":x["id"],"pbctCdtnNo":cno})
    print("== BID_DTL", x["id"], x.get("prpt"), "우리 유찰", x.get("fails"), "→", t2[:3000])
