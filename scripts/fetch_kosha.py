# 공공데이터포털의 안전보건공단 API 4종을 받아 kosha/ 에 저장한다.
# 환경변수 DATA_GO_KR_KEY: 공공데이터포털 인증키(일반·인코딩 키 모두 가능). 저장소 Secrets 에만 둔다.
# 평소에는 새 글만 받고, 월요일·첫 실행·FULL=true 일 때 전체를 다시 받는다.
import html, json, os, re, sys, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timezone, timedelta

KEY = urllib.parse.unquote(os.environ.get('DATA_GO_KR_KEY', '').strip())
BASE = os.environ.get('KOSHA_API_BASE', 'https://apis.data.go.kr/B552468').rstrip('/')
WAIT = float(os.environ.get('KOSHA_WAIT', '0.3'))
NOW = datetime.now(timezone(timedelta(hours=9)))
FULL = os.environ.get('FULL', '').lower() == 'true' or NOW.weekday() == 0
ROWS, MAXPAGE = 100, 150
APIS = [  # 저장 이름, 이름, 경로, 고정값, 추가 변수 묶음, 새 글만 받기 가능
    ('death', '사고사망 게시판', 'news_api02/getNews_api02', 1040, [{}], True),
    ('cases', '국내재해사례', 'disaster_api02/getdisaster_api02', 1060, [{}], True),
    ('guide', '기술지원규정', 'koshaguide/getKoshaGuide', 1050, [{}], False),
    ('sif', '고위험요인(SIF)', 'sifArchive/view', 1170, [{'cateSeCd': c, 'disasterOverview': w} for c in '1' for w in ['중', '재해', '사망']], False),
]

class Stop(Exception): pass

def hide(s):
    s = ' '.join(str(s).split())
    for k in (KEY, urllib.parse.quote(KEY, safe=''), urllib.parse.quote_plus(KEY)):
        if k: s = s.replace(k, '***')
    return s[:300]

def get(path, **q):
    url = '%s/%s?%s' % (BASE, path, urllib.parse.urlencode(dict(q, serviceKey=KEY)))
    last = None
    for i in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (law-api-sync)'}), timeout=60) as r:
                t = r.read().decode('utf-8', 'replace')
            try: d = json.loads(t)
            except ValueError: raise Stop('JSON 이 아닌 응답: ' + hide(t))
            d = d.get('response', d) if isinstance(d, dict) else {}
            h = d.get('header') or {}
            if str(h.get('resultCode')) in ('3', '03'): return {}  # 자료 없음
            if str(h.get('resultCode', '00')) not in ('0', '00', '000', '200'): raise Stop('%s %s' % (h.get('resultCode'), hide(h.get('resultMsg'))))
            return d.get('body') or {}
        except urllib.error.HTTPError as e:
            last = 'HTTP %d %s' % (e.code, hide(e.read().decode('utf-8', 'replace')))
            if e.code in (400, 401, 403, 404): break
        except Stop as e: raise
        except Exception as e: last = type(e).__name__ + ' ' + hide(e)
        time.sleep(WAIT * 10 * (i + 1))
    raise Stop(last)

def clean(r):  # 본문의 HTML 서식과 그림을 빼고 글만 남긴다
    return {k: re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', v))).strip() if isinstance(v, str) else v for k, v in r.items()}

def items(b):
    x = b.get('items') if isinstance(b, dict) else b
    if isinstance(x, dict): x = x.get('item', x)
    if isinstance(x, dict): x = [x]
    return [clean(i) for i in x or [] if isinstance(i, dict)] if isinstance(x, list) else []

sig = lambda r: json.dumps(r, ensure_ascii=False, sort_keys=True)

def collect(path, call, extras, known):
    out, total = [], 0
    for ex in extras:
        for page in range(1, MAXPAGE + 1):
            b = get(path, callApiId=call, pageNo=page, numOfRows=ROWS, **ex)
            got = items(b); n = int(b.get('totalCount') or 0) if isinstance(b, dict) else 0
            if page == 1:
                total += n
                print('  ', path, ex, '전체', n, '받음', len(got), '응답 항목', sorted(b) if isinstance(b, dict) else type(b).__name__)
            out += [dict(r, **({'cateSeCd': ex['cateSeCd']} if 'cateSeCd' in ex else {})) for r in got]
            time.sleep(WAIT)
            if not got or (n and page * ROWS >= n) or (not n and len(got) < ROWS): break
            if known is not None and all(sig(r) in known for r in got): break
    seen, uniq = set(), []
    for r in out:
        if sig(r) not in seen: seen.add(sig(r)); uniq.append(r)
    return uniq, total

def probe():  # SIF 업종 코드 확인용: 코드마다 1건만 물어 건수를 적는다(저장하지 않음)
    for c in os.environ['PROBE'].split():
        try: b = get('sifArchive/view', callApiId=1170, cateSeCd=c, disasterOverview='작업', pageNo=1, numOfRows=1); print('코드', c, b.get('totalCount'), [i.get('cateSeNm') for i in items(b)])
        except Stop as e: print('코드', c, '실패', e)
        time.sleep(WAIT)

def main():
    if not KEY: sys.exit('DATA_GO_KR_KEY 가 비어 있습니다. Secrets 의 이름이 DATA_GO_KR_KEY 인지 확인하세요.')
    if os.environ.get('PROBE'): return probe()
    os.makedirs('kosha', exist_ok=True); rep = {'checked': NOW.strftime('%Y-%m-%d %H:%M'), 'apis': {}}
    for key, name, path, call, extras, inc in APIS:
        p = 'kosha/%s.json' % key
        old = json.load(open(p, encoding='utf-8'))['items'] if os.path.exists(p) else []
        known = {sig(r) for r in old}
        full = FULL or not old or not inc
        r = rep['apis'][key] = {'name': name}
        if old and not inc and not FULL: r['status'] = '건너뜀(월요일에 확인)'; r['count'] = len(old); continue
        try:
            got, total = collect(path, call, extras, None if full else known)
            if not got: raise Stop('결과가 비어 있음')
            if full and len(got) < len(old) * 0.9: raise Stop('%d건에서 %d건으로 크게 줄어 저장하지 않음' % (len(old), len(got)))
            new = [x for x in got if sig(x) not in known]
            now = got if full else new + old
            r.update(status='정상', count=len(now), total=total, new=len(new) if old else 0, fields=sorted({k for x in got[:50] for k in x}))
            if new or len(now) != len(old):
                json.dump({'source': '한국산업안전보건공단 ' + name + ' (공공데이터포털)', 'items': now}, open(p, 'w', encoding='utf-8'), ensure_ascii=False, indent=0)
        except Stop as e: r.update(status='실패', why=hide(e), count=len(old))
        print(name, {k: v for k, v in r.items() if k != 'name'})
    json.dump(rep, open('kosha/report.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    if all(r['status'] == '실패' for r in rep['apis'].values()): sys.exit('네 가지 모두 실패했습니다. 인증키와 활용신청 상태를 확인하세요.')

if __name__ == '__main__': main()
