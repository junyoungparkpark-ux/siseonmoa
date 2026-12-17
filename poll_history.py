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
        for record in snapshot.get('records', []):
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


def normalized(label):
    return re.sub(r'\(주\)|㈜|주식회사|\s+', '', label).casefold()


def registry_rows(agency, pages=2):
    rows = []
    for page in range(1, pages + 1):
        params = {'menuNo': 200467, 'searchCnd': 1, 'searchWrd': agency, 'pageIndex': page}
        with urlopen(REGISTRY + 'list.do?' + urlencode(params), timeout=9) as response:
            body = response.read(400_000).decode('utf-8', 'replace')
        parser = RegistryRows()
        parser.feed(body)
        if not parser.rows:
            break
        rows.extend(parser.rows)
    return rows


def matched_registrations(rows, poll):
    # Registration names can differ only in company markers and spacing.
    agency, client = normalized(poll['agency']), normalized(poll['client'])
    if client in {agency, agency + '자체조사', '자체조사'}:
        clients = {agency, agency + '자체조사', '자체조사'}
    else:
        clients = {client}
    seen, output = set(), []
    for link_id, number, org, commissioner, method, sampling, title, day, region in rows:
        if (normalized(org) != agency or normalized(commissioner) not in clients or region != '전국'
                or not number.isdigit() or not iso_date(day) or day > poll['release'] or number in seen
                or number == str(poll.get('regNo'))):
            continue
        seen.add(number)
        output.append({'register': int(link_id), 'number': int(number), 'date': day,
                       'method': method, 'title': title})
    return sorted(output, key=lambda item: item['date'], reverse=True)


def git_snapshots():
    revisions = subprocess.check_output(
        ['git', 'log', '--reverse', '--format=%H', '--', 'polls.json'], text=True)
    for sha in revisions.splitlines():
        result = subprocess.run(['git', 'show', sha + ':polls.json'], capture_output=True, text=True)
        if result.returncode == 0:
            yield json.loads(result.stdout)


def build(history=True, lookup=True):
    current = json.loads(Path('polls.json').read_text())
    previous = json.loads(ARCHIVE.read_text()) if ARCHIVE.exists() else {}
    snapshots = list(git_snapshots()) if history else []
    series = combine([*snapshots, current], previous)
    registrations = dict(previous.get('registrations', {}))
    if lookup:
        fetched = {}
        today = dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).date().isoformat()
        for poll in current['records']:
            key = poll['id']
            old = registrations.get(key, {})
            registered = str(poll.get('regNo'))
            if old.get('release') == registered and old.get('checked') == today:
                continue
            try:
                agency = poll['agency']
                if agency not in fetched:
                    fetched[agency] = registry_rows(agency)
                matches = matched_registrations(fetched[agency], poll)
            except (OSError, ValueError) as error:
                print(f"{poll['agency']}: registry lookup unavailable ({type(error).__name__})")
            else:
                registrations[key] = {'release': registered, 'checked': today, 'matches': matches}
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
    print('Trend history, method isolation, persistence and registration parsing passed')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--self-test', action='store_true')
    cli.add_argument('--no-git', action='store_true')
    cli.add_argument('--no-lookup', action='store_true')
    options = cli.parse_args()
    if options.self_test:
        self_test()
    else:
        build(history=not options.no_git, lookup=not options.no_lookup)
