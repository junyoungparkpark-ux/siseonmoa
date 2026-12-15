"""Media Cloud coverage pilot. Publishes only aggregate coverage counts, never article content or the API key."""
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

CORE = [
 [
  "kh",
  "경향신문",
  "khan.co.kr"
 ],
 [
  "hk",
  "한겨레",
  "hani.co.kr"
 ],
 [
  "cs",
  "조선일보",
  "chosun.com"
 ],
 [
  "jo",
  "중앙일보",
  "joongang.co.kr"
 ],
 [
  "da",
  "동아일보",
  "donga.com"
 ],
 [
  "kb",
  "KBS",
  "kbs.co.kr"
 ],
 [
  "mb",
  "MBC",
  "imbc.com"
 ],
 [
  "sb",
  "SBS",
  "sbs.co.kr"
 ],
 [
  "jt",
  "JTBC",
  "jtbc.co.kr"
 ],
 [
  "yn",
  "연합뉴스",
  "yna.co.kr"
 ]
]
ROOT = "https://search.mediacloud.org/api/"
LAST = 0
KEY = os.environ.get("MEDIACLOUD_API_KEY", "").strip()
STATE = Path("mediacloud-status.json")

def request(endpoint, **params):
    global LAST
    if LAST:
        time.sleep(max(0,31-(time.monotonic()-LAST)))
    LAST=time.monotonic()
    u=ROOT+endpoint+"?"+urllib.parse.urlencode(params)
    r=urllib.request.Request(u,headers={"Authorization":"Token "+KEY,"Accept":"application/json","User-Agent":"Siseonmoa coverage pilot/1.0"})
    with urllib.request.urlopen(r,timeout=25) as response:
        blob=response.read(5_000_001)
    if len(blob)>5_000_000:
        raise ValueError("response_too_large")
    return json.loads(blob)

def host(value):
    if not isinstance(value,str) or not value:
        return ""
    try:
        return (urllib.parse.urlsplit(value if "://" in value else "https://"+value).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""

def matches(value,domain):
    h=host(value)
    return h==domain or h.endswith("."+domain)

def source_ids(data,domain):
    result=set()
    for row in data.get("results",[]):
        if not isinstance(row,dict):
            continue
        if any(matches(row.get(k),domain) for k in ("name","domain","url","homepage","media_url")):
            v=row.get("id")
            if type(v) is int and v>0:
                result.add(v)
    return sorted(result)

def now():
    return dt.datetime.now(dt.timezone.utc)

def run():
    try:
        previous=json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError,ValueError):
        previous={}
    old={r["domain"]:r for r in previous.get("sources",[]) if isinstance(r,dict) and "domain" in r}
    status={"schema":1,"checkedAt":int(now().timestamp()*1000),"status":"awaiting_key","source":"Media Cloud (aggregate coverage only)","sources":[]}
    for _,name,domain in CORE:
        status["sources"].append(dict(old.get(domain,{}),name=name,domain=domain))
    if not KEY:
        return status
    status["status"]="checking"
    if int(previous.get("retryAfter",0))>status["checkedAt"]:
        status["status"]="rate_limited"
        status["retryAfter"]=previous["retryAfter"]
        return status
    # Only five sources per run, ordered by oldest attempt. Request cap: ten.
    targets=sorted(status["sources"],key=lambda r:r.get("checkedAt",0))[:5]
    end=now().date()
    start=end-dt.timedelta(days=3)
    for row in targets:
        row["checkedAt"]=int(now().timestamp()*1000)
        row["windowStart"]=start.isoformat()
        row["windowEnd"]=end.isoformat()
        row.pop("count",None)
        row.pop("error",None)
        try:
            ids=row.get("ids",[])
            if not ids:
                directory=request("sources/sources/",name=row["domain"],platform="online_news",limit=100,offset=0)
                ids=source_ids(directory,row["domain"])
                row["ids"]=ids
            if not ids:
                row["status"]="directory_no_match"
                continue
            answer=request("search/total-count",start=start.isoformat(),end=end.isoformat(),q="*",platform="onlinenews-mediacloud",ss=",".join(map(str,ids)))
            count=answer.get("count")
            if type(count) is not int or count<0:
                raise ValueError("invalid_count")
            row["count"]=count
            row["status"]="available" if count else "no_recent_matches"
        except urllib.error.HTTPError as err:
            row["status"]="error"
            row["error"]="HTTP "+str(err.code)
            if err.code in (401,403,429):
                status["status"]="rate_limited" if err.code==429 else "authorization_error"
                if err.code==429:
                    retry=err.headers.get("Retry-After","") if err.headers else ""
                    delay=max(3600,int(retry)) if retry.isdigit() else 3600
                    status["retryAfter"]=int(now().timestamp()*1000)+delay*1000
                break
        except (OSError,ValueError,TypeError,KeyError) as err:
            row["status"]="error"
            row["error"]=type(err).__name__
    if status["status"]=="checking":
        status["status"]="checked_partial" if any(not r.get("checkedAt") for r in status["sources"]) else "checked"
    return status

if "--self-test" in sys.argv:
    assert source_ids({"results":[{"id":1,"name":"news.kbs.co.kr"},{"id":2,"name":"fake-kbs.co.kr"}]},"kbs.co.kr")==[1]
    assert not matches("https://kbs.co.kr.example.com","kbs.co.kr")
    assert len(CORE)==10
    print("Media Cloud coverage self-tests passed.")
else:
    result=run()
    STATE.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print("Media Cloud coverage:",result["status"],";",sum(r.get("status")=="available" for r in result["sources"]),"of 10 with recent matches")
