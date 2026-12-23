"""상세 자료에서 아직 안 쓰는 목록 항목 내용 확인"""
import json, os, urllib.parse, urllib.request
key = os.environ["ONBID_API_KEY"]
URL = "https://apis.data.go.kr/B010003/OnbidRlstDtlSrvc2/getRlstDtlInf2"
LISTS = ("leasInfList", "rgstPrmrInfList", "ocpyRelList", "dtbtRqrMtrsList", "papsInf", "apslEvlClgList", "crtnLstClgList", "potoUrlList")
for cid in ["2026-15054-001", "2025-17835-003", "2026-07200-002", "2026-15593-002", "2009-122434-386"]:
    q = {"serviceKey": key, "pageNo": 1, "numOfRows": 3, "resultType": "json", "cltrMngNo": cid}
    try:
        with urllib.request.urlopen(URL + "?" + urllib.parse.urlencode(q), timeout=60) as r:
            d = json.loads(r.read().decode("utf-8", "replace"))
        items = d["body"]["items"]["item"]
        it = items[0] if isinstance(items, list) else items
        print("==", cid, it.get("onbidCltrNm", "")[:40], "| 물건수", len(items) if isinstance(items, list) else 1)
        for k in LISTS:
            v = it.get(k)
            n = len(v) if isinstance(v, list) else (1 if v else 0)
            print("  ", k, n, json.dumps(v[:2] if isinstance(v, list) else v, ensure_ascii=False)[:700] if n else "")
        other = {k: v for k, v in it.items() if not isinstance(v, (list, dict)) and v not in (None, "", " ")}
        print("   기타키", sorted(other.keys()))
    except Exception as e:
        print("==", cid, "ERR", e)
