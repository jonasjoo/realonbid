"""임시: 국토부 실거래가 API 시험"""
import os, urllib.request, urllib.parse
KEY = os.environ["ONBID_API_KEY"]
APIS = {
 "토지": "RTMSDataSvcLandTrade/getRTMSDataSvcLandTrade",
 "아파트": "RTMSDataSvcAptTrade/getRTMSDataSvcAptTrade",
 "아파트상세": "RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev",
 "연립다세대": "RTMSDataSvcRHTrade/getRTMSDataSvcRHTrade",
 "단독다가구": "RTMSDataSvcSHTrade/getRTMSDataSvcSHTrade",
 "오피스텔": "RTMSDataSvcOffiTrade/getRTMSDataSvcOffiTrade",
 "상업업무용": "RTMSDataSvcNrgTrade/getRTMSDataSvcNrgTrade",
 "공장창고": "RTMSDataSvcInduTrade/getRTMSDataSvcInduTrade",
}
for name, path in APIS.items():
    for lawd in ("11110",):
        q = urllib.parse.urlencode({"serviceKey": KEY, "LAWD_CD": lawd, "DEAL_YMD": "202610", "pageNo": 1, "numOfRows": 3}, safe="%")
        url = f"https://apis.data.go.kr/1613000/{path}?{q}"
        try:
            with urllib.request.urlopen(url, timeout=40) as r: t = r.read().decode("utf-8", "replace")
        except Exception as e: t = f"ERR {type(e).__name__} {getattr(e,'code','')}"
        print(f"== {name}: {t[:1600]}\n")
