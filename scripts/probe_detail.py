import json, os, urllib.parse, urllib.request
key = urllib.parse.unquote(os.environ["ONBID_API_KEY"].strip())
for i in json.loads(os.environ["IDS"]):
    q = urllib.parse.urlencode({"serviceKey": key, "pageNo": 1, "numOfRows": 10, "resultType": "json", "cltrMngNo": i})
    raw = urllib.request.urlopen("https://apis.data.go.kr/B010003/OnbidRlstDtlSrvc2/getRlstDtlInf2?" + q, timeout=90).read().decode("utf-8", "replace")
    k = raw.find("evcRsbyTrgtCont")
    print("ID", i, len(raw))
    print("RAW", raw[k:k + 2600].replace("\n", " "))
