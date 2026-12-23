import json, os, urllib.parse, urllib.request
key = os.environ["ONBID_API_KEY"]
BASE = "https://apis.data.go.kr/1613000/BldRgstHubService/"
pnu = "1111015400101160004"
q = {"serviceKey": key, "sigunguCd": pnu[:5], "bjdongCd": pnu[5:10], "platGbCd": "0", "bun": pnu[11:15], "ji": pnu[15:19], "numOfRows": "3", "pageNo": "1", "_type": "json"}
for op in ("getBrTitleInfo", "getBrBasisOulnInfo", "getBrExposInfo", "getBrJijiguInfo"):
    try:
        with urllib.request.urlopen(BASE + op + "?" + urllib.parse.urlencode(q, safe="%"), timeout=30) as r:
            d = json.loads(r.read().decode("utf-8", "replace"))
        items = ((d["response"]["body"].get("items") or {}).get("item")) or []
        if isinstance(items, dict): items = [items]
        print("==", op, "total", d["response"]["body"].get("totalCount"))
        if items:
            ks = list(items[0].keys()); print("  keys:", ks)
            print("  viol:", {k: v for k, v in items[0].items() if "viol" in k.lower() or "위반" in str(v)})
            if op != "getBrTitleInfo": print("  ", json.dumps(items[0], ensure_ascii=False)[:600])
    except Exception as e:
        print("==", op, "ERR", e)
