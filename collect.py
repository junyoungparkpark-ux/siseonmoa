"""Collect public GDELT title/link metadata only. Standard library, no user inputs."""
import datetime as dt
from collections import Counter, defaultdict, deque
import html
import io
import json
import os
import re
import time
import urllib.request
import urllib.error
import unicodedata
import sys
import email.utils
import xml.etree.ElementTree as ET
import urllib.parse
import zipfile
from pathlib import Path

DOMAINS = ["khan.co.kr","sbs.co.kr","donga.com","yna.co.kr","ohmynews.com","hani.co.kr","imbc.com","jtbc.co.kr","kbs.co.kr","chosun.com","joongang.co.kr","tvchosun.com","ichannela.com","ytn.co.kr","newsis.com","news1.kr"]
MORE_PATHS = {
    "biz.chosun.com": "^biz\\.chosun\\.com/(?:policy|stock|real_estate|real-estate|industry|international|it-science|finance|distribution|auto|economy|business)/[a-zA-Z0-9_/-]*\\d{4}/\\d{2}/\\d{2}/[A-Z0-9]{18,32}/?$",
    "mk.co.kr": "^(?:(?:www|m)\\.)?mk\\.co\\.kr/news/(?:politics|economy|business|stock|realestate|world|it|society|education|health|science|environment)/\\d{6,}/?$",
    "hankyung.com": "^(?:(?:www|m)\\.)?hankyung\\.com/article/\\d{8}[a-z0-9]{4,}/?$",
    "sedaily.com": "^(?:(?:www|m)\\.)?sedaily\\.com/(?:NewsView(?:Amp)?|article)/[a-z0-9]{7,}/?$",
    "hankookilbo.com": "^(?:(?:www|m)\\.)?hankookilbo\\.com/news/(?:read|article)/[a-z0-9]{8,}/?$",
    "seoul.co.kr": "^(?:(?:www|m)\\.)?seoul\\.co\\.kr/news/(?:politics|economy|international|plan|society|education|health|science|environment)/[a-z0-9_/-]*\\d{4}/\\d{2}/\\d{2}/\\d{8,}/?$",
    "pressian.com": "^(?:(?:www|m)\\.)?pressian\\.com/pages/articles/\\d{12,}/?$",
    "nocutnews.co.kr": "^(?:(?:www|m)\\.)?nocutnews\\.co\\.kr/news/\\d{6,}/?$",
    "segye.com": "^(?:(?:www|m|web)\\.)?segye\\.com/newsView/\\d{10,}/?$",
    "munhwa.com": "^(?:(?:www|m)\\.)?munhwa\\.com/article/\\d{6,}/?$",
    "kmib.co.kr": "^(?:(?:www|m|news)\\.)?kmib\\.co\\.kr/article/(?:\\d{6,}/?$|view\\.asp\\?.*?arcid=\\d+)",
    "edaily.co.kr": "^(?:(?:www|m)\\.)?edaily\\.co\\.kr/(?:News/Read|news/read)\\?.*?newsId=\\d+",
    "mt.co.kr": "^(?:(?:www|m)\\.)?mt\\.co\\.kr/(?:politics|economy|industry|world|finance|stock|real_estate|policy|market|society|education|health|science|environment|tech)/\\d{4}/\\d{2}/\\d{2}/\\d{10,}/?$",
    "yonhapnewstv.co.kr": "^(?:www\\.)?yonhapnewstv\\.co\\.kr/news/[A-Z]{2,}\\d{8,}[A-Z0-9]*/?$",
    "fnnews.com": "^(?:(?:www|m)\\.)?fnnews\\.com/news/\\d{12,}/?$",
    "asiae.co.kr": "^(?:(?:www|view|m)\\.)?asiae\\.co\\.kr/article/\\d{12,}/?$",
    "heraldcorp.com": "^biz\\.heraldcorp\\.com/article/\\d{6,}/?$",
    "mbn.co.kr": "^(?:(?:www|m)\\.)?mbn\\.co\\.kr/news/(?:politics|economy|world|stock|society|education|health|science|environment|it)/\\d{6,}/?$"
}
DOMAINS += list(MORE_PATHS)
EXTRA_ARTICLE = re.compile("|".join(MORE_PATHS.values()), re.I)
counts = Counter()
kbs_counts = Counter()
candidates = Counter()
rejected = defaultdict(Counter)
run_errors = []
# Keep only article paths supported by the site. Recheck in the browser.
ARTICLE = re.compile("^(?:www\\.|m\\.)?hani\\.co\\.kr/arti/(?:politics|economy|international|society|area|education|health|science|environment)/[^/]+/\\d+\\.html|^imnews\\.imbc\\.com/(?:news|replay)/\\d{4}/[^/]+/article/\\d+_\\d+\\.html|^news\\.jtbc\\.co\\.kr/article/NB\\d+|^news\\.kbs\\.co\\.kr/news/(?:pc/|mobile/)?view/view\\.do\\?.*?ncd=\\d+|^(?:www\\.)?chosun\\.com/(?:politics|economy|international|national|education|health|science|environment|tech)/[a-zA-Z0-9_/-]*\\d{4}/\\d{2}/\\d{2}/[A-Z0-9]+/?|^(?:www\\.|m\\.)?joongang\\.co\\.kr/article/\\d+|^news\\.tvchosun\\.com/site/data/html_dir/\\d{4}/\\d{2}/\\d{2}/\\d+\\.html|^(?:www\\.)?ichannela\\.com/news/detail/(?:amp/)?\\d+\\.do|^(?:www\\.|m\\.)?ytn\\.co\\.kr/_ln/\\d{4}_\\d+|^(?:(?:www|mobile|m|nwww)\\.)?newsis\\.com/view/(?:\\?id=)?NISX\\d+_\\d+|^(?:www\\.|m\\.)?news1\\.kr/(?:politics|economy|finance|realestate|world|industry|local|it-science|society|education|health|science|environment)/[^/]+/\\d+|^(?:www\\.|m\\.)?khan\\.co\\.kr/(?:article/|[^?]+/article/)\\d+|^news\\.sbs\\.co\\.kr/news/endPage\\.do\\?.*?news_id=N\\d+|^(?:www\\.|m\\.)?donga\\.com/(?:[a-z]+/)?news/.*?article/.+|^(?:www\\.|m\\.)?yna\\.co\\.kr/view/[A-Z]+\\d+|^(?:www\\.|m\\.)?ohmynews\\.com/NWS_Web/(?:View/at_pg|Mobile/at_pg)\\.aspx\\?.*?CNTN_CD=A\\d+", re.I)
CORE_DOMAINS = frozenset({
    "chosun.com", "joongang.co.kr", "donga.com", "hani.co.kr", "khan.co.kr", "hankookilbo.com", "kmib.co.kr",
    "kbs.co.kr", "imbc.com", "sbs.co.kr", "jtbc.co.kr", "ytn.co.kr", "tvchosun.com", "ichannela.com",
    "yna.co.kr",
})
EXCLUDE = re.compile("연예|드라마|프로야구|축구|월드컵|KBO|올림픽|야구|스포츠|감독상|가수 |팬미팅|개봉|음원|[가-힣]배우 |예능|로또|날씨|[부인]고\\]|인사\\]|오피니언|사설\\]|칼럼\\]", re.I)
TOPIC = re.compile("국방|전작권|군사|안보|합참|북한|김정은|조선인민군|한미동맹|방위비|미사일|비핵화|징병|병무청|휴전|계엄군|해군|육군|공군|한미연합|군축|전쟁|핵실험|방산|외교|정상회의|정상회담|양자회담|대사관|국빈|외무|한미일|한중일|한일관계|국제정세|안보리|주한미|유엔|유럽연합|G20|G7|NATO|APEC|아세안|순방|국교|중동 정세|우크라이나|금리|주식|금 매입|물가|부동산|금융|증시|주가|경제|은행|코스피|코스닥|환율|원화|예산|추경|재정|세제|세금|관세|수출|수입액|무역|가계부채|고용률|실업률|주택|아파트|전세|월세|대출|산업|기업|반도체|채권|증권|투자|GDP|소비자|물가지수|최저임금|유가 |경기침체|통화정책|연준|공정위|기재부|한은|국채|재경부|금감원|배당금|세수|코인|경상수지|자영업|생산지수|제조업|국회|행안장관|임명|청문보고서|대통령|임명안|여당|야당|여야|국민의힘|국힘|민주당|개혁신당|조국혁신당|정당법|총선|대선|지방선거|선관위|탄핵|청문|개헌|법안|의원|당대표|원내대표|장관|총리|청와대|헌재|헌법재판|국정|국무회의|본회의|의결|국감|특검|공천|지지율|국정조사|대법원장|선거법|비상계엄|시행령|거부권|필리버스터|여소야대|정책위|세액공제|집값|자산운용|연말정산|세법|정년 연장|금값|양도세")
SECTION = re.compile("/(?:politics|political|econo|economy|business|finance|realestate|industry|diplomacy|defense|national-defense|northkorea|north-korea)/", re.I)
MORE = re.compile("감사원|청탁금지법|정무위|법사위|기재위|국방위|행안위|정개특위|국무위원|대법관|교섭단체|시정연설|원내지도부|지자체장|특별법|법률안|청문회|당정협의|지방의회|정년\\s*\\d+세|근로소득|평균소득|순자산|맞벌이|가구소득|가계소득|자산격차|고용보험|노동시장|고용동향|고용지표|취업자|청년고용|산업재해|중대재해|노사협상|임금협상|분양가|토허구역|토지거래허가|재건축|재개발|정비사업|공시가격|매매가|공급망|실적발표|영업이익|매출액|수주액|인수합병|기업공개|시가총액|나스닥|뉴욕증시|원달러|원·달러|기준금리|국제유가|원유가|무역수지|소비심리|물가지표|소득세|법인세|상속세|국민연금|정상\\s*간|정상통화|회담|다자회의|국제회의|국제기구|재외동포|인도·태평양|국제협력|통상협상|반정부 시위|국교정상화|외신기자회견|대사급|공동성명|다자안보|방위사업청|방위산업|군용|군부대|국방부|주한미군|핵시설|핵연료|핵잠|핵탄두|핵물질|군사훈련|연합훈련|대북|남북관계|남북회담|통일부|접경지역|예비군|병역|군단장|참모총장|파병|순환배치|무력충돌|정전협정|휴전협정")
EXTRA_TOPIC = re.compile("복지|저출생|저출산|고령화|인구감소|인구절벽|신혼부부|출생아|연금개혁|국민연금|기초연금|최저임금|정년\\s*(?:연장|\\d+세)|노동|노사|노조|파업|근로시간|근로기준|임금협상|고용보험|고용노동부|산업재해|중대재해|산재|안전·보건|장애인|사회보장|기초생활|돌봄|아동학대|학교폭력|가정폭력|성폭력|범죄|재판|법원|검찰|경찰|구속|기소|수사|재난|교통사고|화재|이민|난민|차별|주거복지|사회갈등|교육부|교육청|교육정책|교권|교사|학생|교원|교수\\s*채용|대학입시|대입|입시|수능|수험생|사교육|등록금|대학\\s*정원|의대\\s*(?:정원|증원|입시)|의과대학\\s*정원|유보통합|고교학점제|초등학교|중학교|고등학교|특수교육|교육과정|학폭|의료|보건복지부|보건정책|공중보건|건강보험|건보료|의대\\s*(?:정원|증원)|의사\\s*(?:인력|정원|파업)|전공의|간호사|응급실|응급의료|의료기관|병원|환자|감염병|질병관리청|백신|치료제|신약|제약|의약품|한의약|한의사|정신건강|필수의료|공공의대|의료비|인공지능|\\bAI\\b|생성형|반도체|과학기술|양자컴퓨터|우주항공|우주청|발사체|인공위성|로봇|데이터센터|사이버보안|정보보호|기후변화|기후위기|탄소중립|온실가스|탄소배출|미세먼지|환경부|기후부|기후에너지|재생에너지|신재생|태양광|풍력|원자력|원전|전력망|전기요금|에너지정책|배터리|이차전지|과학연구|연구개발|녹조|생물다양성|플라스틱|폐기물|미국 대선|해외 선거|유럽 의회|국제사회|외신|해외 정상", re.I)
EXTRA_SECTION = re.compile("/(?:society|social|national|area|local|labor|welfare|law|justice|education|edu|school|health|healthcare|medical|medicine|bio|science|technology|tech|it|it-science|environment|energy|climate|digital|international|world|global)/", re.I)
NOW = dt.datetime.now(dt.timezone.utc)
STAMP = "%Y%m%dT%H%M%SZ"
cutoff = (NOW - dt.timedelta(hours=48)).strftime(STAMP)
path = Path("news.json")
rows = {}
editorials = {}
current = set()
started = time.monotonic()
previous = json.loads(path.read_text()) if path.exists() else {}
completed = {s for s in previous.get("intervals", []) if cutoff <= s <= NOW.strftime(STAMP)}
if previous.get("schema") != 5:
    completed.clear()
old_count = len(completed)
prior_monitor = previous.get('monitor', {})
audit_slots = {k:v for k,v in prior_monitor.get("gkgAuditSlots",{}).items() if cutoff <= k <= NOW.strftime(STAMP) and isinstance(v,dict)}
active_audit = None
def audit_inc(domain, stage):
    if active_audit is not None and domain in DOMAINS:
        bucket = active_audit.setdefault(domain,{})
        bucket[stage] = bucket.get(stage,0)+1
doc_status = {d: dict(v) for d, v in prior_monitor.get('doc', {}).items() if d in DOMAINS and isinstance(v, dict)}
doc_last = 0.0
doc_backoff = dict(prior_monitor.get("docBackoff", {}))
if not doc_backoff:
    last_429 = max((v.get("attemptAt", 0) for v in doc_status.values() if v.get("error") == "HTTP 429"), default=0)
    if last_429:
        doc_backoff = {"streak": 1, "until": last_429 + 30*60*1000}
def backoff_after_429(streak, retry_after=None, now_ms=None):
    now_ms = int(time.time()*1000) if now_ms is None else now_ms
    delay = min(6*3600, 1800 * 2**min(4, max(0, streak-1)))
    if retry_after:
        try:
            delay = max(delay, int(retry_after))
        except (ValueError, TypeError):
            try:
                delay = max(delay, email.utils.parsedate_to_datetime(retry_after).timestamp() - now_ms/1000)
            except (ValueError, TypeError, OverflowError, AttributeError):
                pass
    return int(now_ms + max(0, delay)*1000)
DOMAIN_BYTES = tuple(d.encode() for d in DOMAINS)

print("UTC", NOW.isoformat(), flush=True)



# Preserve only a bounded selection of older headline/link metadata, outside the ranking.
MILESTONE = re.compile(
    r"지명|임명|재가|청문회|청문.{0,3}보고서|취임|첫 국무회의|발의|표결|가결|부결|의결|입법예고|시행|공포|"
    r"탄핵소추|선임계|심판청구|변론|준비기일|선고|파기환송|기각|인용 결정|출범|체결|타결|정상회담|정상회의|"
    r"개막|폐막|서명|비준|공동성명|합의문|기준금리|금리 동결|준공|착공|국방장관.{0,5}회담|출국|출시|개최|"
    r"\d{1,2}일.{0,16}(?:예정|회담|회의|투표|재판|개시)|일정 변경|연기 결정|취소 결정|정정보도"
)

def previous_milestones(old, live, now):
    start = (now - dt.timedelta(days=30)).strftime(STAMP)
    end = now.strftime(STAMP)
    active = {a["url"] for a in live}
    chosen = {}
    for a in old.get("milestones", []) + old.get("articles", []):
        at, title, url = a.get("seendate", ""), a.get("title", ""), a.get("url", "")
        if not start <= at <= end or url in active or not MILESTONE.search(title):
            continue
        if not (0 < len(title) <= 350 and 0 < len(url) <= 1800) or EDITORIAL.search(title):
            continue
        if url not in chosen or at < chosen[url]["seendate"]:
            chosen[url] = dict(title=title, url=url, seendate=at)
    days, domains = Counter(), Counter()
    result, used = [], 0
    for a in sorted(chosen.values(), key=lambda x: x["seendate"], reverse=True):
        date = a["seendate"][:8]
        host = urllib.parse.urlsplit(a["url"]).hostname
        if days[date] >= 72 or domains[date, host] >= 13:
            continue
        size = len(json.dumps(a, ensure_ascii=False).encode("utf-8")) + 30
        if used + size > 395000:
            break
        days[date] += 1
        domains[date, host] += 1
        result.append(a)
        used += size
    return result

def download(url, limit=5_000_000):
    req = urllib.request.Request(url, headers={"User-Agent": "Siseonmoa/1.0 (+https://github.com/junyoungparkpark-ux/siseonmoa)"})
    with urllib.request.urlopen(req, timeout=18) as res:
        data = res.read(limit + 1)
        if len(data) > limit:
            raise ValueError("Oversize response")
        return data


# Keep editorials in a separate feed. A general opinion URL is not sufficient.
EDITORIAL = re.compile(r"[\[【［]\s*사\s*설\s*[\]】］]")
EDITORIAL_PATH = re.compile(r"^(?:(?:www|m)\.)?(?:hani\.co\.kr/arti/opinion/editorial/\d+\.html|chosun\.com/opinion/editorial/\d{4}/\d{2}/\d{2}/[A-Z0-9]+/?)$", re.I)
OPINION_PATH = re.compile(r"^(?:(?:www|m)\.)?(?:mk\.co\.kr/news/editorial/\d+|hankookilbo\.com/news/(?:article|read)/amp/[a-z0-9]+|seoul\.co\.kr/news/editOpinion/editorial/[\d/]+|mt\.co\.kr/opinion/[\d/]+)/?$", re.I)
OFF_TOPIC = re.compile(r"/(?:sports?|entertainment|culture|life|golf|travel|photo|baseball|soccer|movies|lifestyle|column)/", re.I)


DOMAIN_ORDER = sorted(DOMAINS, key=len, reverse=True)
TRACKING = re.compile(r"^(?:utm_.*|influxDiv|kakao_from|plink|cooper|ref|fbclid|gclid)$", re.I)
NON_REPORT = re.compile(r"^\s*[\[【［]\s*(?:칼럼|기고|시론|논단|오피니언|외부기고|독자투고|기자수첩|만평|횡설수설|여의춘추)(?:[\s/·][^\]】］]*)?[\]】］]", re.I)
PUBLISHER_SUFFIX = re.compile(r"\s*(?:[|｜ㅣ]\s*|[-–—]\s*)(?:정치[|｜ㅣ]|경제[|｜ㅣ]|사회[|｜ㅣ]|국제[|｜ㅣ])?\s*(?:한국일보|동아일보|한겨레|경향신문|조선일보|중앙일보|서울신문|국민일보|세계일보|문화일보|매일경제|한국경제|서울경제|이데일리|파이낸셜뉴스|헤럴드경제|연합뉴스|뉴스1|뉴시스|오마이뉴스|프레시안|노컷뉴스|KBS|MBC|SBS|JTBC|YTN|MBN|TV조선|채널A|조선비즈|머니투데이|아시아경제|연합뉴스TV)\s*$", re.I)

def source_domain(url):
    try:
        host = urllib.parse.urlsplit(url).hostname or ""
    except ValueError:
        return ""
    return next((d for d in DOMAIN_ORDER if host == d or host.endswith("." + d)), "")

def canonical_url(u):
    query = urllib.parse.urlencode([(k, v) for k, v in urllib.parse.parse_qsl(u.query, keep_blank_values=True) if not TRACKING.match(k)])
    host = (u.hostname or u.netloc).lower()
    return urllib.parse.urlunsplit(("https", host, u.path, query, ""))

def title_key(title):
    t = PUBLISHER_SUFFIX.sub("", title)
    t = re.sub(r"^\[(?:속보|종합|단독|영상|사진|1보|2보|3보)\]\s*", "", t)
    t = unicodedata.normalize("NFKC", t).lower()
    return "".join(ch for ch in t if ch.isalnum())

def balanced(items, limit):
    # Fill the bounded list in source rounds; no publisher loses all its slots to a high-volume publisher.
    buckets = defaultdict(deque)
    for a in sorted(items, key=lambda x: x["seendate"], reverse=True):
        buckets[source_domain(a["url"])].append(a)
    result = []
    while buckets and len(result) < limit:
        for domain in sorted(buckets, key=lambda d: buckets[d][0]["seendate"], reverse=True):
            result.append(buckets[domain].popleft())
            if not buckets[domain]:
                del buckets[domain]
            if len(result) >= limit:
                break
    return sorted(result, key=lambda x: x["seendate"], reverse=True)

def dedup(items):
    unique = {}
    for a in sorted(items, key=lambda x: x["seendate"], reverse=True):
        key = (source_domain(a["url"]), title_key(a["title"]))
        if key not in unique:
            unique[key] = a
    return list(unique.values())

def add(title, url, stamp, live=True):
    domain = source_domain(url) if isinstance(url,str) else ""
    if live:
        audit_inc(domain,"raw")
    if not all(isinstance(x, str) for x in (title, url, stamp)):
        if live:
            audit_inc(domain,"missingTitle")
        return
    title = " ".join(title.split())
    if not title:
        if live:
            audit_inc(domain,"missingTitle")
        return
    if not re.search("[가-힣]", title):
        if live:
            audit_inc(domain,"nonKorean")
        return
    if live:
        audit_inc(domain,"koreanTitle")
    if len(title) > 350 or len(url) > 1800 or re.search(r"[<>]", title):
        if live:
            audit_inc(domain,"invalid")
        return
    if not re.fullmatch(r"\d{8}T\d{6}Z", stamp) or not cutoff <= stamp <= (NOW + dt.timedelta(minutes=10)).strftime(STAMP):
        if live:
            audit_inc(domain,"invalid")
        return
    try:
        u = urllib.parse.urlsplit(url)
        host = u.hostname or ""
        std_port = u.port in (None, 80, 443)
        if u.scheme not in ("http", "https") or u.username or u.password or not std_port or not any(host == d or host.endswith("."+d) for d in DOMAINS):
            return
    except ValueError:
        if live:
            audit_inc(domain,"invalid")
        return
    domain = source_domain(url)
    if live:
        counts[host] += 1
        audit_inc(domain,"validMetadata")
        candidates[domain] += 1
    def reject(reason):
        if live:
            rejected[domain][reason] += 1
            audit_inc(domain,"excluded_"+reason)
    url = canonical_url(u)
    full = host+u.path + ("?"+u.query if u.query else "")
    path_ok = ARTICLE.match(full) or EXTRA_ARTICLE.match(host+u.path) or EXTRA_ARTICLE.match(full)
    topic_ok = TOPIC.search(title) or MORE.search(title) or SECTION.search(u.path) or EXTRA_TOPIC.search(title) or EXTRA_SECTION.search(u.path)
    if host == "news.kbs.co.kr" and live:
        kbs_counts["invalid path" if not path_ok else "missing topic" if not topic_ok else "topic found"] += 1
    if EDITORIAL.search(title) or EDITORIAL_PATH.match(host + u.path):
        if not (path_ok or OPINION_PATH.match(host + u.path) or EDITORIAL_PATH.match(host + u.path)):
            reject('path')
            return
        cleaned = EDITORIAL.sub("", title).replace("오피니언", "")
        if OFF_TOPIC.search(u.path) or EXCLUDE.search(cleaned) or not (TOPIC.search(cleaned) or MORE.search(cleaned) or EXTRA_TOPIC.search(cleaned)):
            reject('topic')
            return
        if live:
            current.add(url)
            audit_inc(domain,"acceptedEditorial")
        if url not in editorials or editorials[url]["seendate"] < stamp:
            editorials[url] = dict(title=title, url=url, seendate=stamp)
        return
    if not path_ok or not topic_ok:
        reject('path' if not path_ok else 'topic')
        return
    if EXCLUDE.search(title.replace(" ", "")) or EXCLUDE.search(title) or NON_REPORT.search(title) or "/opinion/" in url.lower():
        reject("excluded")
        return
    if re.search(r"/(?:sports?|entertainment|culture|life|golf|opinion|travel|photo|baseball|soccer|movies|lifestyle)/",u.path,re.I):
        reject("excluded")
        return
    if live:
        current.add(url)
        audit_inc(domain,"acceptedReport")
    if url not in rows or rows[url]["seendate"] < stamp:
        rows[url] = dict(title=title, url=url, seendate=stamp)


if path.exists():
    for a in previous["articles"] + previous.get("editorials", []):
        add(a["title"], a["url"], a["seendate"], False)


def doc():
    # Up to four sources per run, oldest attempt first; zero-coverage sources break ties.
    # Domain search includes subdomains; source_domain() enforces the exact allowed suffix.
    # A saturated result is split into two 24-hour windows, within a strict per-run call budget.
    global doc_last, doc_backoff
    if int(time.time()*1000) < doc_backoff.get("until", 0):
        print("DOC rate-limit cooldown; GKG collection continues.", flush=True)
        return
    existing = Counter(source_domain(a["url"]) for a in rows.values())
    domains = sorted(DOMAINS, key=lambda d: (doc_status.get(d, {}).get("attemptAt", 0), existing[d] > 0, existing[d], d))
    calls = 0
    def fetch_domain(domain, begin, end):
        nonlocal calls
        global doc_last
        if calls >= 4 or time.monotonic() - started > 100:
            return None
        time.sleep(max(0, 12.0 - (time.monotonic() - doc_last)))
        doc_last = time.monotonic()
        calls += 1
        params = urllib.parse.urlencode(dict(query="domain:" + domain + " sourcelang:korean", mode="artlist", format="json", sort="datedesc", maxrecords=250, startdatetime=begin.strftime("%Y%m%d%H%M%S"), enddatetime=end.strftime("%Y%m%d%H%M%S")))
        payload = json.loads(download("https://api.gdeltproject.org/api/v2/doc/doc?" + params))
        articles = payload.get("articles")
        if not isinstance(articles, list):
            raise ValueError("Invalid DOC response")
        for a in articles:
            if isinstance(a, dict) and isinstance(a.get("url"), str) and source_domain(a["url"]) == domain:
                add(a.get("title"), a["url"], a.get("seendate"))
        return len(articles)

    for domain in domains[:2]:
        if time.monotonic() - started > 85 or calls >= 4:
            break
        state = {"attemptAt": int(time.time()*1000), "status": "ok", "returned": 0, "capped": False}
        doc_status[domain] = state
        try:
            begin = NOW - dt.timedelta(hours=48)
            total = fetch_domain(domain, begin, NOW)
            if total is None:
                state["status"] = "deferred"
                continue
            state["returned"] = total
            if total >= 250:
                middle = NOW - dt.timedelta(hours=24)
                # Leave budget for the next distinct source whenever possible.
                newer = fetch_domain(domain, middle, NOW)
                older = fetch_domain(domain, begin, middle)
                state["capped"] = newer is None or older is None or newer >= 250 or older >= 250
            state["status"] = "empty" if total == 0 else "ok"
            doc_backoff = {"streak": 0, "until": 0}
        except Exception as err:
            state["status"] = "error"
            state["error"] = ("HTTP " + str(err.code)) if isinstance(err, urllib.error.HTTPError) else type(err).__name__
            print("DOC", domain, state["error"], flush=True)
            if isinstance(err, urllib.error.HTTPError) and err.code == 429:
                streak = int(doc_backoff.get("streak", 0)) + 1
                doc_backoff = {"streak": streak, "until": backoff_after_429(streak, err.headers.get("Retry-After") if err.headers else None)}
                print("DOC rate limited until", doc_backoff["until"], flush=True)
                break
        print("DOC", domain, state, flush=True)


# Public RSS / news sitemap / JSON feeds for the 15 selected core Korean outlets.
# Only title, original article link and publication timestamp metadata are kept.
CORE_RSS_FEEDS = (
    # 조선일보
    "https://www.chosun.com/arc/outboundfeeds/rss/?outputType=xml",
    "https://www.chosun.com/arc/outboundfeeds/rss/category/politics/?outputType=xml",
    "https://www.chosun.com/arc/outboundfeeds/rss/category/economy/?outputType=xml",
    "https://www.chosun.com/arc/outboundfeeds/rss/category/national/?outputType=xml",
    "https://www.chosun.com/arc/outboundfeeds/rss/category/international/?outputType=xml",
    # 동아일보
    "https://rss.donga.com/total.xml",
    "https://rss.donga.com/politics.xml",
    "https://rss.donga.com/economy.xml",
    "https://rss.donga.com/national.xml",
    "https://rss.donga.com/international.xml",
    # 한겨레
    "https://www.hani.co.kr/rss/",
    "https://www.hani.co.kr/rss/politics/",
    "https://www.hani.co.kr/rss/economy/",
    "https://www.hani.co.kr/rss/society/",
    "https://www.hani.co.kr/rss/international/",
    # 경향신문
    "https://www.khan.co.kr/rss/rssdata/total_news.xml",
    "https://www.khan.co.kr/rss/rssdata/politic_news.xml",
    "https://www.khan.co.kr/rss/rssdata/economy_news.xml",
    "https://www.khan.co.kr/rss/rssdata/society_news.xml",
    "https://www.khan.co.kr/rss/rssdata/kh_world.xml",
    # 국민일보
    "https://www.kmib.co.kr/rss/data/kmibPolRss.xml",
    "https://www.kmib.co.kr/rss/data/kmibEcoRss.xml",
    "https://www.kmib.co.kr/rss/data/kmibSocRss.xml",
    "https://www.kmib.co.kr/rss/data/kmibIntRss.xml",
    # SBS
    "https://news.sbs.co.kr/news/SectionRssFeed.do?sectionId=01&plink=RSSREADER",
    "https://news.sbs.co.kr/news/SectionRssFeed.do?sectionId=02&plink=RSSREADER",
    "https://news.sbs.co.kr/news/SectionRssFeed.do?sectionId=03&plink=RSSREADER",
    "https://news.sbs.co.kr/news/SectionRssFeed.do?sectionId=07&plink=RSSREADER",
    # JTBC
    "https://news-ex.jtbc.co.kr/v1/get/rss/issue",
    "https://news-ex.jtbc.co.kr/v1/get/rss/section/10",
    "https://news-ex.jtbc.co.kr/v1/get/rss/section/20",
    "https://news-ex.jtbc.co.kr/v1/get/rss/section/30",
    "https://news-ex.jtbc.co.kr/v1/get/rss/section/40",
    # TV조선
    "https://news.tvchosun.com/site/data/rss/rss.xml",
    # 연합뉴스
    "https://www.yna.co.kr/rss/news.xml",
    "https://www.yna.co.kr/rss/politics.xml",
    "https://www.yna.co.kr/rss/economy.xml",
    "https://www.yna.co.kr/rss/society.xml",
    "https://www.yna.co.kr/rss/international.xml",
    "https://www.yna.co.kr/rss/northkorea.xml",
)
CORE_SITEMAPS = (
    # 중앙일보 최신 기사 구글 뉴스 사이트맵
    "https://www.joongang.co.kr/sitemap/latest-articles",
)
KST_TZ = dt.timezone(dt.timedelta(hours=9))
core_feed_state = {"status": "not_checked", "checkedAt": int(NOW.timestamp() * 1000)}

def feed_download(url, limit=5_000_000):
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (compatible; Siseonmoa/1.0; +https://github.com/junyoungparkpark-ux/siseonmoa)"
    })
    with urllib.request.urlopen(req, timeout=12) as res:
        data = res.read(limit + 1)
        if len(data) > limit:
            raise ValueError("Oversize feed")
        return data

class FeedTreeBuilder(ET.TreeBuilder):
    def doctype(self, name, pubid, system):
        # Never allow actual document declarations, regardless of XML encoding.
        raise ValueError("Unexpected XML declaration")


def parse_xml_safe(blob):
    # A literal HTML snippet inside CDATA is text, not a document declaration.
    def parse(data):
        return ET.fromstring(data, parser=ET.XMLParser(target=FeedTreeBuilder()))
    try:
        return parse(blob)
    except ET.ParseError:
        cleaned = re.sub(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]", b"", blob)
        if cleaned == blob:
            raise
        return parse(cleaned)


def rss_item_records(blob, now, allowed=CORE_DOMAINS):
    root = parse_xml_safe(blob)
    channel = root.find("channel")
    fallback = rss_date(channel.findtext("lastBuildDate") or channel.findtext("pubDate")) if channel is not None else None
    out = []
    for item in root.findall(".//item"):
        url = html.unescape((item.findtext("link") or "").strip())
        if not url or source_domain(url) not in allowed:
            continue
        title = " ".join(html.unescape(re.sub(r"<[^>]+>", "", item.findtext("title") or "")).split())
        if not title:
            continue
        raw_date = (item.findtext("pubDate")
                    or item.findtext("{http://purl.org/dc/elements/1.1/}date")
                    or item.findtext("updated"))
        at = rss_date(raw_date) or fallback or now
        if not now - dt.timedelta(hours=48) <= at <= now + dt.timedelta(minutes=10):
            continue
        out.append((title, url, at.strftime(STAMP)))
    return out

def sitemap_news_records(blob, now, allowed=CORE_DOMAINS):
    root = parse_xml_safe(blob)
    out = []
    for node in root.findall(".//{*}url"):
        url = (node.findtext("{*}loc") or "").strip()
        if not url or source_domain(url) not in allowed:
            continue
        news = node.find("{*}news")
        title_raw = (news.findtext("{*}title") if news is not None else None) or ""
        title = " ".join(html.unescape(re.sub(r"<[^>]+>", "", title_raw)).split())
        if not title:
            continue
        raw_date = (news.findtext("{*}publication_date") if news is not None else None) or node.findtext("{*}lastmod")
        at = rss_date(raw_date)
        if not at or not now - dt.timedelta(hours=48) <= at <= now + dt.timedelta(minutes=10):
            continue
        out.append((title, url, at.strftime(STAMP)))
    return out

def kbs_api_records(now):
    out = []
    kst_now = now.astimezone(KST_TZ)
    for offset in (0, 1):
        d = (kst_now.date() - dt.timedelta(days=offset)).strftime("%Y%m%d")
        q = urllib.parse.urlencode({
            "currentPageNo": 1, "rowsPerPage": 120, "exceptPhotoYn": "Y",
            "datetimeBegin": d + "000000", "datetimeEnd": d + "235959",
            "orderBy": "broadDate_desc",
        })
        payload = json.loads(feed_download("https://news.kbs.co.kr/api/getNewsList?" + q, 4_000_000).decode("utf-8", "replace"))
        for r in payload.get("data") or []:
            code = str(r.get("newsCode") or "").strip()
            title = " ".join(html.unescape(r.get("newsTitle") or "").split())
            stamp_raw = (r.get("serviceTime") or r.get("regDate") or "").strip()
            if not re.fullmatch(r"\d+", code) or not title or not stamp_raw:
                continue
            try:
                at = dt.datetime.strptime(stamp_raw[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=KST_TZ).astimezone(dt.timezone.utc)
            except ValueError:
                continue
            if not now - dt.timedelta(hours=48) <= at <= now + dt.timedelta(minutes=10):
                continue
            out.append((title, "https://news.kbs.co.kr/news/pc/view/view.do?ncd=" + code, at.strftime(STAMP)))
    return out

def mbc_section_records(now):
    out = []
    year = now.astimezone(KST_TZ).year
    seen = set()
    for sec in ("politics", "economy", "society", "world"):
        try:
            body = feed_download(f"https://imnews.imbc.com/news/{year}/{sec}/", 2_000_000).decode("utf-8", "replace")
        except Exception:
            continue
        for href, inner in re.findall(r'(?is)<a[^>]+href="([^"]*/article/\d+_\d+\.html)"[^>]*>(.*?)</a>', body):
            url = urllib.parse.urljoin("https://imnews.imbc.com", href.strip())
            if url in seen or source_domain(url) != "imbc.com":
                continue
            tit = re.search(r'(?is)<span[^>]*class="[^"]*tit[^"]*"[^>]*>(.*?)</span>', inner)
            raw_title = tit.group(1) if tit else re.sub(r'(?is)<span[^>]*class="[^"]*(?:sub|desc|writer)[^"]*"[^>]*>.*?</span>', " ", inner)
            title = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", raw_title)).split())
            if not 6 <= len(title) <= 140:
                continue
            seen.add(url)
            out.append((title, url, now.strftime(STAMP)))
    return out

def ytn_section_records(now):
    out = []
    seen = set()
    for mcd in ("0101", "0102", "0103", "0104"):
        try:
            body = feed_download(f"https://www.ytn.co.kr/news/list.php?mcd={mcd}", 2_000_000).decode("utf-8", "replace")
        except Exception:
            continue
        for href, ts, inner in re.findall(r'(?is)<a[^>]+href="([^"]*_ln/\d{4}_(\d{14})\d*[^"]*)"[^>]*>(.*?)</a>', body):
            url = urllib.parse.urljoin("https://www.ytn.co.kr", href.strip())
            title = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", inner)).split())
            if not title or url in seen or source_domain(url) != "ytn.co.kr":
                continue
            try:
                at = dt.datetime.strptime(ts, "%Y%m%d%H%M%S").replace(tzinfo=KST_TZ).astimezone(dt.timezone.utc)
            except ValueError:
                continue
            if not now - dt.timedelta(hours=48) <= at <= now + dt.timedelta(minutes=10):
                continue
            seen.add(url)
            out.append((title, url, at.strftime(STAMP)))
    return out

def collect_core_feeds():
    global core_feed_state
    checked = int(time.time() * 1000)
    before = set(rows)
    ok_feeds = 0
    errors = 0
    rss_errors = []
    matched = 0
    for url in CORE_RSS_FEEDS:
        if time.monotonic() - started > 150:
            break
        try:
            recs = rss_item_records(feed_download(url), NOW)
            ok_feeds += 1
            matched += len(recs)
            for title, link, mark in recs:
                add(title, link, mark)
        except Exception as err:
            errors += 1
            # Keep diagnostics limited to configured feed paths and fixed reason codes.
            reason = {"Oversize feed": "size-limit", "Unexpected XML declaration": "xml-declaration"}.get(
                str(err), type(err).__name__)
            if isinstance(err, urllib.error.HTTPError):
                reason = "HTTP " + str(err.code)
            rss_errors.append({"url":url, "reason":reason})
            print("RSS error", url, reason, flush=True)
        time.sleep(0.1)
    for url in CORE_SITEMAPS:
        try:
            recs = sitemap_news_records(feed_download(url), NOW)
            ok_feeds += 1
            matched += len(recs)
            for title, link, mark in recs:
                add(title, link, mark)
        except Exception as err:
            errors += 1
            print("Sitemap error", source_domain(url), type(err).__name__, getattr(err, "code", ""), flush=True)
    for name, loader in (("kbs", kbs_api_records), ("mbc", mbc_section_records), ("ytn", ytn_section_records)):
        try:
            recs = loader(NOW)
            if recs:
                ok_feeds += 1
                matched += len(recs)
                for title, link, mark in recs:
                    add(title, link, mark)
        except Exception as err:
            errors += 1
            print("Feed error", name, type(err).__name__, getattr(err, "code", ""), flush=True)
    added = len(set(rows) - before)
    core_feed_state = {
        "status": "ok" if ok_feeds > 0 else "error",
        "checkedAt": checked,
        "okFeeds": ok_feeds,
        "rssErrors": rss_errors,
        "errors": errors,
        "matched": matched,
        "newReports": added,
    }
    print("Core feeds:", core_feed_state, flush=True)
    return added


# Additional official GDELT metadata path. Never scrape the linked publishers.
# Only fresh, dated headline/link records from the official rolling GAL RSS feed.
GAL_URL = "https://data.gdeltproject.org/gdeltv3/gal/feed.rss"
gal_state = {"status":"not_checked","checkedAt":int(NOW.timestamp()*1000)}
def rss_date(value):
    if not value:
        return None
    try:
        parsed = email.utils.parsedate_to_datetime(value.strip())
        return parsed.astimezone(dt.timezone.utc) if parsed.tzinfo else None
    except (TypeError, ValueError, OverflowError):
        try:
            parsed = dt.datetime.fromisoformat(value.strip().replace("Z","+00:00"))
            return parsed.astimezone(dt.timezone.utc) if parsed.tzinfo else None
        except (TypeError, ValueError, OverflowError):
            return None


# Count coverage outside the reader's publisher catalogue. These titles are
# ephemeral matching input, never articles, facts, or links on the live site.
OUTSIDE = frozenset("""mtn.co.kr ddaily.co.kr voakorea.com tf.co.kr kado.net kwnews.co.kr busan.com kookje.co.kr imaeil.com
yeongnam.com idaegu.com joongdo.co.kr cctoday.co.kr daejonilbo.com jjilbo.com
jjan.kr kjdaily.com kwangju.co.kr namdonews.com jejudomin.co.kr jejusori.net
kyeongin.com kgnews.co.kr kyeonggi.com incheonilbo.com dt.co.kr etnews.com
zdnet.co.kr bloter.net digitaltoday.co.kr ajunews.com ekn.kr etoday.co.kr
thebell.co.kr bizwatch.co.kr bizhankook.com seoulfn.com newsway.co.kr dealsite.co.kr
getnews.co.kr newspim.com newdaily.co.kr newsworks.co.kr newsprime.co.kr dailian.co.kr
sisain.co.kr sisajournal.com mediatoday.co.kr mediaus.co.kr vop.co.kr mindlenews.com
kukinews.com straightnews.co.kr pennmike.com everynews.co.kr viewsnnews.com polinews.co.kr
asiatoday.co.kr newsfreezone.co.kr hankooki.com womennews.co.kr the-pr.co.kr newstomato.com
newsquest.co.kr wowtv.co.kr obsnews.co.kr news.ebs.co.kr tbs.seoul.kr ikbc.co.kr
kormedi.com medigatenews.com hkn24.com doctorsnews.co.kr seoulwire.com inews24.com
news2day.co.kr enewstoday.co.kr newswatch.kr gukjenews.com dnews.co.kr""".split()) - set(DOMAINS)
outside_rows = {}
def outside_domain(h):
    parts=h.split(".")
    return next((".".join(parts[-k:]) for k in (2,3,4) if ".".join(parts[-k:]) in OUTSIDE),None)
def outside_title(url, title, mark):
    if not title or len(title)>350 or len(outside_rows)>=8000 or not re.search("[가-힣]{2}",title):
        return
    try:
        u=urllib.parse.urlsplit(url)
        h=(u.hostname or "").lower()
    except ValueError:
        return
    domain=outside_domain(h) or source_domain(url)
    if not domain:
        return
    if u.scheme not in ("https","http") or u.username or u.password or OFF_TOPIC.search(u.path) or "/opinion/" in u.path:
        return
    if NON_REPORT.search(title) or EXCLUDE.search(title) or re.search(r"사설|오피니언|칼럼|기자수첩|포토",title):
        return
    key=(domain,title_key(title))
    if key not in outside_rows or outside_rows[key][2]>mark:
        outside_rows[key]=[domain,title.strip(),mark]

def search_feed(blob):
    if b"<!DOCTYPE" in blob.upper() or b"<!ENTITY" in blob.upper():
        raise ValueError("Unexpected XML declaration")
    items=ET.fromstring(blob).findall("./channel/item")
    result=[]
    for item in items[:60]:
        name=(item.findtext("title") or "").strip()
        traffic=(item.findtext("{*}approx_traffic") or "").strip()
        at=rss_date(item.findtext("pubDate"))
        if not at or not (NOW-dt.timedelta(hours=24)<=at<=NOW+dt.timedelta(minutes=10)):
            continue
        if not 2<=len(name)<=65 or not re.fullmatch(r"[\d,]+\+?",traffic):
            continue
        titles=[html.unescape(t.text or "")[:300] for t in item.findall("{*}news_item/{*}news_item_title")[:5]]
        result.append([name,int(traffic.rstrip("+").replace(",","")),int(at.timestamp()*1000),titles])
    if not result:
        raise ValueError("Empty or stale trends")
    return result

def rank_input():
    trends=[]
    try:
        trends=search_feed(download("https://trends.google.com/trending/rss?geo=KR", 2_000_000))
    except Exception as e:
        print("KR Trends unavailable:",type(e).__name__,getattr(e,"code",""))
    used=sorted({source_domain(a["url"]) for a in items})
    sample=[row for row in outside_rows.values() if row[0] not in used]
    print("Ranking sample:",len(sample),"reports from",sorted({v[0] for v in sample}),";",len(trends),"KR trends")
    return {"press":sample,"trends":trends,"used":used}

def gal_records(blob, now):
    if b"<!DOCTYPE" in blob.upper() or b"<!ENTITY" in blob.upper():
        raise ValueError("Unexpected XML declaration")
    root = ET.fromstring(blob)
    channel = root.find("channel")
    if channel is None:
        raise ValueError("Expected RSS channel")
    latest = rss_date(channel.findtext("lastBuildDate") or channel.findtext("pubDate"))
    if latest and not now-dt.timedelta(hours=2)<=latest<=now+dt.timedelta(minutes=10):
        raise ValueError("Stale RSS channel")
    out=[]
    for item in channel.findall("item"):
        url=(item.findtext("link") or "").strip()
        if not url:
            continue
        title=(item.findtext("title") or "").strip()
        at=rss_date(item.findtext("pubDate")) or latest
        if not at or not now-dt.timedelta(hours=48)<=at<=now+dt.timedelta(minutes=10):
            continue
        outside_title(url,title,at.strftime(STAMP))
        if not source_domain(url):
            continue
        out.append((title,url,at.strftime(STAMP)))
    return out,len(channel.findall("item"))

def supplement_gal():
    global active_audit, gal_state
    checked = int(time.time()*1000)
    before=set(rows)
    try:
        parsed,total=gal_records(download(GAL_URL, 15_000_000),NOW)
        active_audit={}
        for title,url,mark in parsed:
            add(title,url,mark)
        gal_state={"status":"ok","checkedAt":checked,"feedItems":total,"matched":len(parsed),"newReports":len(set(rows)-before),"sources":active_audit}
    except Exception as err:
        gal_state={"status":"error","checkedAt":checked,"error":("HTTP "+str(err.code)) if isinstance(err,urllib.error.HTTPError) else type(err).__name__}
    finally:
        active_audit=None
    print("GAL supplemental feed",gal_state,flush=True)

def archive(base):
    global active_audit
    index = download(base+"lastupdate-translation.txt").decode()
    last = re.search(r"(\d{14})\.translation\.gkg\.csv\.zip", index).group(1)
    end = dt.datetime.strptime(last, "%Y%m%d%H%M%S").replace(tzinfo=dt.timezone.utc)
    print("GKG latest", end.isoformat(), flush=True)
    if end < NOW - dt.timedelta(hours=48):
        return
    # New source files first. Revisit up to four previously collected files per run
    # until all intervals in the rolling window have pre-filter audit statistics.
    eligible = [(end-dt.timedelta(minutes=15*i)) for i in range(192)]
    eligible = [w for w in eligible if w.strftime(STAMP)>=cutoff]
    pending = [w for w in eligible if w.strftime(STAMP) not in completed]
    audit_pending = [w for w in eligible if w.strftime(STAMP) in completed and w.strftime(STAMP) not in audit_slots][:4]
    # Warm start only when there has never been a broader coverage sample.
    warm = [w for w in eligible[:24] if w not in pending and w not in audit_pending] if not prior_monitor.get("ranking",{}).get("warmed") else []
    failures = 0
    for when in pending + audit_pending + warm:
        mark = when.strftime(STAMP)
        if time.monotonic()-started > 245:
            break
        name = when.strftime("%Y%m%d%H%M%S.translation.gkg.csv.zip")
        try:
            blob = download(base+name, 45_000_000)
        except Exception as err:
            print("Missing interval", mark, type(err).__name__)
            failures += 1
            if failures >= 3:
                raise
            continue
        failures = 0
        count = 0
        active_audit = {}
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            info = z.infolist()[0]
            if info.file_size > 300_000_000:
                raise ValueError("Oversize archive")
            with z.open(info) as f:
                for line in f:
                    fields = line.split(b"\t", 26)
                    if len(fields) < 27:
                        continue
                    if when >= NOW-dt.timedelta(hours=12) and b"<PAGE_TITLE>" in fields[26]:
                        match=re.search(rb"<PAGE_TITLE>(.*?)</PAGE_TITLE>", fields[26],re.I)
                        if match:
                            outside_title(fields[4].decode("utf-8","replace"),html.unescape(match[1].decode("utf-8","replace")),mark)
                    if when in warm or not any(d in fields[4] for d in DOMAIN_BYTES):
                        continue
                    count += 1
                    title = re.search(rb"<PAGE_TITLE>(.*?)</PAGE_TITLE>", fields[26], re.I)
                    add(html.unescape(title[1].decode("utf-8", "replace")) if title else "", fields[4].decode("utf-8", "replace"), mark)
        if when not in warm:
            audit_slots[mark] = active_audit
        active_audit = None
        print(name, count, "matches;", len(current), "valid", flush=True)
        completed.add(mark)


POLL_SIGNAL = re.compile(r"여론조사|리얼미터|한국갤럽|에브리리서치|여론조사공정|전국지표조사|여론조사꽃|미디어토마토|코리아정보리서치|조원씨앤아이|한길리서치|리서치웰|제로투원|KSOI|한국사회여론연구소|NBS|지지율|지지도|국정\s*(?:수행|운영)\s*평가|직무\s*수행")
def poll_data():
    raw = json.loads(Path("polls.json").read_text(encoding="utf-8"))
    assert raw["schema"] == 1 and isinstance(raw["records"], list) and 0 < len(raw["records"]) <= 100
    assert type(raw.get("revision", 0)) is int
    ids = set()
    def pct(x):
        return type(x) in (int, float) and 0 <= x <= 100
    def day(x):
        return dt.date.fromisoformat(x)
    def https(x):
        u = urllib.parse.urlsplit(x)
        return u.scheme == "https" and bool(u.hostname) and not u.username and not u.password and not u.port
    for q in raw["records"]:
        assert re.fullmatch(r"[a-z0-9-]+", q["id"]) and q["id"] not in ids
        ids.add(q["id"])
        assert q["reviewStatus"] in ("existing", "reviewed")
        if q["reviewStatus"] == "reviewed":
            assert day(q["reviewedOn"]) >= day(q["release"])
        assert day(q["from"]) <= day(q["to"]) <= day(q["release"])
        assert type(q["sample"]) is int and q["sample"] > 0
        assert all(pct(q[x]) for x in ("rate", "margin", "unsure"))
        assert all(isinstance(q[x], str) and q[x] and not re.search("[<>]",q[x]) for x in ("agency", "client", "method", "population"))
        assert all(type(q[x]) is int and q[x] > 0 for x in ("register", "regNo"))
        assert q["trend"] and q["trend"][-1][0] == q["release"]
        assert all(day(x[0]) <= day(q["release"]) and pct(x[2]) and pct(x[3]) and x[2]+x[3]<=100.2 and https(x[4]) for x in q["trend"])
        totals = [*q["trend"][-1][2:4], q["unsure"]]
        rounded = (q.get("roundedPercentages") is True and q["reviewStatus"] == "reviewed"
                   and all(float(v).is_integer() for v in totals))
        assert abs(sum(totals) - 100) <= (1 if rounded else .300001)
        if q.get("breakdownURL"):
            assert https(q["breakdownURL"])
        for group, labels, expected in (("districts","districtLabels",7), ("ages","ageLabels",6)):
            rows = q[group]
            if not rows:
                continue
            assert len(rows) == (len(q[labels]) if labels in q else expected) <= 25
            assert all(len(x) in (1,3) and type(x[0]) is int and x[0]>=0 and all(v is None or pct(v) for v in x[1:]) and sum(v or 0 for v in x[1:]) <= 100.2 for x in rows)
            assert sum(x[0] for x in rows) == q["sample"]
        assert all(a[0] < b[0] for a,b in zip(q["trend"],q["trend"][1:]))
        assert all(https(x[1]) and all(pct(v[1]) for v in x[2]) for x in q["questions"])
    return raw

# Keep the 30-day archive separate from frequently fetched live metadata.
ARCHIVE_PATH = Path("archive.json")
def archive_snapshot(old, recent, now):
    start = (now-dt.timedelta(days=30)).strftime(STAMP)
    end = (now+dt.timedelta(minutes=10)).strftime(STAMP)
    unique_urls = {}
    for a in old + recent:
        if not isinstance(a, dict) or not all(isinstance(a.get(k), str) for k in ("title","url","seendate")):
            continue
        if not start <= a["seendate"] <= end or not source_domain(a["url"]) or len(a["title"])>350 or len(a["url"])>1800:
            continue
        try:
            dt.datetime.strptime(a["seendate"],STAMP)
        except ValueError:
            continue
        if a["url"] not in unique_urls or unique_urls[a["url"]]["seendate"] < a["seendate"]:
            unique_urls[a["url"]] = a
    buckets = defaultdict(list)
    for a in dedup(unique_urls.values()):
        d=dt.datetime.strptime(a["seendate"],STAMP)+dt.timedelta(hours=9)
        buckets[d.date().isoformat()].append(a)
    result = []
    for d in sorted(buckets,reverse=True):
        result.extend(balanced(buckets[d],200))
    return {"schema":1,"updatedAt":int(now.timestamp()*1000),"articles":sorted(result,key=lambda a:a["seendate"],reverse=True)}

def self_test():
    assert title_key("[속보] 금리 동결｜동아일보") == title_key("금리 동결")
    assert source_domain("https://biz.chosun.com/news/123") == "biz.chosun.com"
    assert canonical_url(urllib.parse.urlsplit("http://news.kbs.co.kr/news/view/view.do?ncd=123&utm_source=a#x")) == "https://news.kbs.co.kr/news/view/view.do?ncd=123"
    sample = [{"url": "https://www.hani.co.kr/" + str(i), "title": "기사 " + str(i), "seendate": "20261215T080000Z"} for i in range(10)]
    sample += [{"url": "https://news.kbs.co.kr/" + str(i), "title": "기사 " + str(i), "seendate": "20261214T080000Z"} for i in range(2)]
    assert {source_domain(a["url"]) for a in balanced(sample, 4)} == {"hani.co.kr", "kbs.co.kr"}
    assert len(dedup([sample[0], dict(sample[0], url="https://www.hani.co.kr/other", title="[속보] 기사 0")])) == 1
    assert backoff_after_429(1, now_ms=0) == 1800000
    assert backoff_after_429(2, now_ms=0) == 3600000
    assert backoff_after_429(1, "7200", 0) == 7200000
    assert poll_data()["records"]
    assert archive_snapshot([], sample, dt.datetime(2026,12,15,10,tzinfo=dt.timezone.utc))["articles"]
    assert not archive_snapshot([], sample, dt.datetime(2027,2,1,10,tzinfo=dt.timezone.utc))["articles"]
    global active_audit
    active_audit = {}
    add("", "https://news.kbs.co.kr/news/view/view.do?ncd=123", NOW.strftime(STAMP))
    assert active_audit["kbs.co.kr"] == {"raw":1,"missingTitle":1}
    active_audit = None
    now_test=dt.datetime(2026,12,15,10,tzinfo=dt.timezone.utc)
    rss=b'<rss><channel><lastBuildDate>Tue, 15 Dec 2026 10:00:00 GMT</lastBuildDate><item><title>test</title><link>https://news.kbs.co.kr/news/view/view.do?ncd=123</link></item><item><title>unrelated</title><link>https://example.com/test</link></item></channel></rss>'
    assert gal_records(rss,now_test)[0]==[("test","https://news.kbs.co.kr/news/view/view.do?ncd=123","20261215T100000Z")]
    assert gal_records(rss,now_test)[1]==2
    feed = '<rss xmlns:ht="https://trends.google.com/trending/rss"><channel><item><title>금리</title><pubDate>'+email.utils.format_datetime(NOW)+'</pubDate><ht:approx_traffic>1,000+</ht:approx_traffic><ht:news_item><ht:news_item_title>금리 동결</ht:news_item_title></ht:news_item></item></channel></rss>'
    sample_trends = search_feed(feed.encode())
    assert sample_trends[0][1]==1000 and sample_trends[0][3]==["금리 동결"]
    rss_sample = ('<rss><channel><item><title>연합 속보</title><link> https://www.yna.co.kr/view/AKR20261223123400001 </link><pubDate>'
                  + email.utils.format_datetime(NOW) + '</pubDate></item><item><title>제외</title><link>https://www.edaily.co.kr/News/Read?newsId=1</link></item></channel></rss>').encode()
    embedded = rss_sample.replace(b'<item>', b'<item><description><![CDATA[<!DOCTYPE html><p>text</p>]]></description>')
    assert rss_item_records(embedded, NOW) == rss_item_records(rss_sample, NOW)
    for invalid in (b'<!DOCTYPE rss><rss/>', '<!DOCTYPE rss><rss/>'.encode('utf-16'), b'<!DOCTYPE html><html/>'):
        try:
            parse_xml_safe(invalid)
        except ValueError:
            continue
        raise AssertionError("Feed parser must reject document declarations")
    parsed_rss = rss_item_records(rss_sample, NOW)
    assert len(parsed_rss) == 1 and parsed_rss[0][0] == "연합 속보"
    sm_sample = ('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:news="http://www.google.com/schemas/sitemap-news/0.9">'
                 '<url><loc>https://www.joongang.co.kr/article/25490268</loc><news:news><news:publication_date>'
                 + NOW.isoformat() + '</news:publication_date><news:title>중앙 단독</news:title></news:news></url></urlset>').encode()
    parsed_sm = sitemap_news_records(sm_sample, NOW)
    assert len(parsed_sm) == 1 and parsed_sm[0][0] == "중앙 단독"
    print("Collector self-tests passed.")

if "--self-test" in sys.argv:
    self_test()
    raise SystemExit(0)

# Collect the 15 core Korean outlets directly from their public RSS/sitemap/listing feeds.
collect_core_feeds()
# Try the independent metadata feed first; its failure must not stop the main collection.
supplement_gal()
# Reserve time for individual queries, then fill missing GKG intervals.
doc()
for base in ("https://storage.googleapis.com/data.gdeltproject.org/gdeltv2/", "https://data.gdeltproject.org/gdeltv2/"):
    if time.monotonic() - started > 245:
        break
    try:
        archive(base)
        break
    except Exception as err:
        run_errors.append(type(err).__name__)
        print("Archive", base, type(err).__name__, str(err)[:160], flush=True)

for url in editorials:
    rows.pop(url, None)
opinion_unique = dedup(editorials.values())
opinions = balanced(opinion_unique, 250)
if not rows:
    raise SystemExit("No regular reports. Keeping previous news.json.")
# When core public feeds supply broad coverage, focus live news on the 15 selected major outlets.
core_rows = {u: a for u, a in rows.items() if source_domain(u) in CORE_DOMAINS}
core_outlets = {source_domain(u) for u in core_rows}
if core_feed_state.get("status") == "ok" and len(core_rows) >= 200 and len(core_outlets) >= 10:
    print("Core-outlet focus active:", len(core_rows), "reports across", len(core_outlets), "major outlets", flush=True)
    rows = core_rows
    core_eds = [e for e in opinions if source_domain(e["url"]) in CORE_DOMAINS]
    if core_eds:
        opinions = core_eds
unique = dedup(rows.values())
items = balanced(unique, 2500)
raw_counts = Counter(source_domain(a["url"]) for a in rows.values())
unique_counts = Counter(source_domain(a["url"]) for a in unique)
kept_counts = Counter(source_domain(a["url"]) for a in items)
report = {d: {"candidates": candidates[d], "rejected": dict(rejected[d]), "duplicates": raw_counts[d]-unique_counts[d], "capacityExcluded": unique_counts[d]-kept_counts[d], "retained": kept_counts[d]} for d in DOMAINS}
kst = NOW.astimezone(dt.timezone(dt.timedelta(hours=9))).date().isoformat()
history = {x["date"]: x for x in prior_monitor.get("daily", []) if isinstance(x, dict) and "date" in x}
history[kst] = {"date": kst, "checkedAt": int(NOW.timestamp()*1000), "retained": len(items), "outlets": sum(v > 0 for v in kept_counts.values()), "counts": dict(kept_counts)}
audit_summary = {d:Counter() for d in DOMAINS}
for slot in audit_slots.values():
    for domain,stats in slot.items():
        if domain in audit_summary:
            audit_summary[domain].update(stats)
monitor = {"coreFeeds": core_feed_state, "gal": gal_state, "gkgAuditSlots": audit_slots, "gkgAudit": {"intervals":len(audit_slots), "sources":{d:dict(v) for d,v in audit_summary.items()}}, "checkedAt": int(NOW.timestamp()*1000), "doc": doc_status, "docBackoff": doc_backoff, "sources": report, "daily": [history[d] for d in sorted(history)[-7:]], "archiveIntervals": len(completed), "archiveErrors": run_errors}
# Failed attempts do not pretend to be a new successful collection.
updated = int(NOW.timestamp()*1000) if current or len(completed) > old_count else previous.get("updatedAt", int(NOW.timestamp()*1000))
print(len(current), "received;", len(items), "retained;", len(kept_counts), "outlets", flush=True)
payload = {"schema":5, "editorials":opinions, "intervals":sorted(completed), "source": "The GDELT Project https://www.gdeltproject.org/", "updatedAt": updated, "articles":items, "monitor":monitor}
if prior_monitor.get("ranking"):
    monitor["ranking"]=prior_monitor["ranking"]
try:
    Path("rank-input.tmp").write_text(json.dumps(rank_input(),ensure_ascii=False),encoding="utf-8")
except Exception as err:
    print("Optional external signals unavailable:",type(err).__name__)
payload["milestones"] = previous_milestones(previous, items, NOW)
try:
    payload["pollData"] = poll_data()
except (OSError, ValueError, KeyError, TypeError, AssertionError, IndexError) as err:
    print("Poll validation failed; keeping prior data:", type(err).__name__, flush=True)
    if previous.get("pollData"):
        payload["pollData"] = previous["pollData"]
payload["pollCandidates"] = [a for a in items if POLL_SIGNAL.search(a["title"])][:80]
try:
    archive_old = json.loads(ARCHIVE_PATH.read_text(encoding="utf-8")).get("articles",[]) if ARCHIVE_PATH.exists() else []
    archive_data = archive_snapshot(archive_old, previous.get("articles",[])+items+payload["milestones"], NOW)
    ARCHIVE_PATH.write_text(json.dumps(archive_data, ensure_ascii=False, separators=(",",":"))+"\n",encoding="utf-8")
except (OSError, ValueError, KeyError, TypeError) as err:
    print("Archive preservation failed:",type(err).__name__,flush=True)
path.write_text(json.dumps(payload, ensure_ascii=False, indent=1)+"\n", encoding="utf-8")
