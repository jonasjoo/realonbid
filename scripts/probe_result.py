"""입찰결과 API 시험 호출 (임시)"""
import json, os, urllib.request, urllib.parse, datetime
KEY = os.environ["ONBID_API_KEY"]
def get(url, params):
    q = urllib.parse.urlencode(dict(params, serviceKey=KEY), safe="%")
    try:
        with urllib.request.urlopen(url + "?" + q, timeout=40) as r:
            return r.read().decode("utf-8", "replace")
    except Exception as e:
        return f"ERR {type(e).__name__}: {getattr(e,'code','')} {str(e)[:200]}"
today = datetime.date.today(); start = today - datetime.timedelta(days=30); end = today - datetime.timedelta(days=1)
base_list = "https://apis.data.go.kr/B010003/OnbidCltrBidRsltListSrvc2"
first = None
for op in ["getCltrBidRsltList2", "getCltrBidRsltList", "getOnbidCltrBidRsltList2", "getBidRsltList2"]:
    for ct in ["0001", "01", "R"]:
        p = {"pageNo": 1, "numOfRows": 3, "resultType": "json", "cltrTypeCd": ct, "prptDivCd": "0007,0005,0002,0010,0008",
             "opbdDtStart": start.strftime("%Y%m%d"), "opbdDtEnd": end.strftime("%Y%m%d")}
        t = get(f"{base_list}/{op}", p)
        print(f"== LIST {op} cltrTypeCd={ct}: {t[:1500]}\n")
        if '"items"' in t or '"item"' in t:
            first = t; break
    if first: break
cid = cno = None
if first:
    try:
        d = json.loads(first); body = d.get("body") or d.get("response", {}).get("body", {})
        it = body.get("items"); it = it.get("item") if isinstance(it, dict) else it; it = it[0] if isinstance(it, list) else it
        print("LIST KEYS:", json.dumps(it, ensure_ascii=False)[:2500]); cid, cno = it.get("cltrMngNo"), it.get("pbctCdtnNo")
    except Exception as e: print("parse", e)
for nm, base, ops in [("RSLT_DTL", "https://apis.data.go.kr/B010003/OnbidCltrBidRsltDtlSrvc2", ["getCltrBidRsltDtl2", "getCltrBidRsltDtlInf2", "getCltrBidRsltDtl"]),
                      ("BID_DTL", "https://apis.data.go.kr/B010003/OnbidCltrBidDtlSrvc2", ["getCltrBidDtl2", "getCltrBidInf2", "getCltrBidDtlInf2", "getCltrBidDtl"])]:
    if not cid: break
    for op in ops:
        t = get(f"{base}/{op}", {"pageNo": 1, "numOfRows": 10, "resultType": "json", "cltrMngNo": cid, "pbctCdtnNo": cno})
        print(f"== {nm} {op}: {t[:3500]}\n")
        if t.startswith("{") and "rror" not in t[:200]: break
