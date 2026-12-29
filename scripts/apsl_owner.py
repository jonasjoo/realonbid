"""
감정평가서에서 소유자(체납자) 이름 뽑기 (GitHub Actions에서 실행)

압류재산 감정평가서 앞쪽(감정평가표·표지)에는 소유자 이름이 적혀 있습니다.
공개 저장소에 실명이 남으면 안 되므로, 이름은 읽자마자 '김○○'처럼 성만 남기고
법인·조합·종중 같은 단체 이름만 그대로 둡니다. 실명은 어디에도 저장하지 않습니다.

- 글자가 들어 있는 PDF는 글자를 바로 읽고, 스캔본이면 앞쪽 몇 장만 OCR(tesseract) 합니다.
- 결과는 data/apsl_owner.json 에 파일별로 모아 두고(못 찾은 것은 "" 로 표시해 다시 받지 않음),
  items.json 의 각 물건에 owner 로 붙입니다.
"""
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ITEMS = os.path.join(ROOT, "data", "items.json")
SIZES = os.path.join(ROOT, "data", "apsl_size.json")
CACHE = os.path.join(ROOT, "data", "apsl_owner.json")
BUDGET = 9 * 60       # 이번 실행에서 쓸 최대 시간(초)
RUN_CAP = 150         # 한 번에 새로 읽을 최대 개수
MAX_MB = 30           # 이보다 큰 파일은 건너뜀
PAGES = 5             # 앞에서 몇 장만 읽음
UA = "Mozilla/5.0 (realgongmae; appraisal owner)"

ORG = re.compile(r"주식회사|\(주\)|㈜|유한회사|조합|법인|공사|재단|협회|교회|종중|문중|회사|은행|신탁|(?:시|군|구|도)청")
STOP = {"의뢰인", "소유자", "대상업체명", "목록표시", "근거", "제출처", "기준시점", "감정평가", "한국자산관리공사",
        "건명", "소유물건", "토지", "건물", "공매", "등기사항전부증명서", "외"}


# 소유자가 아닌 글자(의뢰인·감정평가법인·담당자 직함): 이런 말이 섞이면 버림
BAD = re.compile(r"자산관리공사|감정평가|감정서|평가법인|평가사|본부장|지역본부|지사|의뢰|제출|번호")
# 사람 이름은 흔한 성으로 시작할 때만 (또는·및 같은 낱말을 이름으로 잘못 읽지 않게)
SURNAME2 = ("남궁", "선우", "제갈", "황보", "독고", "사공", "서문", "동방", "어금", "망절")
SURNAME1 = set("김이박최정강조윤장임한오서신권황안송류유전홍고문양손배백허남심노하곽성차주우구민진나지엄채원천방공현함변염여추도소석선설마길연위표명기반왕금옥육인맹제모탁국어은편용예봉경봉사부가복태목형계피두감음빈동온호범좌팽승간상갈단견당화창")


def key_of(url):
    m = re.search(r"atchFileLstNo=(\d+).*?atchSn=(\d+)", url)
    return f"{m.group(1)}_{m.group(2)}" if m else None


def mask(raw):
    """이름을 공개해도 되는 꼴로: 단체는 그대로(최대 24자), 사람은 성 + ○○ (외 n인 유지)"""
    raw = re.sub(r"\s+", " ", raw or "").strip(" :：")
    # 돌아가신 분 표시: '송길동(망)', '亡송길동', '망 송길동' → 이름 뒤에 (망)
    dead = bool(re.search(r"\(\s*(?:망|亡)\s*\)|^\s*(?:亡|망)\s*(?=[가-힣]{2,4}\b)|亡", raw))
    raw = re.sub(r"\(\s*(?:망|亡)\s*\)|^\s*(?:亡|망)\s+|亡", "", raw).strip(" :：()")
    if not raw:
        return None
    r = _mask(raw)
    return (r + "(망)") if r and dead else r


def _mask(raw):
    more = re.search(r"외\s*(\d+)\s*(?:인|명)?", raw)
    tail = f" 외 {more.group(1)}명" if more else ""
    base = raw[:more.start()].strip() if more else raw
    if BAD.search(re.sub(r"\s+", "", base)):
        return None
    if ORG.search(base):
        return re.sub(r"\s+", "", base)[:24] + tail
    nm = re.sub(r"\s+", "", base)
    if re.fullmatch(r"[가-힣]{2,5}", nm) and nm not in STOP and (nm[0] in SURNAME1 or nm[:2] in SURNAME2):
        return nm[0] + "○○" + tail
    return None


def find_owner(text):
    """감정평가서 앞쪽 글자에서 소유자 찾기. 못 찾으면 None"""
    t = text.replace("\r", "")
    # 1) 표지 건명: "홍길동 소유물건", "주식회사OO 외 1 소유 물건"
    for m in re.finditer(r"([가-힣()㈜][가-힣()㈜\s]{1,30}?(?:\s*외\s*\d+\s*(?:인|명)?)?)\s*소\s*유\s*물\s*건", t):
        cand = re.sub(r"^.*(?:건\s*명|:)\s*", "", m.group(1)).strip()
        r = mask(cand)
        if r:
            return r
    # 2) 같은 줄: "소 유 자 홍길동" / "소유자 : 홍길동"
    for m in re.finditer(r"소\s*유\s*자\s*(?:\(대상업체명\))?\s*[:：]?\s*([^\n]{2,40})", t):
        r = mask(m.group(1).split("  ")[0])
        if r:
            return r
    # 3) 표 칸이 따로 읽힌 경우: 의뢰인 값(한국자산관리공사 …본부장) 바로 다음 줄
    lines = [l.strip() for l in t.split("\n") if l.strip()]
    for i, l in enumerate(lines):
        if l.startswith("한국자산관리공사") and l.endswith("장") and "소" in "".join(lines[max(0, i - 25):i]):
            for nx in lines[i + 1:i + 3]:
                if nx.startswith("("):
                    break
                r = mask(nx)
                if r:
                    return r
    return None


def pdf_text(data):
    try:
        from pypdf import PdfReader
        rd = PdfReader(io.BytesIO(data))
        return "\n".join((rd.pages[i].extract_text() or "") for i in range(min(PAGES, len(rd.pages))))
    except Exception:
        return ""


def ocr_text(data):
    if not (shutil.which("pdftoppm") and shutil.which("tesseract")):
        return ""
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "a.pdf")
        open(src, "wb").write(data)
        try:
            subprocess.run(["pdftoppm", "-r", "200", "-gray", "-f", "2", "-l", "4", "-png", src, os.path.join(d, "p")],
                           check=True, timeout=60, capture_output=True)
        except Exception:
            return ""
        out = []
        for f in sorted(os.listdir(d)):
            if f.endswith(".png"):
                try:
                    r = subprocess.run(["tesseract", os.path.join(d, f), "-", "-l", "kor", "--psm", "6"],
                                       timeout=60, capture_output=True, text=True)
                    out.append(r.stdout)
                except Exception:
                    pass
        return "\n".join(out)


def owner_of(url):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read(MAX_MB * 1048576 + 1)
        if len(data) > MAX_MB * 1048576 or not data.startswith(b"%PDF"):
            return ""
    except Exception:
        return None      # 받기 실패 → 다음에 다시
    txt = pdf_text(data)
    own = find_owner(txt) if txt.strip() else None
    if not own:
        own = find_owner(ocr_text(data))
    return own or ""


def main():
    data = json.load(open(ITEMS, encoding="utf-8"))
    cache = json.load(open(CACHE, encoding="utf-8")) if os.path.exists(CACHE) else {}
    sizes = json.load(open(SIZES, encoding="utf-8")) if os.path.exists(SIZES) else {}
    items = data["items"]
    todo, seen = [], set()
    # 압류재산(캠코 양식)만. 지분 물건 먼저(누구 지분인지가 중요), 그 안에서 마감 빠른 것 먼저
    for it in sorted(items, key=lambda x: (0 if x.get("share") else 1, x.get("end") or "9999")):
        a = it.get("apsl")
        if it.get("prpt") != "압류재산" or not a or not a.get("url"):
            continue
        k = key_of(a["url"])
        if not k or k in cache or k in seen or (sizes.get(k) or 0) > MAX_MB:
            continue
        seen.add(k)
        todo.append((k, a["url"]))
    todo = todo[:RUN_CAP]
    start, got, miss, fail = time.time(), 0, 0, 0

    def job(t):
        if time.time() - start > BUDGET:
            return t[0], "skip"
        return t[0], owner_of(t[1])

    with ThreadPoolExecutor(max_workers=4) as ex:
        for k, own in ex.map(job, todo):
            if own == "skip":
                continue
            if own is None:
                fail += 1
                continue
            cache[k] = own
            if own:
                got += 1
            else:
                miss += 1
    print(f"감정평가서 소유자: 새로 찾음 {got}건, 못 찾음 {miss}건, 받기 실패 {fail}건, 누적 {len(cache)}건")

    n = 0
    for it in items:
        it.pop("owner", None)
        a = it.get("apsl")
        if a and a.get("url") and cache.get(key_of(a["url"])):
            it["owner"] = cache[key_of(a["url"])]
            n += 1
    json.dump(cache, open(CACHE, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    json.dump(data, open(ITEMS, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print(f"items.json 에 소유자 반영 {n}건")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "test":
        for s in sys.argv[2:]:
            print(repr(s), "→", find_owner(s))
    else:
        main()
