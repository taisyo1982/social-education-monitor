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
import shutil
import subprocess
import tempfile
import time
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from dataclasses import dataclass
from copy import copy
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit, parse_qsl, urlencode, unquote
from urllib.robotparser import RobotFileParser
from zoneinfo import ZoneInfo

import httpx
import job_alerts
from lxml import html
from pypdf import PdfReader

BASE = Path(__file__).resolve().parent
JST = ZoneInfo("Asia/Tokyo")
UA = "SocialEducationRecruitMonitor/1.2 (public recruitment information; low-rate)"
MAX_BYTES = 12 * 1024 * 1024
CORE = r"社会教育主事補?|社会教育士|社会教育職|社会教育専門|社会教育指導員"
FIELD = CORE + r"|生涯学習|公民館|社会教育施設|地域学校協働|青少年教育|青少年活動|社会教育事業|学芸員|図書館司書|文化振興|スポーツ振興|文化・スポーツ"
RECRUIT = r"採用|職員募集|職員を募集|職員の募集|職員公募|求人|任用|募集要項|募集要領|受験案内|社会教育主事補?の?募集|社会教育士の?募集|社会教育指導員の?募集|学芸員の?募集|司書の?募集"
EDU = r"教育委員会|社会教育|生涯学習|公民館|教育文化|文化スポーツ"
NEWS = r"新着情報|新着一覧|お知らせ一覧|町からのお知らせ|市からのお知らせ|更新情報"
FIXED = r"会計年度(?:任用)?職員|会計年度任用|臨時職員|任期付[き]?職員|任期の定め(?:が)?ある|任期の定めあり|地域おこし協力隊|非常勤|契約社員"
REGULAR = r"正規職員|正職員|任期の定めなし|任期の定めのない|一般行政職|(?<!非)常勤職員"
AGE = r"(?:満\s*)?\d{2}\s*歳\s*(?:以下|未満|以上|まで)|(?:昭和|平成|令和)\s*\d{1,2}\s*年\s*(?:\d{1,2}\s*月\s*\d{1,2}\s*日\s*)?(?:以降|以後|以前|生まれ)|年齢不問|年齢制限なし|年齢の制限はありません"
AGE += r"|(?:19|20)\d{2}\s*年\s*(?:\d{1,2}\s*月\s*\d{1,2}\s*日\s*)?(?:以降|以後|以前|生まれ)|\d{2}\s*(?:歳)?\s*[~〜～–−-]\s*\d{2}\s*歳"
DEADLINE = r"応募締切日?|募集締切日?|申込締切日?|申込期限|応募期限|受付期間|募集期間|申込期間|応募期間|申込受付期間|受付締切日?|受付期限|締切日|申込み期間"
DATE = r"(?:(?:令和|平成|昭和)\s*(?:元|\d{1,2})\s*年|20\d{2}\s*年)\s*\d{1,2}\s*月\s*\d{1,2}\s*日|20\d{2}[-/.]\d{1,2}[-/.]\d{1,2}"
DATE_RE = re.compile(DATE)
VERSION = 15
RELEASE = "v1.2"
RESULT_PAGE = r"(?:最終|第[12一二]次|補欠)?合格者|合格発表|採用試験実施状況|選考結果|試験結果"
TEACHER = r"教員採用|教職員採用|教諭採用|教員選考|教員候補|教職員募集"
OTHER_JOB = r"土木技師|土木技術|建築技術|機械技術|電気技術|保育士|看護師|薬剤師|医師|保健師|栄養士|消防吏員|測量技師|水産技師|給食調理員"
FORM = r"履歴書|申込書|申請書|職務経歴書|記載例|受験票|面接カード|活動・調査等経歴書"
CLOSED = r"(?:受付|募集|応募|申込(?:み)?)(?:期間)?(?:は|を|が)?(?:終了(?!後|前|予定|時|まで)|締め切|締切済)|現在(?:は)?応募終了|募集終了いたしました"
CLOSED_TITLE = CLOSED + r"|[【\[（(]\s*(?:終了|締切済|受付終了)\s*[】\]）)]|(?:募集|受付)終了$"
AGE_EXCEPTION = r"年齢(?:条件|要件|制限)?(?:に|が|を|は|の)?(?:[^。\n]{0,45}?(?:該当しない|該当しなかった|満たさない|超える|超過|外れる|対象外|合わない|上回る|問わず)[^。\n]{0,35}?(?:ご相談|御相談|応相談|相談可|相談に応じ|相談してください|相談下さい|相談ください)|\s*(?:について(?:は)?|に関して(?:は)?)?\s*(?:ご相談|御相談|応相談|相談可|相談に応じ|相談してください|相談下さい|相談ください))|年齢(?:条件|要件|制限)?[^。\n]{0,25}?(?:例外規定|制限を緩和|弾力的)"
FIXED_PERIOD = r"(?:雇用|任用|契約)期間\s*[:：]?\s*(?:"+DATE+r")\s*(?:\([^)]{1,4}\))?\s*[~〜～–−-]\s*(?:"+DATE+r")"
CONSULT_TAG = "年齢条件相談可（要確認）"
DETAIL = r"受験資格|応募資格|応募要件|受験要件|募集要領|募集要項|実施要領|募集締切|採用予定日|採用予定人数|採用予定者数|職務内容|業務内容"
SPECIAL = r"学芸員|図書館司書"
CATEGORIES = ("採用","教育","新着")
INTERVIEW = r"職員インタビュー|先輩職員|働いている職員の様子|職員の声|職員に聞いて|仕事紹介|職員紹介"
ARCHIVE = r"過去の(?:職員)?採用|過年度|採用試験の実施状況|過去の試験|アーカイブ|バックナンバー"
ENTRY = {
    "採用": r"(?:市|町|村|道|県|区)?職員採用(?:試験)?(?:情報|案内)?|採用情報|職員(?:を|の)?募集(?:情報|案内|します)?|正規職員(?:採用)?|正職員(?:の募集|募集|採用)?|人事・採用|職員採用・人事|人事(?:・|・職員)?採用(?:情報)?|職員採用情報一覧|職員募集情報一覧|職員採用・募集情報|採用・募集情報|職員採用試験のご案内|職員採用試験案内|職員採用について|職員募集について|職員採用情報について|職員採用試験情報|正規職員採用情報|正職員採用情報|採用試験情報|職員採用・人事情報|職員の採用",
    "教育": r"教育委員会(?:事務局)?(?:社会教育部|教育部)?(?:社会教育課|生涯学習課)?|(?:教育部)?(?:社会教育|生涯学習)(?:課|文化課|推進課|係|部|について)?|教育委員会の概要|教育委員会について|教育委員会(?:事務局)?のページ|社会教育・生涯学習|生涯学習・社会教育|社会教育・文化|生涯学習・文化",
    "新着": r"新着(?:情報|一覧|記事)?|最新情報|お知らせ(?:一覧|情報)?|更新情報|市からのお知らせ|町からのお知らせ|村からのお知らせ|新着情報一覧|お知らせ・新着情報|新着・更新情報|新着のお知らせ|最新のお知らせ",
}
# 採用目的と明らかに異なる文書。曖昧な添付ファイルは採用ページの文脈で扱う。
NON_RECRUIT = r"教育委員会(?:会議|定例会|臨時会|議事録|会議録|開催結果|点検)|会議録|議事録|点検[・･と及び]?評価|社会教育(?:中期|推進|基本)*計画|生涯学習(?:推進|基本|中期)*計画|新着図書|閲覧雑誌|図書案内|利用予約|施設予約|指定管理者|入札|仕様書|企画書作成要領|選定委員会|定員適正化|人材育成(?:基本)?方針|人事異動|特定事業主行動計画|給与公表|人事行政の運営等の状況|町内事業者の求人|市内事業者の求人|民間求人|民間企業求人|町内企業求人|近隣企業求人|消防団員募集|ボランティア募集|参加者募集|講座受講者募集"
NON_RECRUIT_PATH = r"kaigiroku|kyouikuiinkaigi|kyouikuiinkaikaisaikekka|tenken[_-]?(?:hyouka|hyoka)|hyoukahoukoku|tekiseika|tokuteijigyounushi|jinzaiikusei|/riyou/yoyaku/|/shite_kan/|/minkankyujin/|/chonaikigyo/|/kinrinkigyo/|/gikaidayori/|/gikai-dayori/"
JOB_PATH = r"(?:^|[/_-])(?:saiyo(?:u)?|recruit(?:ment)?|shokuinsaiyo(?:u)?|syokuinsaiyo(?:u)?|seisyokuin|seikisyokuin|shokuinbosyu|syokuinbosyu|jinji[_-]saiyo(?:u)?)(?:[/_.-]|$)"
CORE_PATH = r"syakaikyouikushuji|shakaikyoikushuji|syakaisyuji|shakaishuji"
HIRING_CUE = r"職員(?:採用|募集|公募|を募集|の募集)|採用(?:試験|予定|資格|募集|要項|要領)|正(?:規)?職員|受験案内|募集要(?:項|領)|応募資格|採用情報"
# 集落支援員は正規職員の根拠がなければ参考扱い（役割名だけで有期と断定しない）。
SUPPORT_ROLE = r"集落支援員"
ENTRY_PATH = r"/(?:kyoikuiinkai|kyouikuiinkai|kyoiku_iinkai|shakaikyoiku|syakaikyouiku|shogaigakushu|syougai_gakusyuu|saiyo|saiyou|recruit|recruitment|seisyokuin|seikisyokuin)(?:/(?:index\.html?)?)?$"
NON_EMPLOYMENT = r"ネーミング\s*ライツ|命名権|(?:生涯学習)?リーダーバンク|講師(?:・指導者)?(?:バンク|登録)|指導者登録(?:制度|者)?|体験講座(?:の)?指導講師募集"
PERSONNEL_CUE = r"職員(?:の|を)?(?:採用|募集|公募)|採用(?:試験|予定日|予定人数|予定者数|人員|区分|年月日)|受験資格|任用資格|雇用形態|雇用期間|任用期間|勤務時間|給料月額|基本給|初任給|正規職員|正職員|会計年度任用職員|任期の定め"
OFFTOPIC_PATH = r"/(?:hospital|byoin|byouin|shobo|shoubou|shobohonbu|syobo|syoubou|firedep|firedepartment|kotsu|koutuu|koutsu|subway|suido|suidou)(?:[/_.-]|$)"
OFFTOPIC_TITLE = r"(?:病院|消防|交通局|地下鉄|水道局)(?:の)?(?:職員|採用|募集)|看護(?:師|職員)|消防吏員|薬剤師|医師"
RESULT_FILE = r"(?:goukakusya|goukakusha|gokakusha|gokakusya|goukakuhappyou|goukaku_happyou|kango_recruit)(?:[_.-]|$)"
NONJOB_TAG = "非職員募集（対象外）"
ACTION_TAGS = {CONSULT_TAG, "優先確認", "社会教育主事等・要詳細確認", "要確認"}



def norm(text):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text or "")).strip()


# PDFの段組み・字間調整による分割だけを既知の語単位で補正する。
PDF_TERMS = (
    "ネーミングライツ","リーダーバンク","指導者登録制度","社会教育主事任用資格","社会教育主事","社会教育士","社会教育事業","社会教育施設",
    "地域学校協働","生涯学習","学芸員","図書館司書","公民館",
    "業務内容","職務内容","仕事内容","勤務場所","応募要件","応募資格","受験資格",
    "採用区分","採用人員","採用予定数","採用予定日","採用年月日",
    "募集期間","受付期間","応募期間","申込期間","申込み期間","募集締切日","応募締切日","試験日","試験実施日","試験会場","募集開始日","提出書類","選考方法",
    "給料月額","給与","基本給","初任給","大卒","短大卒","正職員","正規職員",
    "会計年度任用職員","任用期間","雇用期間","年齢条件","年齢制限","年齢要件",
    "採用者決定まで","合格者が採用予定者数に達するまで",
)
PDF_JOIN = [(re.compile(r"\s*".join(map(re.escape,w))),w)
            for w in sorted(PDF_TERMS,key=len,reverse=True)]

def pdf_text(text):
    text=norm(text)
    for pattern,word in PDF_JOIN:
        text=pattern.sub(word,text)
    text=re.sub(r"(昭|平|令)\s*(和|成)",r"\1\2",text)
    text=re.sub(r"(?<=\d)\s+(?=\d\s*[年月日])","",text)
    return text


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
    # 追跡用パラメータのみ除去。自治体CMSのcontent/id等は保持。
    q = p.query
    if re.search(r"(?:^|&)(?:utm_[^=]+|fbclid|gclid)=", q, re.I):
        q = urlencode([(k,v) for k,v in parse_qsl(q,keep_blank_values=True)
                       if not re.match(r"utm_|fbclid$|gclid$",k,re.I)])
    path=re.sub(r"%[0-9a-fA-F]{2}",lambda m:m.group().upper(),p.path or "/")
    return urlunsplit((p.scheme, p.netloc.lower(), path, q, ""))


def hostkey(url):
    return (urlsplit(url).hostname or "").lower().removeprefix("www.")


def kind(label):
    label = norm(label)
    if re.search(TEACHER, label) and not re.search(FIELD, label): return ""
    if re.search(RECRUIT, label): return "採用"
    if re.search(EDU, label): return "教育"
    if re.search(NEWS, label): return "新着"
    if re.search(r"サイトマップ|組織一覧|各課|行政情報|市政情報|町政情報|村政情報|市役所|町役場", label): return "探索"
    return ""


def entry_kind(label):
    label=norm(label)
    # CMSごとのタイトル区切り・末尾の自治体名を除去。本文全体の語では判定しない。
    label=re.split(r"\s*[|｜]\s*|\s*/\s*|\s+[-－]\s+|\s*[»›≫]\s*",label,maxsplit=1)[0].strip()
    label=re.sub(r"^(?:北海道)?[一-龯ぁ-んァ-ヶ]{1,12}[市町村]の(?=職員|採用|教育|新着|お知らせ)","",label)
    # 自治体の正式名を含む入口見出しに対応（個別職種・年度・結果を入口としない）。
    label=re.sub(r"^(?:北海道)?[一-龯ぁ-んァ-ヶ]{1,12}[市町村](?:の)?(?=職員|正規職員|正職員|採用情報)","",label)
    if re.fullmatch(r"採用情報\s*\(職員\)|人事・職員採用|人事・採用・職員|職員採用・給与・定員|人事・給与・採用|採用・人事|採用・職員|役場職員|町職員|市職員募集|職員等(?:採用|募集)(?:情報)?|職員等採用募集(?:\(まとめ\))?|職員の募集及び採用情報|職員・臨時職員の募集|職員の募集情報|職員募集情報一覧|職員採用ポータル|募集・採用情報|資格・採用|職員(?:の)?採用情報(?:ページ)?|職員採用資格試験情報のお知らせ|職員の募集一覧|採用・募集",label):
        return "採用"
    if re.fullmatch(r"新着更新情報|新着・更新情報一覧|新着一覧|お知らせ一覧ページ|更新順の新着情報一覧|行政からのお知らせ",label):
        return "新着"
    if re.fullmatch(r"教育委員会・社会教育部|教育委員会教育グループ|教育委員会教育課社会教育担当|教育委員会社会教育係|社会教育関連|社会教育に関すること|社会教育課の業務内容",label):
        return "教育"
    for k,pattern in ENTRY.items():
        if re.fullmatch(pattern,label):
            return k
    if re.fullmatch(r"採用情報(?:・募集)?|職員(?:採用|募集)(?:情報)?(?:の)?(?:一覧|ページ|トップ)|(?:職員|人事)・(?:採用|募集)(?:情報)?|人事[・、]職員(?:採用|募集)|人事・職員情報|職員採用情報・試験情報|(?:職員採用(?:試験)?|職員募集)\s*\((?:正規職員|正職員)\)|職員(?:採用|募集)・人事",label):
        return "採用"
    if re.fullmatch(r"(?:社会教育|生涯学習)(?:・(?:文化|スポーツ|文化スポーツ|社会教育|生涯学習))?(?:課|係|担当|情報|のページ)?|教育委員会(?:事務局)?(?:の)?(?:組織|紹介|案内)|公民館(?:一覧|情報)",label):
        return "教育"
    if re.fullmatch(r"(?:市|町|村|教育委員会)の(?:新着情報|お知らせ)|新着記事一覧|お知らせ・募集|お知らせ一覧|新着情報・お知らせ",label):
        return "新着"
    return ""


def entry_path_kind(url):
    path=unquote(urlsplit(url).path).lower()
    if re.search(r"/(?:faq|tag|tags|search)(?:[/_.-]|$)",path): return ""
    if re.search(r"/(?:saiyo(?:u)?|recruit(?:ment)?|shokuinsaiyo(?:u)?|syokuinsaiyo(?:u)?|seisyokuin|seikisyokuin|saiyou?j(?:y)?ouhou|shokuinbosyu|syokuinbosyu|shokuinsaiyoujyouhou|jinji[_-]shokuin|jinji[_-]saiyo(?:u)?|jinji[_-]saiyo[_-]shokuin|employment|職員募集)(?:/(?:index\.html?)?)?$",path): return "採用"
    if re.search(r"/(?:kyoikuiinkai|kyouikuiinkai|kyoiku_iinkai|shakaikyoiku|shakaikyouiku|syakaikyouiku|syakaikyoiku|shogaigakushu(?:u)?|syogaigakushu|syougaigakusyuu|syougaigakusyu|shogai_gakushu|shakai|教育委員会)(?:/(?:index\.html?)?)?$",path): return "教育"
    if re.search(r"/(?:whatsnew|news_?list|shinchaku|news|oshirase|topics|new_info|newstopics|backnumber)(?:\.html?|/(?:index\.html?)?)?$",path) or re.search(r"/soshiki/list1-1\.html$",path): return "新着"
    return ""


def archive_variant(url):
    """同一新着一覧のページ送り・月別・カテゴリ別。個別記事のIDは対象外。"""
    p=urlsplit(url); path=unquote(p.path).lower()
    q=dict(parse_qsl(p.query))
    if any(k in q for k in ("id","content","news","article")): return ""
    if re.search(r"/(?:news|oshirase|whatsnew|backnumber|new_info|topics|newstopics|docs)(?:[/_.-]|$)",path) and any(k in q for k in ("d","date","month","year","c","cat","category","p","page","os","f")):
        return p.netloc+path.rstrip("/").removesuffix("/index.html")
    if re.search(r"/(?:more(?:@docs(?:_\d+)?)?|index)(?:\.p\d+|-\d+)\.html$",path):
        return p.netloc+re.sub(r"(?:\.p\d+|-\d+)\.html$",".html",path)
    if re.search(r"/more@docs(?:_\d+)?\.html$",path):
        return p.netloc+path
    return ""


def directory_family(url):
    """末尾スラッシュ/index.htmlの別表記候補。URLを同一視せず取得順の調整だけに使う。"""
    p=urlsplit(url)
    path=re.sub(r"/index\.html?$","/",p.path,flags=re.I).rstrip("/")
    return (p.scheme,p.netloc,path,p.query)


def fiscal_priority(label,url):
    """年度の明記された採用資料を優先。日付なし・随時募集は低評価にしない。"""
    today=datetime.now(JST).date()
    current=today.year-(today.month<4)
    name=unquote(urlsplit(url).path).rsplit("/",1)[-1]
    years=[2018+int(x) for x in re.findall(r"令和\s*(\d{1,2})\s*年度",label)]
    years += [int(x) for x in re.findall(r"(?<!\d)(20\d{2})年度",label)]
    years += [2018+int(x) for x in re.findall(r"(?:^|[_-])(?:R|reiwa)(\d{1,2})(?=[_.-]|saiyo|siken|shiken|bosyu|fuyu|haru|natsu|aki|募集|採用|冬|春|夏|秋|$)",name,re.I)]
    # 日付付き記事・ファイルの古さは優先度だけに反映。恒常的な入口や随時求人は除外しない。
    if not years and not entry_kind(label) and not entry_path_kind(url):
        path=unquote(urlsplit(url).path)
        dates=re.findall(r"(?:/|_)(20\d{2})(?:[-/]\d{2}[-/]\d{2}|\d{4})(?=[/_.-]|$)",path)
        if dates: return 8 if max(map(int,dates))>=current else -22
    if not years: return 0
    y=max(years)
    return 24 if y>=current+1 else 14 if y==current else -35


def nonemployment_document(title, head=""):
    # 表題・冒頭に根拠がある場合だけ。職員募集の業務説明中の語は除外しない。
    title=norm(title)
    if re.search(NON_EMPLOYMENT,title) and not re.search(PERSONNEL_CUE,title):
        return True
    if re.search(CORE,title) and re.search(r"採用|募集|任用",title): return False
    head=pdf_text(head)[:420]
    return bool(re.search(NON_EMPLOYMENT,head) and not re.search(PERSONNEL_CUE,head)
                and (re.search(r"募集|登録制度|応募資格",head)))


def entry_scope_ok(k,url):
    path=unquote(urlsplit(url).path).lower()
    if re.search(OFFTOPIC_PATH,path) or re.search(r"/(?:faq|tag|tags|search)(?:[/_.-]|$)",path):
        return False
    if k=="新着" and re.search(r"/(?:senkyo|gikai|bousai|bosai|kankou|kanko|tourism|museum|kokyo_kotsu|kokyokotu_osirase)(?:[/_.-]|$)",path):
        return False
    return True


def reviewed_title_matches(page, title):
    """外部で照合した公式入口も、今回取得したタイトル/本文見出しが一致した場合だけ認定する。"""
    if not title: return False
    def key(value):
        return re.sub(r"[\s・･:：|｜/／－−–—()（）]+","",norm(value)).strip("-")
    target=key(title)
    if len(target)<2: return False
    titles=[page.title,*page.sections]
    for value in titles:
        parts=re.split(r"\s*[|｜／]\s*|\s+[-–—－]\s+",norm(value))
        if any(key(v)==target for v in parts+[value]): return True
    return False


def entry_label(page, label, expected="", reviewed=""):
    if page.pdf or exclusion_reason(page.title,page.url): return ""
    title=norm(page.title)
    # CMSのページ名のみを評価し、サイト共通タイトル・下位一覧の文言と分離する。
    short=re.split(r"\s*[|｜]\s*|\s+/\s+|\s+[−－-]\s+",title,maxsplit=1)[0]
    if re.search(RESULT_PAGE+"|"+INTERVIEW+"|"+CLOSED_TITLE,short): return ""
    if re.search(FIELD+"|"+OTHER_JOB,short) and re.search(r"募集|採用",short):
        return ""
    if reviewed and expected in CATEGORIES and entry_scope_ok(expected,page.url) and reviewed_title_matches(page,reviewed):
        return expected
    result=entry_kind(short)
    if result and entry_scope_ok(result,page.url): return result
    linked=entry_kind(label) or (label if label in CATEGORIES else "")
    path_kind=entry_path_kind(page.url)
    # 登録・リンク名・URLの根拠と、実ページ本文の見出し/一覧根拠を組み合わせる。
    # サイト名だけのtitleや汎用ヘッダーのリンクのみでは確認済みにしない。
    headings=[*page.sections,*[norm(x) for x in page.text.splitlines()[:35] if len(norm(x))<=55]]
    # 単独の職種募集を採用一覧と誤認しない。本文の採用案内見出しは下記の入口根拠と組み合わせる。
    if re.search(r"募集します|募集のお知らせ|令和\s*\d+\s*年度|選考試験",short) and not entry_kind(short):
        return ""
    main=page.main_links if page.main_links is not None else page.links
    for k in dict.fromkeys(x for x in (expected,linked,path_kind) if x):
        if not entry_scope_ok(k,page.url): continue
        if any(entry_kind(h)==k for h in headings): return k
        if k=="採用":
            if re.search(r"職員(?:の)?採用|職員(?:の)?募集|採用情報|採用試験|人事・採用|人事・職員",short): return k
            if expected==k and path_kind==k and any(re.search(HIRING_CUE,l) for l,_ in main): return k
            # 正規職員向け等の複数の採用リンク、または明示された一覧見出し。
            if (expected==k or linked==k or path_kind==k) and sum(bool(re.search(HIRING_CUE,l)) for l,_ in main)>=2: return k
        elif k=="教育":
            if kind(short)=="教育": return k
            if expected==k and path_kind==k and (re.search(EDU,page.text[:500]) or any(re.search(EDU,l) for l,_ in main)): return k
            if sum(bool(re.search(EDU,l)) for l,_ in main)>=2: return k
        elif k=="新着":
            if kind(title)=="新着" or entry_kind(title)=="新着": return k
            if path_kind==k and re.search(r"新着|お知らせ|更新情報|最新情報",title): return k
            if len(main)>=2 and sum(bool(re.search(r"(?:20\d{2}|令和\s*\d+年|\d{1,2}月\d{1,2}日)",l)) for l,_ in main)>=2: return k
    return ""


def ignored_url(url):
    path=urlsplit(url).path.lower()
    return bool(path.endswith((".xml",".rss",".atom",".doc",".docx",".xls",".xlsx",".zip",".pptx"))
                or "/rss/" in path or "@@" in path or "%40%40" in path or path.endswith(("/banner_click.php","/adv/ba.php")))


def old_link(label,url):
    if re.search(ARCHIVE,label) or re.search(r"/(?:kako|archive)/|@archive",url,re.I):
        return True
    today=datetime.now(JST).date()
    year=today.year-(today.month<4)
    for m in re.finditer(r"令和\s*(\d+)\s*年(?:度)?|(?<!\d)(20\d{2})\s*年(?:度)?",label):
        y=2018+int(m[1]) if m[1] else int(m[2])
        if y<year:
            return True
    return False


def exclusion_reason(label, url, parent_title=""):
    """明白な非採用文書だけを除外。採用要領らしい不明PDFは見捨てない。"""
    label=norm(label)
    path=unquote(urlsplit(url).path).lower()
    identity=label+" "+path
    if nonemployment_document(label):
        return "職員採用ではない募集・登録"
    explicit_target=bool(re.search(FIELD,label) and re.search(r"採用|募集|求人|任用",label))
    if not explicit_target and (re.search(OFFTOPIC_PATH,path) or re.search(OFFTOPIC_TITLE,label) or
            (path.endswith(".pdf") and re.search(OFFTOPIC_TITLE,parent_title) and not re.search(FIELD,parent_title))):
        return "対象職種外の採用・施設ページ"
    if not explicit_target and re.search(r"(?:会計年度任用職員|非常勤職員|任期付(?:き)?職員|臨時職員).{0,18}(?:募集|採用|任用選考)",label) and not re.search(r"正規|正職員|任期の定めのない",label) and not re.search(r"一覧|関係|全般",label):
        return "明示された有期・会計年度任用職員募集"
    if re.search(RESULT_FILE,Path(path).name):
        return "合格発表・対象外資料"
    if path.endswith(".pdf") and not re.search(CORE+"|募集要項|募集要領|実施要領|試験案内|受験案内",label):
        if re.search(FORM,label) or re.search(r"(?:^|[_-])(?:entrysheet|entry_sheet|mensetusi-to|mensetsu_sheet|moushikomisyo|moushikomisho|mousikomisyo|mousikomihouhou)(?:[_.-]|$)",Path(path).name,re.I):
            return "応募様式・申込手続資料（募集要項ではない）"
    if path.endswith(".pdf") and nonemployment_document(parent_title) and not re.search(PERSONNEL_CUE,label):
        return "非職員募集ページの添付文書"
    if re.search(CORE,label) and re.search(r"採用|募集|求人|任用",label) and not re.search(r"計画|会議録|議事録|点検|評価|参加者|指定管理",label):
        return ""
    # 複合メニューの長いリンク名に議事録等が含まれていても、明示的な入口そのものは捨てない。
    if not re.search(NON_RECRUIT_PATH,path,re.I) and not path.endswith(".pdf") and (entry_kind(label) or re.search(ENTRY_PATH,path,re.I)):
        return ""
    if re.search(NON_RECRUIT,identity) or re.search(NON_RECRUIT_PATH,path,re.I):
        return "採用と無関係な文書・ページ"
    if re.search(NON_RECRUIT,parent_title) and path.endswith(".pdf") and not re.search(HIRING_CUE,label) and not re.search(CORE_PATH,path):
        return "非採用ページの添付文書"
    return ""


def explicit_target_link(label,url,parent=""):
    """対象職種の試験案内も保持。教育講座や施設案内だけでは採用としない。"""
    label=norm(label)
    return bool(re.search(CORE_PATH,unquote(urlsplit(url).path),re.I) or
                re.search(FIELD,label) and (re.search(RECRUIT+"|"+HIRING_CUE+r"|(?:試験|受験|応募)(?:案内|要項|要領|資格)|試験区分",label)
                 or parent=="採用" and re.search(CORE,label) and len(label)<=100))


def priority(label, url, parent, parent_title=""):

    label = norm(label)
    path = urlsplit(url).path.lower()
    pdf = path.endswith(".pdf")
    if ignored_url(url) or exclusion_reason(label,url,parent_title): return 0
    if re.search(FIXED,label) and re.search(r"募集|採用|任用選考",label) and not re.search(r"正規|正職員|任期の定めのない|一覧",label): return 0
    if re.search(CORE_PATH,unquote(path),re.I): return 190
    if re.search(INTERVIEW,label) and not re.search(r"募集要項|募集要領",label): return 0
    if (re.search(ARCHIVE,label) or re.search(r"/(?:kako|archive)/|@archive",url,re.I)) and not re.search(CORE,label): return 0
    if old_link(label,url) and not re.search(CORE,label): return 20
    if archive_variant(url) and not re.search(HIRING_CUE+"|"+CORE,label): return 45
    if (k:=entry_kind(label)): return {"採用":133,"教育":132,"新着":131}[k]
    if entry_path_kind(url): return 132
    if re.search(ENTRY_PATH,unquote(path),re.I): return 125
    if re.search(r"/(?:sitemap|sitemaps|soshiki|organization|gyosei|chosei|shisei)(?:[/_.-]|$)",path) and re.search(r"サイトマップ|組織|行政|市政|町政|村政|人事",label): return 85
    if re.search(r"ログイン|お問い合わせ|メール|申込フォーム|申請フォーム|SNS|動画", label): return 0
    if re.search(RESULT_PAGE, label) or (re.search(FORM,label) and not re.search(r"募集要項|募集要領|受験案内|試験案内|実施要領",label)): return 0
    if explicit_target_link(label,url,parent): return 190 if re.search(CORE,label) or re.search(CORE_PATH,unquote(url),re.I) else 160
    field = bool(re.search(FIELD, label))
    if not field and re.search(TEACHER, label): return 0
    if not field and re.search(FIXED, label): return 0
    if not field and re.search(OTHER_JOB, label): return 0
    if re.search(CORE,label) and (pdf or re.search(RECRUIT,label)): return 190
    if field and re.search(RECRUIT, label): return 145
    if field and pdf and parent=="採用": return 140
    if pdf and parent!="採用" and not re.search(HIRING_CUE,label): return 0
    if re.search(RECRUIT, label): return 115
    if re.search(NEWS, label): return 112
    if re.search(r"教育委員会|社会教育課|生涯学習課|生涯学習推進課|社会教育係|生涯学習係|教育文化課|公民館一覧", label) and len(label)<45:
        return 110
    if field: return 95 if parent == "採用" else 60
    if re.search(EDU, label): return 75
    if re.search(r"サイトマップ|組織一覧|各課の案内|行政情報|市政情報|町政情報|村政情報|人事[・職員情報]*", label): return 85
    if parent == "採用" and pdf:
        return 92 if re.search(r"募集|要項|要領|案内|試験|受験|詳細", label) else 55
    if parent in ("採用", "教育", "新着") and re.search(r"募集|要項|案内|試験|受験|詳細|一覧|次へ", label): return 55
    if re.search(JOB_PATH,path,re.I): return 125
    if re.search(r"saiyo|saiyou|recruit|bosyu|bosh[u]?u|shokuin", path, re.I): return 62
    return 0


@dataclass
class Page:
    url: str
    title: str
    text: str
    links: list
    pdf: bool = False
    sections: tuple = ()
    main_links: list | None = None
    text_source: str = "native"
    layout_text: str = ""


def ocr_pdf(content, pages):
    """採用資料に限定した、全ページ4枚以下の日本語OCR。失敗は手動確認に残す。"""
    if not 1<=pages<=4 or not shutil.which("pdftoppm") or not shutil.which("tesseract"):
        raise ValueError("PDFの文字抽出不能（OCR対象外または未導入、手動確認）")
    try:
        with tempfile.TemporaryDirectory(prefix="recruit-ocr-") as tmp:
            source=Path(tmp)/"source.pdf"; source.write_bytes(content)
            prefix=Path(tmp)/"page"
            subprocess.run(["pdftoppm","-r","180","-png","-f","1","-l",str(pages),str(source),str(prefix)],check=True,timeout=20,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
            images=sorted(Path(tmp).glob("page-*.png"))
            if len(images)!=pages: raise ValueError("OCRページ数不一致")
            output=[]
            for img in images:
                proc=subprocess.run(["tesseract",str(img),"stdout","-l","jpn+eng","--psm","3"],check=True,timeout=15,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
                output.append(proc.stdout.decode("utf-8","replace"))
            if any(len(norm(x))<20 for x in output): raise ValueError("OCR文字数不足")
            return "\n".join(output)
    except (OSError,subprocess.SubprocessError,ValueError) as exc:
        raise ValueError("PDFの文字抽出不能（OCR失敗、手動確認）") from exc


def decode_page(url, content, content_type="", ocr=False):
    if content.startswith(b"%PDF") or "application/pdf" in content_type or urlsplit(url).path.lower().endswith(".pdf"):
        reader = PdfReader(io.BytesIO(content))
        if len(reader.pages) > 80:
            raise ValueError("PDFが80ページ超（手動確認）")
        extracted=[p.extract_text() or "" for p in reader.pages]
        text = "\n".join(extracted)
        if len(norm(text)) < 30 or (ocr and any(len(norm(x))<20 for x in extracted) and 1<=len(extracted)<=4):
            if ocr:
                text=ocr_pdf(content,len(reader.pages))
                return Page(url, Path(urlsplit(url).path).name,text,[],True,text_source="ocr")
            raise ValueError("PDFの文字抽出不能（画像PDF等、手動確認）")
        layout=""
        # 高価な座標レイアウト抽出は対象職種が見えるPDFに限定。通常抽出の失敗を隠さない。
        if re.search(job_alerts.ROLE,pdf_text(text)) and len(reader.pages)<=20:
            try: layout="\n".join(p.extract_text(extraction_mode="layout") or "" for p in reader.pages)
            except Exception: layout=""
        return Page(url, Path(urlsplit(url).path).name, text, [], True, layout_text=layout)
    if ignored_url(url) or "xml" in content_type.lower():
        raise ValueError("RSS/XML・対象外文書（募集本文ではない）")
    if "html" not in content_type and not content.lstrip().startswith(b"<"):
        raise ValueError("HTML/PDF以外")
    charset = re.search(r"charset\s*=\s*([\w-]+)", content_type, re.I)
    parser = html.HTMLParser(encoding=charset.group(1) if charset else None, no_network=True)
    root = html.fromstring(content, parser=parser)
    title = norm(" ".join(root.xpath("//title/text()")))
    # 最初の見出しだけを使用。下位の求人一覧・合格発表をページ名に混入させない。
    headings = [norm(t.text_content()) for t in root.xpath("//main//h1|//article//h1|//*[@role='main']//h1")]
    if not headings:
        headings = [norm(t.text_content()) for t in root.xpath("//h1")]
    if headings and headings[0] and headings[0] not in title:
        title = " / ".join(dict.fromkeys([headings[0], title]))[:500]
    sections=tuple(norm(h.text_content()) for h in root.xpath("//main//h2|//main//h3|//article//h2|//*[@role='main']//h2"))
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
    # mainが複数あるCMSでは空のタブや短い補助記事を優先しない。
    # mainがない旧CMSは本文コンテナを認識。実際に空のJSページは未取得のまま。
    main = root.xpath("//main|//*[@role='main']|//*[@id='main' or @id='mainContent' or @id='maincontent' or @id='main-contents' or @id='mainContents' or @id='maincontents' or @id='main_contents' or @id='contents-main' or @id='contentMain' or @id='contents' or @id='content']")
    if not main: main=root.xpath("//article")
    body = max(main,key=lambda el:len(norm(el.text_content()))) if main else root
    # 旧CMSの本文コンテナにある見出しも現在のページ根拠として使用する。
    # ヘッダー・フッターの見出しを候補に加えない。
    if body is not root:
        sections=tuple(dict.fromkeys([*sections,*(norm(h.text_content()) for h in body.xpath(".//h1|.//h2|.//h3"))]))
    main_links=[]
    for a in body.xpath(".//a[@href]"):
        label=norm(a.text_content() or a.get("title") or " ".join(a.xpath(".//img/@alt")))
        try: target=canonical(urljoin(url,a.get("href")))
        except (ValueError,TypeError): continue
        if label and target!=url: main_links.append((label[:250],target))
    # HTMLのブロック境界を保持し、年齢条件や表の読み取りを補助する。
    for br in body.xpath(".//br"):
        br.tail = "\n" + (br.tail or "")
    text = "\n".join(norm(t) for t in body.itertext() if norm(t))
    if len(text) < 25:
        # 実際の本文に短い一覧リンクがある静的ページは取得成功。
        # ヘッダーのみ・JS依存の空ページは引き続き未取得。
        if not (text and any(entry_kind(l) or re.search(HIRING_CUE,l) for l,_ in main_links)):
            raise ValueError("ページ本文が空または動的レンダリング依存")
    rows=[]
    for tr in body.xpath(".//tr"):
        cells=[norm(c.text_content()) for c in tr.xpath("./th|./td")]
        if cells: rows.append(" | ".join(cells))
    return Page(url, title, text, list(dict.fromkeys(links)), sections=sections, main_links=list(dict.fromkeys(main_links)),layout_text="\n".join(rows))


class Fetcher:
    def __init__(self, allowed, delay=1.0, allow_http=False):
        self.allowed = set(allowed)
        self.delay = delay
        self.allow_http = allow_http
        self.last = {}
        self.rules = {}
        self.robot_errors = {}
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
        if origin in self.robot_errors:
            raise ValueError(self.robot_errors[origin])
        if origin not in self.rules:
            try:
                _, data, _ = self.raw(origin + "/robots.txt", True)
            except Exception as exc:
                # 同一オリジンのrobots取得障害はその自治体・その回だけ記憶。回避せず次回再試行する。
                self.robot_errors[origin]="robots.txt取得不能: "+str(exc)
                raise ValueError(self.robot_errors[origin]) from exc
            parser = RobotFileParser()
            parser.parse(data.decode("utf-8", "replace").splitlines())
            self.rules[origin] = parser
            self.delay = max(self.delay, parser.crawl_delay(UA.split("/")[0]) or parser.crawl_delay("*") or 0)
        if not self.rules[origin].can_fetch(UA.split("/")[0], url):
            raise ValueError("robots.txtで対象外")

    def get(self, url, ocr=False):
        try:
            return decode_page(*self.raw(url),ocr=ocr)
        except (httpx.RemoteProtocolError, httpx.ReadTimeout, httpx.ReadError, httpx.ConnectTimeout):
            # 一時的なHTTP通信切断だけを1回再試行する。robots・HTTPエラー・TLSエラーは迂回しない。
            time.sleep(max(2, self.delay))
            return decode_page(*self.raw(url),ocr=ocr)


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
        a = norm(a)
        if re.search(r"年齢不問|年齢制限なし|年齢の制限はありません", a):
            labels.append("年齢条件適合の可能性")
            continue
        m = re.search(r"(\d{2})\s*歳\s*(以下|未満|まで)", a)
        r = re.search(r"(\d{2})\s*(?:歳)?\s*[~〜～–−-]\s*(\d{2})\s*歳", a)
        if m or r:
            upper = int(m[1]) - (m[2] == "未満") if m else int(r[2])
            lower = int(r[1]) if r else 0
            if upper < target_age-1 or lower > target_age:
                labels.append("年齢上限対象外の可能性")
            elif upper < target_age or lower == target_age:
                labels.append("年齢の基準日要確認")
            else:
                labels.append("年齢条件適合の可能性")
            continue
        m = re.search(r"(昭和|平成|令和)\s*(\d+)\s*年", a)
        g = re.search(r"((?:19|20)\d{2})\s*年", a)
        if (m or g) and re.search("以降|以後|以前", a):
            year = {"昭和":1925,"平成":1988,"令和":2018}[m[1]] + int(m[2]) if m else int(g[1])
            after = not a.endswith("以前")
            if year != birth_year:
                labels.append("年齢条件適合の可能性" if (birth_year > year) == after else "年齢上限対象外の可能性")
            else:
                day = re.search(r"年\s*(\d+)\s*月\s*(\d+)\s*日", a)
                if not day:
                    labels.append("年齢条件適合の可能性")
                elif birth_date:
                    try:
                        cutoff = date(year, int(day[1]), int(day[2]))
                        ok = birth_date >= cutoff if after else birth_date <= cutoff
                        labels.append("年齢条件適合の可能性" if ok else "年齢上限対象外の可能性")
                    except ValueError:
                        labels.append("生年月日・基準日要照合")
                else:
                    labels.append("生年月日・基準日要照合")
    return labels[0] if labels and len(set(labels)) == 1 else "年齢条件要確認（複数・不明）"


def parse_deadline(text):
    text = norm(text)
    # 期間の開始年を省略された末日へ継承。複数の募集期日が混在する場合は断定しない。
    ends = set()
    rolling = False
    for m in re.finditer(DEADLINE, text):
        span = text[m.end():m.end()+95]
        span = re.split(r"採用試験|採用予定日|試験実施|試験日|募集開始日|応募資格|受験資格|提出書類|選考方法|"+DEADLINE, span, maxsplit=1)[0]
        if re.match(r"^[ :：]*(?:随時|採用予定者数|合格者が|定員に|採用者が|採用者決定|採用決定|充足|定員に達)", span):
            rolling = True
            continue
        dates = [x for x in DATE_RE.finditer(span) if date_value(x.group())]
        if not dates:
            continue
        last = date_value(dates[-1].group())
        tail = span[dates[-1].end():]
        short = re.match(r"\s*(?:\([^)]{1,3}\))?\s*[~〜～–−-]\s*(?:(\d{1,2})\s*月\s*)?(\d{1,2})\s*日", tail)
        if short:
            try:
                mo = int(short[1]) if short[1] else last.month
                last = date(last.year + (mo < last.month), mo, int(short[2]))
            except ValueError:
                continue
        ends.add(last)
    if len(ends) == 1 and not rolling:
        return next(iter(ends)).isoformat()
    if rolling and not ends:
        return "随時・充足まで（継続要確認）"
    return ""


def candidate(page, origin, birth_year, target_age, birth_date=None):
    raw_text = norm(page.text)
    s = pdf_text(page.text) if page.pdf else raw_text
    title = norm(page.title + " " + origin)
    # PDFのファイル名は職種を示さないため、冒頭の募集表題も評価する。
    head = title + (" " + s[:420] if page.pdf else "")
    if nonemployment_document(page.title,s if page.pdf else "") or ignored_url(page.url) or exclusion_reason(title,page.url) or re.search(INTERVIEW,title):
        return None
    if re.search(RESULT_PAGE, title) or (re.search(TEACHER, title) and not re.search(FIELD, title)):
        return None
    if re.search(FORM, title) and not re.search(r"募集要領|募集要項|実施要領|受験案内|試験案内", title):
        return None
    # 職種が明記された全く別の単独募集は、共通ナビ等に社会教育語があっても求人候補にしない。
    short=re.split(r"\s*[|｜]\s*|\s+/\s+|\s+[−－-]\s+",norm(page.title),maxsplit=1)[0]
    if not page.pdf and not re.search(FIELD,short) and re.search(r"介添員|介助員|介添え員|検診車|健診車|運転手|運転士|不登校支援員",short) and re.search(r"募集|採用|任用",short):
        return None
    fields = list(dict.fromkeys(m.group() for m in re.finditer(FIELD, head + " " + s)))
    if not fields:
        return None
    # 公民館が試験会場としてのみ現れる一般職試験は社会教育職ではない。
    # 本文に別の職務根拠がある場合は除外しない。
    if not re.search(FIELD,head) and set(fields)=={"公民館"}:
        nonvenue=re.sub(r"(?:試験会場|試験場所|会場|集合場所|実施場所)[^。]{0,60}?公民館(?:[^。]{0,30}?(?:会議室|ホール|研修室))?", "", page.text)
        if not re.search(r"公民館",nonvenue): return None
    preview = evidence(s, FIELD, 170, 6)
    local = " ".join(preview)
    if not (re.search(RECRUIT, head) or (re.search(FIELD,head) and re.search(r"募集|採用",head)) or (re.search(RECRUIT, local) and re.search(DETAIL, local))):
        return None
    # 求人一覧は個別募集への入口。年齢や給与の混在による誤判定を防ぐ。
    field_links = [(label,url) for label,url in (page.main_links if page.main_links is not None else page.links)
                   if re.search(FIELD,label) and not exclusion_reason(label,url,page.title) and not re.search(RESULT_PAGE+"|"+FORM,label)
                   and (re.search(RECRUIT,label) or urlsplit(url).path.lower().endswith(".pdf") or (re.search(RECRUIT,head) and re.search(CORE,label) and len(label)<100))]
    # 過去一覧のページ送りは求人そのものではない。リンク探索は別途継続する。
    if archive_variant(page.url) and not any(re.search(CORE,l) for l,_ in field_links):
        return None
    direct = bool(re.search(FIELD, head) and (re.search(RECRUIT, head) or re.search(r"募集|採用",head) or re.search(DETAIL, s)))
    listing = bool(not page.pdf and not direct and field_links)
    if not direct and not listing:
        # 職種が本文中にだけ記載される募集も残す。ただし詳細の根拠が必要。
        if not re.search(DETAIL, local) or not re.search(RECRUIT, head):
            return None
    mixed = listing or bool(re.search(OTHER_JOB, head))
    if not mixed and not re.search(FIELD, head) and re.search(OTHER_JOB, s):
        mixed = True
    target_terms = list(dict.fromkeys(m.group() for m in re.finditer(FIELD, head))) or fields
    # 学芸員・司書の資格はユーザーが取得済みと確認されていない。
    special_only = bool(re.search(SPECIAL, " ".join(target_terms)) and not re.search(CORE, " ".join(target_terms)))
    fixed_single = not mixed and bool(re.search(FIXED, head + " " + s[:850]) or re.search(FIXED_PERIOD,s)) and not re.search(REGULAR, head + " " + s[:850])
    if fixed_single:
        employment = "有期・会計年度等（除外候補）"
    elif re.search(REGULAR, head + " " + local) and not re.search(FIXED, head + " " + local) and not mixed:
        employment = "正規の可能性"
    elif re.search(FIXED, local) and not re.search(REGULAR, local) and not mixed:
        employment = "有期の可能性（原文確認）"
    else:
        employment = "雇用形態要確認（混在含む）"
    age = []
    if not mixed:
        for m in re.finditer(AGE,s):
            a=m.group()
            if re.search(r"(?:昭和|平成|令和|19\d{2}|20\d{2})",a):
                before=s[max(0,m.start()-35):m.start()]
                after=s[m.end():m.end()+20]
                if re.match(r"\s*(?:採用|任用|入庁|勤務|受付|募集)",after) or re.search(r"(?:採用日|任用開始日|採用予定日)\s*[:：]?\s*$",before):
                    continue
                if not (re.search(r"生まれ|出生",a+after) or re.search(r"生年月日|年齢|生年",before)):
                    continue
            if a not in age: age.append(a)
        age=age[:12]
    deadline_evidence = evidence(s, DEADLINE, 50, 8)
    deadline = parse_deadline(s) if not mixed else ""
    ended = bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}",deadline) and date.fromisoformat(deadline) < datetime.now(JST).date())
    # 終了文言は関連している単独の求人のみ判定。過去求人を併載するページは要照合。
    closed_title = bool(re.search(CLOSED_TITLE,norm(page.title))) or (page.pdf and bool(re.search(CLOSED_TITLE,norm(origin))))
    explicit_closed = closed_title or (not mixed and bool(re.search(CLOSED, head + " " + local)))
    # 年齢の相談規定は本人の応募資格を確定しない。複数職種の条件は結びつけない。
    exception_evidence = evidence(s, AGE_EXCEPTION, 45, 3) if not mixed else []
    age_status = age_label(age, birth_year, target_age, birth_date)
    if exception_evidence:
        age_status = "年齢条件は相談可能（応募可否未確定）"
    tag = "要確認"
    if ended or explicit_closed: tag = "終了日候補あり"
    elif listing: tag = "募集一覧（詳細リンク参照）"
    elif mixed: tag = "複数職種・要照合"
    elif employment.startswith("有期"): tag = "除外候補"
    elif re.search(SUPPORT_ROLE,head) and not re.search(CORE,head) and employment!="正規の可能性":
        tag = "雇用形態要確認（参考）"
    elif exception_evidence and not special_only: tag = CONSULT_TAG
    elif age_status == "年齢上限対象外の可能性": tag = "年齢要件に注意"
    elif special_only: tag = "別資格要確認"
    elif employment == "正規の可能性" and age_status == "年齢条件適合の可能性": tag = "優先確認"
    elif re.search(CORE, head + " " + local): tag = "社会教育主事等・要詳細確認"
    elif not re.search(PERSONNEL_CUE, norm(page.title)+" "+(s[:850] if page.pdf else s)):
        tag = "雇用根拠要確認（参考）"
    content = {"url":page.url, "title":page.title, "terms":target_terms, "employment":employment, "age":age,
               "age_status":age_status,"age_exception_evidence":exception_evidence,"closed_title":closed_title,"deadline":deadline,
               "qualification_evidence":evidence(s, r"応募資格|応募要件|受験資格|社会教育主事(?:任用)?資格|社会教育士(?:の)?資格|自動車運転免許", 70, 4) if not mixed else [],"deadline_evidence":deadline_evidence,
               "salary_evidence":evidence(s, r"給料月額|基本給|初任給|給与", 70, 3),
               "job_evidence":evidence(s, r"業務内容|職務内容|仕事内容|勤務場所", 90, 3),
               "evidence":preview, "tag":tag, "detail_urls":[url for _,url in field_links],
               "mixed":mixed, "fixed_signal":bool(re.search(FIXED,s) or re.search(FIXED_PERIOD,s)),
               "regular_list_title":bool(not page.pdf and re.search(r"正(?:規)?職員(?:の)?(?:募集|採用)",norm(page.title)) and not re.search(FIXED,norm(page.title)))}
    # 年齢判定・募集終了の変化も記録する。URLの異なる同一文書は実行内で集約。
    stable = {k:v for k,v in content.items() if k not in ("url","detail_urls","mixed","fixed_signal","regular_list_title") and (k not in ("age_exception_evidence","closed_title","qualification_evidence") or v)}
    content["digest"] = hashlib.sha256(json.dumps(stable, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    content["document_digest"] = hashlib.sha256(raw_text.encode()).hexdigest()
    return content


def task_lane(label, url, parent="", linked=False):
    """採用詳細と入口探索を分ける。職種不詳の募集要領も詳細候補に残す。"""
    label=norm(label)
    if ignored_url(url) or exclusion_reason(label,url): return ""
    if explicit_target_link(label,url,parent): return "detail"
    if re.search(FIELD,label) and (re.search(RECRUIT,label) or linked or
                                  parent=="採用" and (re.search(r"募集|要項|要領|受験|職種",label) or urlsplit(url).path.lower().endswith(".pdf"))):
        return "detail"
    if urlsplit(url).path.lower().endswith(".pdf"): return "detail"
    if entry_kind(label) or entry_path_kind(url): return "basic"
    if re.search(JOB_PATH,urlsplit(url).path,re.I) and not re.search(HIRING_CUE+"|"+FIELD,label):
        return "basic"
    if parent=="採用" and re.search(r"募集|採用|受験|試験|要領|要項|案内",label):
        return "detail"
    if re.search(RECRUIT,label) and not re.search(TEACHER,label):
        return "detail"
    if kind(label) in ("教育","新着","探索"): return "basic"
    return "basic" if not linked else "detail"


def ocr_candidate(url,label,context,active=False):
    if not urlsplit(url).path.lower().endswith(".pdf") or exclusion_reason(label,url,context): return False
    if active: return True
    if re.search(FORM+"|"+RESULT_PAGE,label): return False
    # R9saiyou_1.pdf などの採用要項名。リンク名が抽象的でも画像PDFを手動対象だけで放置しない。
    filename=unquote(urlsplit(url).path).rsplit("/",1)[-1]
    file_hint=re.search(r"(?:saiyo(?:u)?|syokuin|shokuin|bosyuu?|boshuu?|shiken|siken|採用|募集要項|募集要領)",filename,re.I)
    return bool(re.search(CORE+"|"+HIRING_CUE,label) or re.search(CORE_PATH,unquote(url),re.I)
                or re.search(HIRING_CUE,context) or file_hint)


def blocked_reason(reason):
    return bool(re.search(r"robots\.txt|403 Forbidden|SSL:|CERTIFICATE_VERIFY_FAILED|未登録ドメイン|公開IP以外|HTTPのみ|文字抽出不能|動的レンダリング依存|取得サイズ上限|PDFが80ページ超|リダイレクト過多", reason,re.I))


def load_route_plan():
    data=json.loads((BASE/"data"/"monitor_plan.json").read_text(encoding="utf-8"))
    return data["rows"]


def external_candidates(scope, today=None):
    today=today or datetime.now(JST).date().isoformat()
    data=json.loads((BASE/"data"/"external_candidates.json").read_text(encoding="utf-8"))
    return [c for c in data["candidates"] if (scope=="all" or c["prefecture"]==scope) and c["as_of"]<=today<=c["deadline"]]


def critical_task(task):
    """採用詳細の未確認を独立集計。一般ナビゲーションとは混ぜない。"""
    label=task.get("label",""); url=task.get("url",""); context=task.get("parent_title","")
    if task.get("reason","").startswith("OCRで本文取得"):
        return True  # 原本確認待ち
    if label in ("採用","前回検出した募集","既知の公式募集要領","採用関連入口候補") or entry_kind(label)=="採用" or explicit_target_link(label,url,"採用" if task.get("lane")=="detail" else ""):
        return True
    return task.get("lane")=="detail" and bool(re.search(HIRING_CUE+"|"+RECRUIT,label) or ocr_candidate(url,label,context))


def route_assessment(result):
    current=set(result.get("current_coverage",[]))
    routes=result.get("watch_checks",[])
    supported=any(x.get("role")=="補助入口" and x.get("status")=="採用関連本文・リンク確認" for x in routes)
    if "採用" in current: state="採用入口取得"
    elif supported: state="採用補助経路取得（範囲限定）"
    elif current & {"教育","新着"}: state="教育・新着経路のみ"
    elif result.get("pages"): state="本文取得・監視経路未確認"
    else: state="本文未取得"
    pending=sum(critical_task(x) for x in result.get("pending",[]))
    errors=sum(critical_task(x) for x in result.get("errors",[]))
    gaps=sum(x.get("status")!="本文取得" for x in result.get("active_checks",[]))
    return {"route_state":state,"important_pending":pending,"important_errors":errors,"active_gaps":gaps,
            "critical_open":bool(pending or errors or gaps)}


def crawl(row, seeds, previous, args, fetcher_factory=Fetcher, resume=None, entries=None, fingerprints=None, verified_recruit=False, checked_at=None, reviewed_entries=None, watch_routes=None):
    mode=getattr(args,"mode","discover")
    direct=mode=="monitor" and verified_recruit and any(entry_scope_ok("採用",u) and not exclusion_reason("",u) for u in (entries or {}).get("採用",[]))
    strategy="direct" if direct else "bootstrap" if mode=="monitor" else "discover"
    # 通常監視は1自治体あたり10件（上限設定より多くしない）。
    if direct:
        args=copy(args)
        args.max_pages=min(args.max_pages,getattr(args,"monitor_pages",10))
        args.basic_pages=min(getattr(args,"basic_pages",10),5)
    entries={k:list(v) for k,v in (entries or {}).items()}
    checked_at=checked_at or {}
    if resume and resume.get("version") in (6,7,8,9,10,11,12,13,14,VERSION):
        for k,urls in resume.get("entrypoints",{}).items():
            bucket=entries.setdefault(k,[])
            for u in urls:
                if u not in bucket and len(bucket)<3: bucket.append(u)
    entries={k:[u for u in urls if entry_scope_ok(k,u) and not exclusion_reason("",u)] for k,urls in entries.items()}
    fingerprints=fingerprints or {}
    entry_urls={canonical(u):k for k,urls in entries.items() if k in CATEGORIES for u in urls}
    reviewed_entries={canonical(u):title for u,title in (reviewed_entries or {}).items() if canonical(u) in entry_urls}
    homes=[row["homepage"],*seeds,*entry_urls]
    allowed={hostkey(u) for u in homes}
    # 台帳のURLは既知の公式ホスト内だけを登録する。外部サービスへ追跡しない。
    watch={canonical(x["url"]):x for x in (watch_routes or []) if hostkey(x["url"]) in allowed and x.get("role") in ("補助入口","個別募集")}
    watch_evidence=set()
    f=fetcher_factory(allowed,args.delay,args.allow_http)
    queues={"basic":[],"detail":[]}
    seen=set(); pages=[]; hits={}; documents=[]; closed_job_urls=set(); failures={}; discovered={}; queued={}; contexts={}
    applicant=getattr(args,"applicant_profile",None)
    # 旧キューの組み替えのみ。DBの履歴やカーソルは保持される。
    migration = resume if resume and resume.get("version") in (4,5,6) else None
    if resume and resume.get("version") in (7,8,9,10,11,12,13,14):
        # v7・v8からはキューを失わず通常の再開として扱う。
        resume={**resume,"version":VERSION}
    if resume and resume.get("version")!=VERSION: resume=None
    if resume and not resume.get("pending") and not resume.get("errors"): resume=None
    done=set((resume or {}).get("done_urls",[]))
    aliases=dict((resume or {}).get("aliases",{}))
    coverage=set((resume or migration or {}).get("coverage",[]))
    current=set(); seq=0; fetch_count=0; duplicates=0
    lane_counts=Counter(); diff_counts=Counter()
    omitted=set(); depth_deferred=set(); excluded={}; detail_success=0
    deferred_errors={}; archive_taken=Counter(); carry_urls=set(); ocr_attempts=0
    active_requested=list(dict.fromkeys(canonical(u) for u in previous))
    active_urls={aliases.get(u,u) for u in active_requested}
    active_attempted=set(); active_rejected={}
    learned_ambiguous=[]; ocr_retry=set(); attached=set()
    def ocr_eligible(url,label,context):
        return ocr_candidate(url,label,context,url in active_urls)
    max_basic=max(1,min(max(1,args.max_pages-1),getattr(args,"basic_pages",10)))
    # 入口探索の待ち行列は抑制する。個別求人候補は件数上限制限せず保持する。
    discovery_cap=18
    root=canonical(row["homepage"])

    def put(url,label,score,depth,lane,refresh=False,essential=False,parent_title=""):
        nonlocal seq
        try: url=canonical(url)
        except ValueError: return
        if ignored_url(url) or hostkey(url) not in allowed:
            if url in active_urls: active_rejected[url]="対象外形式または未登録ホスト"
            return
        # HTTPリンクは同一公式ホストのHTTPS候補として検証する。HTTPを許可する設定は変更しない。
        if url.startswith("http://") and not args.allow_http:
            url="https://"+url[len("http://"):]
        url=aliases.get(url,url)
        reason=exclusion_reason(label,url,parent_title)
        if reason and url!=root:
            excluded[url]=reason
            if url in active_urls: active_rejected[url]=reason
            return
        if url not in active_urls and re.search(FIXED,label) and re.search(r"募集|採用|任用選考",label) and not re.search(r"正規|正職員|任期の定めのない|一覧",label):
            excluded[url]="明示された有期・会計年度任用職員募集"; return
        if url in seen or (url in done and not refresh): return
        if lane=="basic" and archive_variant(url) and not re.search(HIRING_CUE+"|"+CORE,label) and url not in entry_urls:
            # 月別・ページ送りを入口の代替とはしない。代表一覧は別途探索する。
            if not essential or score<150:
                omitted.add(url); return
        if url in active_urls: lane="detail"; score=max(score,300); refresh=True; essential=True
        if url in queued and queued[url][0]>=score: return
        if lane=="basic" and not essential and url not in queued:
            active=sum(1 for u,(v,l) in queued.items() if l=="basic" and u not in seen)
            if active>=discovery_cap:
                # 低優先の探索候補だけを抑制し、採用リンク・明示入口は保持する。
                omitted.add(url); return
        omitted.discard(url)
        queued[url]=(score,lane)
        contexts[url]=parent_title
        seq+=1
        heapq.heappush(queues[lane],(-score,seq,url,label,depth))

    if migration:
        for item in migration.get("pending",[])+migration.get("errors",[]):
            u=item.get("url",""); label=item.get("label","")
            reason=exclusion_reason(label,u,item.get("parent_title",""))
            if reason:
                excluded[u]=reason; continue
            # v6の無関係な詳細キューを引き継がず、採用根拠のある項目は消さない。
            if item.get("lane")=="detail" and (re.search(FIELD+"|"+HIRING_CUE,label) or re.search(CORE_PATH,unquote(u),re.I)):
                score=priority(label,u,"採用")
                if score: put(u,label,max(score,165 if re.search(CORE,label) else 120),0,"detail",True,True)
            elif migration.get("version")==6 and item.get("lane")=="detail" and urlsplit(u).path.lower().endswith(".pdf"):
                # 根拠不明のPDFを消去せず、旧キュー由来の低優先再確認へ。
                put(u,label,45,0,"detail",True,True)
            elif migration.get("version")==6 and item.get("reason") and blocked_reason(item["reason"]):
                put(u,label,90,0,item.get("lane","basic"),True,True)
            elif migration.get("version")==6 and (entry_kind(label) or re.search(JOB_PATH,urlsplit(u).path,re.I)):
                put(u,label,145,0,"basic",True,True)
    if resume:
        for item in resume.get("pending",[]):
            reason=exclusion_reason(item["label"],item["url"],item.get("parent_title",""))
            if reason:
                excluded[item["url"]]=reason; continue
            lane=item.get("lane") or task_lane(item["label"],item["url"])
            if lane:
                u=item["url"]; label=item["label"]; parent_title=item.get("parent_title","")
                # v9以前の固定スコアを再計算し、未取得詳細は次回優先する。
                score=priority(label,u,"採用" if lane=="detail" else "",parent_title)
                if lane=="detail":
                    carry_urls.add(canonical(u))
                    score=max(score,65)
                elif not score:
                    omitted.add(u); continue
                put(u,label,score,0,lane,refresh=True,essential=bool(entry_kind(label)) or lane=="detail",parent_title=parent_title)
        for e in resume.get("errors",[]):
            reason=exclusion_reason(e.get("label",""),e["url"],e.get("parent_title",""))
            if reason:
                excluded[e["url"]]=reason; continue
            lane=e.get("lane","basic")
            # 恒常的障害は短期間に連続して取得しない。入口と継続候補は別枠で再確認する。
            try: age=(datetime.now(JST).date()-date.fromisoformat(e.get("last_error_at","")[:10])).days
            except ValueError: age=999
            eligible=(getattr(args,"ocr",False) and (mode=="discover" or e["url"] in active_urls or explicit_target_link(e.get("label",""),e["url"],"採用")) and
                      "文字抽出不能" in e.get("reason","") and "OCR" not in e.get("reason","") and
                      ocr_eligible(e["url"],e.get("label",""),e.get("parent_title","")))
            if eligible: ocr_retry.add(e["url"])
            if not eligible and blocked_reason(e.get("reason","")) and 0<=age<(1 if explicit_target_link(e.get("label",""),e["url"],"採用") else 7) and e["url"] not in entry_urls and e["url"] not in active_urls and e["url"]!=root:
                deferred_errors[e["url"]]={**e,"manual":True,"deferred":True}
                queued.pop(e["url"],None)
                continue
            put(e["url"],e.get("label","再確認"),195 if eligible else 100,0,lane,refresh=True,essential=True,parent_title=e.get("parent_title",""))
    if not direct:
        put(root,"公式トップ",210,0,"basic",True,True)
    elif any(not entries.get(k) for k in CATEGORIES):
        put(root,"未把握入口の探索",195,0,"basic",True,True)
    # 直接監視は採用入口を最優先し、教育・新着の入口も1つずつ維持する。
    # 2件目以降は詳細探索で網羅。採用は2件まで（3件目は週次・手動探索で確認）。
    for k, urls in entries.items():
        if k not in CATEGORIES: continue
        limit=2 if k=="採用" else 1
        if direct and len(urls)>limit:
            if k=="採用": urls=[urls[0],*sorted(urls[1:],key=lambda u:checked_at.get(u,""))]
            else: urls=sorted(urls,key=lambda u:checked_at.get(u,""))
        for i,u in enumerate(urls):
            if direct and i>=limit: continue
            put(u,k, (215-i*5 if k=="採用" else 205-i*5) if direct else (205 if i==0 else 145),0,"basic",True,True)
    for u in seeds:
        if urlsplit(u).path.lower().endswith(".pdf"):
            put(u,"既知の公式募集要領",240,0,"detail",True,True)
        else:
            put(u,"既知の公式ページ",150,0,"basic",True,True)
    for u,item in watch.items():
        if item["role"]=="補助入口":
            # 補助経路は採用入口と別枠。既知の一覧が得られない町でも毎回再確認する。
            put(u,item.get("label","公式採用関連入口"),222 if not verified_recruit else 175,0,"basic",True,True)
        else:
            put(u,item.get("label","公式個別募集"),205 if explicit_target_link(item.get("label",""),u) else 155,0,"detail",True,True)
    for old in previous:
        put(old,"前回検出した募集",300,0,"detail",True,True)

    def pop(lane):
        # 過去の登録済み入口より、今回まだ未確認の種類を優先。
        # 同種の一覧で基本枠を使い切らないよう、取得のたびに順位を更新する。
        valid=[x for x in queues[lane] if x[2] not in seen and queued.get(x[2])==(-x[0],lane)]
        if not valid:
            queues[lane].clear(); return None
        def rank(item):
            neg,seq,url,label,depth=item
            score=-neg
            k=entry_urls.get(url) or entry_kind(label) or entry_path_kind(url)
            if lane=="basic" and url!=root:
                if k in CATEGORIES:
                    score+=55 if k not in current else -75
                elif k=="" and len(current)<3 and re.search(r"サイトマップ|組織一覧|行政情報|市政情報|町政情報|村政情報|人事",label):
                    score+=25
                if archive_variant(url) and not re.search(CORE,label) and url not in entry_urls:
                    score-=80
            if score<200 and any(directory_family(p["url"])==directory_family(url) and p["url"]!=url for p in pages):
                score-=65
            if lane=="detail":
                if score<200:
                    score+=fiscal_priority(label,url)
                    if url in carry_urls: score+=25
                    if archive_variant(url) and not re.search(CORE,label): score-=70
                    if url in ocr_retry: score+=35
                    # 既知の同一内容URLの別表記は後回し（未知の内容は消さない）。
                    if url in fingerprints and any(fingerprints.get(p["url"])==fingerprints[url] for p in pages): score-=45
                    if url not in fingerprints: score+=14
                    elif not re.search(CORE,label) and not re.search(CORE_PATH,unquote(url),re.I): score-=18
            return (-score,seq)
        chosen=min(valid,key=rank)
        queues[lane].remove(chosen); heapq.heapify(queues[lane])
        _,_,url,label,depth=chosen
        return url,label,depth

    try:
        while fetch_count<args.max_pages:
            # 最初に基本巡回を行い、残りの予算は募集の詳細へ。詳細がなければ入口探索に戻る。
            active_pending=any(u not in seen and queued.get(u,(0,""))[1]=="detail" for u in active_urls|attached)
            # 入口を全部揃えることより、明示された社会教育職の詳細を優先する。
            urgent_detail=bool("採用" in current or watch_evidence) and any(u not in seen and queued.get(u)==(-score,"detail") and explicit_target_link(label,u,"採用")
                              for score,_,u,label,_ in queues["detail"])
            first="detail" if active_pending or urgent_detail else "basic" if lane_counts["basic"]<max_basic and len(current)<3 else "detail"
            task=pop(first); lane=first
            if task is None:
                lane="detail" if first=="basic" else "basic"
                task=pop(lane)
            if task is None: break
            url,label,depth=task
            seen.add(url); fetch_count+=1; lane_counts[lane]+=1
            if url in active_urls: active_attempted.add(url)
            try:
                # OCRは詳細探索時、職員募集と根拠のあるPDFのみ。1自治体1件、4ページ以下。
                may_ocr=(getattr(args,"ocr",False) and ocr_attempts==0
                         and (mode=="discover" or url in active_urls or url in attached or explicit_target_link(label,url,"採用"))
                         and isinstance(f,Fetcher) and ocr_eligible(url,label,contexts.get(url,"")))
                # ネイティブ抽出に成功したPDFではOCR枠を消費しない。
                try:
                    page=f.get(url,ocr=True) if may_ocr else f.get(url)
                except Exception as err:
                    if may_ocr and "OCR" in str(err): ocr_attempts+=1
                    raise
                if page.text_source=="ocr": ocr_attempts+=1
                final=canonical(page.url)
                if hostkey(final) not in allowed:
                    raise ValueError("未登録ドメインへの遷移（要確認）: "+final)
                if url!=final: aliases[url]=final
                done.update((url,final))
                if final in seen and final!=url:
                    duplicates+=1; continue
                seen.add(final)
                p_kind=kind(page.title) or kind(label)
                expected=entry_urls.get(url) or entry_urls.get(final)
                ek=entry_label(page,label,expected or "",reviewed_entries.get(url,"") or reviewed_entries.get(final,""))
                if final==root and url!=root:
                    ek=""
                # 個別職種の募集要項は一覧入口として学習せず、詳細候補として処理する。
                if ek=="採用" and re.search(CORE+"|"+SPECIAL+"|"+SUPPORT_ROLE+"|"+OTHER_JOB,page.title) and re.search(r"募集|採用",page.title):
                    ek=""
                rejected=exclusion_reason(page.title,final) or ("職員採用ではない募集・登録" if page.pdf and nonemployment_document(page.title,page.text) else "")
                if rejected and final!=root:
                    ek=""; p_kind="対象外"; excluded[final]=rejected
                if url==root and any(re.match(r"^(?:新着情報|お知らせ|更新情報)(?:\s*[A-Z ]+)?$",h) for h in page.sections):
                    current.add("新着"); coverage.add("新着")
                audited=watch.get(url) or watch.get(final)
                if audited and audited["role"]=="補助入口" and not rejected and not page.pdf and not re.search(RESULT_PAGE+"|"+CLOSED_TITLE,page.title):
                    main=page.main_links if page.main_links is not None else page.links
                    if (ek=="採用" or re.search(HIRING_CUE,page.title+" "+" ".join(page.sections)) or
                            any(re.search(HIRING_CUE,l) or explicit_target_link(l,u,"採用") for l,u in main)):
                        watch_evidence.add(final)
                if expected in CATEGORIES and ek!=expected and not rejected:
                    learned_ambiguous.append({"url":final,"kind":expected})
                if direct and expected in CATEGORIES and ek!=expected and expected not in current:
                    put(root,"入口再探索",195,0,"basic",True,True)
                if ek in CATEGORIES:
                    current.add(ek); coverage.add(ek)
                    discovered.setdefault(ek,[])
                    if final not in discovered[ek] and (not archive_variant(final) or final in entry_urls or entry_kind(page.title)==ek): discovered[ek].append(final)
                # 内容は毎回取得し、リンク・年齢・期限も再判定する。ハッシュは変更状態の表示に用いる。
                digest=hashlib.sha256((norm(page.title)+"\n"+norm(page.text)+"\n"+json.dumps(sorted(page.links),ensure_ascii=False)).encode()).hexdigest()
                diff="新規" if final not in fingerprints else "変更" if fingerprints[final]!=digest else "変更なし"
                diff_counts[diff]+=1
                pages.append({"url":final,"title":page.title,"kind":ek or p_kind or "その他","entry":ek or "",
                              "lane":lane,"digest":digest,"diff":diff,"expected_entry":expected or "", "text_source":page.text_source})
                if rejected and final!=root: continue
                hit=None
                if not page.pdf and re.search(job_alerts.ROLE,page.title) and re.search(CLOSED_TITLE,norm(page.title)):
                    # Specific vacancy explicitly marked closed: don't push its still-accessible PDF.
                    for ll,lu in (page.main_links if page.main_links is not None else page.links):
                        if urlsplit(lu).path.lower().endswith(".pdf") or re.search(job_alerts.ROLE,ll):
                            closed_job_urls.add(canonical(lu))
                if applicant is not None and url!=root and (page.pdf or re.search(job_alerts.ROLE,page.title+" "+page.text)):
                    documents.append((page,label))
                # 職種特定済みの募集案内→直リンク別紙は、採用入口より先に再確認する。
                dedicated=not page.pdf and re.search(job_alerts.ROLE,page.title) and re.search(r"採用|募集|任用",page.title) and not re.search(job_alerts.OTHER,page.title)
                if dedicated:
                    for ll,lu in page.main_links if page.main_links is not None else page.links:
                        if urlsplit(lu).path.lower().endswith(".pdf") and re.search(r"募集要(?:項|領)|試験案内|受験案内|採用案内|選考案内|別紙|"+job_alerts.ROLE,ll) and not exclusion_reason(ll,lu,page.title):
                            attached.add(canonical(lu))
                            put(lu,ll,275,depth+1,"detail",True,True,parent_title=page.title)
                if url!=root:
                    hit=candidate(page,label,args.birth_year,args.target_age,args.birth_date)
                    if hit:
                        if page.text_source=="ocr":
                            hit["text_source"]="ocr"
                            # OCRの読み間違いがあり得るため、原本の目視確認を明示。
                            hit["digest"]=hashlib.sha256((hit["digest"]+"|OCR").encode()).hexdigest()
                        hits[hit["url"]]=hit
                    if page.text_source=="ocr":
                        failures[final]={"url":final,"label":label,"lane":lane,"reason":"OCRで本文取得（原本の目視確認が必要）","last_error_at":now(),"manual":True,"parent_title":contexts.get(url,"")}
                if hit or (lane=="detail" and (re.search(HIRING_CUE,page.title+" "+label) or (page.pdf and re.search(HIRING_CUE,pdf_text(page.text)[:700])))):
                    detail_success+=1
                linked=set(hit.get("detail_urls",[])) if hit else set()
                parent_kind = ek or ("採用" if final in watch_evidence else "") or kind(page.title) or kind(label)
                # 一般の求人・人事情報と教育ページを混同しない。
                if exclusion_reason(page.title,final): parent_kind=""
                main_links=set(page.main_links) if page.main_links is not None else set(page.links)
                for ll,lu in page.links:
                    try: lu=canonical(lu)
                    except ValueError: continue
                    if hostkey(lu) not in allowed or lu in seen: continue
                    if lu in deferred_errors and lu not in entry_urls and lu not in active_urls:
                        continue
                    reason=exclusion_reason(ll,lu,page.title)
                    if reason:
                        excluded[lu]=reason; continue
                    # 既知入口・明示採用リンクは毎回確認。過去に閲覧しただけで省略しない。
                    lk=entry_kind(ll) or entry_path_kind(lu)
                    if lk and not entry_scope_ok(lk,lu): lk=""
                    family=archive_variant(lu)
                    if family and not re.search(HIRING_CUE+"|"+CORE,ll) and lu not in entry_urls:
                        if (not lk or lk in current or archive_taken[family]>=1):
                            omitted.add(lu); continue
                        archive_taken[family]+=1
                    if lu in done and not (lk or parent_kind=="採用" or re.search(HIRING_CUE,ll) or lu in linked or explicit_target_link(ll,lu,parent_kind) or re.search(JOB_PATH,urlsplit(lu).path,re.I)): continue
                    score=priority(ll,lu,parent_kind,page.title)
                    if not score:
                        # 教育ページの内容不明PDFは採用資料と断定できないため、探索省略として記録。
                        if urlsplit(lu).path.lower().endswith(".pdf") and parent_kind=="教育": omitted.add(lu)
                        continue
                    is_linked=lu in linked or explicit_target_link(ll,lu,parent_kind)
                    next_lane=task_lane(ll,lu,parent_kind,is_linked)
                    if not lk and next_lane=="basic" and re.search(JOB_PATH,urlsplit(lu).path,re.I) and "採用" not in current:
                        score=max(score,167)
                    if is_linked: next_lane="detail"
                    if not next_lane: continue
                    if direct:
                        # 既知の入口から採用・募集、その添付を優先。入口喪失時だけ探索経路を許す。
                        hiring=bool(re.search(HIRING_CUE+"|"+CORE,ll) or re.search(JOB_PATH+"|"+CORE_PATH,unquote(lu),re.I))
                        if next_lane=="basic" and not lk and not hiring and "採用" in current:
                            omitted.add(lu); continue
                        if next_lane=="detail":
                            # 同一URLのPDF差替えも見逃さないよう既知資料を残す。新規・長期間未取得を優先。
                            if lu not in fingerprints:
                                score+=12
                            else:
                                try:
                                    days=(datetime.now(JST).date()-date.fromisoformat(checked_at.get(lu,"")[:10])).days
                                    score+=min(30,max(0,days)*3)
                                except ValueError:
                                    pass
                    # 共通ヘッダー・フッターの一般リンクは毎頁たどらない。
                    # 明示的な入口・社会教育職関連リンクは本文外でも保持。
                    if url!=root and (ll,lu) not in main_links and not lk and not re.search(FIELD,ll) and not is_linked and not ("採用" not in current and re.search(JOB_PATH,urlsplit(lu).path,re.I)):
                        omitted.add(lu); continue
                    if is_linked or next_lane=="detail" and re.search(FIELD,ll):
                        score=max(score,190 if re.search(CORE,ll) else 160)
                    elif lk and lk not in current:
                        score=max(score,166); next_lane="basic"
                    # 講座・一般施設情報は入口の確認後は探索しない。過年度の一般採用は低優先・調査範囲外。
                    if next_lane=="basic" and not lk and not re.search(JOB_PATH,urlsplit(lu).path,re.I) and (set(CATEGORIES)<=current or (score<70 and not re.search(r"サイトマップ|組織一覧|各課|行政情報|市政情報|町政情報|村政情報|人事",ll))):
                        omitted.add(lu); continue
                    if score<=20 and not re.search(CORE,ll):
                        omitted.add(lu); continue
                    if depth>=args.depth:
                        # 詳細候補を深さ制限で消さない。次回は新しい起点として再開する。
                        if next_lane=="detail":
                            depth_deferred.add(lu); put(lu,ll,score,0,next_lane,refresh=True,essential=True,parent_title=page.title)
                        else: omitted.add(lu)
                        continue
                    put(lu,ll,score,depth+1,next_lane,refresh=bool(lk or parent_kind=="採用" or is_linked or re.search(HIRING_CUE,ll) or re.search(JOB_PATH,urlsplit(lu).path,re.I)),essential=bool(lk) or is_linked or bool(re.search(JOB_PATH,urlsplit(lu).path,re.I)),parent_title=page.title)
            except Exception as exc:
                failures[url]={"url":url,"label":label,"lane":lane,"reason":str(exc)[:350],"last_error_at":now(),"manual":blocked_reason(str(exc)),"parent_title":contexts.get(url,"")}
                if direct and entry_urls.get(url) in CATEGORIES and entry_urls.get(url) not in current:
                    put(root,"入口再探索",195,0,"basic",True,True)
    finally:
        f.close()
    assessments=[]
    if applicant is not None:
        # リダイレクト別名を原本のURLに統一してから、同一募集の親子資料を照合。
        docs=[]
        for page,label in documents:
            page=copy(page)
            page.links=[(l,aliases.get(canonical(u),canonical(u))) for l,u in page.links]
            if page.main_links is not None: page.main_links=[(l,aliases.get(canonical(u),canonical(u))) for l,u in page.main_links]
            docs.append((page,label))
        assessments,blocked=job_alerts.evaluate_documents(docs,applicant,datetime.now(JST),pdf_text)
        closed_job_urls.update(blocked)
    pending=[]
    for lane,queue in queues.items():
        for score,_,u,label,depth in sorted(queue):
            if u not in seen and queued.get(u)==(-score,lane):
                pending.append({"url":u,"label":label,"score":-score,"depth":depth,"lane":lane,"parent_title":contexts.get(u,"")})
    # 今回予算内で再試行できなかった手動確認対象も台帳から消さない。
    pending_urls={x["url"] for x in pending}
    for e in (resume or migration or {}).get("errors",[]):
        if e.get("url") in pending_urls and e["url"] not in failures and (e.get("manual") or blocked_reason(e.get("reason",""))):
            failures[e["url"]]={**e,"manual":True,"deferred":True}
    for u,e in deferred_errors.items():
        if u not in seen and u not in failures:
            failures[u]=e
    # 取得・待ち行列・除外に属するURLを省略件数から二重計上しない（履歴は保持）。
    omitted.difference_update(seen)
    omitted.difference_update(pending_urls)
    omitted.difference_update(excluded)
    errors=list(failures.values())
    basic_remaining=sum(x["lane"]=="basic" for x in pending)
    detail_remaining=sum(x["lane"]=="detail" for x in pending)
    basic_complete=set(CATEGORIES)<=current
    detail_errors=sum(e["lane"]=="detail" for e in errors)
    detail_status=("詳細未完了" if detail_remaining or detail_errors else
                   "詳細対象未確定" if "採用" not in current else
                   "詳細候補確認済" if detail_success else
                   "確認範囲内に詳細候補なし" if basic_complete else "詳細対象未確定")
    # 完全なサイト網羅とは異なる。省略した探索URLがあれば従来の充足状態に数えない。
    status="確認範囲充足" if not direct and basic_complete and not errors and not pending and not omitted else "部分確認" if pages else "未確認"
    return {"version":VERSION,"mode":mode,"strategy":strategy,"code":row["code"],"name":row["name"],"prefecture":row["prefecture"],"status":status,
            "coverage":sorted(coverage),"current_coverage":sorted(current),"entrypoints":discovered,"aliases":aliases,
            "pages":pages,"errors":errors,"queue_remaining":len(pending),"pending":pending,"done_urls":sorted(done),
            "basic_complete":basic_complete,"detail_status":detail_status,"basic_remaining":basic_remaining,"detail_remaining":detail_remaining,
            "excluded_nonrecruit":len(excluded),"excluded_examples":[{"url":u,"reason":reason} for u,reason in sorted(excluded.items())[:30]],
            "omitted_discovery":len(omitted),"omitted_examples":sorted(omitted)[:30],
            "lane_counts":dict(lane_counts),"diff_counts":dict(diff_counts),
            "fetch_count":fetch_count,"duplicates":duplicates,"hits":list(hits.values()),"closed_job_urls":sorted(closed_job_urls),"job_assessments":[j for j in assessments if j["url"] not in {aliases.get(u,u) for u in closed_job_urls}],"at":now(),
            "entry_ambiguous":learned_ambiguous,"active_checks":[{"url":u,"status":
                "本文取得" if aliases.get(u,u) in {p["url"] for p in pages} else
                "取得失敗" if aliases.get(u,u) in active_attempted else
                "対象外・要確認" if aliases.get(u,u) in active_rejected else "予算・未試行",
                "reason":active_rejected.get(aliases.get(u,u),"")} for u in active_requested],
            "watch_checks":[{"url":u,"role":x["role"],"label":x.get("label",""),"source":x.get("source",""),
                "status":"採用関連本文・リンク確認" if aliases.get(u,u) in watch_evidence else
                         "本文取得・区分未確定" if aliases.get(u,u) in {p["url"] for p in pages} and x["role"]=="補助入口" else
                         "本文取得（個別資料）" if aliases.get(u,u) in {p["url"] for p in pages} else
                         "未取得" if u in failures or aliases.get(u,u) in failures else "未試行・対象外",
                "reason":failures.get(u,failures.get(aliases.get(u,u),{})).get("reason","")} for u,x in watch.items()],
            "ocr_attempts":ocr_attempts}


def setup(db):
    db.executescript("""
      PRAGMA journal_mode=DELETE;
      CREATE TABLE IF NOT EXISTS fingerprints(code TEXT, url TEXT, digest TEXT, at TEXT, PRIMARY KEY(code,url));
      CREATE TABLE IF NOT EXISTS entrypoints(code TEXT, kind TEXT, url TEXT, at TEXT, PRIMARY KEY(code,kind,url));
      CREATE TABLE IF NOT EXISTS cursor(scope TEXT PRIMARY KEY, code TEXT);
      CREATE TABLE IF NOT EXISTS checks(code TEXT PRIMARY KEY, at TEXT, status TEXT, result TEXT);
      CREATE TABLE IF NOT EXISTS monitor_checks(code TEXT PRIMARY KEY, at TEXT, status TEXT, result TEXT);
      CREATE TABLE IF NOT EXISTS findings(code TEXT,url TEXT,digest TEXT,first_seen TEXT,last_seen TEXT,data TEXT,PRIMARY KEY(code,url));
      CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY,at TEXT,scope TEXT,report TEXT);
      CREATE TABLE IF NOT EXISTS outbox(id TEXT PRIMARY KEY, message TEXT, sent INTEGER DEFAULT 0);
    """)


def select_batch(db, rows, scope, count, retry_count, priorities, mode="discover"):
    cursor_scope=scope if mode=="discover" else "monitor:"+scope
    existing = db.execute("SELECT code FROM cursor WHERE scope=?", (cursor_scope,)).fetchone()
    last = existing[0] if existing else ""
    start = next((i for i,r in enumerate(rows) if r["code"] > last), 0)
    batch = (rows[start:] + rows[:start])[:min(count,len(rows))]
    used = {r["code"] for r in batch}
    rowmap = {r["code"]:r for r in rows}
    retry = []
    if retry_count:
        retry_sql=("SELECT code,result FROM monitor_checks ORDER BY at,code" if mode=="monitor" else "SELECT code,result FROM checks WHERE status!='確認範囲充足' ORDER BY at,code")
        records=[(code,json.loads(raw)) for code,raw in db.execute(retry_sql) if code in rowmap and code not in used]
        if mode=="monitor":
            records=[(code,r) for code,r in records if r.get("errors") or "採用" not in r.get("current_coverage",[]) or route_assessment(r)["critical_open"]]
        else:
            first=[x for x in records if "採用" not in x[1].get("current_coverage",[])]
            prefix=first[:max(1,retry_count//2)]
            records=prefix+[x for x in records if x not in prefix]
        for code,_ in records:
            if code in rowmap and code not in used:
                retry.append(rowmap[code]); used.add(code)
                if len(retry) >= retry_count: break
    priority_rows = [rowmap[c] for c in dict.fromkeys(priorities) if c in rowmap and c not in used]
    return batch, retry, priority_rows


def repair_targets(db, rows, quota):
    """前回全国ログと最新DBの未確認先を照合。直近成功は過去の未取得で上書きしない。
    最新試行日時の古いものから、本文未取得と重要資料待ちを交互に再調査。
    """
    if quota<=0: return []
    baseline={}
    path=BASE/"data"/"national_monitor_baseline_20270102.csv"
    if path.exists():
        with path.open(encoding="utf-8-sig",newline="") as f:
            baseline={r["code"]:r for r in csv.DictReader(f)}
    latest={}
    for table in ("checks","monitor_checks"):
        for code,at,raw in db.execute(f"SELECT code,at,result FROM {table}"):
            if code not in latest or at>latest[code][0]:
                latest[code]=(at,json.loads(raw))
    missing=[]; important=[]
    for row in rows:
        code=row["code"]
        if code in latest and (code not in baseline or latest[code][0]>=baseline[code]["as_of"]):
            at,r=latest[code]; a=route_assessment(r)
            if not r.get("pages"): missing.append((at,code,row))
            elif a["critical_open"] or "採用" not in r.get("current_coverage",[]): important.append((at,code,row))
        elif code in baseline:
            b=baseline[code]
            if b["route_state"]=="本文未取得": missing.append((b["as_of"],code,row))
            elif any(int(b[k]) for k in ("important_pending","important_errors","active_gaps")) or b["route_state"] not in ("採用入口取得","採用補助経路取得（範囲限定）"):
                important.append((b["as_of"],code,row))
    missing.sort(key=lambda x:x[:2]); important.sort(key=lambda x:x[:2])
    from itertools import zip_longest
    return [x[2] for pair in zip_longest(missing,important) for x in pair if x is not None][:quota]


def record(db, result):
    for p in result.get("pages",[]):
        if p.get("digest"):
            db.execute("INSERT OR REPLACE INTO fingerprints VALUES (?,?,?,?)",(result["code"],p["url"],p["digest"],result["at"]))
    for p in result.get("pages",[]):
        if p.get("kind")=="対象外" or exclusion_reason(p.get("title",""),p["url"]):
            db.execute("DELETE FROM entrypoints WHERE code=? AND url=?",(result["code"],p["url"]))
        expected=p.get("expected_entry")
        # 分類不能は入口廃止の証拠ではない。過去の入口は維持し今回確認とは区別する。
        # 明確に別の入口へ移転して再確認されたときのみ旧URLを置換する。
        if expected and p.get("entry")==expected:
            for source,destination in result.get("aliases",{}).items():
                if destination==p["url"] and source!=destination:
                    db.execute("DELETE FROM entrypoints WHERE code=? AND kind=? AND url=?",(result["code"],expected,source))
    for k, urls in result.get("entrypoints",{}).items():
        for url in urls:
            db.execute("INSERT OR REPLACE INTO entrypoints VALUES (?,?,?,?)",(result["code"],k,url,result["at"]))
    result_no_hits = {k:v for k,v in result.items() if k != "hits"}
    check_table="monitor_checks" if result.get("mode")=="monitor" else "checks"
    db.execute(f"INSERT OR REPLACE INTO {check_table} VALUES (?,?,?,?)",
               (result["code"],result["at"],result["status"],json.dumps(result_no_hits,ensure_ascii=False)))
    changes = []
    seen_docs = set()
    aliases=result.get("aliases",{})
    def resolved(u):
        return aliases.get(u,u)
    all_hits=[dict(h) for h in result["hits"]]
    for h in all_hits:
        h["detail_urls"]=[resolved(u) for u in h.get("detail_urls",[])]
    for h in all_hits:
        if h.get("mixed",True) or h.get("fixed_signal",True) or h["employment"]!="雇用形態要確認（混在含む）":
            continue
        for parent in all_hits:
            if (parent.get("regular_list_title") and parent["tag"]!="終了日候補あり" and h["url"] in parent.get("detail_urls",[])
                    and set(h["terms"]) & set(parent["terms"])):
                h["employment"]="正規の可能性（公式一覧と照合）"
                h["employment_source"]=parent["url"]
                if h["tag"]=="社会教育主事等・要詳細確認" and h["age_status"]=="年齢条件適合の可能性":
                    h["tag"]="優先確認"
                h["digest"]=hashlib.sha256((h["digest"]+"|正規一覧照合|"+parent["url"]).encode()).hexdigest()
                break
    # 個別募集まで取得した場合は、同じ求人の一覧ページを詳細通知しない。
    detailed = {h["url"]:h for h in all_hits if h["tag"] not in ("募集一覧（詳細リンク参照）","複数職種・要照合")}
    closed_links = {u for h in all_hits if h.get("closed_title") for u in h.get("detail_urls",[])}
    open_links = {u for h in all_hits if h["tag"]!="終了日候補あり" for u in h.get("detail_urls",[])}
    prior_docs = {}
    for url, data in db.execute("SELECT url,data FROM findings WHERE code=?",(result["code"],)):
        data=json.loads(data)
        if data.get("document_digest"):
            prior_docs.setdefault(data["document_digest"],[]).append((url,data))
    for h in sorted(all_hits, key=lambda x: (x["tag"] not in ACTION_TAGS, not x["url"].lower().endswith(".pdf"))):
        h=dict(h)
        if h["tag"] in ACTION_TAGS and h["url"] in closed_links - open_links:
            h["tag"]="終了日候補あり"
            h["digest"]=hashlib.sha256((h["digest"]+"|リンク元募集終了").encode()).hexdigest()
        core = any(re.search(CORE,t) for t in h["terms"])
        links=h.get("detail_urls",[])
        linked_core = any(url in detailed and any(re.search(CORE,t) for t in detailed[url]["terms"]) for url in links)
        if h["tag"] in ("募集一覧（詳細リンク参照）","複数職種・要照合") and core and not linked_core:
            # 一覧の掲載職種は見逃さない。個別募集にアクセス不能なら未確定の要確認として通知。
            h["tag"]="社会教育主事等・要詳細確認"
            h["digest"]=hashlib.sha256((h["digest"]+"|未解決の詳細").encode()).hexdigest()
        elif h["tag"] in ACTION_TAGS and not h["url"].lower().endswith(".pdf"):
            for url in links:
                detail=detailed.get(url)
                if detail and set(h["terms"]) & set(detail["terms"]):
                    h["tag"]="募集一覧（詳細リンク参照）"
                    h["digest"]=hashlib.sha256((h["digest"]+"|個別募集へ集約").encode()).hexdigest()
                    break
        doc = h.get("document_digest")
        if doc and doc in seen_docs:
            continue
        if doc:
            seen_docs.add(doc)
        old = db.execute("SELECT digest,first_seen,data FROM findings WHERE code=? AND url=?", (result["code"],h["url"])).fetchone()
        if old and h.get("text_source")=="ocr" and json.loads(old[2]).get("tag") in ACTION_TAGS and h["tag"] not in ACTION_TAGS:
            continue
        db.execute("INSERT OR REPLACE INTO findings VALUES (?,?,?,?,?,?)",
                   (result["code"],h["url"],h["digest"],old[1] if old else result["at"],result["at"],json.dumps(h,ensure_ascii=False)))
        same_document = doc and any(url != h["url"] and prior.get("tag")==h["tag"] and prior.get("deadline")==h["deadline"] and prior.get("age_status")==h["age_status"] for url,prior in prior_docs.get(doc,[]))
        if (not old or old[0] != h["digest"]) and not same_document:
            changes.append({"type":"更新" if old else "新規検出", "name":result["name"], "prefecture":result["prefecture"],**h})
    observed={resolved(x["url"]) for x in result.get("pages",[]) if x.get("text_source")!="ocr"}
    detected={resolved(h["url"]) for h in all_hits}
    # 成功取得した同一URLで候補根拠が消えた場合のみ、継続一覧から外す。募集終了とは断定しない。
    for url,old_data in db.execute("SELECT url,data FROM findings WHERE code=?",(result["code"],)).fetchall():
        h=json.loads(old_data)
        if h.get("tag") in ACTION_TAGS and url in observed and url not in detected:
            h["tag"]="再確認時に候補根拠なし（要手動確認）"
            h["last_rechecked"]=result["at"]
            h["digest"]=hashlib.sha256((h["digest"]+"|根拠未検出").encode()).hexdigest()
            db.execute("UPDATE findings SET digest=?,data=? WHERE code=? AND url=?",
                       (h["digest"],json.dumps(h,ensure_ascii=False),result["code"],url))
            changes.append({"type":"更新","name":result["name"],"prefecture":result["prefecture"],**h})
    return changes


def reclassify_findings(db, rows):
    """旧版の誤検出を根拠付きで対象外へ。検出日時と履歴は保持する。"""
    changes=[]
    names={r["code"]:r for r in rows}
    for code,url,raw in db.execute("SELECT code,url,data FROM findings").fetchall():
        if code not in names: continue
        h=json.loads(raw)
        if h.get("tag")==NONJOB_TAG: continue
        excerpts=(h.get("evidence") or [""])[0]
        if nonemployment_document(h.get("title",""),excerpts):
            h["tag"]=NONJOB_TAG
            h["digest"]=hashlib.sha256((h["digest"]+"|"+NONJOB_TAG).encode()).hexdigest()
            db.execute("UPDATE findings SET digest=?,data=? WHERE code=? AND url=?",(h["digest"],json.dumps(h,ensure_ascii=False),code,url))
            row=names[code]
            changes.append({"type":"対象外へ再分類","name":row["name"],"prefecture":row["prefecture"],**h})
    for code,k,url in db.execute("SELECT code,kind,url FROM entrypoints").fetchall():
        if code in names and (not entry_scope_ok(k,url) or exclusion_reason("",url)):
            db.execute("DELETE FROM entrypoints WHERE code=? AND kind=? AND url=?",(code,k,url))
    return changes


def write_report(results, changes, next_code, scope, out, db, mode="discover", batch_counts=None, application=None):
    totals = Counter(r["status"] for r in results)
    primary = [c for c in changes if c["tag"] in ACTION_TAGS]
    review = [c for c in changes if c["tag"] not in ACTION_TAGS]
    prefs = [r for r in results if r["code"].startswith("P")]
    historical = {code:status for code,status in db.execute("SELECT code,status FROM checks WHERE code NOT LIKE 'P%'")}
    registry = read_registry(BASE/"data"/"municipalities.csv",1741)
    codes = {r["code"] for r in registry if scope=="all" or r["prefecture"]==scope}
    recorded = codes & historical.keys()
    report_total = sum(historical[c]=="確認範囲充足" for c in recorded)
    attempted = [r for r in results if not r["code"].startswith("P")]
    ready={code for code,url in db.execute("SELECT code,url FROM entrypoints WHERE kind='採用'") if code in codes and entry_scope_ok("採用",url)}
    review_path=BASE/"data"/"official_review.json"
    reviewed_data=json.loads(review_path.read_text(encoding="utf-8"))
    official_count=sum("採用" in v for c,v in reviewed_data.get("entries",{}).items() if c in codes)
    assessment={r["code"]:route_assessment(r) for r in results}
    routes=Counter(assessment[r["code"]]["route_state"] for r in attempted)
    external=external_candidates(scope)
    # 集計上の「閲覧済み」は少なくとも本文を取得した自治体。完全網羅とは別。
    lines = [f"# 社会教育系採用監視 {RELEASE} — {datetime.now(JST):%Y-%m-%d %H:%M JST}", "",
        f"- 実行モード: {'通常監視（直接監視・入口未把握時は探索）' if mode=='monitor' else '詳細探索'}",
        f"- 直接監視 {sum(r.get('strategy')=='direct' for r in attempted)} / 入口探索 {sum(r.get('strategy')!='direct' for r in attempted)} 自治体",
        f"- 公式サイト事前照合済み採用入口: {official_count}/{len(codes)} 自治体（外部照合。今回の取得成功・DB学習とは別）",
        f"- 累積採用入口把握（直接監視候補）: {len(ready)}/{len(codes)} 自治体（今回の取得成功とは別）",
        f"- 対象: {scope} / 今回自治体巡回 {len(attempted)} / 本文取得 {sum(bool(r['pages']) for r in attempted)}",
        f"- 採用の監視経路: 採用入口 {routes['採用入口取得']} / 補助入口 {routes['採用補助経路取得（範囲限定）']} / 教育・新着のみ {routes['教育・新着経路のみ']} / 本文取得・経路未確認 {routes['本文取得・監視経路未確認']} / 本文未取得 {routes['本文未取得']}",
        f"- 重要資料の未確認自治体 {sum(assessment[r['code']]['critical_open'] for r in attempted)}（今回の重要資料待ち・取得失敗・継続候補再確認漏れ。その他の未確認範囲も求人なしとはしない）",
        f"- 旧・厳密な全探索範囲充足 {sum(r['status']=='確認範囲充足' for r in attempted)} / 部分・未確認 {sum(r['status']!='確認範囲充足' for r in attempted)}",
        f"- 外部照合情報（自動取得とは別・掲載内容の原本確認）: {len(external)} 件",
        f"- 累積詳細探索台帳: {len(recorded)}/{len(codes)} 自治体に巡回記録あり / 確認範囲充足 {report_total} / 未巡回 {len(codes)-len(recorded)}",
        f"- 都道府県横断: {len(prefs)}件試行 / 本文取得 {sum(bool(r['pages']) for r in prefs)}",
        f"- 通知対象の新規・更新候補: {len(primary)} 件 / 参考・対象外: {len(review)} 件（求人の確定数ではありません）",
        f"- リダイレクト重複: {sum(r.get('duplicates',0) for r in results)} 件（本文・候補の二重計上を抑制）",
        f"- 登録・学習入口の本文取得済み／区分未確定: {sum(len(r.get('entry_ambiguous',[])) for r in results)} URL（過去確認済み台帳は保持）",
        f"- 継続候補・雇用根拠URLの再確認: 本文取得 {sum(x['status']=='本文取得' for r in results for x in r.get('active_checks',[]))} / その他 {sum(x['status']!='本文取得' for r in results for x in r.get('active_checks',[]))} URL",
        f"- OCR試行: {sum(r.get('ocr_attempts',0) for r in results)} PDF",
        f"- 今回の入口確認: 採用 {sum('採用' in r.get('current_coverage',[]) for r in attempted)} / 教育 {sum('教育' in r.get('current_coverage',[]) for r in attempted)} / 新着 {sum('新着' in r.get('current_coverage',[]) for r in attempted)}",
        f"- 基本巡回完了（今回3入口取得）: {sum(r.get('basic_complete',False) for r in attempted)} / {len(attempted)}",
        f"- 詳細調査未完了: {sum(r.get('detail_status')=='詳細未完了' for r in attempted)} / 詳細対象未確定: {sum(r.get('detail_status','詳細対象未確定')=='詳細対象未確定' for r in attempted)}",
        f"- 本文・リンク差分: 新規 {sum(r.get('diff_counts',{}).get('新規',0) for r in results)} / 変更 {sum(r.get('diff_counts',{}).get('変更',0) for r in results)} / 変更なし {sum(r.get('diff_counts',{}).get('変更なし',0) for r in results)}",
        f"- 低優先探索省略: {sum(r.get('omitted_discovery',0) for r in results)} URL（調査範囲外・求人なしとは判定しない）",
        f"- 非採用資料の除外: {sum(r.get('excluded_nonrecruit',0) for r in results)} URL（ルール判定・完全網羅の保証なし）",
        f"- 手動確認候補: {sum(e.get('manual',False) for r in results for e in r['errors'])} URL",
        *([f"- 基本巡回 {batch_counts[0]} / 再確認 {batch_counts[1]} / 重点 {batch_counts[2]} 自治体"] if batch_counts is not None else []),
        f"- 次回基本巡回開始: {next_code}", "", "## 新規・更新候補", ""]
    if application is not None:
        summary=job_alerts.report_lines(*application)
        lines[2:2]=summary
        # The legacy extraction is retained for audit, never a LINE candidate count.
        lines=[x.replace("通知対象の新規・更新候補:", "従来の広域抽出候補（LINE判定とは別）:") if x.startswith("- 通知対象の新規・更新候補:") else x for x in lines]
        lines=[x.replace("## 新規・更新候補","## 広域抽出（参考・LINE判定とは別）") for x in lines]
    for c in sorted(primary,key=lambda x: ({CONSULT_TAG:0,"優先確認":1,"社会教育主事等・要詳細確認":2}.get(x["tag"],3),x["prefecture"],x["name"])):
        lines += [f"### {c['type']}｜{c['prefecture']} {c['name']}｜{c['tag']}",
                  f"- 公式URL: {c['url']}",f"- ページ名: {c['title']}", * (["- 本文抽出: OCR（年齢・締切等は原本で確認）"] if c.get("text_source")=="ocr" else []),f"- 職種語: {'、'.join(c['terms'])}",
                  f"- 雇用形態: {c['employment']}",
                  *([f"- 雇用形態の公式根拠: {c['employment_source']}"] if c.get("employment_source") else []),f"- 年齢: {c['age_status']}／{'、'.join(c['age']) or '記載抽出なし'}",
                  f"- 締切候補: {c['deadline'] or '要確認'}",
                  *([f"- 年齢相談の根拠: {c['age_exception_evidence'][0]}"] if c.get("age_exception_evidence") else []),
                  *([f"- 資格要件の根拠: {' / '.join(c['qualification_evidence'][:2])}"] if c.get("qualification_evidence") else []),
                  f"- 根拠抜粋: {' / '.join(c['evidence'][:2]) or '本文を確認'}",
                  f"- 給与等: {' / '.join(c['salary_evidence'][:1]) or '要確認'}",
                  f"- 業務等: {' / '.join(c['job_evidence'][:1]) or '要確認'}",""]
    if not primary: lines += ["広域抽出候補は検出されませんでした。未確認範囲は求人なしとは判定しません。", ""]
    lines += ["## 外部照合で判明した求人（自動取得・新規検出数とは別）",""]
    for c in external:
        lines += [f"- {c['name']}｜{c['role']}｜応募期限 {c['deadline']}｜照合日 {c['as_of']}｜{c['url']}",
                  f"  - 募集要項: {c['detail_url']} / {c['note']}"]
    if not external: lines.append("- 期限内の登録済み外部照合情報なし（網羅調査ではない）")
    lines += ["", "## 参考・対象外（通知対象外）", ""]
    for c in review:
        lines.append(f"- {c['name']}｜{c['tag']}｜{'、'.join(c['terms'])}｜{c['age_status']}｜{c['deadline'] or '締切要確認'}｜{c['url']}")
    if not review: lines.append("- なし")
    # 前回までの候補を残す。現時点の募集継続・応募資格は保証しない。
    names={r["code"]:r for r in registry}
    names.update({r["code"]:r for r in read_registry(BASE/"data"/"prefectures.csv",47)})
    active=[]
    today=datetime.now(JST).date().isoformat()
    for code,url,first,last,data in db.execute("SELECT code,url,first_seen,last_seen,data FROM findings ORDER BY last_seen DESC,url"):
        row=names.get(code,{})
        if scope!="all" and row.get("prefecture")!=scope: continue
        h=json.loads(data)
        deadline=h.get("deadline","")
        if h.get("tag") not in ACTION_TAGS or (re.fullmatch(r"\d{4}-\d{2}-\d{2}",deadline) and deadline<today): continue
        active.append((code,row.get("name",""),url,first,last,h))
    lines += ["", "## 継続確認候補（過去検出を含む・募集継続未保証）",""]
    current_by_code={r["code"]:r for r in results}
    for code,name,url,first,last,h in active[:30]:
        rr=current_by_code.get(code)
        checked="今回巡回対象外" if rr is None else "今回本文取得" if rr.get("aliases",{}).get(url,url) in {p["url"] for p in rr.get("pages",[])} else "今回本文未取得"
        if rr and checked=="今回本文未取得":
            check=next((x for x in rr.get("active_checks",[]) if x["url"]==url),None)
            if check: checked+="（"+check["status"]+(("："+check["reason"]) if check.get("reason") else "")+"）"
            else: checked+="（再確認枠外・未試行）"
        lines.append(f"- {name}｜{h['tag']}｜{h.get('deadline') or '締切要確認'}｜最終検出 {last}｜{checked}｜{url}")
    if not active: lines.append("- なし")
    if len(active)>30: lines.append(f"- 全{len(active)}件は active_candidates.csv を参照")
    lines += ["", "## 実行記録（全試行自治体・都道府県）",""]
    for r in results:
        lines.append(f"- {r['code']} {r['name']}｜{r['status']}｜{len(r['pages'])}頁／探索残 {r['queue_remaining']}｜{'・'.join(r['coverage']) or '対象区分未把握'}")
        lines.append(f"  - 基本: {'完了' if r.get('basic_complete') else '未完了'} / {r.get('detail_status','詳細対象未確定')} / 詳細探索残 {r.get('detail_remaining',0)} / 低優先探索省略 {r.get('omitted_discovery',0)}")
        lines.append("  - 今回入口: "+ "・".join(r.get("current_coverage",[])) + " / 未確認入口: "+"・".join(k for k in CATEGORIES if k not in r.get("current_coverage",[])))
        a=assessment[r["code"]]
        lines.append(f"  - 監視経路: {a['route_state']} / 重要資料待ち {a['important_pending']} / 重要資料未取得等 {a['important_errors']} / 継続候補未確認 {a['active_gaps']}")
        lines += [f"  - 公式照合経路: {x['role']}｜{x['status']}｜{x['url']}" for x in r.get("watch_checks",[])]
        lines += [f"  - 入口区分要確認: {x['kind']}｜{x['url']}" for x in r.get("entry_ambiguous",[])]
        lines += [f"  - [{p['kind']}・{p.get('diff','未比較')}{'・OCR' if p.get('text_source')=='ocr' else ''}] {p['url']}" for p in r["pages"]]
        lines += [f"  - {'手動確認' if e.get('reason','').startswith('OCRで本文取得') else '前回未取得・今回未再試行' if e.get('deferred') else '未取得'}: {e['url']} — {e['reason']}" for e in r["errors"]]
        lines += [f"  - 詳細未確認: {x['url']}" for x in r.get("pending",[]) if x.get("lane")=="detail"]
        if r.get("excluded_nonrecruit"):
            lines.append(f"  - 明白な非採用資料の除外: {r['excluded_nonrecruit']} URL（例: "+ " / ".join(x["url"] for x in r.get("excluded_examples",[])[:3])+")")
        if r.get("omitted_discovery"):
            lines.append("  - 低優先探索省略の例（最大3件）: "+ " / ".join(r.get("omitted_examples",[])[:3]))
    out.mkdir(parents=True,exist_ok=True)
    report = "\n".join(lines) + "\n"
    (out/"latest.md").write_text(report,encoding="utf-8")
    (out/"latest.json").write_text(json.dumps({"at":now(),"scope":scope,"mode":mode,"next":next_code,"batch_counts":batch_counts,"results":results,"changes":changes,"external_candidates":external,"application_candidates":application[0] if application else [],"application_queued":application[1] if application else []},ensure_ascii=False,indent=2),encoding="utf-8")
    with (out/"active_candidates.csv").open("w",encoding="utf-8-sig",newline="") as fh:
        w=csv.writer(fh); w.writerow(["code","name","url","first_seen","last_detected","tag","terms","employment","age_status","deadline","status"])
        for code,name,url,first,last,h in active:
            w.writerow([code,name,url,first,last,h["tag"],"、".join(h["terms"]),h["employment"],h["age_status"],h.get("deadline",""),"募集継続・応募資格要確認"])
    with (out/"coverage.csv").open("w",encoding="utf-8-sig",newline="") as fh:
        w = csv.writer(fh); w.writerow(["code","last_checked","status","pages","errors","remaining","recruit","education","news"])
        for code, at, status, result in db.execute("SELECT code,at,status,result FROM checks ORDER BY code"):
            r=json.loads(result); w.writerow([code,at,status,len(r["pages"]),len(r["errors"]),r["queue_remaining"],*(int(k in r.get("coverage",[])) for k in CATEGORIES)])
    with (out/"entrypoints.csv").open("w",encoding="utf-8-sig",newline="") as fh:
        w=csv.writer(fh); w.writerow(["code","kind","url","last_checked"])
        w.writerows(db.execute("SELECT code,kind,url,at FROM entrypoints ORDER BY code,kind,url"))
    existing={code:(at,status,json.loads(data)) for code,at,status,data in db.execute("SELECT code,at,status,result FROM checks")}
    with (out/"municipality_status.csv").open("w",encoding="utf-8-sig",newline="") as fh:
        w=csv.writer(fh); w.writerow(["code","prefecture","name","homepage","last_checked","status","basic","detail","recruit","education","news","detail_remaining","omitted_discovery","errors","excluded_nonrecruit"])
        for row in registry:
            if row["code"] not in codes: continue
            at,status,r=existing.get(row["code"],("","未巡回",{}))
            verified=r.get("version") in (4,5,6,7,8,9,10,11,12,13,14,VERSION)
            w.writerow([row["code"],row["prefecture"],row["name"],row["homepage"],at,status,
                        "完了" if verified and r.get("basic_complete") else "未完了" if verified else "未判定",
                        r.get("detail_status","未判定"),*(int(k in r.get("current_coverage",[])) for k in CATEGORIES),
                        r.get("detail_remaining",""),r.get("omitted_discovery",""),len(r.get("errors",[])),r.get("excluded_nonrecruit","")])
    monitoring={code:(at,status,json.loads(data)) for code,at,status,data in db.execute("SELECT code,at,status,result FROM monitor_checks")}
    with (out/"monitor_status.csv").open("w",encoding="utf-8-sig",newline="") as fh:
        w=csv.writer(fh); w.writerow(["code","prefecture","name","last_monitor","strategy","status","pages","recruit","education","news","detail_remaining","errors"])
        for row in registry:
            if row["code"] not in codes: continue
            at,status,r=monitoring.get(row["code"],("","未実行",{}))
            w.writerow([row["code"],row["prefecture"],row["name"],at,r.get("strategy",""),status,len(r.get("pages",[])),
                        *(int(k in r.get("current_coverage",[])) for k in CATEGORIES),r.get("detail_remaining",""),len(r.get("errors",[]))])
    # 両モードから最新のURL単位の失敗・成功状況を統合する。通常監視で詳細探索台帳を消さない。
    combined={}
    for code in set(existing)|set(monitoring):
        records=sorted([x for x in (existing.get(code),monitoring.get(code)) if x],key=lambda x:x[0])
        errors_by={}; pending_by={}
        for at,status,r in records:
            for x in r.get("pending",[]):
                pending_by[x["url"]]={**x,"last_pending_at":at}
            for e in r.get("errors",[]):
                errors_by[e["url"]]={**e,"last_error_at":e.get("last_error_at",at)}
            success_urls={page["url"] for page in r.get("pages",[]) if page.get("text_source")!="ocr"}
            for u in success_urls:
                errors_by.pop(u,None); pending_by.pop(u,None)
            for u,final in r.get("aliases",{}).items():
                if final in success_urls:
                    errors_by.pop(u,None); pending_by.pop(u,None)
        at,status,latest=records[-1]
        combined[code]=(at,status,{**latest,"errors":list(errors_by.values()),"pending":list(pending_by.values())})
    # 最新実測と事前照合の違いを自治体単位で追跡。過去値を最新値として扱わない。
    route_plan=load_route_plan()
    with (out/"monitor_routes.csv").open("w",encoding="utf-8-sig",newline="") as fh:
        w=csv.writer(fh); w.writerow(["code","prefecture","name","homepage","last_attempt","route_state","important_pending","important_errors","active_gaps","previous_review_status","previous_review_url","supplemental_urls","latest_failures","note"])
        for row in registry:
            code=row["code"]
            if code not in codes: continue
            at,status,r=combined.get(code,("","未巡回",{}))
            a=route_assessment(r); historical=route_plan.get(code,{})
            w.writerow([code,row["prefecture"],row["name"],row["homepage"],at,a["route_state"] if at else "未巡回",a["important_pending"],a["important_errors"],a["active_gaps"],historical.get("review_status",""),historical.get("review_url","")," / ".join(x["url"] for x in historical.get("routes",[]))," / ".join(dict.fromkeys(x.get("reason","") for x in r.get("errors",[])))[:2500],"補助経路・過去取得・未取得は求人なしの根拠にしない"])
    with (out/"repair_queue.csv").open("w",encoding="utf-8-sig",newline="") as fh:
        w=csv.writer(fh); w.writerow(["code","prefecture","name","homepage","last_attempt","priority","reason","known_recruit_urls","manual_errors"])
        known={code:[] for code in codes}
        for code,url in db.execute("SELECT code,url FROM entrypoints WHERE kind='採用' ORDER BY at DESC"):
            if code in known: known[code].append(url)
        for row in registry:
            code=row["code"]
            if code not in codes: continue
            at,status,r=combined.get(code,("","未巡回",{}))
            manual=[e for e in r.get("errors",[]) if e.get("manual") or blocked_reason(e.get("reason",""))]
            reason=[]
            if not r.get("pages"): reason.append("本文未取得・未巡回")
            a=route_assessment(r)
            if not known.get(code): reason.append("採用入口未登録（補助経路と区別）")
            elif "採用" not in r.get("current_coverage",[]): reason.append("最新回で採用入口未確認")
            if a["critical_open"]: reason.append("重要資料・継続候補未確認")
            if manual: reason.append("手動確認URLあり")
            if not reason: continue
            priority="高" if not r.get("pages") or a["critical_open"] or a["route_state"] in ("本文取得・監視経路未確認","教育・新着経路のみ") else "中"
            w.writerow([code,row["prefecture"],row["name"],row["homepage"],at,priority," / ".join(reason)," / ".join(known.get(code,[])[:3]),len(manual)])
    with (out/"manual_review.csv").open("w",encoding="utf-8-sig",newline="") as fh:
        w=csv.writer(fh); w.writerow(["code","name","last_checked","url","reason"])
        for code,(at,status,r) in sorted(combined.items()):
            if code not in codes and not (code.startswith("P") and (scope=="all" or r.get("prefecture")==scope)): continue
            for e in r.get("errors",[]):
                if e.get("manual") or blocked_reason(e.get("reason","")):
                    w.writerow([code,r.get("name",""),e.get("last_error_at",at),e["url"],e["reason"]])
    with (out/"unconfirmed_urls.csv").open("w",encoding="utf-8-sig",newline="") as fh:
        w=csv.writer(fh); w.writerow(["code","name","last_checked","type","url","reason","label"])
        for code,(at,status,r) in sorted(combined.items()):
            if code not in codes and not (code.startswith("P") and (scope=="all" or r.get("prefecture")==scope)): continue
            for e in r.get("errors",[]):
                w.writerow([code,r.get("name",""),e.get("last_error_at",at),"未取得",e["url"],e.get("reason",""),e.get("label","")])
            for x in r.get("pending",[]):
                if x.get("lane")=="detail":
                    w.writerow([code,r.get("name",""),x.get("last_pending_at",at),"詳細未確認",x["url"],"探索予算・深さ等",x.get("label","")])
    return report, totals


def notify_outbox(db, limit=5, application_mode=False):
    """API受理と端末到達は別。認証情報・本文・レスポンス本文をログに出さない。"""
    token = os.environ.get("LINE_CHANNEL_ACCESS_TOKEN","").strip()
    uid = os.environ.get("LINE_USER_ID","").strip()
    status={"at":now(),"token_configured":bool(token),"user_id_configured":bool(uid),
            "accepted":0,"failed":0,"http_status":None,"result":"未実行"}
    if application_mode:
        job_alerts.expire_pending(db,datetime.now(JST))
        db.commit()
    pending=lambda: db.execute("SELECT COUNT(*) FROM outbox WHERE sent=0").fetchone()[0]
    if not token or not uid:
        status["result"]="認証情報未設定"
        print("LINE未設定：結果はレポートに保存（通知未送信）")
    else:
        import uuid
        query="SELECT id,message FROM outbox WHERE sent=0 ORDER BY id DESC LIMIT ?"
        if application_mode:
            query="""SELECT o.id,o.message FROM outbox o LEFT JOIN job_delivery j ON j.id=o.id WHERE o.sent=0
                     ORDER BY CASE WHEN j.id IS NULL THEN 2 WHEN json_extract(j.data,'$.status')='応募条件適合候補' THEN 0 ELSE 1 END,
                     COALESCE(NULLIF(json_extract(j.data,'$.expires'),''),'9999'),o.id LIMIT ?"""
        for rid,msg in db.execute(query,(limit,)).fetchall():
            if application_mode:
                job_alerts.expire_pending(db,datetime.now(JST))
                if not db.execute("SELECT 1 FROM outbox WHERE id=? AND sent=0",(rid,)).fetchone(): continue
            headers={"Authorization":f"Bearer {token}","X-Line-Retry-Key":str(uuid.uuid5(uuid.NAMESPACE_URL,rid))}
            try:
                with httpx.Client(timeout=20) as client:
                    response=client.post("https://api.line.me/v2/bot/message/push",headers=headers,
                                         json={"to":uid,"messages":[{"type":"text","text":msg[:4900]}]})
                status["http_status"]=response.status_code
                accepted=(response.status_code==200 or
                          response.status_code==409 and bool(response.headers.get("x-line-accepted-request-id")))
                if not accepted:
                    status["failed"]+=1
                    status["result"]="API送信失敗"
                    break
                db.execute("UPDATE outbox SET sent=1 WHERE id=?", (rid,))
                if application_mode: db.execute("UPDATE job_delivery SET accepted=1 WHERE id=?",(rid,))
                db.commit()
                status["accepted"]+=1
            except httpx.HTTPError:
                status["failed"]+=1
                status["result"]="通信障害"
                break
        if not status["failed"]:
            status["result"]="API受理（端末到達は別）" if status["accepted"] else "送信待ちなし"
    status["pending"]=pending()
    print(f"LINE通知: {status['result']} / API受理 {status['accepted']} / 未送信 {status['pending']} / HTTP {status['http_status'] or '-'}",flush=True)
    if status["failed"] or not token or not uid:
        print("::warning::LINE通知未完了。state/line_status.json と設定を確認してください。")
    return status


def line_test():
    import uuid
    db=sqlite3.connect(":memory:")
    try:
        setup(db)
        db.execute("INSERT INTO outbox(id,message) VALUES (?,?)",("test-"+str(uuid.uuid4()),
                   f"社会教育採用監視 {RELEASE}：LINE通知の接続テストです。"))
        db.commit()
        status=notify_outbox(db,limit=1)
        if not status["accepted"]:
            raise SystemExit(1)
    finally:
        db.close()


def run(args):
    all_rows = read_registry(BASE/"data"/"municipalities.csv",1741)
    pref_rows = read_registry(BASE/"data"/"prefectures.csv",47)
    seeds = json.loads((BASE/"data"/"seeds.json").read_text(encoding="utf-8"))
    registered=json.loads((BASE/"data"/"entrypoints.json").read_text(encoding="utf-8"))
    review_path=BASE/"data"/"official_review.json"
    official_review=json.loads(review_path.read_text(encoding="utf-8"))
    reviewed=official_review.get("entries",{})
    fallbacks=official_review.get("fallbacks",{})
    plan=load_route_plan()
    rows = all_rows if args.scope=="all" else [r for r in all_rows if r["prefecture"]==args.scope]
    if not rows: raise ValueError("対象都道府県が見つかりません")
    args.state.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect(args.state/"monitor.sqlite3")
    setup(db)
    job_alerts.setup(db)
    args.applicant_profile=job_alerts.profile_from(args,BASE/"data"/"applicant_profile.json")
    try:
        mode=getattr(args,"mode","discover")
        changes=reclassify_findings(db, rows+[r for r in pref_rows if args.scope=="all" or r["prefecture"]==args.scope])
        cycle_start=datetime.now(JST)
        externals=external_candidates(args.scope)
        job_alerts.prepare(db,[],[],args.applicant_profile,cycle_start,args.notify)
        db.commit()
        priorities=["016632","015121","016080","016624","015172","015857"]
        if mode in ("monitor","discover"):
            # 両モードで既知の有効候補がある自治体を優先枠に追加（最大20自治体）。
            scoped={r["code"] for r in rows}
            active_codes=[]
            for code,raw in db.execute("SELECT code,data FROM job_assessments ORDER BY at DESC"):
                j=json.loads(raw)
                if j.get("status") in job_alerts.ALERT and code in scoped and code not in active_codes and (not j.get("expires") or datetime.fromisoformat(j["expires"])>cycle_start):
                    active_codes.append(code)
                if len(active_codes)>=20: break
            for code,data in db.execute("SELECT code,data FROM findings ORDER BY last_seen DESC"):
                h=json.loads(data); deadline=h.get("deadline","")
                if code not in scoped or code in active_codes or h.get("tag") not in ACTION_TAGS or not any(re.search(CORE,t) for t in h.get("terms",[])): continue
                if re.fullmatch(r"\d{4}-\d{2}-\d{2}",deadline) and deadline<datetime.now(JST).date().isoformat(): continue
                active_codes.append(code)
                if len(active_codes)>=20: break
            priorities+=active_codes
        batch,retry,pri=select_batch(db,rows,args.scope,args.batch,args.retry,priorities,mode=mode)
        repair=repair_targets(db,rows,getattr(args,"repair_quota",0))
        repair_codes={r["code"] for r in repair}
        selected=list({r["code"]:r for r in batch+retry+pri+repair}.values())
        if args.prefectures: selected += pref_rows if args.scope=="all" else [r for r in pref_rows if r["prefecture"]==args.scope]
        tasks={}
        for row in selected:
            old=[]; sources=[]
            for u,raw in db.execute("SELECT url,data FROM job_assessments WHERE code=? ORDER BY at DESC",(row["code"],)):
                j=json.loads(raw)
                if j.get("status") not in job_alerts.ALERT or j.get("expires") and datetime.fromisoformat(j["expires"])<=datetime.now(JST): continue
                if u not in old: old.append(u)
                for related in j.get("related_urls",[]):
                    if related not in old: old.append(related)
                if len(old)>=3: break
            for j in externals:
                if j["code"]==row["code"]:
                    for u in (j["detail_url"],j["url"]):
                        if u not in old: old.append(u)
            for url, data in db.execute("SELECT url,data FROM findings WHERE code=? ORDER BY last_seen DESC",(row["code"],)):
                h=json.loads(data)
                deadline=h.get("deadline","")
                if h.get("tag") in ACTION_TAGS and any(re.search(CORE,t) for t in h.get("terms",[])) and not (re.fullmatch(r"\d{4}-\d{2}-\d{2}",deadline) and deadline<datetime.now(JST).date().isoformat()):
                    if url not in old: old.append(url)
                    source=h.get("employment_source")
                    if source and source not in sources: sources.append(source)
            old=list(dict.fromkeys(old+sources))[:4]
            resume = None
            table="monitor_checks" if mode=="monitor" else "checks"
            rec=db.execute(f"SELECT result,status FROM {table} WHERE code=?",(row["code"],)).fetchone()
            if rec and rec[1]!="確認範囲充足":
                prior=json.loads(rec[0])
                if prior.get("pending") or prior.get("errors"):
                    resume=prior
            # 通常監視にも詳細探索で残った重要資料を引き継ぐ。
            # 旧モードの未取得を現在の取得成功には数えない。
            other="checks" if mode=="monitor" else "monitor_checks"
            older=db.execute(f"SELECT result,at FROM {other} WHERE code=?",(row["code"],)).fetchone()
            if older:
                prior_other=json.loads(older[0])
                backlog=[x for x in prior_other.get("pending",[]) if critical_task(x) and not db.execute("SELECT 1 FROM fingerprints WHERE code=? AND url=? AND at>=?",(row["code"],x["url"],older[1])).fetchone()]
                if backlog:
                    resume=resume or {"version":VERSION,"pending":[],"errors":[]}
                    have={x["url"] for x in resume.get("pending",[])}
                    resume={**resume,"pending":[*resume.get("pending",[]),*(x for x in backlog if x["url"] not in have)]}
                err_backlog=[x for x in prior_other.get("errors",[]) if critical_task(x) and not db.execute("SELECT 1 FROM fingerprints WHERE code=? AND url=? AND at>=?",(row["code"],x["url"],older[1])).fetchone()]
                if err_backlog:
                    resume=resume or {"version":VERSION,"pending":[],"errors":[]}
                    have={x["url"] for x in resume.get("errors",[])}
                    resume={**resume,"errors":[*resume.get("errors",[]),*(x for x in err_backlog if x["url"] not in have)]}
            learned={}
            for k,url in sorted(db.execute("SELECT kind,url FROM entrypoints WHERE code=? ORDER BY at DESC,url",(row["code"],)),key=lambda x:bool(archive_variant(x[1]))):
                if not entry_scope_ok(k,url) or exclusion_reason("",url): continue
                urls=learned.setdefault(k,[])
                if len(urls)<3 and url not in urls: urls.append(url)
            # 公式の登録候補を優先し、学習済み入口を補う。病院等の入口は混ぜない。
            entries={k:[u for u in v if entry_scope_ok(k,u) and not exclusion_reason("",u)] for k,v in registered.get(row["code"],{}).items()}
            supplementary=learned
            reviewed_row=reviewed.get(row["code"],{})
            reviewed_titles={x["url"]:x["title"] for k,v in reviewed_row.items() for x in v
                             if k in CATEGORIES and entry_scope_ok(k,x["url"]) and not exclusion_reason("",x["url"])}
            entries={k:list(dict.fromkeys([x["url"] for x in reviewed_row.get(k,[]) if x["url"] in reviewed_titles]+learned.get(k,[])+entries.get(k,[])))[:3] for k in CATEGORIES}
            for k,urls in supplementary.items():
                bucket=entries.setdefault(k,[])
                for url in urls:
                    if len(bucket)<3 and url not in bucket: bucket.append(url)
            # 前回の本文取得で区分が未確定でも、明確なURL構造かつ種別の一致する候補は再探索する。
            if rec:
                last_check=json.loads(rec[0])
                for page in last_check.get("pages",[]):
                    u=page.get("url",""); k=entry_path_kind(u)
                    if k in CATEGORIES and k not in last_check.get("current_coverage",[]) and page.get("kind") in (k,"その他") and entry_scope_ok(k,u) and not exclusion_reason(page.get("title",""),u):
                        bucket=entries.setdefault(k,[])
                        if len(bucket)<3 and u not in bucket: bucket.append(u)
            fingerprints={}; checked_at={}
            for url,digest,at in db.execute("SELECT url,digest,at FROM fingerprints WHERE code=?",(row["code"],)):
                fingerprints[url]=digest; checked_at[url]=at
            # 入口が古いだけでは消去しないが、最新通常監視で取得不能なら次回トップも再探索する。
            verified=bool(learned.get("採用"))
            if mode=="monitor" and rec:
                last_monitor=json.loads(rec[0])
                if "採用" not in last_monitor.get("current_coverage",[]): verified=False
            tasks[row["code"]]=(row,list(dict.fromkeys(seeds.get(row["code"],[])+fallbacks.get(row["code"],[]))),old,resume,entries,fingerprints,verified,checked_at,reviewed_titles,plan.get(row["code"],{}).get("routes",[]))
        results_by={}
        cursor_scope=args.scope if mode=="discover" else "monitor:"+args.scope
        cursor_index=0
        def advance_cursor():
            nonlocal cursor_index
            while cursor_index<len(batch) and batch[cursor_index]["code"] in results_by: cursor_index+=1
            if cursor_index:
                db.execute("INSERT OR REPLACE INTO cursor VALUES (?,?)",(cursor_scope,batch[cursor_index-1]["code"]))
        def save_progress(complete=False):
            data={"started":cycle_start.isoformat(),"updated":now(),"scope":args.scope,"mode":mode,"planned":len(tasks),"completed":len(results_by),"complete":complete}
            tmp=args.state/"progress.json.tmp"
            tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
            tmp.replace(args.state/"progress.json")
        save_progress()
        application=([],[])
        early_accepted=0
        early_failed=False
        # 既知の有力候補自治体と都道府県を先に実行する。結果レポートは従来順。
        rank={c:i for i,c in enumerate(priorities)}
        order=sorted(tasks,key=lambda c:(0 if c in rank else 1 if c in repair_codes else 2 if c.startswith("P") else 3,rank.get(c,999)))
        budget=getattr(args,"budget_minutes",0)
        stop_at=time.monotonic()+budget*60 if budget else float("inf")
        work=iter(order)
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            future={}
            def replenish():
                while len(future)<args.workers and time.monotonic()<stop_at:
                    code=next(work,None)
                    if code is None: break
                    task=tasks[code]; task_args=args
                    if code in repair_codes:
                        task_args=copy(args)
                        if hasattr(task_args,"max_pages"):
                            task_args.max_pages=min(60,max(task_args.max_pages,12))
                            task_args.monitor_pages=min(task_args.max_pages,max(getattr(task_args,"monitor_pages",9),12))
                    fut=pool.submit(crawl,task[0],task[1],task[2],task_args,resume=task[3],entries=task[4],fingerprints=task[5],verified_recruit=task[6],checked_at=task[7],reviewed_entries=task[8],watch_routes=task[9])
                    future[fut]=code
            replenish()
            while future:
                done,_=wait(future,return_when=FIRST_COMPLETED)
                for fut in done:
                    code=future.pop(fut)
                    try: result=fut.result()
                    except Exception as exc:
                        row=tasks[code][0]
                        result={"version":VERSION,"mode":mode,"strategy":"bootstrap" if mode=="monitor" else "discover","basic_complete":False,"detail_status":"詳細対象未確定","code":code,"name":row["name"],"prefecture":row["prefecture"],"status":"未確認","coverage":[],"pages":[],"errors":[{"url":row["homepage"],"reason":str(exc)[:350]}],"queue_remaining":0,"hits":[],"at":now()}
                    results_by[code]=result
                    result.update(route_assessment(result))
                    changes.extend(record(db,result))
                    checked=datetime.now(JST)
                    recs,queued=job_alerts.prepare(db,[result],[c for c in externals if c["code"]==code],args.applicant_profile,checked,args.notify,reset=False)
                    application[0].extend(recs); application[1].extend(queued)
                    if queued or len(results_by)%25==0:
                        advance_cursor()
                        db.commit()  # 全国巡回途中でもDM用台帳・取得履歴を保存
                        save_progress()
                    # 本物の候補を検出した時点で個別通知。API障害時は終盤に再試行。
                    if queued and args.notify and not early_failed:
                        interim=notify_outbox(db,limit=500,application_mode=True)
                        early_accepted+=interim["accepted"]
                        early_failed=bool(interim["failed"] or not interim["token_configured"] or not interim["user_id_configured"])
                    print(code,result["name"],result["status"],len(result["pages"]),flush=True)
                replenish()
        results=[results_by[r["code"]] for r in selected if r["code"] in results_by]
        completed_batch=[]
        for row in batch:
            if row["code"] not in results_by: break
            completed_batch.append(row)
        cursor_scope=args.scope if mode=="discover" else "monitor:"+args.scope
        if completed_batch:
            last=completed_batch[-1]["code"]
            db.execute("INSERT OR REPLACE INTO cursor VALUES (?,?)",(cursor_scope,last))
            nxt=next((r for r in rows if r["code"]>last),rows[0])
        else:
            nxt=batch[0]
        next_code=f"{nxt['code']} {nxt['prefecture']}{nxt['name']}"
        complete=len(results)==len(tasks)
        clock=datetime.now(JST)
        # 手動小バッチの対象外だった外部照合求人も期限内に提示。
        recs,queued=job_alerts.prepare(db,[],[c for c in externals if c["code"] not in results_by],args.applicant_profile,clock,args.notify,reset=False)
        application[0].extend(recs); application[1].extend(queued)
        # 巡回中に期限が過ぎたものを現行適合候補の表示から外す（早期通知はその時点での判定）。
        application[0][:]=[c for c in application[0] if not c.get("expires") or datetime.fromisoformat(c["expires"])>clock]
        job_alerts.write_csv(db,args.state,args.scope,clock,cycle_start)
        report,_=write_report(results,changes,next_code,args.scope,args.state,db,mode=mode,batch_counts=(sum(r["code"] in results_by for r in batch),sum(r["code"] in results_by for r in retry),sum(r["code"] in results_by for r in pri)),application=application)
        coverage_note=f"\n## 実行予算・再調査\n\n- 今回の予定 {len(tasks)} / 実行済み {len(results)} / 未試行 {len(tasks)-len(results)}（都道府県含む）\n- 重点再調査 {sum(c in results_by for c in repair_codes)} / {len(repair_codes)} 自治体。\n- {'予定分完了' if complete else '実行予算により中断。未試行は求人なしとせず、次回カーソルから継続。'}\n"
        report=report.replace("\n\n","\n\n"+coverage_note.lstrip()+"\n",1)
        (args.state/"latest.md").write_text(report,encoding="utf-8")
        report_json=args.state/"latest.json"
        data=json.loads(report_json.read_text(encoding="utf-8"))
        data["cycle"]={"planned":len(tasks),"completed":len(results),"complete":complete,"next_code":next_code,"repair_planned":len(repair_codes),"repair_completed":sum(c in results_by for c in repair_codes)}
        report_json.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf-8")
        rid=now()+"-"+args.scope+"-"+mode
        db.execute("INSERT OR REPLACE INTO runs VALUES (?,?,?,?)",(rid,now(),args.scope,report))
        db.execute("DELETE FROM runs WHERE id NOT IN (SELECT id FROM runs ORDER BY at DESC LIMIT 30)")
        db.execute("DELETE FROM outbox WHERE sent=1 AND id NOT IN (SELECT id FROM outbox WHERE sent=1 ORDER BY id DESC LIMIT 30)")
        eligible=sum(c["status"]==job_alerts.ALERT[0] for c in application[0])
        review_count=sum(c["status"]==job_alerts.ALERT[1] for c in application[0])
        routes=Counter(r.get("route_state","本文未取得") for r in results if not r["code"].startswith("P"))
        msg=(f"社会教育採用監視 {RELEASE} {datetime.now(JST):%m/%d %H:%M}\n"
             f"{'通常監視' if mode=='monitor' else '詳細探索'}｜自治体 {sum(not r['code'].startswith('P') for r in results)}試行\n"
             f"応募条件適合候補 {eligible}件 / 重要・本人確認 {review_count}件（今回確認分）\n"
             f"新規・再送キュー {len(application[1])}件（個別LINE）\n"
             f"採用入口取得 {routes['採用入口取得']}自治体 / 重要資料未確認 {sum(r.get('critical_open',False) for r in results if not r['code'].startswith('P'))}自治体\n"
             f"重点再調査 {sum(c in results_by for c in repair_codes)} / {len(repair_codes)}｜未試行 {len(tasks)-len(results)}（県含む）\n"
             "未確認範囲は求人なしとは判定しません。")
        if os.environ.get("REPORT_URL"): msg+="\n詳細: "+os.environ["REPORT_URL"]
        if args.notify:
            db.execute("INSERT OR IGNORE INTO outbox(id,message) VALUES (?,?)",(rid,msg))
        db.commit()
        if args.notify:
            line_status=notify_outbox(db,limit=500,application_mode=True)
            line_status["accepted"]+=early_accepted
            line_status["early_accepted"]=early_accepted
            (args.state/"line_status.json").write_text(json.dumps(line_status,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
            with (args.state/"latest.md").open("a",encoding="utf-8") as fh:
                fh.write(f"\n## LINE通知結果\n\n- {line_status['result']} / API受理 {line_status['accepted']}件 / 未送信 {line_status['pending']}件 / HTTP {line_status['http_status'] or '-'}\n")
            report_json=args.state/"latest.json"
            data=json.loads(report_json.read_text(encoding="utf-8"))
            data["line_status"]=line_status
            report_json.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf-8")
            db.execute("UPDATE runs SET report=? WHERE id=?",((args.state/"latest.md").read_text(encoding="utf-8"),rid))
            db.commit()
        for ext in ("md","json"):
            (args.state/f"latest_{mode}.{ext}").write_bytes((args.state/f"latest.{ext}").read_bytes())
        save_progress(complete=complete)
        print(msg)
    finally: db.close()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--scope",default="all",help="all または都道府県名")
    p.add_argument("--mode",choices=("monitor","discover"),default="discover",help="monitor: 既知入口の通常監視 / discover: 詳細探索")
    p.add_argument("--monitor-pages",type=int,default=10,help="確認済み採用入口の通常監視時の最大ページ数")
    p.add_argument("--batch",type=int,default=100)
    p.add_argument("--retry",type=int,default=8)
    p.add_argument("--repair-quota",type=int,default=0,help="前回未取得・重要資料未確認の重点再調査枠")
    p.add_argument("--budget-minutes",type=float,default=0,help="巡回の新規開始停止までの分数（0=無制限、実行中は完了待ち）")
    p.add_argument("--workers",type=int,default=6)
    p.add_argument("--max-pages",type=int,default=18)
    p.add_argument("--basic-pages",type=int,default=10,help="詳細確認を始める前の基本巡回の取得上限（詳細候補がない場合は残りも使用）")
    p.add_argument("--depth",type=int,default=3)
    p.add_argument("--delay",type=float,default=1.2)
    p.add_argument("--birth-year",type=int,default=1982)
    p.add_argument("--target-age",type=int,default=45)
    p.add_argument("--birth-date",type=date.fromisoformat,default=None)
    # 公開リポジトリへ誕生日の値を保存しない。Secretsの環境変数のみ。
    p.add_argument("--state",type=Path,default=BASE/"state")
    p.add_argument("--prefectures",action="store_true")
    p.add_argument("--allow-http",action="store_true")
    p.add_argument("--notify",action="store_true")
    p.add_argument("--ocr",action="store_true",help="詳細探索時に採用資料の画像PDFを限定的に日本語OCR（要pdftoppm、tesseract jpn+eng）")
    p.add_argument("--line-test",action="store_true",help="巡回・履歴変更なしでLINEテストを1件送信")
    a=p.parse_args()
    if a.line_test:
        line_test(); return
    if a.repair_quota<0 or a.budget_minutes<0 or a.batch<1 or a.retry<0 or not 1<=a.workers<=12 or not 1<=a.max_pages<=60 or a.delay<1 or a.depth<0 or not 1<=a.basic_pages<=60 or not 1<=a.monitor_pages<=60:
        p.error("batch>=1, retry>=0, workers=1..12, max-pages=1..60, basic-pages=1..60, delay>=1, depth>=0")
    if not a.birth_date and os.environ.get("APPLICANT_BIRTH_DATE","").strip():
        try: a.birth_date=date.fromisoformat(os.environ["APPLICANT_BIRTH_DATE"].strip())
        except ValueError: p.error("APPLICANT_BIRTH_DATE は YYYY-MM-DD 形式")
    if a.birth_date and a.birth_date.year!=a.birth_year: p.error("生年月日の年が不一致")
    run(a)


if __name__=="__main__": main()
