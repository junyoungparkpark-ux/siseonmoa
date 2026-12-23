"""Preserve reviewed trend results and look up older official registrations.

Registration matches are leads. Their totals enter the chart only after
the national presidential job-approval question and result are verified.
"""
import argparse
import datetime as dt
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import urlencode, urlsplit, parse_qs
from urllib.request import urlopen

REGISTRY = 'https://www.nesdc.go.kr/portal/bbs/B0000005/'
FIELDS = ('agency', 'client', 'method', 'population')
ARCHIVE = Path('poll-history.json')


def series_key(record):
    return tuple(record[field] for field in FIELDS)


def iso_date(value):
    try:
        return dt.date.fromisoformat(value).isoformat() == value
    except (TypeError, ValueError):
        return False


def row_ok(row):
    return (isinstance(row, list) and len(row) == 5 and iso_date(row[0])
            and isinstance(row[1], str) and 0 < len(row[1]) <= 80
            and all(type(value) in (int, float) and 0 <= value <= 100 for value in row[2:4])
            and sum(row[2:4]) <= 100.2 and isinstance(row[4], str)
            and urlsplit(row[4]).scheme == 'https' and bool(urlsplit(row[4]).hostname))


def combine(snapshots, previous):
    grouped = {}

    def add(record):
        key = series_key(record)
        entry = grouped.setdefault(key, {**dict(zip(FIELDS, key)), 'trend': {}})
        for row in record['trend']:
            if row_ok(row):
                entry['trend'][row[0]] = row

    for record in previous.get('series', []):
        add(record)
    for snapshot in snapshots:
        for record in snapshot.get('records', []) + snapshot.get('separatePolls', []):
            if record.get('reviewStatus') in {'existing', 'reviewed'}:
                add(record)
    output = []
    for key in sorted(grouped):
        entry = grouped[key]
        entry['trend'] = sorted(entry['trend'].values())
        if entry['trend']:
            output.append(entry)
    return output


class RegistryRows(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows, self.cols = [], []
        self.url = None
        self.cell = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'a' and {'row', 'tr'} <= set(attrs.get('class', '').split()):
            params = parse_qs(urlsplit(attrs.get('href', '')).query)
            key = params.get('nttId', [''])[0]
            if key.isdigit():
                self.url, self.cols = key, []
        if self.url and tag == 'span' and 'col' in attrs.get('class', '').split():
            self.cell = []

    def handle_data(self, text):
        if self.cell is not None:
            self.cell.append(text)

    def handle_endtag(self, tag):
        if tag == 'span' and self.cell is not None:
            self.cols.append(' '.join(' '.join(self.cell).split()))
            self.cell = None
        if tag == 'a' and self.url:
            if len(self.cols) >= 8:
                self.rows.append((self.url, *self.cols[:8]))
            self.url = None


NBS_ORGS = ('한국리서치', '케이스탯리서치', '코리아리서치', '엠브레인퍼블릭')
AGENCY_ALIASES = {
    '한국갤럽조사연구소': '한국갤럽',
    '한국사회여론연구소': '한국사회여론연구소(ksoi)',
    '케이에스오아이(한국사회여론연구소)': '한국사회여론연구소(ksoi)',
}


def normalized(label):
    return re.sub(r'\(주\)|㈜|주식회사|\s+', '', label).casefold()


def clean_client(label):
    return re.sub(r'[·ㆍ∙/]+', '/', normalized(label))


def agency_search_terms(poll):
    pid = poll.get('id', '')
    if pid == 'gallup':
        return ['한국갤럽조사연구소']
    if pid == 'ksoi-ars':
        return ['한국사회여론연구소', '케이에스오아이']
    if pid == 'nbs':
        return ['한국리서치', '케이스탯리서치', '코리아리서치인터내셔널', '엠브레인퍼블릭']
    return [poll['agency']]


def registry_rows(agency, pages=4):
    rows = []
    seen_ids = set()
    for page in range(1, pages + 1):
        params = {'menuNo': 200467, 'searchCnd': 1, 'searchWrd': agency, 'pageIndex': page}
        with urlopen(REGISTRY + 'list.do?' + urlencode(params), timeout=12) as response:
            body = response.read(400_000).decode('utf-8', 'replace')
        parser = RegistryRows()
        parser.feed(body)
        if not parser.rows:
            break
        fresh = [r for r in parser.rows if r[0] not in seen_ids]
        if not fresh:
            break
        seen_ids.update(r[0] for r in fresh)
        rows.extend(fresh)
    return rows


def matched_registrations(rows, poll):
    # Registration names can differ in company markers, aliases, and spacing.
    pid = poll.get('id', '')
    raw_agency = normalized(poll['agency'])
    agency = AGENCY_ALIASES.get(raw_agency, raw_agency)
    client = clean_client(poll['client'])
    base_agency = agency.removesuffix('(ksoi)')
    if client in {agency, base_agency, agency + '자체조사', base_agency + '자체조사', '자체조사'}:
        clients = {agency, base_agency, agency + '자체조사', base_agency + '자체조사', '자체조사'}
    else:
        clients = {client}
    poll_method = normalized(poll.get('method', ''))
    want_ars = 'ars' in poll_method
    want_cati = '전화면접' in poll_method or 'cati' in poll_method
    seen, output = set(), []
    for link_id, number, org, commissioner, method, sampling, title, day, region in rows:
        if (region != '전국' or not number.isdigit() or not iso_date(day)
                or day > poll['release'] or number in seen or number == str(poll.get('regNo'))):
            continue
        org_norm = AGENCY_ALIASES.get(normalized(org), normalized(org))
        comm_norm = AGENCY_ALIASES.get(clean_client(commissioner), clean_client(commissioner))
        comm_base = comm_norm.removesuffix('자체조사').removesuffix('(ksoi)')
        if pid == 'nbs':
            if not (any(k in org_norm for k in NBS_ORGS) and all(k in comm_norm for k in NBS_ORGS)):
                continue
        else:
            if org_norm != agency:
                continue
            if comm_norm not in clients and comm_base not in clients:
                continue
        m_norm = normalized(method)
        if want_ars and not want_cati and 'ars' not in m_norm:
            continue
        if want_cati and not want_ars and '전화면접' not in m_norm:
            continue
        seen.add(number)
        output.append({'register': int(link_id), 'number': int(number), 'date': day,
                       'method': method, 'title': title,
                       '_row': (link_id, number, org, commissioner, method, sampling, title, day, region)})
    return sorted(output, key=lambda item: item['date'], reverse=True)


def backfill_recent_trends(current, series, registrations, raw_rows_by_id, days=95, max_checks=60):
    """Verify official NESDC result PDFs from the last ~3 months and append missing trend rows."""
    import poll_sync as sync

    now = dt.datetime.now(sync.KST)
    cutoff = (now.date() - dt.timedelta(days=days)).isoformat()
    by_key = {series_key(entry): entry for entry in series}
    checked = 0
    added = 0
    for poll in current['records']:
        key = series_key(poll)
        entry = by_key.get(key)
        if not entry:
            continue
        existing_dates = [dt.date.fromisoformat(r[0]) for r in entry['trend']]
        matches = raw_rows_by_id.get(poll['id'], [])
        for item in matches:
            if checked >= max_checks or item['date'] < cutoff:
                break
            reg_date = dt.date.fromisoformat(item['date'])
            # Skip registrations already covered by an existing verified release on/shortly after reg_date.
            if any(0 <= (d - reg_date).days <= 4 for d in existing_dates):
                continue
            checked += 1
            row = item['_row']
            url = sync.detail_url(row[0])
            try:
                page = sync.Page(sync.get(url).decode())
                info = sync.metadata(row, page)
                matched = sync.series_for(row, page, current)
                if not matched or matched['id'] != poll['id']:
                    continue
                if not sync.public_registration(info, page, now) or not sync.has_result(page):
                    continue
                day = info['scheduled'].date().isoformat()
                if day > poll['release'] or any(r[0] == day for r in entry['trend']):
                    continue
                table = sync.result_pdf(page, url)
                flower = poll['id'] in ('flower-ars', 'flower-cati')
                if flower and 'Base=전체' in re.sub(r'\s+', '', table):
                    levels, _, _ = sync.flower_approval(poll['id'], table, info['sample'], {}, info)
                else:
                    levels, _, _ = sync.read_table(poll['id'], table, info['sample'], {})
                if not sync.valid_levels(levels):
                    continue
                label = info['start'][5:].replace('-', '.') + '~' + (
                    info['end'][8:] if info['start'][:7] == info['end'][:7] else info['end'][5:].replace('-', '.'))
                new_row = [day, label, levels[0], levels[1], url]
                if row_ok(new_row):
                    entry['trend'].append(new_row)
                    entry['trend'].sort(key=lambda r: r[0])
                    existing_dates.append(dt.date.fromisoformat(day))
                    added += 1
                    print('Backfilled', poll['id'], info['regNo'], day, levels[:2], flush=True)
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                print('Skip backfill', poll['id'], item['number'], type(exc).__name__, str(exc)[:60], flush=True)
    print(f'3-month PDF backfill checked={checked} added={added}', flush=True)


def git_snapshots():
    revisions = subprocess.check_output(
        ['git', 'log', '--reverse', '--format=%H', '--', 'polls.json'], text=True)
    for sha in revisions.splitlines():
        result = subprocess.run(['git', 'show', sha + ':polls.json'], capture_output=True, text=True)
        if result.returncode == 0:
            yield json.loads(result.stdout)


def build(history=True, lookup=True, backfill=True):
    current = json.loads(Path('polls.json').read_text())
    previous = json.loads(ARCHIVE.read_text()) if ARCHIVE.exists() else {}
    snapshots = list(git_snapshots()) if history else []
    series = combine([*snapshots, current], previous)
    registrations = dict(previous.get('registrations', {}))
    raw_rows_by_id = {}
    if lookup:
        fetched = {}
        today = dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).date().isoformat()
        for poll in current['records']:
            key = poll['id']
            registered = str(poll.get('regNo'))
            try:
                rows = []
                for term in agency_search_terms(poll):
                    if term not in fetched:
                        fetched[term] = registry_rows(term)
                    rows.extend(fetched[term])
                matches = matched_registrations(rows, poll)
            except (OSError, ValueError) as error:
                print(f"{poll['agency']}: registry lookup unavailable ({type(error).__name__})")
            else:
                raw_rows_by_id[key] = matches
                public_matches = [{k: v for k, v in m.items() if k != '_row'} for m in matches]
                registrations[key] = {'release': registered, 'checked': today, 'matches': public_matches}
        if backfill and raw_rows_by_id:
            backfill_recent_trends(current, series, registrations, raw_rows_by_id)
    output = {'schema': 1, 'series': series, 'registrations': registrations}
    ARCHIVE.write_text(json.dumps(output, ensure_ascii=False, indent=1) + '\n')


def self_test():
    sample = {'agency': 'A', 'client': 'B', 'method': 'ARS', 'population': '전국',
              'reviewStatus': 'reviewed', 'trend': [['2026-06-01', '5.27~28', 50, 47, 'https://example.org/one']]}
    newer = {**sample, 'trend': [['2026-06-11', '6.08~09', 48, 49, 'https://example.org/two']]}
    different = {**newer, 'method': 'CATI'}
    merged = combine([{'records': [sample]}, {'records': [different, newer]}], {})
    assert len(merged) == 2 and [len(s['trend']) for s in merged] == [2, 1]
    assert combine([{'records': [newer]}], {'series': merged}) == merged
    assert not row_ok(['2026-02-30', '범위', 10, 0, 'https://example.org/'])
    parser = RegistryRows()
    parser.feed('<a class="row tr" href="/portal/bbs/B0000005/view.do?nttId=22">' +
                ''.join('<span class="col">' + value + '</span>' for value in
                        ['21', '(주)A', 'B', 'ARS', 'RDD', '정례', '2026-06-01', '전국']) + '</a>')
    matches = matched_registrations(parser.rows, {**sample, 'release': '2026-06-11', 'regNo': 23})
    assert len(matches) == 1 and matches[0]['register'] == 22
    # Alias and NBS 4-agency joint matching
    gallup_row = [('99', '17300', '한국갤럽조사연구소', '한국갤럽조사연구소', '무선전화면접', '가상번호', '정례', '2026-11-01', '전국')]
    gallup_poll = {'id': 'gallup', 'agency': '한국갤럽', 'client': '한국갤럽 자체 조사', 'method': '무선전화면접 100%', 'release': '2026-12-18', 'regNo': 17414}
    assert len(matched_registrations(gallup_row, gallup_poll)) == 1
    nbs_row = [('88', '17350', '(주)엠브레인퍼블릭', '(주)한국리서치/케이스탯리서치/(주)코리아리서치인터내셔널/(주)엠브레인퍼블릭', '무선전화면접', '가상번호', '정례', '2026-11-20', '전국')]
    nbs_poll = {'id': 'nbs', 'agency': '전국지표조사(NBS)', 'client': '한국리서치·케이스탯리서치·코리아리서치인터내셔널·엠브레인퍼블릭 공동 자체조사', 'method': '무선 전화면접 100%', 'release': '2026-12-10', 'regNo': 17399}
    assert len(matched_registrations(nbs_row, nbs_poll)) == 1
    print('Trend history, method isolation, persistence and registration parsing passed')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--self-test', action='store_true')
    cli.add_argument('--no-git', action='store_true')
    cli.add_argument('--no-lookup', action='store_true')
    cli.add_argument('--no-backfill', action='store_true')
    options = cli.parse_args()
    if options.self_test:
        self_test()
    else:
        build(history=not options.no_git, lookup=not options.no_lookup, backfill=not options.no_backfill)
