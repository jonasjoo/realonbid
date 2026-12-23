"""토지이용계획 수집 (브이월드 getLandUseAttr)

물건마다 필지(PNU)의 토지이용계획 목록(용도지역·도시계획시설·사업구역 등)을 받아
data/landuse.json 에 모아 두고, items.json 의 각 물건에 "uses" 로 붙인다.
화면은 이 값으로 '수용 가능' 배지를 미리 붙이고, 키워드 '수용' 검색이 처음부터 전체에 먹힌다.

- 키: GitHub 비밀값 VWORLD_KEY (없으면 조용히 건너뜀)
- 한 번 받은 필지는 30일 동안 다시 받지 않음
- PNU 가 없는 물건은 주소로 PNU 를 찾아봄 (브이월드 검색)
- 브이월드 접속이 막히면(해외 접속 차단 등) 기존 자료만 붙이고 끝냄
"""
import json, os, re, sys, time, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone

DATA = os.path.join(os.path.dirname(__file__), "..", "data")
ITEMS = os.path.join(DATA, "items.json")
CACHE = os.path.join(DATA, "landuse.json")
DOMAIN = "https://jonasjoo.github.io"
REFRESH_DAYS = 30
RUN_CAP = int(os.environ.get("LANDUSE_MAX", "1500"))  # 한 번 실행에 받을 최대 필지 수
KST = timezone(timedelta(hours=9))


def get(url, params, timeout=15):
    q = url + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(q, headers={"Referer": DOMAIN + "/realonbid/", "User-Agent": "Mozilla/5.0 realgongmae"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def std_pnu(p):
    """온비드 PNU(산 구분 0/1) → 표준 PNU(1/2)"""
    if p and re.fullmatch(r"\d{19}", p) and p[10] in "01":
        return p[:10] + str(int(p[10]) + 1) + p[11:]
    return p


def find_rows(d):
    """응답 안에서 목록(field) 찾기"""
    if isinstance(d, dict):
        for k, v in d.items():
            if k == "field":
                return v if isinstance(v, list) else [v]
            r = find_rows(v)
            if r is not None:
                return r
    return None


def land_uses(key, pnu):
    d = get("https://api.vworld.kr/ned/data/getLandUseAttr",
            {"key": key, "domain": DOMAIN, "pnu": pnu, "format": "json", "numOfRows": "100", "pageNo": "1"})
    rows = find_rows(d)
    if rows is None:
        # 결과 없음(NOT_FOUND)과 오류 구분
        txt = json.dumps(d, ensure_ascii=False)
        if any(w in txt.upper() for w in ("INCORRECT_KEY", "UNAVAILABLE", "LIMIT", "ERROR")):
            raise RuntimeError(txt[:200])
        return []
    out, seen = [], set()
    for r in rows:
        n = (r.get("prposAreaDstrcCodeNm") or r.get("prposAreaDstrcNm") or "").strip()
        c = (r.get("cnflcAtNm") or "").strip()
        if n and (n, c) not in seen:
            seen.add((n, c))
            out.append({"n": n, "c": c})
    return out


def addr_of(it):
    """물건명에서 첫 지번 주소만 (예: '… 성거읍 송남리 48 / 46-1 …' → '… 송남리 48')"""
    name = (it.get("name") or "").split(" / ")[0]
    m = re.match(r"(.+?\d+(?:-\d+)?)(?:\s|$|,|\()", name)
    return m.group(1) if m else None


def pnu_by_addr(key, addr):
    d = get("https://api.vworld.kr/req/search",
            {"key": key, "domain": DOMAIN, "service": "search", "request": "search", "version": "2.0",
             "type": "address", "category": "parcel", "query": addr, "size": "1", "format": "json"})
    items = (((d.get("response") or {}).get("result") or {}).get("items")) or []
    if items:
        i = str(items[0].get("id") or "")
        if re.fullmatch(r"\d{19}", i):
            return i
    return None


def main():
    key = os.environ.get("VWORLD_KEY", "").strip()
    data = json.load(open(ITEMS, encoding="utf-8"))
    items = data["items"]
    cache = json.load(open(CACHE, encoding="utf-8")) if os.path.exists(CACHE) else {}
    cache.setdefault("p", {})   # pnu → {at, u:[{n,c}]}
    cache.setdefault("a", {})   # 주소 → 표준 pnu (주소로 찾은 것)
    now = datetime.now(KST)
    calls = 0

    def target_pnu(it):
        if it.get("pnu"):
            return std_pnu(it["pnu"])
        a = addr_of(it)
        return cache["a"].get(a) if a else None

    if not key:
        print("  VWORLD_KEY 없음: 토지이용계획 수집 건너뜀")
    else:
        # 접속 확인 (해외 서버 접속을 막는지)
        try:
            land_uses(key, "1168010600109450010")
            calls += 1
            ok = True
        except Exception as e:
            print(f"  브이월드 접속 실패: {e} → 기존 자료만 붙임")
            ok = False
        if ok:
            st = {"calls": calls}

            def fetch_uses():
                """토지이용계획: 없거나 30일 지난 필지 (PNU 아는 것부터)"""
                want = []
                for it in items:
                    p = target_pnu(it)
                    if not p:
                        continue
                    c = cache["p"].get(p)
                    if c and (now - datetime.fromisoformat(c["at"])).days < REFRESH_DAYS:
                        continue
                    want.append(p)
                want = list(dict.fromkeys(want))
                fails, done = 0, 0
                for p in want:
                    if st["calls"] >= RUN_CAP:
                        break
                    try:
                        cache["p"][p] = {"at": now.isoformat(timespec="seconds"), "u": land_uses(key, p)}
                        fails = 0
                    except Exception as e:
                        fails += 1
                        print("  토지이용계획 오류", p, str(e)[:120])
                        if fails >= 10:
                            print("  연속 오류 10번: 중단")
                            st["calls"] = RUN_CAP
                            break
                    st["calls"] += 1
                    done += 1
                    time.sleep(0.05)
                return len(want) - done

            def find_pnus():
                """PNU 없는 물건: 주소로 PNU 찾기 (아직 시도 안 한 주소만)"""
                for it in items:
                    if st["calls"] >= RUN_CAP:
                        break
                    if it.get("pnu"):
                        continue
                    a = addr_of(it)
                    if not a or a in cache["a"]:
                        continue
                    try:
                        cache["a"][a] = pnu_by_addr(key, a)
                    except Exception as e:
                        print("  주소 검색 오류", a, str(e)[:120])
                        cache["a"][a] = None
                    st["calls"] += 1
                    time.sleep(0.05)

            fetch_uses()
            find_pnus()
            left = fetch_uses()
            calls = st["calls"]
            print(f"  브이월드 호출 {calls}회 (남은 필지 {left}개는 다음 실행에)")

    # 물건에 붙이기
    n = 0
    for it in items:
        p = target_pnu(it)
        c = cache["p"].get(p) if p else None
        if c is not None:
            it["uses"] = c["u"]
            if not it.get("pnu"):
                it["pnu2"] = p[:10] + str(int(p[10]) - 1) + p[11:]  # 주소로 찾은 PNU (화면과 같은 온비드 방식 0/1)
            n += 1
        else:
            it.pop("uses", None)
    # 지금 목록에 없는 필지는 정리 (1년 넘게 안 쓰인 것)
    live = {target_pnu(it) for it in items}
    for p in list(cache["p"]):
        if p not in live and (now - datetime.fromisoformat(cache["p"][p]["at"])).days > 365:
            del cache["p"][p]
    json.dump(cache, open(CACHE, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    json.dump(data, open(ITEMS, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print(f"  토지이용계획 붙은 물건 {n}/{len(items)}건")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        # 이 단계가 실패해도 온비드 수집 결과는 그대로 저장되게
        print("  토지이용계획 단계 오류:", e)
        sys.exit(0)
