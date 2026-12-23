"""일괄입찰 물건 상세에 묶인 물건 목록이 있는지 시험"""
import json, os, urllib.parse, urllib.request
key = os.environ["ONBID_API_KEY"]
U = {"detail": "https://apis.data.go.kr/B010003/OnbidRlstDtlSrvc2/getRlstDtlInf2",
     "bidinf": "https://apis.data.go.kr/B010003/OnbidCltrBidDtlSrvc2/getCltrBidInf2"}
for cid, cdtn in (("2026-1000-056989", "6323039"), ("2025-1100-079034", "5677318")):
    for name, url in U.items():
        q = {"serviceKey": key, "pageNo": 1, "numOfRows": 10, "resultType": "json", "cltrMngNo": cid}
        if name == "bidinf": q["pbctCdtnNo"] = cdtn
        try:
            with urllib.request.urlopen(url + "?" + urllib.parse.urlencode(q), timeout=40) as r:
                raw = r.read().decode("utf-8", "replace")
            print("==", cid, name, len(raw))
            d = json.loads(raw)
            def walk(o, path=""):
                if isinstance(o, dict):
                    for k, v in o.items(): walk(v, path + "." + k)
                elif isinstance(o, list):
                    print("   LIST", path, len(o))
                    if o: walk(o[0], path + "[0]")
                else:
                    s = str(o)
                    if s and s != "None": print("  ", path, "=", s[:160])
            walk(d)
        except Exception as e:
            print("==", cid, name, "ERR", e)
