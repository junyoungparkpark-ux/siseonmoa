"""Independently reconcile registrations, committed data and public poll cards."""
import datetime as dt
import json
import os
import sys
from pathlib import Path
import time
from urllib.request import Request, urlopen

import poll_support as support

KST = dt.timezone(dt.timedelta(hours=9))
SITE = 'https://junyoungparkpark-ux.github.io/siseonmoa/'
RAW = 'https://raw.githubusercontent.com/junyoungparkpark-ux/siseonmoa/main/'
REASONS = {
    'before-release':'공표 전', 'restricted-or-ineligible':'공표 제한 또는 대상 외',
    'awaiting-table':'원표 대기', 'awaiting-public-source':'공표 자료 대기',
    'unmatched-sample':'별도 표본 대조 필요','format-review':'원문 형식 확인 필요',
    'source-unavailable':'원문 연결 실패','source-conflict':'수치 대조 필요',
    'other-survey':'기타 조사', 'ocr-review':'스캔 원문 확인 필요',
}


def missing_registrations(rows, review, now):
    """Catch registrations that never made it into the collector's queue."""
    cutoff = (now.date() - dt.timedelta(days=5)).isoformat()
    return sorted({r[1] for r in rows if r[8] == '전국' and cutoff <= r[7] <= now.date().isoformat()
                   and review.get(r[1],{}).get('register') != int(r[0])})


def check_index(review):
    import poll_sync
    return missing_registrations(poll_sync.registry_front(), review, dt.datetime.now(KST))


def check_rows(polls, review, now):
    published = support.records_by_number(polls)
    report, alerts = [], []
    for number, row in sorted(review.items(),reverse=True):
        if row['status'] == 'older':
            continue
        if row['status'] == 'separate-or-other':
            if number not in published:
                report.append((number,row.get('agency',''),'분류 대기','—','신규 기관 또는 별도 표본 확인'))
            continue
        record = published.get(number)
        if record and record.get('register') != row['register']:
            record = None
        reason = row.get('reason','')
        due = dt.datetime.fromisoformat(row['scheduled']) if row.get('scheduled') else None
        if not record and row['status'].startswith(('verified','new wave')):
            alerts.append(number+' 검증 완료 기록과 수록 정보 불일치')
        elif reason in ('source-conflict','format-review','source-unavailable','ocr-review'):
            alerts.append(number+' '+REASONS[reason])
        elif due and due <= now and reason != 'restricted-or-ineligible':
            if not record and now-due > dt.timedelta(minutes=90):
                alerts.append(number+' 예정 시각 90분 경과, 실제 공표 확인 필요')
            elif row['status']=='national-only' and now-due > dt.timedelta(hours=49):
                alerts.append(number+' 원표 재확인 필요')
        label = row.get('agency','')+' '+row.get('method','')
        details = '—' if not record else str(len(record.get('questions', [])))+'개'
        gaps = support.missing_fields(record, 'party' in row.get('missing',[]))
        partial = ', '.join({'ages':'연령','districts':'지역','questions':'문항','party':'정당 지지도'}[x]
                            for x in gaps if x!='national')
        status = REASONS.get(reason, '대조 완료' if record else '확인 필요')
        report.append((number,label,'수록' if record else '보류',details,
                       status+(' · '+partial+' 보완 필요' if partial else '')))
    for p in polls.get('separatePolls', []):
        since = (now.date()-dt.date.fromisoformat(p['release'])).days
        if p['id']=='realmeter-asiae-weekly-ars' and (since>7 or (since==7 and now.hour>=10)):
            alerts.append('리얼미터 대통령 주간 신규 공표 여부 확인 필요')
        if p['id']=='realmeter-asiae-weekly-ars' and not p.get('relatedSurveys') and since >= 1:
            alerts.append('리얼미터 주간 발표와 별도 정당 조사 연결 여부 확인 필요')
        report.append(('별도', p['agency']+' 대통령 주간',p['release'],str(len(p['questions']))+'개',
                       '등록 조사와 표본 분리'))
    return report,alerts


def matches_snapshot(data, wanted):
    return (data.get('revision') == wanted['revision'] and data.get('records') == wanted['records']
            and data.get('separatePolls',[]) == wanted.get('separatePolls',[]))


def download(base):
    req=Request(base+'polls.json?check='+str(int(time.time())),headers={'Cache-Control':'no-cache'})
    with urlopen(req,timeout=10) as res:
        if not res.url.startswith(base):
            raise ValueError('unexpected mirror')
        return json.loads(res.read(1_500_000))


def check_cards(page, polls):
    rows = polls['records']+polls.get('separatePolls',[])
    latest = max(p['release'] for p in rows)
    expected = [p for p in rows if p['release'] == latest]
    root = page.locator('#pollBanner')
    root.locator('.front-poll-card').first.wait_for(state='visible',timeout=12000)
    if (latest[5:].replace('-','.') not in root.locator('.front-poll-meta').inner_text()
            or root.locator('.front-poll-card').count()!=len(expected)):
        raise ValueError('latest release mismatch')
    for poll in expected:
        card = root.locator('[data-act="pollDetail:'+poll['id']+'"]')
        text = card.inner_text(timeout=3500)
        if (poll['agency'] not in text or f"{poll['trend'][-1][2]:.1f}%" not in text
                or f"{poll['sample']:,}명" not in text):
            raise ValueError('poll card mismatch')
    root.locator('[data-act="polls"]').click(timeout=5000)
    today = dt.datetime.now(KST).date().isoformat()
    todays = [p for p in rows if p['release']==today]
    cards = root.locator('.smFeatures .pollBody')
    if cards.count()!=len(todays) or (not todays and not root.locator('.smEmpty').is_visible()):
        raise ValueError('today filter mismatch')
    for p in todays:
        card = root.locator('.pollBody[data-act="pollDetail:'+p['id']+'"]')
        text = card.inner_text(timeout=3500).replace(' ','').replace('\n','')
        if not all(f'{v:.1f}%' in text for v in (*p['trend'][-1][2:4], p['unsure'])):
            raise ValueError('today totals mismatch')
        card.click(timeout=4000)
        dialog = page.locator('dialog[open]')
        dialog.locator('[data-act="pollTab:issues"]').click(timeout=4000)
        if dialog.locator('.pollQuestions details').count() != sum(len(r['questions']) for r in [p,*p.get('relatedSurveys',[])]):
            raise ValueError('question count mismatch')
        page.keyboard.press('Escape')
        dialog.wait_for(state='hidden',timeout=3000)
        page.wait_for_function('!returningFromDialog && !history.state?.overlay', timeout=5000)
    root.locator('[data-act="pollView:agencies"]').first.click(timeout=5000)
    listing = root.locator('.smRow')
    listing.first.wait_for(timeout=5000)
    titles = listing.evaluate_all('(nodes) => nodes.map(node => [node.dataset.act, node.title])')
    actual = dict(titles)
    if len(actual)!=len(rows):
        raise ValueError('agency count mismatch')
    for p in rows:
        title = actual.get('pollChart:'+p['id'],'')
        if any(v not in title for v in [p['release'],p['agency'],
                                        f"긍정 {p['trend'][-1][2]:.1f}%", f"부정 {p['trend'][-1][3]:.1f}%"]):
            raise ValueError('agency row mismatch')
    return f'홈 최신 {len(expected)}건, 오늘 {len(todays)}건 상세 및 기관별 {len(rows)}건 확인'


def browser_check(wanted):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser = support.launch(pw)
        try:
            ctx = browser.new_context(service_workers='block',locale='ko-KR',timezone_id='Asia/Seoul')
            def route_request(route):
                url=route.request.url
                if route.request.method=='GET' and (url.startswith(SITE) or url.startswith(RAW)):
                    route.continue_()
                else:
                    route.abort()
            ctx.route('**/*',route_request)
            page = ctx.new_page()
            page.goto(SITE+'?pollcheck='+str(int(time.time())),wait_until='domcontentloaded',timeout=20000)
            page.wait_for_function('rev => typeof pollRevision === "number" && pollRevision >= rev',
                                   arg=wanted['revision'],timeout=16000)
            return check_cards(page,wanted)
        finally:
            browser.close()


def check_live(wanted, attempts=5):
    state = {}
    for attempt in range(attempts):
        for name,base in [('GitHub 원본',RAW),('공개 사이트',SITE)]:
            if state.get(name)=='일치':
                continue
            try:
                state[name] = '일치' if matches_snapshot(download(base),wanted) else '버전 또는 수치 불일치'
            except (OSError, ValueError, AttributeError) as exc:
                state[name] = '조회 실패 '+type(exc).__name__
        if all(v=='일치' for v in state.values()):
            break
        if attempt+1<attempts:
            time.sleep(20)
    failures = [k+' '+v for k,v in state.items() if v!='일치']
    try:
        state['브라우저'] = browser_check(wanted)
    except Exception as exc:
        state['브라우저'] = '화면 미확인 '+type(exc).__name__
        failures.append(state['브라우저'])
    return state,failures


def main():
    polls = json.loads(Path('polls.json').read_text())
    review = json.loads(Path('poll-review.json').read_text())
    report,alerts = check_rows(polls,review,dt.datetime.now(KST))
    state,failures = check_live(polls)
    try:
        missed = check_index(review)
        if missed:
            failures.append('여심위 목록에만 있는 전국 등록번호 '+', '.join(missed))
        else:
            state['여심위 최신 목록'] = '전국 등록번호 대조 완료'
    except (OSError, RuntimeError, ValueError) as exc:
        failures.append('여심위 목록 대조 실패 '+type(exc).__name__)
    lines = [f"## 여론조사 반영 점검 · 버전 {polls['revision']}",'']
    lines.extend(f'- {k} {v}' for k,v in state.items())
    lines += ['', '| 등록 | 조사 | 자료 | 문항 | 대조 상태 |','|---|---|---|---|---|']
    for row in report:
        lines.append('| '+' | '.join(v.replace('|',' ').replace('<','').replace('>','') for v in row)+' |')
    lines += ['', '문항 수는 현재 수록 건수이며 원표의 전체 문항 수와 다를 수 있습니다.']
    for problem in failures:
        lines.append('- 확인 실패 · '+problem)
    for alert in alerts:
        print('::warning::'+alert)
        lines.append('- '+alert)
    message='\n'.join(lines)+'\n'
    print(message)
    if os.getenv('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'],'a') as out:
            out.write(message)
    if failures:
        raise SystemExit(' · '.join(failures))


def reconcile():
    import poll_sync
    review = json.loads(Path('poll-review.json').read_text())
    try:
        missed = check_index(review)
    except (OSError, RuntimeError, ValueError) as exc:
        print('::warning::Second registry check unavailable:', type(exc).__name__)
        return
    if missed:
        print('Retrying newly visible registration numbers:', missed)
        os.environ['TRIGGER'] = 'news'
        poll_sync.main()


if __name__=='__main__':
    if sys.argv[1:] == ['--reconcile']:
        reconcile()
    else:
        main()
