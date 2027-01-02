# 국가건설기준센터(KCSC) Open API로 건설기준 목록과 개정 여부를 확인해 kcsc/ 에 저장한다.
# 환경변수 KCSC_API_KEY : 인증키. 저장소 Secrets 에만 둔다.
# 환경변수 KCSC_TEXT    : 'true' 일 때만 기준 본문을 kcsc/text/ 에 저장한다. 공개 저장소이므로 기본은 저장하지 않는다.
# 결과: kcsc/index.json(목록), kcsc/report.json(마지막 확인 결과), kcsc/changes.json(개정 이력)
import json, os, re, sys, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timezone, timedelta

KEY = os.environ.get('KCSC_API_KEY', '').strip()
TEXT = os.environ.get('KCSC_TEXT', '').strip().lower() == 'true'
BASE = os.environ.get('KCSC_API_BASE', 'https://kcsc.re.kr/OpenApi').rstrip('/')
KST = timezone(timedelta(hours=9))
OUT = 'kcsc'
WAIT = float(os.environ.get('KCSC_WAIT', '0.4'))

def hide(s):
    s = str(s)
    for k in (KEY, urllib.parse.quote(KEY, safe='')):
        if k: s = s.replace(k, '***')
    return s[:300]

def get(path):
    url = '%s/%s?%s' % (BASE, path, urllib.parse.urlencode({'key': KEY}))
    last = None
    for i in range(3):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (law-api-sync; personal study)'})
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode('utf-8', 'replace'))
        except urllib.error.HTTPError as e:
            last = 'HTTP %d' % e.code
            if e.code in (401, 403, 404): break
        except Exception as e:
            last = '%s: %s' % (type(e).__name__, e)
        time.sleep(WAIT * 5 * (i + 1))
    raise RuntimeError(hide(last))

def in_scope(c):  # 표준시방서 전체 + 설계기준 중 지반(11)·가설(21)
    t, code = str(c.get('codeType') or ''), str(c.get('code') or '')
    return t == 'KCS' or (t == 'KDS' and code[:2] in ('11', '21'))

def load(p, default):
    return json.load(open(p, encoding='utf-8')) if os.path.exists(p) else default

def save(p, x):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p + '.tmp', 'w', encoding='utf-8') as f: json.dump(x, f, ensure_ascii=False, indent=1)
    os.replace(p + '.tmp', p)

def body(c):  # 안내문은 code, 일부 구현은 fullCode 로 조회한다. 본문이 나오는 쪽을 쓴다.
    for code in dict.fromkeys([str(c['code']), str(c.get('fullCode') or c['code'])]):
        try: d = get('CodeViewer/%s/%s' % (c['codeType'], urllib.parse.quote(code)))
        except RuntimeError as e:
            if 'HTTP 404' in str(e): continue
            raise
        d = d[0] if isinstance(d, list) and d else d
        if isinstance(d, dict) and d.get('list') and str(d.get('code')) == str(c['code']): return d
    raise RuntimeError('본문이 비어 있음')

def main():
    if not KEY: sys.exit('KCSC_API_KEY 가 비어 있습니다. Settings > Secrets and variables > Actions 를 확인하세요.')
    try: raw = get('CodeList')
    except RuntimeError as e: sys.exit('목록을 받지 못했습니다: %s' % e)
    rows = [c for c in raw if isinstance(c, dict) and c.get('code') and c.get('codeType')] if isinstance(raw, list) else []
    if not rows:
        one = raw[0] if isinstance(raw, list) and raw else raw
        sys.exit('목록이 비어 있습니다. 인증키 승인 여부를 확인하세요. 안내: %s' % hide(one.get('message') if isinstance(one, dict) else one))
    now = datetime.now(KST).strftime('%Y-%m-%d %H:%M')
    new = {}
    for c in rows:
        if in_scope(c):
            new['%s %s' % (c['codeType'], c['code'])] = {
                'codeType': c['codeType'], 'code': str(c['code']), 'fullCode': c.get('fullCode'), 'name': (c.get('name') or '').strip(),
                'version': c.get('version'), 'updateDate': c.get('updateDate'), 'parents': [p.get('name') for p in c.get('listParentCodes') or []]}
    old = load(OUT + '/index.json', {}).get('codes', {})
    if not new or len(new) < len(old) * 0.9:
        sys.exit('중단: 대상이 %d건에서 %d건으로 크게 줄었습니다. 기존 자료를 그대로 둡니다.' % (len(old), len(new)))
    brief = lambda k, x: {'key': k, 'name': x['name'], 'version': x['version'], 'updateDate': x['updateDate']}
    added = [brief(k, x) for k, x in new.items() if k not in old] if old else []
    changed = [dict(brief(k, x), was=[old[k]['version'], old[k]['updateDate']]) for k, x in new.items()
               if k in old and (x['version'], x['updateDate']) != (old[k]['version'], old[k]['updateDate'])]
    removed = [brief(k, x) for k, x in old.items() if k not in new]
    fails, got = [], 0
    if TEXT:
        for k, x in new.items():
            p = '%s/text/%s.json' % (OUT, re.sub(r'[^A-Za-z0-9_.-]', '_', k))
            have = load(p, {}).get('meta', {})
            if (have.get('version'), have.get('updateDate')) == (x['version'], x['updateDate']): continue
            try:
                save(p, {'meta': x, 'list': body(x)['list']}); got += 1
            except Exception as e: fails.append({'key': k, 'name': x['name'], 'why': hide(e)})
            time.sleep(WAIT)
        for r in removed:
            p = '%s/text/%s.json' % (OUT, re.sub(r'[^A-Za-z0-9_.-]', '_', r['key']))
            if os.path.exists(p): os.remove(p)
    save(OUT + '/index.json', {'source': '국가건설기준센터 Open API', 'codes': new})
    if added or changed or removed:
        log = load(OUT + '/changes.json', [])
        save(OUT + '/changes.json', ([{'date': now, 'added': added, 'changed': changed, 'removed': removed}] + log)[:200])
    save(OUT + '/report.json', {'checked': now, 'listTotal': len(rows), 'inScope': len(new), 'first': not old, 'added': len(added),
                                'changed': len(changed), 'removed': len(removed), 'textSaved': got, 'fails': fails})
    msg = '확인 %d건(전체 %d건), 신규 %d, 개정 %d, 폐지 %d, 본문 저장 %d, 실패 %d' % (len(new), len(rows), len(added), len(changed), len(removed), got, len(fails))
    print(msg)
    if os.environ.get('GITHUB_STEP_SUMMARY'): open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8').write(msg + '\n')
    if fails and not got: sys.exit('본문을 하나도 받지 못했습니다. 예: %s' % fails[0]['why'])

if __name__ == '__main__': main()
