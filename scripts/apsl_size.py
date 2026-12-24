"""
감정평가서 파일 크기 확인 (GitHub Actions에서 실행)

구글 문서 뷰어는 큰 파일(약 25MB 넘음)을 못 열어서, 파일 크기를 미리 알아두면
화면에서 작은 파일은 '새 창 보기', 큰 파일은 '바로 내려받기'로 나눌 수 있습니다.
파일 내용은 받지 않고 크기(헤더)만 묻습니다. 결과는 data/apsl_size.json 에 모아 두고,
items.json 의 각 감정평가서에 sz(MB)를 붙입니다.
"""
import json
import os
import re
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ITEMS = os.path.join(ROOT, "data", "items.json")
CACHE = os.path.join(ROOT, "data", "apsl_size.json")
BUDGET = 4 * 60      # 이번 실행에서 쓸 최대 시간(초)
RUN_CAP = 400        # 한 번에 새로 물어볼 최대 개수
UA = "Mozilla/5.0 (realgongmae; file size check)"


def key_of(url):
    m = re.search(r"atchFileLstNo=(\d+).*?atchSn=(\d+)", url)
    return f"{m.group(1)}_{m.group(2)}" if m else None


def size_mb(url):
    """Range 0-0 요청으로 전체 크기만 확인. 실패하면 None."""
    try:
        req = urllib.request.Request(url, headers={"Range": "bytes=0-0", "User-Agent": UA})
        with urllib.request.urlopen(req, timeout=15) as r:
            cr = r.headers.get("Content-Range") or ""
            m = re.search(r"/(\d+)$", cr)
            n = int(m.group(1)) if m else int(r.headers.get("Content-Length") or 0)
            if r.status == 200 and not m and n <= 1:
                return None
            return round(n / 1048576, 1) if n > 1 else None
    except Exception:
        return None


def main():
    data = json.load(open(ITEMS, encoding="utf-8"))
    cache = json.load(open(CACHE, encoding="utf-8")) if os.path.exists(CACHE) else {}
    items = data["items"]
    todo = []
    for it in items:
        a = it.get("apsl")
        if a and a.get("url"):
            k = key_of(a["url"])
            if k and k not in cache and k not in [t[0] for t in todo]:
                todo.append((k, a["url"]))
    todo = todo[:RUN_CAP]
    start, done, fail = time.time(), 0, 0

    def job(t):
        if time.time() - start > BUDGET:
            return t[0], "skip"
        return t[0], size_mb(t[1])

    with ThreadPoolExecutor(max_workers=6) as ex:
        for k, mb in ex.map(job, todo):
            if mb == "skip":
                continue
            if mb is None:
                fail += 1
                continue
            cache[k] = mb
            done += 1
    # 처음 몇 개가 모두 실패하면(사이트가 해외 접속을 막는 경우 등) 알려만 줌
    print(f"감정평가서 크기: 새로 {done}건, 실패 {fail}건, 누적 {len(cache)}건")

    n = 0
    for it in items:
        a = it.get("apsl")
        if a and a.get("url"):
            k = key_of(a["url"])
            if k in cache:
                a["sz"] = cache[k]
                n += 1
    json.dump(cache, open(CACHE, "w", encoding="utf-8"), ensure_ascii=False)
    json.dump(data, open(ITEMS, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print(f"items.json 에 크기 반영 {n}건")


if __name__ == "__main__":
    main()
