"""Sync Seoul housing statistics from official REB weekly PDFs, R-ONE/ECOS/MOLIT via KHMI, and RTMS deal feeds.

Zero API keys and zero AI/LLM token cost. Fails closed on schema or district mismatches.
"""
from __future__ import annotations

import datetime as dt
from html import unescape
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

KST = dt.timezone(dt.timedelta(hours=9))
MARKETS_FILE = Path('markets.json')
TOWNS_FILE = Path('neighborhoods.json')

TRUSTED_HOSTS = {
    'www.reb.or.kr',
    'www.khmi.kr',
    'apt.k9gle.com',
    'realestateticker.kr',
}

SEOUL_GUS = (
    '종로구', '중구', '용산구', '성동구', '광진구', '동대문구', '중랑구', '성북구',
    '강북구', '도봉구', '노원구', '은평구', '서대문구', '마포구', '양천구', '강서구',
    '구로구', '금천구', '영등포구', '동작구', '관악구', '서초구', '강남구', '송파구', '강동구',
)
SEOUL_SHORT_TO_GU = {g[:-1]: g for g in SEOUL_GUS}
SEOUL_REGIONS_5 = ('도심권', '동북권', '서북권', '서남권', '동남권')

# Partition all 25 Seoul districts into 5 mutually exclusive tiers for diffusion/lead-lag analysis.
SEOUL_TIERS = (
    ('tier1', '강남3구 · 용산', '최상급지 · 선행 지표', ('강남구', '서초구', '송파구', '용산구')),
    ('tier2', '성동 · 마포 · 광진', '도심 한강벨트 핵심권', ('성동구', '마포구', '광진구')),
    ('tier3', '양천 · 영등포 · 동작 · 강동', '학군 · 한강 준상급지', ('양천구', '영등포구', '동작구', '강동구')),
    ('tier4', '도심 · 서북 · 동북 · 강서', '직주근접 중견 주거권 (8개 구)', (
        '종로구', '중구', '서대문구', '은평구', '성북구', '동대문구', '중랑구', '강서구',
    )),
    ('tier5', '노도강 · 금관구', '외곽 중저가 실수요권 (6개 구)', (
        '노원구', '도봉구', '강북구', '금천구', '관악구', '구로구',
    )),
)

METRO_AREAS = (
    ('과천', '과천시'),
    ('성남 분당', '성남 분당구'),
    ('용인 수지', '용인 수지구'),
    ('하남', '하남시'),
    ('광명', '광명시'),
    ('안양 동안', '안양 동안구'),
    ('수원 영통', '수원 영통구'),
    ('화성 동탄', '화성 동탄구'),
)

REB_LIST_URL = 'https://www.reb.or.kr/reb/na/ntt/selectNttList.do?mi=9565&bbsId=1154'
REB_INFO_URL = 'https://www.reb.or.kr/reb/na/ntt/selectNttInfo.do?bbsId=1154&mi=9565&nttSn='
REB_DOCVIEW_POST = 'https://www.reb.or.kr/reb/docView.do'
REB_DOCVIEW_GET = 'https://www.reb.or.kr/docview/v4/documents/'

KHMI_BUNDLE_URL = (
    'https://www.khmi.kr/api/indicators/bundle'
    '?vars=V002,V026,V003,V004,V006.1,V006.2,V006.3,V007,V021,V022,V023,V031,V032,V037,V043,V050,V056,V057,V061'
    '&start=2024-01'
)
K9GLE_HIGH_URL = 'https://apt.k9gle.com/new-high/%EC%84%9C%EC%9A%B8'
K9GLE_DROP_URL = 'https://apt.k9gle.com/drop/%EC%84%9C%EC%9A%B8'
RETICKER_SEOUL_URL = 'https://realestateticker.kr/kr/11?ty=SH'


def fetch_bytes(url: str, referer: str | None = None, data: bytes | None = None) -> bytes:
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or parsed.netloc not in TRUSTED_HOSTS:
        raise ValueError(f'untrusted origin: {url}')
    last_err: Exception | None = None
    for attempt in range(3):
        if attempt:
            time.sleep((2, 5)[attempt - 1])
        headers = {
            'User-Agent': 'Mozilla/5.0 (compatible; SiseonMoa/1.0; +https://junyoungparkpark-ux.github.io/siseonmoa/)',
            'Accept': '*/*',
            'Accept-Language': 'ko-KR,ko;q=0.9',
        }
        if referer:
            headers['Referer'] = referer
        if data is not None:
            headers['Content-Type'] = 'application/x-www-form-urlencoded; charset=UTF-8'
        try:
            with urlopen(Request(url, data=data, headers=headers), timeout=25) as resp:
                final = urlsplit(resp.url)
                if final.scheme != 'https' or final.netloc not in TRUSTED_HOSTS:
                    raise ValueError(f'untrusted redirect: {resp.url}')
                body = resp.read(8_000_001)
                if len(body) > 8_000_000:
                    raise ValueError('payload exceeds 8MB')
                return body
        except HTTPError as exc:
            if exc.code < 500 or attempt == 2:
                raise
            last_err = exc
        except OSError as exc:
            if attempt == 2:
                raise
            last_err = exc
    assert last_err is not None
    raise last_err


def compound_pct(rates: list[float] | tuple[float, ...]) -> float:
    prod = 1.0
    for r in rates:
        prod *= 1.0 + r / 100.0
    return round((prod - 1.0) * 100.0, 2)


def parse_reb_list_html(html: str) -> tuple[str, str]:
    """Return (ntt_sn, survey_iso_date) for the latest weekly apartment price release."""
    matches = []
    for ntt_sn, ymd in re.findall(
        r'data-id="(\d+)"[^>]*class="nttInfoBtn"[^>]*>\s*주간\s*아파트\s*가격\s*동향\s*\(\s*(\d{8})\s*기준\s*\)',
        html,
    ):
        iso = f'{ymd[:4]}-{ymd[4:6]}-{ymd[6:8]}'
        dt.date.fromisoformat(iso)
        matches.append((iso, ntt_sn))
    if not matches:
        raise ValueError('No weekly apartment price post found on REB press list')
    matches.sort(reverse=True)
    survey_date, ntt_sn = matches[0]
    return ntt_sn, survey_date


def parse_reb_detail_html(html: str) -> tuple[str, str | None]:
    """Return (pdf_file_key, registered_iso_date_or_None) from REB press detail HTML."""
    keys = re.findall(
        r"RAONKUPLOAD\.AddUploadedFile\('\d+',\s*'[^']*\.pdf',\s*'',\s*'\d+',\s*'([a-f0-9]{32})'",
        html,
        re.I,
    )
    if not keys:
        keys = re.findall(r"\.pdf[^<]{0,40}<a[^>]*openDocView\('([a-f0-9]{32})'\)", html, re.I)
    if not keys:
        raise ValueError('REB PDF fileKey not found in detail page')
    reg_m = re.search(r'<th[^>]*>\s*등록일\s*</th>\s*<td[^>]*>\s*(\d{4})\.(\d{2})\.(\d{2})', html)
    reg_date = f'{reg_m[1]}-{reg_m[2]}-{reg_m[3]}' if reg_m else None
    return keys[0], reg_date


ROW_8_RE = re.compile(
    r'^\s*([가-힣]+(?:\s+[가-힣]+)*)\s+'
    r'(-|[+-]?\d+\.\d+)\s+(-|[+-]?\d+\.\d+)\s+'
    r'([+-]?\d+\.\d+)\s+([+-]?\d+\.\d+)\s+([+-]?\d+\.\d+)\s+'
    r'([+-]?\d+\.\d+)\s+([+-]?\d+\.\d+)\s+([+-]?\d+\.\d+)\s*$'
)


def _clean_comment_lines(block: str) -> dict[str, str]:
    text = re.sub(r'-\s*\d+\s*-', ' ', block)
    lines = [re.sub(r'\s+', ' ', ln).strip() for ln in text.splitlines() if ln.strip()]
    joined = ' '.join(lines)
    seoul_m = re.search(r'ㅇ\s*\[서울\s*:[^\]]+\]\s*(.*?)(?=ㅇ\s*\[(?:인천|경기|지방|4대광역시)|□\s*\[|$)', joined)
    if not seoul_m:
        return {}
    s_body = seoul_m[1].strip()
    bullets = [b.strip() for b in re.split(r'(?:^|\s)-\s+', s_body) if b.strip()]
    out: dict[str, str] = {}
    for b in bullets:
        if b.startswith('(강북'):
            out['gangbuk'] = b
        elif b.startswith('(강남'):
            out['gangnam'] = b
        elif 'summary' not in out:
            out['summary'] = b
    gyeonggi_m = re.search(r'ㅇ\s*\[경기\s*:[^\]]+\]\s*-\s*(.*?)(?=ㅇ\s*\[|□\s*\[|붙임|$)', joined)
    if gyeonggi_m:
        out['gyeonggi'] = gyeonggi_m[1].strip()
    return out


def parse_reb_weekly_pdf(text: str, survey_date: str) -> dict:
    """Parse pdftotext -layout output of REB weekly apartment price trend PDF."""
    sd = dt.date.fromisoformat(survey_date)
    if not re.search(rf'\(\s*0?{sd.month}\.\s*0?{sd.day}일\s*기준\s*\)', text):
        raise ValueError(f'PDF survey date marker ({sd.month}.{sd.day}일 기준) mismatch')

    rel_m = re.search(r'배포일시\s*(\d{4})\.\s*(\d{1,2})\.\s*(\d{1,2})', text)
    released = (
        f'{int(rel_m[1]):04d}-{int(rel_m[2]):02d}-{int(rel_m[3]):02d}'
        if rel_m else survey_date
    )

    # Extract commentary from main body (before 붙임 1)
    body_part = text.split('붙임 1', 1)[0]
    sale_body, lease_body = body_part, ''
    if '주간 아파트 전세가격 동향' in body_part:
        sale_body, lease_body = body_part.split('주간 아파트 전세가격 동향', 1)
    sale_comments = _clean_comment_lines(sale_body)
    lease_comments = _clean_comment_lines(lease_body)

    t1_matches = list(re.finditer(r'^\s*붙임\s*1\s+(?!:)[^\n]*통계표', text, re.M))
    t2_matches = list(re.finditer(r'^\s*붙임\s*2\s+(?!:)[^\n]*통계표', text, re.M))
    t3_matches = list(re.finditer(r'^\s*붙임\s*3\s+(?!:)[^\n]*통계표', text, re.M))
    if t1_matches and t2_matches:
        t1_start, t1_end = t1_matches[-1].start(), t1_matches[-1].end()
        t2_start, t2_end = t2_matches[-1].start(), t2_matches[-1].end()
        t3_start = t3_matches[-1].start() if t3_matches else len(text)
        t1_part = text[t1_end:t2_start]
        t2_part = text[t2_end:t3_start]
    elif '붙임 1' in text and '붙임 2' in text:
        t1_after = text.rsplit('붙임 1', 1)[1]
        t1_part, t2_after = t1_after.rsplit('붙임 2', 1)
        t2_part = t2_after.rsplit('붙임 3', 1)[0]
    else:
        raise ValueError('REB PDF missing 붙임 1 or 붙임 2 tables')

    def parse_sido_table(chunk: str) -> tuple[dict[str, dict], list[str]]:
        mode = None
        out: dict[str, dict[str, dict]] = {'sale': {}, 'lease': {}}
        week_labels: list[str] = []
        for raw in chunk.splitlines():
            line = raw.strip()
            if '매매가격지수 변동률' in line:
                mode = 'sale'
                continue
            if '전세가격지수 변동률' in line:
                mode = 'lease'
                continue
            if mode and not week_labels:
                 dates = re.findall(r'\b(\d{1,2}\.\d{1,2})\b', line)
                 if len(dates) == 6:
                     week_labels = dates
            if not mode:
                continue
            m = ROW_8_RE.match(raw)
            if not m:
                continue
            name = re.sub(r'\s+', '', m[1])
            y25 = None if m[2] == '-' else float(m[2])
            y26 = None if m[3] == '-' else float(m[3])
            weeks = [float(m[i]) for i in range(4, 10)]
            out[mode][name] = {'prevYtd': y25, 'ytd': y26, 'weeks': weeks}
        return out, week_labels

    sido_tables, week_labels = parse_sido_table(t1_part)
    for req in ('전국', '수도권', '지방', '서울', '경기', '인천'):
        if req not in sido_tables['sale'] or req not in sido_tables['lease']:
            raise ValueError(f'Missing {req} in REB 붙임 1 table')

    metro_tables: dict[str, dict[str, dict]] = {
        'sale': {'seoul_gu': {}, 'seoul_reg': {}, 'gyeonggi': {}, 'incheon': {}},
        'lease': {'seoul_gu': {}, 'seoul_reg': {}, 'gyeonggi': {}, 'incheon': {}},
    }
    sido_prefixes = {'서울', '경기', '인천', '서', '울', '경', '기', '인', '천'}
    incheon_markers = {'제물포', '영종', '미추홀', '연수', '남동', '부평', '계양', '서해', '검단'}
    mode = None
    seen_incheon = False
    for raw in t2_part.splitlines():
        line = raw.strip()
        if not line or line.startswith('*'):
            continue
        if '매매가격지수 변동률' in line:
            mode = 'sale'
            seen_incheon = False
            continue
        if '전세가격지수 변동률' in line:
            mode = 'lease'
            seen_incheon = False
            continue
        compact = re.sub(r'\s+', '', line)
        if compact == '인천':
            seen_incheon = True
            continue
        if compact in ('서울', '경기') or not mode:
            continue
        m = ROW_8_RE.match(raw)
        if not m:
            continue
        tokens = m[1].split()
        if len(tokens) >= 2 and tokens[0] in sido_prefixes:
            rest_joined = ''.join(tokens[1:])
            full_joined = ''.join(tokens)
            if (
                rest_joined in SEOUL_SHORT_TO_GU
                or rest_joined in SEOUL_REGIONS_5
                or (full_joined not in SEOUL_SHORT_TO_GU and full_joined not in SEOUL_REGIONS_5)
            ):
                if tokens[0] in ('인천', '인', '천'):
                    seen_incheon = True
                tokens = tokens[1:]
        raw_name = ' '.join(tokens)
        no_space = ''.join(tokens)
        entry = {
            'prevYtd': None if m[2] == '-' else float(m[2]),
            'ytd': None if m[3] == '-' else float(m[3]),
            'weeks': [float(m[i]) for i in range(4, 10)],
        }
        seoul_done = len(metro_tables[mode]['seoul_gu']) == 25
        if not seoul_done:
            if no_space in SEOUL_REGIONS_5:
                metro_tables[mode]['seoul_reg'][no_space] = entry
                continue
            if no_space in SEOUL_SHORT_TO_GU and SEOUL_SHORT_TO_GU[no_space] not in metro_tables[mode]['seoul_gu']:
                metro_tables[mode]['seoul_gu'][SEOUL_SHORT_TO_GU[no_space]] = entry
                continue
        if seen_incheon or no_space in incheon_markers:
            seen_incheon = True
            metro_tables[mode]['incheon'][raw_name] = entry
        else:
            metro_tables[mode]['gyeonggi'][raw_name] = entry

    if set(metro_tables['sale']['seoul_gu']) != set(SEOUL_GUS):
        missing = sorted(set(SEOUL_GUS) - set(metro_tables['sale']['seoul_gu']))
        raise ValueError(f'Missing Seoul sale districts in REB PDF: {missing}')
    if set(metro_tables['lease']['seoul_gu']) != set(SEOUL_GUS):
        missing = sorted(set(SEOUL_GUS) - set(metro_tables['lease']['seoul_gu']))
        raise ValueError(f'Missing Seoul lease districts in REB PDF: {missing}')

    return {
        'surveyDate': survey_date,
        'released': max(released, survey_date),
        'weekLabels': week_labels,
        'sido': sido_tables,
        'metro': metro_tables,
        'comments': {'sale': sale_comments, 'lease': lease_comments},
    }


def build_eight_tuple(sale_entry: dict, lease_entry: dict, survey_date: str) -> list[float]:
    """Use the published calendar-year cumulative columns, never extrapolate a 52-week return."""
    sw, lw = sale_entry['weeks'], lease_entry['weeks']
    if sale_entry['ytd'] is None or lease_entry['ytd'] is None:
        raise ValueError(f'Missing cumulative index at {survey_date}')
    s_ytd, l_ytd = round(sale_entry['ytd'], 2), round(lease_entry['ytd'], 2)
    return [
        round(sw[-1], 2),
        round(sw[-2], 2),
        compound_pct(sw[-4:]),
        s_ytd,
        round(lw[-1], 2),
        round(lw[-2], 2),
        compound_pct(lw[-4:]),
        l_ytd,
    ]


def build_seoul_headline_and_brief(reb: dict) -> tuple[str, str]:
    s_weeks = reb['sido']['sale']['서울']['weeks']
    cur, prev = s_weeks[-1], s_weeks[-2]
    gu_rates = {g: reb['metro']['sale']['seoul_gu'][g]['weeks'][-1] for g in SEOUL_GUS}
    up_gus = [g for g, v in gu_rates.items() if v > 0]
    flat_gus = [g for g, v in gu_rates.items() if v == 0]
    down_gus = [g for g, v in gu_rates.items() if v < 0]

    streak = 0
    sign = 1 if cur > 0 else -1 if cur < 0 else 0
    if sign != 0:
        for w in reversed(s_weeks):
            if (w > 0 and sign > 0) or (w < 0 and sign < 0):
                streak += 1
            else:
                break

    def fmt_signed(v: float) -> str:
        return f'+{v:.2f}%' if v > 0 else f'−{abs(v):.2f}%' if v < 0 else '0.00%'

    if cur < 0:
        prefix = f'서울 아파트값 {streak}주째 하락({fmt_signed(cur)})' if streak >= 2 else f'서울 아파트값 하락({fmt_signed(cur)})'
        tail = f'{len(up_gus)}개 구 상승·{len(down_gus)}개 구 하락' if up_gus else f'25개 구 중 {len(down_gus)}개 구 하락'
    elif cur > 0:
        prefix = f'서울 아파트값 {streak}주째 상승({fmt_signed(cur)})' if streak >= 2 else f'서울 아파트값 상승({fmt_signed(cur)})'
        tail = f'{len(up_gus)}개 구 상승·{len(down_gus)}개 구 하락' if down_gus else f'{len(up_gus)}개 구 상승'
    else:
        prefix = '서울 아파트값 보합(0.00%)'
        tail = f'상승 {len(up_gus)}곳 · 보합 {len(flat_gus)}곳 · 하락 {len(down_gus)}곳'
    headline = f'{prefix}, {tail}'

    sorted_down = sorted(gu_rates.items(), key=lambda kv: (kv[1], kv[0]))
    sorted_up = sorted(gu_rates.items(), key=lambda kv: (-kv[1], kv[0]))
    parts = [
        f'서울 주간 매매가격 변동률은 직전 주 {fmt_signed(prev)}에서 이번 주 {fmt_signed(cur)}를 기록했다(전세 {fmt_signed(reb["sido"]["lease"]["서울"]["weeks"][-1])}).'
    ]
    if down_gus and sorted_down[0][1] < 0:
        top_dn = ', '.join(f'{g}({fmt_signed(v)})' for g, v in sorted_down[:3] if v < 0)
        if up_gus and sorted_up[0][1] > 0:
            top_up = ', '.join(f'{g}({fmt_signed(v)})' for g, v in sorted_up[:2] if v > 0)
            parts.append(f'{top_dn} 등은 하락했고 {top_up} 등은 올랐다.')
        else:
            parts.append(f'{top_dn} 순으로 하락 폭이 컸다.')
    elif up_gus and sorted_up[0][1] > 0:
        top_up = ', '.join(f'{g}({fmt_signed(v)})' for g, v in sorted_up[:3] if v > 0)
        parts.append(f'{top_up} 순으로 오름폭이 컸다.')

    summary_comment = reb['comments']['sale'].get('summary', '')
    if summary_comment:
        clean_c = summary_comment.rstrip('. ')
        parts.append(f'한국부동산원은 서울 매매 동향을 “{clean_c}”으로 요약했다.')
    return headline, ' '.join(parts)


def parse_reticker_weekly_balance(html: str, survey_date: str) -> tuple[float, float] | None:
    """Extract (sale_supply_index, lease_supply_index) only when stamped for survey_date."""
    sd = dt.date.fromisoformat(survey_date)
    stamp = f'({sd.year}년 {sd.month}월 {sd.day}일 주)'
    if stamp not in html:
        return None
    sale_m = re.search(r'<dt>\s*매매수급지수\s*</dt>\s*<dd><span[^>]*>([\d.]+)</span></dd>', html)
    lease_m = re.search(r'<dt>\s*전세수급지수\s*</dt>\s*<dd><span[^>]*>([\d.]+)</span></dd>', html)
    if not sale_m or not lease_m:
        return None
    s_val, l_val = float(sale_m[1]), float(lease_m[1])
    if not (0 < s_val <= 200 and 0 < l_val <= 200):
        return None
    return round(s_val, 2), round(l_val, 2)


def build_tier_and_metro_analytics(reb: dict) -> tuple[list[dict], list[dict]]:
    sale_gu = reb['metro']['sale']['seoul_gu']
    lease_gu = reb['metro']['lease']['seoul_gu']
    tiers_out = []
    for tid, name, desc, gus in SEOUL_TIERS:
        n = len(gus)
        s_weeks = [round(sum(sale_gu[g]['weeks'][i] for g in gus) / n, 2) for i in range(6)]
        l_weeks = [round(sum(lease_gu[g]['weeks'][i] for g in gus) / n, 2) for i in range(6)]
        s_ytd = round(sum((sale_gu[g]['ytd'] or 0.0) for g in gus) / n, 2)
        l_ytd = round(sum((lease_gu[g]['ytd'] or 0.0) for g in gus) / n, 2)
        leaders = sorted(
            ((g, round(sale_gu[g]['weeks'][-1], 2)) for g in gus),
            key=lambda kv: kv[1],
        )
        tiers_out.append({
            'id': tid,
            'name': name,
            'desc': desc,
            'districts': list(gus),
            'saleWeek': s_weeks[-1],
            'salePrev': s_weeks[-2],
            'sale4w': compound_pct(s_weeks[-4:]),
            'saleYtd': s_ytd,
            'leaseWeek': l_weeks[-1],
            'lease4w': compound_pct(l_weeks[-4:]),
            'leaseYtd': l_ytd,
            'weeks': s_weeks,
            'upCount': sum(1 for g in gus if sale_gu[g]['weeks'][-1] > 0),
            'downCount': sum(1 for g in gus if sale_gu[g]['weeks'][-1] < 0),
            'minGu': [leaders[0][0], leaders[0][1]],
            'maxGu': [leaders[-1][0], leaders[-1][1]],
        })

    metro_out = []
    for s_key, label in (('서울', '서울 전체'), ('경기', '경기 전체'), ('인천', '인천 전체')):
        se = reb['sido']['sale'][s_key]
        le = reb['sido']['lease'][s_key]
        metro_out.append({
            'name': label,
            'kind': 'sido',
            'saleWeek': round(se['weeks'][-1], 2),
            'salePrev': round(se['weeks'][-2], 2),
            'sale4w': compound_pct(se['weeks'][-4:]),
            'saleYtd': se['ytd'],
            'leaseYtd': le['ytd'],
            'leaseWeek': round(le['weeks'][-1], 2),
            'lease4w': compound_pct(le['weeks'][-4:]),
            'weeks': [round(x, 2) for x in se['weeks']],
        })
    gg_sale = reb['metro']['sale']['gyeonggi']
    gg_lease = reb['metro']['lease']['gyeonggi']
    for raw_key, display in METRO_AREAS:
        if raw_key not in gg_sale or raw_key not in gg_lease:
            continue
        se = gg_sale[raw_key]
        le = gg_lease[raw_key]
        metro_out.append({
            'name': display,
            'kind': 'city',
            'saleWeek': round(se['weeks'][-1], 2),
            'salePrev': round(se['weeks'][-2], 2),
            'sale4w': compound_pct(se['weeks'][-4:]),
            'saleYtd': se['ytd'],
            'leaseYtd': le['ytd'],
            'leaseWeek': round(le['weeks'][-1], 2),
            'lease4w': compound_pct(le['weeks'][-4:]),
            'weeks': [round(x, 2) for x in se['weeks']],
        })
    return tiers_out, metro_out


def parse_khmi_bundle(bundle: dict) -> dict[str, dict[str, float]]:
    """Extract {metric_key: {period: float_value}} for Seoul and national macro series."""
    out: dict[str, dict[str, float]] = {}
    for m in bundle.get('metrics', []):
        scope = m.get('scope')
        if scope not in ('sido', 'nation'):
            continue
        var = m.get('var', '')
        col = m.get('column') or ''
        periods = m.get('periods') or []
        series_map = m.get('series') or {}
        if scope == 'sido':
            vals = series_map.get('서울')
        else:
            vals = series_map.get('전국')
            if vals is None:
                seoul_key = next((k for k in series_map if '서울' in k), None)
                vals = series_map.get(seoul_key) if seoul_key else None
        if not vals or len(vals) != len(periods):
            continue
        key = var
        if var == 'V006':
            if '_월세' in col or ('월세' in col and '전월세_' not in col and '전체' not in col):
                key = 'V006_wolse'
            elif '_전세' in col:
                key = 'V006_jeonse'
            elif '_전체' in col or '전체' in col:
                key = 'V006_total'
        points = {p: float(v) for p, v in zip(periods, vals) if v is not None and re.fullmatch(r'\d{4}-\d{2}', p)}
        if points:
            out[key] = points
    for req in ('V002', 'V026', 'V003', 'V007', 'V031', 'V032', 'V037', 'V043', 'V056', 'V061'):
        if req not in out:
            raise ValueError(f'KHMI bundle missing required indicator {req}')
    return out


def _month_index(ym: str) -> int:
    return int(ym[:4]) * 12 + int(ym[5:7])


def apply_khmi_updates(data: dict, series: dict[str, dict[str, float]], reb_comments: dict) -> None:
    housing = data['housing']

    # 1. Update housing.ratio.rows consecutively (preserving checkedDashboard consecutive-month rule)
    ratio_rows = housing['ratio']['rows']
    last_ym = ratio_rows[-1][0]
    for ym, val in sorted(series['V003'].items()):
        if _month_index(ym) == _month_index(last_ym) + 1:
            ratio_rows.append([ym, round(val, 2)])
            last_ym = ym
        elif ym == last_ym:
            ratio_rows[-1][1] = round(val, 2)
    if len(ratio_rows) > 18:
        housing['ratio']['rows'] = ratio_rows[-18:]

    # 2. Update housing.loans if ECOS V056 has a newer month
    v056 = sorted(series['V056'].items())
    if len(v056) >= 2 and v056[-1][0] >= housing['loans']['month']:
        cur_m, cur_r = v056[-1]
        _, prev_r = v056[-2]
        if cur_m > housing['loans']['month']:
            housing['loans'] = {
                'month': cur_m,
                'rate': round(cur_r, 2),
                'change': round(cur_r - prev_r, 2),
                'sources': [
                    ['한국은행 ECOS', 'https://ecos.bok.or.kr/'],
                    ['KHMI 금융지표', 'https://www.khmi.kr/dashboard'],
                ],
            }

    # 3. Build aligned 24-month macro timeline (interest rate x transaction volume x sale/lease index)
    months = sorted(series['V002'].keys() & series['V026'].keys())[-24:]
    if len(months) < 12 or _month_index(months[-1]) - _month_index(months[0]) != len(months) - 1:
        raise ValueError('Insufficient consecutive price and lease months')
    existing = housing.get('analytics', {}).get('macro', {}).get('rows', [])
    if existing and months[-1] < existing[-1]['month']:
        raise ValueError('Older monthly housing snapshot')
    v050 = series.get('V050', {})
    v050_sorted = sorted(v050.keys())
    loan_deltas: dict[str, float] = {}
    for i in range(1, len(v050_sorted)):
        m_cur, m_prev = v050_sorted[i], v050_sorted[i - 1]
        if _month_index(m_cur) - _month_index(m_prev) == 1:
            loan_deltas[m_cur] = round(v050[m_cur] - v050[m_prev], 1)

    macro_rows = []
    for ym in months:
        w_cnt = series.get('V006_wolse', {}).get(ym)
        t_cnt = series.get('V006_total', {}).get(ym)
        wolse_pct = round(w_cnt / t_cnt * 100.0, 1) if (w_cnt is not None and t_cnt and t_cnt > 0) else None
        deals = series['V007'].get(ym)
        macro_rows.append({
            'month': ym,
            'saleIdx': round(series['V002'][ym], 2),
            'leaseIdx': round(series['V026'][ym], 2),
            'deals': int(round(deals)) if deals is not None else None,
            'mortgageRate': round(series['V056'][ym], 2) if ym in series['V056'] else None,
            'jeonseLoanRate': round(series['V057'][ym], 2) if ym in series.get('V057', {}) else None,
            'baseRate': round(series['V043'][ym], 2) if ym in series['V043'] else None,
            'loanDeltaBln': loan_deltas.get(ym),
            'wolseShare': wolse_pct,
            'jeonseRatio': round(series['V003'][ym], 2) if ym in series['V003'] else None,
        })

    deal_pts = [(r['month'], r['deals']) for r in macro_rows if r['deals'] is not None]
    rate_pts = [(r['month'], r['mortgageRate']) for r in macro_rows if r['mortgageRate'] is not None]
    recent_deals = deal_pts[-12:] if len(deal_pts) >= 12 else deal_pts
    recent_rates = rate_pts[-12:] if len(rate_pts) >= 12 else rate_pts
    peak_deal_m, peak_deal_v = max(recent_deals, key=lambda x: x[1])
    last_deal_m, last_deal_v = deal_pts[-1]
    low_rate_m, low_rate_v = min(recent_rates, key=lambda x: x[1])
    last_rate_m, last_rate_v = rate_pts[-1]

    # 4. Build 4 official agency sentiment & supply-demand gauges
    def latest_gauge(var_key: str) -> tuple[str, float, float, list[float]]:
        pts = sorted(series[var_key].items())
        ym, cur = pts[-1]
        prev = pts[-2][1] if len(pts) >= 2 else cur
        spark = [round(v, 1) for _, v in pts[-6:]]
        return ym, round(cur, 1), round(cur - prev, 1), spark

    csi_m, csi_v, csi_d, csi_sp = latest_gauge('V061')
    sent_m, sent_v, sent_d, sent_sp = latest_gauge('V037')
    sbal_m, sbal_v, sbal_d, sbal_sp = latest_gauge('V031')
    lbal_m, lbal_v, lbal_d, lbal_sp = latest_gauge('V032')

    wolse_pts = [
        (r['month'], r['wolseShare'])
        for r in macro_rows
        if r['wolseShare'] is not None
    ]
    if len(wolse_pts) < 2 or any(not 0 <= v <= 100 for _, v in wolse_pts):
        raise ValueError('Incomplete monthly rent shares')
    w_m, w_v = wolse_pts[-1]
    w_d = round(w_v - wolse_pts[-2][1], 1) if len(wolse_pts) >= 2 else 0.0
    conv_pts = sorted(series.get('V004', {}).items())
    conv_m, conv_v = (conv_pts[-1][0], round(conv_pts[-1][1], 2)) if conv_pts else ('', 0.0)

    w_bal = housing['weekly']['balance']
    gauges = [
        {
            'id': 'bok-csi',
            'agency': '한국은행 ECOS',
            'title': '서울 주택가격전망CSI',
            'period': csi_m,
            'value': csi_v,
            'unit': '',
            'delta': csi_d,
            'baseline': 100,
            'rule': '100 초과 시 1년 뒤 집값 상승 전망 우세',
            'spark': csi_sp,
            'url': 'https://ecos.bok.or.kr/',
        },
        {
            'id': 'krihs-sentiment',
            'agency': '국토연구원 · R-ONE',
            'title': '서울 주택시장 소비심리지수',
            'period': sent_m,
            'value': sent_v,
            'unit': '',
            'delta': sent_d,
            'baseline': 115,
            'rule': '115 이상 상승국면 · 95~115 보합 · 95 미만 하강',
            'spark': sent_sp,
            'url': 'https://www.reb.or.kr/r-one/',
        },
        {
            'id': 'reb-supply-demand',
            'agency': '한국부동산원',
            'title': '서울 매매 · 전세 수급지수',
            'period': housing['weekly'].get('balanceDate', housing['weekly']['date']),
            'comparable': housing['weekly'].get('balanceComparable', True),
            'value': round(w_bal[0], 1),
            'subValue': round(w_bal[2], 1),
            'unit': '',
            'delta': round(w_bal[1], 2),
            'subDelta': round(w_bal[3], 2),
            'monthlySale': [sbal_m, sbal_v, sbal_d],
            'monthlyLease': [lbal_m, lbal_v, lbal_d],
            'baseline': 100,
            'rule': '100 초과 시 매수·전세수요 우위, 100 미만 공급 우위',
            'spark': sbal_sp,
            'url': 'https://www.reb.or.kr/r-one/',
        },
        {
            'id': 'molit-wolse',
            'agency': '국토교통부 실거래 · R-ONE',
            'title': '서울 아파트 월세 비중',
            'period': w_m,
            'value': w_v,
            'unit': '%',
            'delta': w_d,
            'conversionRate': [conv_m, conv_v],
            'baseline': 50,
            'rule': f'전월세 신고 중 월세(보증부 포함) 비율 · 전환율 {conv_v:.2f}%({conv_m})',
            'spark': [v for _, v in wolse_pts[-6:]],
            'url': 'https://rt.molit.go.kr/',
        },
    ]

    # Supply pipeline (trailing 12 months sum vs prior 12 months)
    pipeline = {}
    for code, key_name in (('V021', 'permits'), ('V022', 'starts'), ('V023', 'completions')):
        pts = sorted(series.get(code, {}).items())
        if len(pts) >= 24:
            last12 = int(round(sum(v for _, v in pts[-12:])))
            prev12 = int(round(sum(v for _, v in pts[-24:-12])))
            yoy = round((last12 / prev12 - 1.0) * 100.0, 1) if prev12 > 0 else 0.0
            pipeline[key_name] = {
                'through': pts[-1][0],
                'last12m': last12,
                'prev12m': prev12,
                'yoyPct': yoy,
            }

    analytics = housing.setdefault('analytics', {})
    analytics['macro'] = {
        'rows': macro_rows,
        'summary': {
            'peakDeals': [peak_deal_m, peak_deal_v],
            'latestDeals': [last_deal_m, last_deal_v],
            'dealsDropPct': round((last_deal_v / peak_deal_v - 1.0) * 100.0, 1) if peak_deal_v else 0.0,
            'lowRate': [low_rate_m, low_rate_v],
            'latestRate': [last_rate_m, last_rate_v],
            'rateRisePp': round(last_rate_v - low_rate_v, 2),
            'latestBaseRate': [sorted(series['V043'].keys())[-1], round(series['V043'][sorted(series['V043'].keys())[-1]], 2)],
            'latestWolse': [w_m, w_v, int(round(series['V006_wolse'][w_m])), int(round(series['V006_total'][w_m]))],
        },
        'sources': [
            ['한국부동산원 R-ONE', 'https://www.reb.or.kr/r-one/'],
            ['한국은행 ECOS', 'https://ecos.bok.or.kr/'],
            ['국토교통부 실거래가', 'https://rt.molit.go.kr/'],
            ['KHMI 공공지표 API', 'https://www.khmi.kr/dashboard'],
        ],
    }
    analytics['sentiment'] = {
        'gauges': gauges,
        'rebCommentary': reb_comments,
        'supplyPipeline': pipeline,
        'sources': [
            ['한국은행 소비자동향조사', 'https://ecos.bok.or.kr/'],
            ['국토연구원 · R-ONE', 'https://www.reb.or.kr/r-one/'],
            ['국토교통부 주택건설실적', 'https://kosis.kr/'],
        ],
    }


def _parse_korean_manwon(text: str) -> int:
    clean = text.replace(',', '').replace(' ', '')
    eok_m = re.search(r'(\d+)억', clean)
    man_m = re.search(r'(?:억|^)(\d+)만?원', clean)
    total = 0
    if eok_m:
        total += int(eok_m[1]) * 10000
    if man_m:
        total += int(man_m[1])
    if total <= 0:
        raise ValueError(f'Cannot parse price: {text}')
    return total


def parse_k9gle_seoul_html(html: str, kind: str) -> dict:
    """Parse apt.k9gle.com /new-high/서울 or /drop/서울 SSR HTML."""
    if kind not in ('high', 'drop'):
        raise ValueError('Unknown transaction comparison')
    # Match the published period and metric, independent of CSS classes and emphasis tags.
    metric = r'신고가' if kind == 'high' else r'하락\s*거래'
    visible = re.sub(r'<(?:script|style)\b[^>]*>.*?</(?:script|style)>', '', html, flags=re.I | re.S)
    visible = ' '.join(unescape(re.sub(r'<[^>]+>', ' ', visible)).split())
    month = r'\d{4}년\s*(?:0?[1-9]|1[0-2])월'
    matches = set(re.findall(
        rf'({month}(?:\s*[~∼]\s*{month})?)\s*서울특별시\s*아파트\s*{metric}(?:는|은)?\s*([\d,]+)\s*건',
        visible,
    ))
    if len(matches) != 1:
        raise ValueError(f'k9gle {kind} summary missing or ambiguous')
    period, count = matches.pop()
    period = re.sub(r'\s*[~∼]\s*', '~', period)
    total_count = int(count.replace(',', ''))

    by_gu: dict[str, int] = {}
    for anchor in re.findall(r'<a\b[^>]*>(.*?)</a>', html, re.I | re.S):
        label = unescape(re.sub(r'<[^>]+>', ' ', anchor)).strip()
        pair = re.fullmatch(r'([가-힣]+구)\s*([\d,]+)\s*건', label)
        if pair and pair[1] in SEOUL_GUS:
            by_gu[pair[1]] = int(pair[2].replace(',', ''))

    html = re.sub(r'>\s+<', '><', html)
    row_re = re.compile(
        r'<tr><td>(\d{4}\.\d{2}\.\d{2})</td>'
        r'<td><a href="(/apt/[^"]+)">([^<]+)</a><small>서울\s+([^<]+)</small></td>'
        r'<td>([\d.]+)㎡\([^)]*\)\s*·\s*(-?\d+)층</td>'
        r'<td[^>]*>([^<]+)</td>'
        r'<td[^>]*><b>([^<]+)</b>.*?</td>'
        r'<td[^>]*>[▲▼+-]?([\d.]+)%</td></tr>',
        re.S,
    )
    deals = []
    seen_apts: set[str] = set()
    all_parsed = []
    for m in row_re.finditer(html):
        d_iso = m[1].replace('.', '-')
        apt_url = 'https://apt.k9gle.com' + unescape(m[2])
        apt_name = unescape(m[3]).strip()
        gu_dong = ' '.join(unescape(m[4]).split())
        area = round(float(m[5]), 2)
        floor = int(m[6])
        prior_p = _parse_korean_manwon(unescape(m[7]))
        cur_p = _parse_korean_manwon(unescape(m[8]))
        pct = round(float(m[9]) * (-1 if kind == 'drop' else 1), 1)
        all_parsed.append((d_iso, gu_dong, apt_name, area, floor, prior_p, cur_p, pct, apt_url))

    if total_count and not all_parsed:
        raise ValueError(f'No matching {kind} transaction rows')
    # Prefer representative family-sized apartments (>= 50m2), deduplicated by complex name
    for min_area in (50.0, 0.0):
        for item in all_parsed:
            if len(deals) >= 6:
                break
            key = f'{item[1]}|{item[2]}'
            if item[3] >= min_area and key not in seen_apts:
                seen_apts.add(key)
                deals.append(list(item))
        if len(deals) >= 6:
            break

    return {
        'period': period,
        'count': total_count,
        'byGu': by_gu,
        'deals': deals,
    }


def compute_town_recovery(towns_raw: dict) -> list[dict]:
    """Compare recent median to the peak of available examples, not all local deals."""
    out = []
    for t in towns_raw.get('towns', []):
        sales = t.get('sales') or []
        # Focus on standard 59~135m2 apartments when >= 4 exist, otherwise all sales
        core = [r for r in sales if 55.0 <= float(r[2]) <= 140.0]
        pool = core if len(core) >= 4 else sales
        if len(pool) < 3:
            continue
        # Normalize to per-84m2 equivalent price (manwon) so different areas within the band don't distort
        per84 = [float(r[4]) * (84.0 / float(r[2])) for r in pool]
        peak_84 = max(per84)
        recent_slice = per84[:3]
        recent_med_84 = sorted(recent_slice)[len(recent_slice) // 2]
        recovery = round(recent_med_84 / peak_84 * 100.0, 1) if peak_84 > 0 else 100.0
        band84 = t.get('bands', [None, None])[1]
        out.append({
            'name': t['name'],
            'gu': t['gu'],
            'median84': band84[0] if band84 else None,
            'jeonse84': band84[2] if band84 else None,
            'deals12m': t['all'][1],
            'sampleCount': len(pool),
            'asOf': towns_raw.get('asOf'),
            'latestDate': sales[0][0],
            'latestApt': sales[0][1],
            'latestPrice': sales[0][4],
            'latestArea': round(float(sales[0][2]), 1),
            'recoveryPct': min(100.0, recovery),
            'url': t['sources'][1],
        })
    return out


def fetch_reb_weekly() -> tuple[dict, str]:
    """Read the official weekly report without changing any dashboard data."""
    # 1. REB Official Weekly PDF
    list_html = fetch_bytes(REB_LIST_URL).decode('utf-8', 'replace')
    ntt_sn, survey_date = parse_reb_list_html(list_html)
    detail_url = REB_INFO_URL + ntt_sn
    detail_html = fetch_bytes(detail_url, REB_LIST_URL).decode('utf-8', 'replace')
    file_key, reg_date = parse_reb_detail_html(detail_html)

    doc_res = json.loads(
        fetch_bytes(REB_DOCVIEW_POST, detail_url, f'fileKey={file_key}'.encode()).decode('utf-8', 'replace')
    )
    doc_id = doc_res.get('docViewId')
    if not doc_id or not re.fullmatch(r'[A-Za-z0-9_-]+', str(doc_id)):
        raise ValueError(f'Unexpected REB docView response: {doc_res}')
    pdf_bytes = fetch_bytes(REB_DOCVIEW_GET + str(doc_id), detail_url)
    if not pdf_bytes.startswith(b'%PDF-'):
        raise ValueError('REB StreamDocs did not return a PDF')
    pdf_text = subprocess.run(
        ['pdftotext', '-layout', '-f', '1', '-l', '20', '-', '-'],
        input=pdf_bytes,
        capture_output=True,
        timeout=25,
        check=True,
    ).stdout.decode('utf-8', 'replace')

    reb = parse_reb_weekly_pdf(pdf_text, survey_date)
    if reg_date and reg_date > reb['released']:
        reb['released'] = reg_date

    return reb, detail_url


def sync_housing(check_only: bool = False) -> bool:
    data = json.loads(MARKETS_FILE.read_text(encoding='utf-8'))
    before = json.dumps(data, ensure_ascii=False, sort_keys=True)

    reb, detail_url = fetch_reb_weekly()
    survey_date = reb['surveyDate']
    old_weekly = data['housing']['weekly']
    old_date = old_weekly['date']
    if survey_date < max(old_date, data['seoul']['date']) or survey_date > dt.datetime.now(KST).date().isoformat():
        raise ValueError('Unexpected weekly release date, keeping the verified dashboard')
    city_tuple = build_eight_tuple(reb['sido']['sale']['서울'], reb['sido']['lease']['서울'], survey_date)
    gu_tuples = {}
    seoul_districts_rate = {}
    for g in SEOUL_GUS:
        gt = build_eight_tuple(
            reb['metro']['sale']['seoul_gu'][g],
            reb['metro']['lease']['seoul_gu'][g],
            survey_date,
        )
        gu_tuples[g] = gt
        seoul_districts_rate[g] = gt[0]

    headline, brief = build_seoul_headline_and_brief(reb)
    data['seoul'] = {
        'date': survey_date,
        'released': reb['released'],
        'rate': city_tuple[0],
        'previous': city_tuple[1],
        'districts': seoul_districts_rate,
        'headline': headline,
        'brief': brief,
        'sources': [
            ['한국부동산원 보도자료', detail_url],
            ['한국부동산원 R-ONE', 'https://www.reb.or.kr/r-one/'],
        ],
    }

    balance = list(old_weekly['balance'])
    balance_date = old_weekly.get('balanceDate', old_date)
    balance_comparable = old_weekly.get('balanceComparable', True)
    try:
        rt_html = fetch_bytes(RETICKER_SEOUL_URL).decode('utf-8', 'replace')
        parsed_bal = parse_reticker_weekly_balance(rt_html, survey_date)
        if parsed_bal:
            s_bal, l_bal = parsed_bal
            gap = (dt.date.fromisoformat(survey_date) - dt.date.fromisoformat(balance_date)).days
            if gap == 0:
                # Corrections must keep the previous week's reference point.
                base_sale, base_lease = balance[0] - balance[1], balance[2] - balance[3]
            else:
                base_sale, base_lease = balance[0], balance[2]
                balance_comparable = gap == 7
            balance = [s_bal, round(s_bal - base_sale, 2), l_bal, round(l_bal - base_lease, 2)]
            balance_date = survey_date
    except (OSError, ValueError) as exc:
        print('Weekly balance secondary feed skipped:', type(exc).__name__, str(exc)[:80])

    data['housing']['weekly'] = {
        'date': survey_date,
        'city': city_tuple,
        'districts': gu_tuples,
        'balance': balance,
        'balanceDate': balance_date,
        'balanceComparable': balance_comparable,
        'cumulativePeriod': 'ytd',
        'sources': [
            ['한국부동산원 보도자료', detail_url],
            ['한국부동산원 R-ONE', 'https://www.reb.or.kr/r-one/'],
            ['수급지수 대조', 'https://realestateticker.kr/kr/11?ty=SH'],
        ],
    }

    tiers_out, metro_out = build_tier_and_metro_analytics(reb)
    analytics = data['housing'].setdefault('analytics', {})
    analytics['asOf'] = survey_date
    analytics['released'] = reb['released']
    analytics['weekLabels'] = reb['weekLabels']
    analytics['tiers'] = tiers_out
    analytics['metro'] = metro_out

    # 2. KHMI Official R-ONE / ECOS / MOLIT / KOSIS Bundle
    try:
        khmi_raw = json.loads(fetch_bytes(KHMI_BUNDLE_URL).decode('utf-8', 'replace'))
        khmi_series = parse_khmi_bundle(khmi_raw)
        candidate = json.loads(json.dumps(data))
        apply_khmi_updates(candidate, khmi_series, reb['comments'])
        data = candidate
        analytics = data['housing']['analytics']
    except (OSError, ValueError, KeyError, IndexError, TypeError, ArithmeticError) as exc:
        if check_only or not analytics.get('macro') or not analytics.get('sentiment'):
            raise
        analytics['sentiment']['rebCommentary'] = reb['comments']
        print('::warning::Keeping previous monthly housing indicators:', type(exc).__name__)

    # 3. MOLIT Real-Transaction Record-High vs Drop Radar (apt.k9gle.com + neighborhoods.json)
    try:
        high_html = fetch_bytes(K9GLE_HIGH_URL).decode('utf-8', 'replace')
        drop_html = fetch_bytes(K9GLE_DROP_URL).decode('utf-8', 'replace')
        high_info = parse_k9gle_seoul_html(high_html, 'high')
        drop_info = parse_k9gle_seoul_html(drop_html, 'drop')
        total_hd = high_info['count'] + drop_info['count']
        if high_info['period'] != drop_info['period'] or not total_hd:
            raise ValueError('Incompatible deal windows')
        for report in (high_info, drop_info):
            if sum(report['byGu'].values()) != report['count']:
                raise ValueError('District counts do not match Seoul total')
        gu_radar = {}
        for g in SEOUL_GUS:
            hc = high_info['byGu'].get(g, 0)
            dc = drop_info['byGu'].get(g, 0)
            gu_radar[g] = [hc, dc, round(hc / (hc + dc) * 100.0, 1) if (hc + dc) > 0 else 50.0]
        town_rec = []
        if TOWNS_FILE.exists():
            town_rec = compute_town_recovery(json.loads(TOWNS_FILE.read_text(encoding='utf-8')))
        analytics['radar'] = {
            'period': high_info['period'],
            'newHighCount': high_info['count'],
            'dropCount': drop_info['count'],
            'highSharePct': round(high_info['count'] / total_hd * 100.0, 1) if total_hd > 0 else 50.0,
            'byDistrict': gu_radar,
            'highDeals': high_info['deals'],
            'dropDeals': drop_info['deals'],
            'townRecovery': town_rec,
            'sources': [
                ['국토교통부 실거래가', 'https://rt.molit.go.kr/'],
                ['서울 신고가 집계', K9GLE_HIGH_URL],
                ['서울 하락거래 집계', K9GLE_DROP_URL],
            ],
        }
    except (OSError, ValueError, KeyError, TypeError, IndexError, ArithmeticError) as exc:
        print('Real-deal radar feed skipped:', type(exc).__name__, str(exc)[:80])
    else:
        print('Verified Seoul transaction counts:', high_info['count'], drop_info['count'])

    after = json.dumps(data, ensure_ascii=False, sort_keys=True)
    changed = after != before
    print(
        f'Housing sync verified: REB={survey_date} (released {reb["released"]}), '
        f'Seoul={data["seoul"]["rate"]:+.2f}%, changed={changed}'
    )
    if changed and not check_only:
        staging = MARKETS_FILE.with_suffix('.housing.tmp')
        staging.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        staging.replace(MARKETS_FILE)
    return changed


if __name__ == '__main__':
    try:
        sync_housing(check_only='--check' in sys.argv)
    except (OSError, ValueError, KeyError, IndexError, TypeError, ArithmeticError, subprocess.SubprocessError) as exc:
        if '--check' in sys.argv or os.environ.get('GITHUB_WORKFLOW') != 'Verify market closes':
            raise
        # Publish independently validated closes before the workflow flags the failed feed.
        with Path('.market-pending').open('a') as marker:
            marker.write('\nSeoul housing')
        print('::warning::Keeping the previous housing snapshot:', type(exc).__name__, str(exc)[:100])
