"""건축물대장(건축HUB) API 시험: 몇 필지 표제부를 받아 필드 확인"""
import json, os, urllib.parse, urllib.request
key = os.environ["ONBID_API_KEY"]
BASE = "https://apis.data.go.kr/1613000/BldRgstHubService/"
tests = ["1111015400101160004", "1168010400100760012", "1130510300104660153", "1159010700100980034"]
for pnu in tests:
    q = {"serviceKey": key, "sigunguCd": pnu[:5], "bjdongCd": pnu[5:10], "platGbCd": "1" if pnu[10] == "2" else "0",
         "bun": pnu[11:15], "ji": pnu[15:19], "numOfRows": "5", "pageNo": "1", "_type": "json"}
    for op in ("getBrTitleInfo", "getBrRecapTitleInfo"):
        url = BASE + op + "?" + urllib.parse.urlencode(q, safe="%")
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                txt = r.read().decode("utf-8", "replace")
            print("==", pnu, op, len(txt))
            try:
                d = json.loads(txt)
                body = d.get("response", {}).get("body", {})
                print("  total", body.get("totalCount"), d.get("response", {}).get("header"))
                items = (body.get("items") or {}).get("item") or []
                if isinstance(items, dict): items = [items]
                for it in items[:2]:
                    print("  ", json.dumps(it, ensure_ascii=False)[:1500])
            except Exception:
                print("  raw", txt[:500])
        except Exception as e:
            print("==", pnu, op, "ERR", e)
