"""법원경매정보 접속 시험 (임시)"""
import json, re, urllib.error, time, random, urllib.request, http.cookiejar
from datetime import datetime, timedelta, timezone
KST = timezone(timedelta(hours=9))
BASE = "https://www.courtauction.go.kr"
PAGE = "/pgj/index.on?w2xPath=/pgj/ui/pgj100/PGJ151F00.xml&pgjId=151F00"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
cj = http.cookiejar.CookieJar()
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
def get(path):
    try:
        r = op.open(urllib.request.Request(BASE + path, headers={"User-Agent": UA, "Accept-Language": "ko-KR"}), timeout=30)
        print("GET", path[:60], r.status); return r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        t = e.read().decode("utf-8","replace"); print("GET", path[:60], e.code, t[:300].replace("\n"," ")); return t
def post(path, body, sub=None):
    h = {"User-Agent": UA, "Accept": "application/json, text/javascript, */*; q=0.01", "Accept-Language": "ko-KR,ko;q=0.9",
         "Origin": BASE, "Referer": BASE + PAGE, "X-Requested-With": "XMLHttpRequest", "Content-Type": "application/json; charset=UTF-8"}
    if sub: h.update({"submissionid": sub, "sc-userid": "SYSTEM"})
    try:
        r = op.open(urllib.request.Request(BASE + path, data=json.dumps(body).encode(), headers=h, method="POST"), timeout=30)
        return json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        print("POST", e.code, e.read().decode("utf-8","replace")[:300]); return {}
def body(large="", pmax="", page=1, size=100):
    now = datetime.now(KST)
    keys = ["rletDspslSpcCondCd","rprsAdongSdCd","rprsAdongSggCd","rprsAdongEmdCd","rdnmSdCd","rdnmSggCd","rdnmNo","mvprpDspslPlcAdongSdCd","mvprpDspslPlcAdongSggCd","mvprpDspslPlcAdongEmdCd","rdDspslPlcAdongSdCd","rdDspslPlcAdongSggCd","rdDspslPlcAdongEmdCd","cortOfcCd","jdbnCd","execrOfcDvsCd","mclDspslGdsLstUsgCd","sclDspslGdsLstUsgCd","cortAuctnMbrsId","aeeEvlAmtMin","aeeEvlAmtMax","lwsDspslPrcRateMin","lwsDspslPrcRateMax","flbdNcntMin","flbdNcntMax","objctArDtsMin","objctArDtsMax","mvprpArtclKndCd","mvprpArtclNm","mvprpAtchmPlcTypCd","lafjOrderBy","csNo","dspslDxdyYmd","fstDspslHm","scndDspslHm","thrdDspslHm","fothDspslHm","dspslPlcNm","lwsDspslPrcMin","grbxTypCd","gdsVendNm","fuelKndCd","carMdyrMax","carMdyrMin","carMdlNm","sideDvsCd"]
    info = {k: "" for k in keys}
    info.update({"bidDvsCd": "000331", "mvprpRletDvsCd": "00031R", "cortAuctnSrchCondCd": "0004601", "lclDspslGdsLstUsgCd": large,
                 "notifyLoc": "off", "pgmId": "PGJ151F01", "cortStDvs": "1", "statNum": 1,
                 "bidBgngYmd": now.strftime("%Y%m%d"), "bidEndYmd": (now + timedelta(days=45)).strftime("%Y%m%d"), "lwsDspslPrcMax": pmax})
    return {"dma_pageInfo": {"pageNo": page, "pageSize": size, "bfPageNo": "", "startRowNo": "", "totalCnt": "", "totalYn": "Y", "groupTotalCount": ""},
            "dma_srchGdsDtlSrchInfo": info}
get("/"); html = get(PAGE); print("첫 화면:", len(html), "bytes, 쿠키:", [c.name for c in cj])
# 특수조건 코드 찾기 (화면 정의 xml)
try:
    x = get("/pgj/ui/pgj100/PGJ151F00.xml")
    print("화면xml:", len(x)); 
    for m in sorted(set(re.findall(r"[a-zA-Z/_]+\.on", x)))[:40]: print("  xhr", m)
    i = x.find("rletDspslSpcCondCd"); print("특수조건 주변:", x[max(0,i-300):i+300].replace("\n"," ") if i>=0 else "없음")
except Exception as e: print("화면xml 실패", e)
for label, large in [("토지", "10000"), ("건물", "20000")]:
    time.sleep(2.5 + random.random())
    d = post("/pgj/pgjsearch/searchControllerMain.on", body(large, "100000000"), "mf_wfm_mainFrame_sbm_selectGdsDtlSrch")
    data = d.get("data") or {}
    print(label, "status", d.get("status"), d.get("message"), "ipcheck", data.get("ipcheck"), "total", (data.get("dma_pageInfo") or {}).get("totalCnt"))
    rows = data.get("dlt_srchResult") or []
    bigo = [r.get("mulBigo","") for r in rows]
    print("  지분 표기 예:", [b for b in bigo if "지분" in b][:5], "/ 100건 중 지분", sum("지분" in b for b in bigo))
    if rows: print("  예시:", json.dumps({k: rows[0].get(k) for k in ["srnSaNo","jiwonNm","hjguSido","hjguSigu","hjguDong","daepyoLotno","gamevalAmt","minmaePrice","yuchalCnt","maeGiil","mulBigo","jimokList","areaList","minArea","maxArea","sclsUtilCd"]}, ensure_ascii=False))
