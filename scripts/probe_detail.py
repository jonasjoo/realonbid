import json, os, sys, urllib.parse, urllib.request
key = urllib.parse.unquote(os.environ["ONBID_API_KEY"].strip())
ids = json.loads(os.environ["IDS"])
for i in ids:
    q = urllib.parse.urlencode({"serviceKey": key, "pageNo": 1, "numOfRows": 10, "resultType": "json", "cltrMngNo": i})
    raw = urllib.request.urlopen("https://apis.data.go.kr/B010003/OnbidRlstDtlSrvc2/getRlstDtlInf2?" + q, timeout=90).read().decode("utf-8","replace")
    print("ID", i, len(raw)); k=raw.find("evcRsbyTrgtCont"); print("RAW", raw[k:k+2600].replace("
"," "))
    try:
        js = json.loads(raw)
    except Exception:
        print(raw[:500]); continue
    def walk(o, path=""):
        if isinstance(o, dict):
            for k, v in o.items(): walk(v, f"{path}.{k}")
        elif isinstance(o, list):
            for n, v in enumerate(o[:6]): walk(v, f"{path}[{n}]")
        else:
            s = str(o)
            if len(s) > 120: s = s[:120] + "…"
            if "Url" in path or "Adr" in path and "http" in s: return
            print(path, "=", s)
    walk(js)
