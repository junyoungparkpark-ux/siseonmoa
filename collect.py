"""Collect public GDELT title/link metadata only. Standard library, no user inputs."""
import datetime as dt
import html
import io
import json
import re
import time
import urllib.request
import urllib.parse
import zipfile
from pathlib import Path

DOMAINS = ["khan.co.kr","sbs.co.kr","donga.com","yna.co.kr","ohmynews.com","hani.co.kr","imbc.com","jtbc.co.kr","kbs.co.kr","chosun.com","joongang.co.kr","tvchosun.com","ichannela.com","ytn.co.kr","newsis.com","news1.kr"]
NOW = dt.datetime.now(dt.timezone.utc)
STAMP = "%Y%m%dT%H%M%SZ"
cutoff = (NOW - dt.timedelta(hours=48)).strftime(STAMP)
path = Path("news.json")
rows = {}
current = set()
print("UTC", NOW.isoformat(), flush=True)


def download(url, limit=5_000_000):
    req = urllib.request.Request(url, headers={"User-Agent": "Siseonmoa/1.0 (+https://github.com/junyoungparkpark-ux/siseonmoa)"})
    with urllib.request.urlopen(req, timeout=18) as res:
        data = res.read(limit + 1)
        if len(data) > limit:
            raise ValueError("Oversize response")
        return data


def add(title, url, stamp, live=True):
    if not all(isinstance(x, str) for x in (title, url, stamp)):
        return
    title = " ".join(title.split())
    if len(title) > 350 or len(url) > 1800 or not re.search("[가-힣]", title) or re.search(r"[<>]", title):
        return
    if not re.fullmatch(r"\d{8}T\d{6}Z", stamp) or not cutoff <= stamp <= (NOW + dt.timedelta(minutes=10)).strftime(STAMP):
        return
    try:
        u = urllib.parse.urlsplit(url)
        host = u.hostname or ""
        if u.scheme not in ("http", "https") or u.username or u.password or u.port or not any(host == d or host.endswith("."+d) for d in DOMAINS):
            return
    except ValueError:
        return
    if live:
        current.add(url)
    if url not in rows or rows[url]["seendate"] < stamp:
        rows[url] = dict(title=title, url=url, seendate=stamp)


if path.exists():
    for a in json.loads(path.read_text())["articles"]:
        add(a["title"], a["url"], a["seendate"], False)


def doc():
    for i in (0, 8):
        if i:
            time.sleep(7)
        q = "(" + " OR ".join("domain:"+d for d in DOMAINS[i:i+8]) + ") sourcelang:korean"
        params = urllib.parse.urlencode(dict(query=q, mode="artlist", format="json", sort="datedesc", maxrecords=250, timespan="48h"))
        data = download("https://api.gdeltproject.org/api/v2/doc/doc?" + params)
        if not data.strip().startswith(b"{"):
            print("DOC response", repr(data[:120]))
            break
        articles = json.loads(data)["articles"]
        print("DOC", i, len(articles), flush=True)
        for a in articles:
            add(a.get("title"), a.get("url"), a.get("seendate"))


def archive(base):
    index = download(base+"lastupdate-translation.txt").decode()
    last = re.search(r"(\d{14})\.translation\.gkg\.csv\.zip", index).group(1)
    end = dt.datetime.strptime(last, "%Y%m%d%H%M%S").replace(tzinfo=dt.timezone.utc)
    print("GKG latest", end.isoformat(), flush=True)
    if end < NOW - dt.timedelta(hours=48):
        return
    for i in range(4):
        when = end - dt.timedelta(minutes=15*i)
        name = when.strftime("%Y%m%d%H%M%S.translation.gkg.csv.zip")
        blob = download(base+name, 45_000_000)
        count = 0
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            info = z.infolist()[0]
            if info.file_size > 300_000_000:
                raise ValueError("Oversize archive")
            with z.open(info) as f:
                for line in f:
                    fields = line.split(b"\t", 26)
                    if len(fields) < 27 or not any(d.encode() in fields[4] for d in DOMAINS):
                        continue
                    count += 1
                    title = re.search(rb"<PAGE_TITLE>(.*?)</PAGE_TITLE>", fields[26])
                    if title:
                        add(html.unescape(title[1].decode("utf-8", "replace")), fields[4].decode("utf-8", "replace"), when.strftime(STAMP))
        print(name, count, "matches;", len(current), "valid", flush=True)
        if len(current) >= 300:
            break


try:
    doc()
except Exception as err:
    print("DOC", type(err).__name__, str(err)[:160], flush=True)
if len(current) < 25:
    for base in ("https://storage.googleapis.com/data.gdeltproject.org/gdeltv2/", "https://data.gdeltproject.org/gdeltv2/"):
        try:
            archive(base)
            if current:
                break
        except Exception as err:
            print("Archive", base, type(err).__name__, str(err)[:160], flush=True)

if not current:
    raise SystemExit("No current metadata received. Keeping previous news.json.")
items = sorted(rows.values(), key=lambda x: x["seendate"], reverse=True)[:1000]
print(len(current), "received;", len(items), "retained;", items[0]["seendate"])
payload = {"source": "The GDELT Project https://www.gdeltproject.org/", "updatedAt": int(NOW.timestamp()*1000), "articles": items}
path.write_text(json.dumps(payload, ensure_ascii=False, indent=1)+"\n", encoding="utf-8")
