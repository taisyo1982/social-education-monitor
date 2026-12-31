#!/usr/bin/env python3
"""自治体公式採用情報の巡回・差分監視。候補抽出は確認補助であり、応募可否の保証ではない。"""
import argparse
import csv
import hashlib
import heapq
import io
import ipaddress
import json
import os
import re
import socket
import sqlite3
import sys
import time
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser
from zoneinfo import ZoneInfo

import httpx
from lxml import html
from pypdf import PdfReader

BASE = Path(__file__).resolve().parent
JST = ZoneInfo("Asia/Tokyo")
UA = "SocialEducationRecruitMonitor/1.0 (public recruitment information; low-rate)"
MAX_BYTES = 12 * 1024 * 1024
CORE = r"社会教育主事補?|社会教育士|社会教育職|社会教育専門|社会教育指導員"
FIELD = CORE + r"|生涯学習|公民館|社会教育施設|地域学校協働|青少年教育|青少年活動|社会教育事業|学芸員|図書館司書|文化振興|スポーツ振興|文化・スポーツ"
RECRUIT = r"採用|職員募集|職員を募集|職員の募集|職員公募|求人|任用|募集要項|募集要領|受験案内"
EDU = r"教育委員会|社会教育|生涯学習|公民館|教育文化|文化スポーツ"
NEWS = r"新着情報|新着一覧|お知らせ一覧|町からのお知らせ|市からのお知らせ|更新情報"
FIXED = r"会計年度任用|臨時職員|任期付[き]?職員|地域おこし協力隊|非常勤|契約社員"
REGULAR = r"正規職員|正職員|任期の定めなし|任期の定めのない|一般行政職|常勤職員"
AGE = r"(?:満\s*)?\d{2}\s*歳\s*(?:以下|未満|以上|まで)|(?:昭和|平成|令和)\s*\d{1,2}\s*年\s*(?:\d{1,2}\s*月\s*\d{1,2}\s*日\s*)?(?:以降|以後|以前|生まれ)|年齢不問|年齢制限なし|年齢の制限はありません"
DEADLINE = r"応募締切|募集締切|申込締切|申込期限|応募期限|受付期間|募集期間|申込期間|応募期間|申込受付期間|受付締切|受付期限|締切日|申込み期間"
DATE = r"(?:(?:令和|平成|昭和)\s*(?:元|\d{1,2})\s*年|20\d{2}\s*年)\s*\d{1,2}\s*月\s*\d{1,2}\s*日|20\d{2}[-/.]\d{1,2}[-/.]\d{1,2}"
DATE_RE = re.compile(DATE)


def norm(text):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text or "")).strip()


def now():
    return datetime.now(JST).isoformat(timespec="seconds")


def read_registry(path, expected):
    with path.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    if len(rows) != expected or len({r["code"] for r in rows}) != expected:
        raise ValueError(f"台帳件数またはコード重複の異常: {path}, {len(rows)}")
    for r in rows:
        if not r["homepage"].startswith("https://") or not r["name"]:
            raise ValueError(f"不正な台帳行: {r['code']}")
    return sorted(rows, key=lambda r: r["code"])


def canonical(url):
    p = urlsplit(url)
    if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password:
        raise ValueError("HTTP(S) 公開URLのみ")
    if p.port not in (None, 80, 443):
        raise ValueError("非標準ポート")
    return urlunsplit((p.scheme, p.netloc.lower(), p.path or "/", p.query, ""))


def hostkey(url):
    return (urlsplit(url).hostname or "").lower().removeprefix("www.")


def kind(label):
    label = norm(label)
    if re.search(RECRUIT, label): return "採用"
    if re.search(EDU, label): return "教育"
    if re.search(NEWS, label): return "新着"
    if re.search(r"サイトマップ|組織一覧|各課|行政情報|市政情報|町政情報|村政情報|市役所|町役場", label): return "探索"
    return ""


def priority(label, url, parent):
    label = norm(label)
    pdf = urlsplit(url).path.lower().endswith(".pdf")
    if re.search(r"ログイン|お問い合わせ|メール|申込フォーム|申請フォーム|SNS|動画", label): return 0
    if re.search(FIELD, label) and re.search(RECRUIT, label): return 120
    if re.search(FIELD, label): return 93 if parent == "採用" else 75
    if re.search(RECRUIT, label): return 85
    if re.search(EDU, label): return 72
    if re.search(NEWS, label): return 55
    if re.search(r"サイトマップ|組織一覧|各課の案内|行政情報|市政情報|町政情報|村政情報", label): return 45
    if parent == "採用" and pdf: return 80 if re.search(r"募集|要項|案内|試験|受験|詳細", label) else 38
    if parent in ("採用", "教育", "新着") and re.search(r"募集|要項|案内|試験|受験|詳細|一覧|次へ", label): return 48
    if re.search(r"saiyo|saiyou|recruit|bosyu|bosh[u]?u|shokuin", urlsplit(url).path, re.I): return 62
    return 0


@dataclass
class Page:
    url: str
    title: str
    text: str
    links: list
    pdf: bool = False


def decode_page(url, content, content_type=""):
    if content.startswith(b"%PDF") or "application/pdf" in content_type or urlsplit(url).path.lower().endswith(".pdf"):
        reader = PdfReader(io.BytesIO(content))
        if len(reader.pages) > 35:
            raise ValueError("PDFが35ページ超（手動確認）")
        text = "\n".join(p.extract_text() or "" for p in reader.pages)
        if len(norm(text)) < 30:
            raise ValueError("PDFの文字抽出不能（画像PDF等、手動確認）")
        return Page(url, Path(urlsplit(url).path).name, text, [], True)
    if "html" not in content_type and not content.lstrip().startswith(b"<"):
        raise ValueError("HTML/PDF以外")
    charset = re.search(r"charset\s*=\s*([\w-]+)", content_type, re.I)
    parser = html.HTMLParser(encoding=charset.group(1) if charset else None, no_network=True)
    root = html.fromstring(content, parser=parser)
    title = norm(" ".join(root.xpath("//title/text()")))
    headings = [norm(t.text_content()) for t in root.xpath("//h1|//h2")][:8]
    if headings:
        title = " / ".join(dict.fromkeys([*headings, title]))[:500]
    links = []
    for a in root.xpath("//a[@href]"):
        label = norm(a.text_content() or a.get("title") or " ".join(a.xpath(".//img/@alt")))
        try:
            target = canonical(urljoin(url, a.get("href")))
        except (ValueError, TypeError):
            continue
        if label and target != url:
            links.append((label[:250], target))
    for node in root.xpath("//script|//style|//noscript|//header|//footer|//nav|//aside"):
        node.drop_tree()
    main = root.xpath("//main|//*[@role='main']|//article")
    body = main[0] if main else root
    # HTMLのブロック境界を保持し、年齢条件や表の読み取りを補助する。
    for br in body.xpath(".//br"):
        br.tail = "\n" + (br.tail or "")
    text = "\n".join(norm(t) for t in body.itertext() if norm(t))
    if len(text) < 25:
        raise ValueError("ページ本文が空または動的レンダリング依存")
    return Page(url, title, text, list(dict.fromkeys(links)))


class Fetcher:
    def __init__(self, allowed, delay=1.0, allow_http=False):
        self.allowed = set(allowed)
        self.delay = delay
        self.allow_http = allow_http
        self.last = {}
        self.rules = {}
        self.client = httpx.Client(timeout=httpx.Timeout(12, connect=7), headers={"User-Agent": UA}, follow_redirects=False, trust_env=False)

    def close(self):
        self.client.close()

    def guard(self, url):
        url = canonical(url)
        p = urlsplit(url)
        if hostkey(url) not in self.allowed:
            raise ValueError("未登録ドメインへの遷移（要確認）: " + url)
        if p.scheme == "http" and not self.allow_http:
            raise ValueError("HTTPのみのURL（要確認）: " + url)
        for info in socket.getaddrinfo(p.hostname, p.port or (443 if p.scheme == "https" else 80), type=socket.SOCK_STREAM):
            if not ipaddress.ip_address(info[4][0]).is_global:
                raise ValueError("公開IP以外への接続を拒否")
        return url

    def raw(self, url, is_robots=False):
        for _ in range(6):
            url = self.guard(url)
            p = urlsplit(url)
            origin = f"{p.scheme}://{p.netloc}"
            if not is_robots:
                self.check_robots(url)
            wait = self.delay - (time.monotonic() - self.last.get(origin, 0))
            if wait > 0:
                time.sleep(wait)
            self.last[origin] = time.monotonic()
            with self.client.stream("GET", url) as response:
                if response.status_code in (301, 302, 303, 307, 308):
                    url = urljoin(url, response.headers["location"])
                    continue
                if is_robots and response.status_code in (404, 410):
                    return url, b"", "text/plain"
                response.raise_for_status()
                data = bytearray()
                limit = 512 * 1024 if is_robots else MAX_BYTES
                for chunk in response.iter_bytes():
                    data.extend(chunk)
                    if len(data) > limit:
                        raise ValueError("取得サイズ上限超過")
                return url, bytes(data), response.headers.get("content-type", "")
        raise ValueError("リダイレクト過多")

    def check_robots(self, url):
        p = urlsplit(url)
        origin = f"{p.scheme}://{p.netloc}"
        if origin not in self.rules:
            _, data, _ = self.raw(origin + "/robots.txt", True)
            parser = RobotFileParser()
            parser.parse(data.decode("utf-8", "replace").splitlines())
            self.rules[origin] = parser
            self.delay = max(self.delay, parser.crawl_delay(UA.split("/")[0]) or parser.crawl_delay("*") or 0)
        if not self.rules[origin].can_fetch(UA.split("/")[0], url):
            raise ValueError("robots.txtで対象外")

    def get(self, url):
        return decode_page(*self.raw(url))


def date_value(value):
    s = norm(value)
    m = re.fullmatch(r"(令和|平成|昭和)\s*(元|\d+)\s*年\s*(\d+)\s*月\s*(\d+)\s*日", s)
    try:
        if m:
            era, y, mo, day = m.groups()
            return date({"令和":2018, "平成":1988, "昭和":1925}[era] + (1 if y == "元" else int(y)), int(mo), int(day))
        nums = re.findall(r"\d+", s)
        if len(nums) == 3 and len(nums[0]) == 4:
            return date(*map(int, nums))
    except ValueError:
        pass
    return None


def evidence(text, pattern, radius=120, limit=4):
    s = norm(text)
    matches = []
    for m in re.finditer(pattern, s):
        piece = s[max(0, m.start()-radius):m.end()+radius]
        if piece not in matches:
            matches.append(piece)
        if len(matches) >= limit: break
    return matches


def age_label(age, birth_year, target_age, birth_date=None):
    if not age:
        return "年齢条件要確認"
    labels = []
    for a in age:
        if re.search(r"年齢不問|年齢制限なし|年齢の制限はありません", a):
            labels.append("年齢条件適合の可能性")
        m = re.search(r"(\d{2})\s*歳\s*(以下|未満|まで)", a)
        # 判定基準日が不明なので断定しない。
        if m:
            upper = int(m[1]) - (m[2] == "未満")
            labels.append("年齢上限対象外の可能性" if upper < target_age-1 else "年齢の基準日要確認" if upper < target_age else "年齢条件適合の可能性")
        m = re.search(r"(昭和|平成|令和)\s*(\d+)\s*年", a)
        if m and re.search("以降|以後", a):
            year = {"昭和":1925,"平成":1988,"令和":2018}[m[1]] + int(m[2])
            if year > birth_year:
                labels.append("年齢上限対象外の可能性")
            elif year < birth_year:
                labels.append("年齢条件適合の可能性")
            else:
                labels.append("生年月日・基準日要照合")
                if birth_date:
                    day = re.search(r"年\s*(\d+)\s*月\s*(\d+)\s*日", a)
                    if day:
                        try:
                            labels[-1] = "年齢条件適合の可能性" if birth_date >= date(year, int(day[1]), int(day[2])) else "年齢上限対象外の可能性"
                        except ValueError: pass
    return labels[0] if labels and len(set(labels)) == 1 else "年齢条件要確認（複数・不明）"


def candidate(page, origin, birth_year, target_age, birth_date=None):
    s = norm(page.text)
    title = norm(page.title + " " + origin)
    fields = list(dict.fromkeys(m.group() for m in re.finditer(FIELD, title + " " + s)))
    if not fields:
        return None
    preview = evidence(s, FIELD, 170, 6)
    local = " ".join(preview)
    if not (re.search(RECRUIT, title) or (re.search(RECRUIT, local) and (re.search(REGULAR, local) or re.search(FIXED, local) or re.search(r"受験資格|応募資格|締切|採用予定", local)))):
        return None
    if re.search(FIXED, title) and not re.search(REGULAR, title):
        employment = "有期・会計年度等（除外候補）"
    elif re.search(REGULAR, local + " " + title) and not re.search(FIXED, local + " " + title):
        employment = "正規の可能性"
    elif re.search(FIXED, local) and not re.search(REGULAR, local):
        employment = "有期の可能性（原文確認）"
    else:
        employment = "雇用形態要確認（混在含む）"
    age = list(dict.fromkeys(m.group() for m in re.finditer(AGE, s)))[:12]
    deadline_evidence = evidence(s, DEADLINE, 50, 8)
    # 締切の直後だけを読み、日付が一意でない・日付省略のときは要確認にする。
    end_dates = set()
    for m in re.finditer(DEADLINE, s):
        span = s[m.end():m.end()+100]
        dates = [date_value(x.group()) for x in DATE_RE.finditer(span)]
        dates = [d for d in dates if d]
        if dates:
            end_dates.add(dates[-1])
    deadline = next(iter(end_dates)).isoformat() if len(end_dates) == 1 else ""
    ended = bool(deadline and date.fromisoformat(deadline) < datetime.now(JST).date())
    age_status = age_label(age, birth_year, target_age, birth_date)
    # 日付はあくまで抽出候補。自動で通知対象から除外しない。
    tag = "要確認"
    if employment.startswith("有期・"): tag = "除外候補"
    elif ended: tag = "終了日候補あり"
    elif age_status == "年齢上限対象外の可能性": tag = "年齢要件に注意"
    elif employment == "正規の可能性" and age_status == "年齢条件適合の可能性": tag = "優先確認"
    elif re.search(CORE, title + " " + local): tag = "社会教育主事等・要詳細確認"
    content = {"url":page.url, "title":page.title, "terms":fields, "employment":employment, "age":age,
               "age_status":age_status,"deadline":deadline,"deadline_evidence":deadline_evidence,
               "salary_evidence":evidence(s, r"給料月額|基本給|初任給|給与", 70, 3),
               "job_evidence":evidence(s, r"業務内容|職務内容|仕事内容|勤務場所", 90, 3),
               "evidence":preview, "tag":tag}
    # 時間に依存するタグ以外の根拠が変わっていれば更新。
    stable = {k:v for k,v in content.items() if k not in ("tag", "age_status")}
    content["digest"] = hashlib.sha256(json.dumps(stable, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return content


def crawl(row, seeds, previous, args, fetcher_factory=Fetcher, resume=None):
    homes = [row["homepage"], *seeds]
    allowed = {hostkey(u) for u in homes}
    f = fetcher_factory(allowed, args.delay, args.allow_http)
    queue, seen, pages, errors, hits = [], set(), [], [], {}
    done = set((resume or {}).get("done_urls", []))
    queued = {}
    coverage = set((resume or {}).get("coverage", []))
    seq = 0

    def put(url, label, score, depth):
        nonlocal seq
        try: url = canonical(url)
        except ValueError: return
        if hostkey(url) not in allowed or url in seen or url in done or queued.get(url, -1) >= score: return
        queued[url] = score
        seq += 1
        heapq.heappush(queue, (-score, seq, url, label, depth))

    if resume:
        for item in resume.get("pending", []):
            put(item["url"],item["label"],item["score"],item["depth"])
        for e in resume.get("errors",[]):
            put(e["url"],"再確認",100,0)
    else:
        put(row["homepage"], "公式トップ", 150, 0)
        for u in seeds: put(u, "既知の公式ページ", 130, 0)
        for old in previous: put(old, "前回検出した募集", 125, 0)
    try:
        while queue and len(seen) < args.max_pages:
            neg_score, _, url, label, depth = heapq.heappop(queue)
            if url in seen or url in done or queued.get(url)!=-neg_score: continue
            seen.add(url)
            try:
                page = f.get(url)
                done.add(url)
                p_kind = kind(page.title) or kind(label)
                if p_kind in ("採用","教育","新着"):
                    coverage.add(p_kind)
                pages.append({"url":page.url,"title":page.title,"kind":p_kind or "その他"})
                hit = candidate(page, label, args.birth_year, args.target_age, args.birth_date)
                if hit:
                    hits[hit["url"]] = hit
                if depth < args.depth:
                    for link_label, link_url in page.links:
                        score = priority(link_label, link_url, p_kind)
                        if score:
                            put(link_url, link_label, score, depth+1)
            except Exception as exc:
                errors.append({"url":url,"reason":str(exc)[:350]})
    finally:
        f.close()
    pending = [{"url":u,"label":label,"score":-score,"depth":depth} for score,_,u,label,depth in sorted(queue) if u not in seen and u not in done and queued.get(u)==-score]
    remaining = len(pending)
    status = "確認範囲充足" if {"採用","教育","新着"} <= coverage and not errors and not remaining else "部分確認" if pages else "未確認"
    return {"code":row["code"],"name":row["name"],"prefecture":row["prefecture"],"status":status,
            "coverage":sorted(coverage),"pages":pages,"errors":errors,"queue_remaining":remaining,"pending":pending,"done_urls":sorted(done),"hits":list(hits.values()),"at":now()}


def setup(db):
    db.executescript("""
      PRAGMA journal_mode=DELETE;
      CREATE TABLE IF NOT EXISTS cursor(scope TEXT PRIMARY KEY, code TEXT);
      CREATE TABLE IF NOT EXISTS checks(code TEXT PRIMARY KEY, at TEXT, status TEXT, result TEXT);
      CREATE TABLE IF NOT EXISTS findings(code TEXT,url TEXT,digest TEXT,first_seen TEXT,last_seen TEXT,data TEXT,PRIMARY KEY(code,url));
      CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY,at TEXT,scope TEXT,report TEXT);
      CREATE TABLE IF NOT EXISTS outbox(id TEXT PRIMARY KEY, message TEXT, sent INTEGER DEFAULT 0);
    """)


def select_batch(db, rows, scope, count, retry_count, priorities):
    existing = db.execute("SELECT code FROM cursor WHERE scope=?", (scope,)).fetchone()
    last = existing[0] if existing else ""
    start = next((i for i,r in enumerate(rows) if r["code"] > last), 0)
    batch = (rows[start:] + rows[:start])[:min(count,len(rows))]
    used = {r["code"] for r in batch}
    rowmap = {r["code"]:r for r in rows}
    retry = []
    if retry_count:
        for code, in db.execute("SELECT code FROM checks WHERE status!='確認範囲充足' ORDER BY at,code"):
            if code in rowmap and code not in used:
                retry.append(rowmap[code]); used.add(code)
                if len(retry) >= retry_count: break
    priority_rows = [rowmap[c] for c in priorities if c in rowmap and c not in used]
    return batch, retry, priority_rows


def record(db, result):
    result_no_hits = {k:v for k,v in result.items() if k != "hits"}
    db.execute("INSERT OR REPLACE INTO checks VALUES (?,?,?,?)",
               (result["code"],result["at"],result["status"],json.dumps(result_no_hits,ensure_ascii=False)))
    changes = []
    for h in result["hits"]:
        old = db.execute("SELECT digest,first_seen FROM findings WHERE code=? AND url=?", (result["code"],h["url"])).fetchone()
        db.execute("INSERT OR REPLACE INTO findings VALUES (?,?,?,?,?,?)",
                   (result["code"],h["url"],h["digest"],old[1] if old else result["at"],result["at"],json.dumps(h,ensure_ascii=False)))
        if not old or old[0] != h["digest"]:
            changes.append({"type":"更新" if old else "新規検出", "name":result["name"], "prefecture":result["prefecture"],**h})
    return changes


def write_report(results, changes, next_code, scope, out, db):
    totals = Counter(r["status"] for r in results)
    prefs = [r for r in results if r["code"].startswith("P")]
    attempted = [r for r in results if not r["code"].startswith("P")]
    # 集計上の「閲覧済み」は少なくとも本文を取得した自治体。完全網羅とは別。
    lines = [f"# 社会教育系採用監視 — {datetime.now(JST):%Y-%m-%d %H:%M JST}", "",
        f"- 対象: {scope} / 今回自治体巡回 {len(attempted)} / 本文取得 {sum(bool(r['pages']) for r in attempted)}",
        f"- 確認範囲充足 {sum(r['status']=='確認範囲充足' for r in attempted)} / 部分・未確認 {sum(r['status']!='確認範囲充足' for r in attempted)}",
        f"- 都道府県横断: {len(prefs)}件試行 / 本文取得 {sum(bool(r['pages']) for r in prefs)}",
        f"- 変更・新規候補: {len(changes)} 件（求人の確定数ではありません）",
        f"- 次回開始: {next_code}", "", "## 新規・更新候補", ""]
    for c in sorted(changes,key=lambda x: (x["tag"] not in ("優先確認","社会教育主事等・要詳細確認"),x["prefecture"],x["name"])):
        lines += [f"### {c['type']}｜{c['prefecture']} {c['name']}｜{c['tag']}",
                  f"- 公式URL: {c['url']}",f"- ページ名: {c['title']}",f"- 職種語: {'、'.join(c['terms'])}",
                  f"- 雇用形態: {c['employment']}",f"- 年齢: {c['age_status']}／{'、'.join(c['age']) or '記載抽出なし'}",
                  f"- 締切候補: {c['deadline'] or '要確認'}",
                  f"- 根拠抜粋: {' / '.join(c['evidence'][:2]) or '本文を確認'}",
                  f"- 給与等: {' / '.join(c['salary_evidence'][:1]) or '要確認'}",
                  f"- 業務等: {' / '.join(c['job_evidence'][:1]) or '要確認'}",""]
    if not changes: lines += ["新規・更新候補は検出されませんでした。未確認範囲は求人なしとは判定しません。", ""]
    lines += ["## 実行記録（全試行自治体・都道府県）",""]
    for r in results:
        lines.append(f"- {r['code']} {r['name']}｜{r['status']}｜{len(r['pages'])}頁／探索残 {r['queue_remaining']}｜{'・'.join(r['coverage']) or '対象区分未把握'}")
        lines += [f"  - [{p['kind']}] {p['url']}" for p in r["pages"]]
        lines += [f"  - 未取得: {e['url']} — {e['reason']}" for e in r["errors"]]
    out.mkdir(parents=True,exist_ok=True)
    report = "\n".join(lines) + "\n"
    (out/"latest.md").write_text(report,encoding="utf-8")
    (out/"latest.json").write_text(json.dumps({"at":now(),"scope":scope,"next":next_code,"results":results,"changes":changes},ensure_ascii=False,indent=2),encoding="utf-8")
    with (out/"coverage.csv").open("w",encoding="utf-8-sig",newline="") as fh:
        w = csv.writer(fh); w.writerow(["code","last_checked","status","pages","errors","remaining"])
        for code, at, status, result in db.execute("SELECT code,at,status,result FROM checks ORDER BY code"):
            r=json.loads(result); w.writerow([code,at,status,len(r["pages"]),len(r["errors"]),r["queue_remaining"]])
    return report, totals


def notify_outbox(db):
    token = os.environ.get("LINE_CHANNEL_ACCESS_TOKEN")
    uid = os.environ.get("LINE_USER_ID")
    if not token or not uid:
        print("LINE未設定：結果はレポートに保存（通知未送信）")
        return
    for rid, msg in db.execute("SELECT id,message FROM outbox WHERE sent=0 ORDER BY id").fetchall():
        # LINE本文は長さ上限を超えないようにする。詳細はレポートへ。
        import uuid
        headers={"Authorization":f"Bearer {token}","X-Line-Retry-Key":str(uuid.uuid5(uuid.NAMESPACE_URL,rid))}
        with httpx.Client(timeout=20) as client:
            response=client.post("https://api.line.me/v2/bot/message/push",headers=headers,json={"to":uid,"messages":[{"type":"text","text":msg[:4900]}]})
        if response.status_code!=409: response.raise_for_status()
        db.execute("UPDATE outbox SET sent=1 WHERE id=?", (rid,)); db.commit()


def run(args):
    all_rows = read_registry(BASE/"data"/"municipalities.csv",1741)
    pref_rows = read_registry(BASE/"data"/"prefectures.csv",47)
    seeds = json.loads((BASE/"data"/"seeds.json").read_text(encoding="utf-8"))
    rows = all_rows if args.scope=="all" else [r for r in all_rows if r["prefecture"]==args.scope]
    if not rows: raise ValueError("対象都道府県が見つかりません")
    args.state.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect(args.state/"monitor.sqlite3")
    setup(db)
    try:
        batch,retry,pri=select_batch(db,rows,args.scope,args.batch,args.retry,["015121","016080","016624","016632"])
        selected=batch+retry+pri
        if args.prefectures: selected += pref_rows if args.scope=="all" else [r for r in pref_rows if r["prefecture"]==args.scope]
        tasks={}
        for row in selected:
            old=[r[0] for r in db.execute("SELECT url FROM findings WHERE code=? ORDER BY last_seen DESC LIMIT 4",(row["code"],))]
            resume = None
            if row["code"] in {r["code"] for r in retry}:
                rec=db.execute("SELECT result FROM checks WHERE code=?",(row["code"],)).fetchone()
                if rec:
                    prior=json.loads(rec[0])
                    if prior.get("pending") or prior.get("errors"):
                        resume=prior
            tasks[row["code"]]=(row,seeds.get(row["code"],[]),old,resume)
        results_by={}
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            future={pool.submit(crawl,task[0],task[1],task[2],args,resume=task[3]):code for code,task in tasks.items()}
            for fut in as_completed(future):
                code=future[fut]
                try: result=fut.result()
                except Exception as exc:
                    row=tasks[code][0]
                    result={"code":code,"name":row["name"],"prefecture":row["prefecture"],"status":"未確認","coverage":[],"pages":[],"errors":[{"url":row["homepage"],"reason":str(exc)[:350]}],"queue_remaining":0,"hits":[],"at":now()}
                results_by[code]=result
                print(code,result["name"],result["status"],len(result["pages"]),flush=True)
        results=[results_by[r["code"]] for r in selected]
        changes=[]
        for result in results: changes.extend(record(db,result))
        last=batch[-1]["code"]
        db.execute("INSERT OR REPLACE INTO cursor VALUES (?,?)",(args.scope,last))
        nxt=next((r for r in rows if r["code"]>last),rows[0])
        next_code=f"{nxt['code']} {nxt['prefecture']}{nxt['name']}"
        report,_=write_report(results,changes,next_code,args.scope,args.state,db)
        rid=now()+"-"+args.scope
        db.execute("INSERT OR REPLACE INTO runs VALUES (?,?,?,?)",(rid,now(),args.scope,report))
        db.execute("DELETE FROM runs WHERE id NOT IN (SELECT id FROM runs ORDER BY at DESC LIMIT 30)")
        db.execute("DELETE FROM outbox WHERE sent=1 AND id NOT IN (SELECT id FROM outbox WHERE sent=1 ORDER BY id DESC LIMIT 30)")
        interesting=[c for c in changes if c["tag"] not in ("除外候補","終了日候補あり","年齢要件に注意")]
        msg=f"社会教育採用監視 {datetime.now(JST):%m/%d %H:%M}\n今回 {len(batch)}自治体＋再確認{len(retry)}＋重点{len(pri)}\n本文取得 {sum(bool(r['pages']) for r in results if not r['code'].startswith('P'))}自治体\n都道府県 {sum(r['code'].startswith('P') for r in results)}件試行\n新規・更新候補 {len(changes)}件（優先・要確認 {len(interesting)}件）\n次回 {next_code}"
        for c in interesting[:8]:
            msg+=f"\n\n{c['name']}｜{c['tag']}\n{c['age_status']}\n{c['url']}"
        if os.environ.get("REPORT_URL"): msg+="\n\n詳細: "+os.environ["REPORT_URL"]
        if args.notify and os.environ.get("LINE_CHANNEL_ACCESS_TOKEN") and os.environ.get("LINE_USER_ID"):
            db.execute("INSERT OR IGNORE INTO outbox(id,message) VALUES (?,?)",(rid,msg))
        db.commit()
        if args.notify: notify_outbox(db)
        print(msg)
    finally: db.close()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--scope",default="all",help="all または都道府県名")
    p.add_argument("--batch",type=int,default=100)
    p.add_argument("--retry",type=int,default=8)
    p.add_argument("--workers",type=int,default=6)
    p.add_argument("--max-pages",type=int,default=18)
    p.add_argument("--depth",type=int,default=3)
    p.add_argument("--delay",type=float,default=1.2)
    p.add_argument("--birth-year",type=int,default=1982)
    p.add_argument("--target-age",type=int,default=45)
    p.add_argument("--birth-date",type=date.fromisoformat,default=None)
    p.add_argument("--state",type=Path,default=BASE/"state")
    p.add_argument("--prefectures",action="store_true")
    p.add_argument("--allow-http",action="store_true")
    p.add_argument("--notify",action="store_true")
    a=p.parse_args()
    if a.batch<1 or a.retry<0 or not 1<=a.workers<=12 or not 1<=a.max_pages<=60 or a.delay<1 or a.depth<0:
        p.error("batch>=1, retry>=0, workers=1..12, max-pages=1..60, delay>=1, depth>=0")
    if a.birth_date and a.birth_date.year!=a.birth_year: p.error("生年月日の年が不一致")
    run(a)


if __name__=="__main__": main()
