import os, urllib.parse, urllib.request
key = os.environ["VWORLD_KEY"].strip()
pnu = "5221044026004110008"
tests = {
  "토지특성": ("https://api.vworld.kr/ned/data/getLandCharacteristics", {"pnu": pnu, "stdrYear": "2025", "format": "json", "numOfRows": "5", "pageNo": "1"}),
  "토지이용계획": ("https://api.vworld.kr/ned/data/getLandUseAttr", {"pnu": pnu, "format": "json", "numOfRows": "50", "pageNo": "1"}),
}
for name, (url, p) in tests.items():
    p = dict(p, key=key, domain="https://jonasjoo.github.io")
    req = urllib.request.Request(url + "?" + urllib.parse.urlencode(p), headers={"Origin": "https://jonasjoo.github.io", "Referer": "https://jonasjoo.github.io/realonbid/"})
    try:
        r = urllib.request.urlopen(req, timeout=40)
        body = r.read().decode("utf-8", "replace")
        print("==", name, r.status, "CORS:", r.headers.get("Access-Control-Allow-Origin"))
        print(body[:1800].replace("\n", " "))
    except Exception as e:
        print("==", name, "실패", e)
