"""임시 시험: 물건상세 입찰정보 / 입찰결과상세"""
import json, os, urllib.request, urllib.parse
KEY = os.environ["ONBID_API_KEY"]
def get(url, params):
    q = urllib.parse.urlencode(dict(params, serviceKey=KEY), safe="%")
    try:
        with urllib.request.urlopen(url + "?" + q, timeout=40) as r: return r.read().decode("utf-8", "replace")
    except Exception as e: return f"ERR {type(e).__name__}: {getattr(e,'code','')}"
LIST = "https://apis.data.go.kr/B010003/OnbidRlstListSrvc2/getRlstCltrList2"
BID = "https://apis.data.go.kr/B010003/OnbidCltrBidDtlSrvc2"
# 진행 중 물건 몇 개의 원본(목록 API) 행을 받아 번호들 확보
t = get(LIST, {"pageNo":1,"numOfRows":6,"resultType":"json","prptDivCd":"0007,0005,0002,0010,0008","dspsMthodCd":"0001","alcYn":"Y","pvctTrgtYn":"N"})
d = json.loads(t); it = d["body"]["items"]; it = it.get("item") if isinstance(it, dict) else it
print("LIST ROW KEYS:", sorted(it[0].keys()))
print("LIST ROW:", json.dumps(it[0], ensure_ascii=False)[:1500])
for x in it[:4]:
    base = {"pageNo":1,"numOfRows":20,"resultType":"json","cltrMngNo":x["cltrMngNo"]}
    for op in ["getCltrBidInf2"]:
        for extra in [{"pbctCdtnNo": x.get("pbctCdtnNo")}, {}, {"pbctCdtnNo": x.get("pbctCdtnNo"), "pbctNo": x.get("pbctNo")}, {"onbidCltrno": x.get("onbidCltrno"), "pbctCdtnNo": x.get("pbctCdtnNo")}]:
            r = get(f"{BID}/{op}", dict(base, **extra))
            print(f"== BID {x['cltrMngNo']} prpt={x.get('prptDivNm')} usbd={x.get('usbdNft')} nsq={x.get('pbctNsq')} {list(extra)} → {r[:2500]}\n")
            if '"item' in r: break
# 낙찰 물건 결과상세 (지분, 압류재산)
RL = "https://apis.data.go.kr/B010003/OnbidCltrBidRsltListSrvc2/getCltrBidRsltList2"
RD = "https://apis.data.go.kr/B010003/OnbidCltrBidRsltDtlSrvc2/getCltrBidRsltDtl2"
t = get(RL, {"pageNo":1,"numOfRows":5,"resultType":"json","cltrTypeCd":"0001","prptDivCd":"0007,0005,0002,0010,0008","dspsMthodCd":"0001","pbctStatCd":"0010","alcYn":"Y","opbdDtStart":"20261201","opbdDtEnd":"20261221"})
d = json.loads(t); rs = d["body"]["items"]; rs = rs.get("item") if isinstance(rs, dict) else rs
for x in rs[:3]:
    r = get(RD, {"pageNo":1,"numOfRows":20,"resultType":"json","cltrMngNo":x["cltrMngNo"],"pbctCdtnNo":x["pbctCdtnNo"]})
    print(f"== RSLT_DTL {x['cltrMngNo']} {x.get('prptDivNm')} → {r[:3000]}\n")
