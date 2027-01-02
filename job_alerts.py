"""応募可能性の独立判定と期限付き通知台帳。巡回・探索用の候補とは別。
ルール判定は原本の受験資格確認を代替しない。
"""
from __future__ import annotations
import csv
import hashlib
import json
import re
import unicodedata
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")
CORE = r"社会教育主事補?|社会教育士|社会教育専門(?:職|員)|社会教育職|社会教育指導員|社会教育担当職員|社会教育事業担当"
ROLE = CORE + r"|一般事務\s*\((?:社会教育|生涯学習|公民館|青少年教育|地域学校協働)\)|公民館(?:職員|主事|指導員|専門員|事業担当)|(?:生涯学習|青少年教育|社会教育施設|地域学校協働|文化振興|スポーツ振興)(?:専門職|専門員|職員|指導員|推進員|コーディネーター|担当職)|学芸員|図書館司書"
HIRING = r"職員(?:の|を)?(?:採用|募集)|採用(?:資格)?試験|採用選考|採用予定|募集要(?:項|領)|受験案内|任用選考"
DETAIL = r"受験資格|応募資格|応募要件|受験要件|試験区分|募集職種|採用区分|職務内容|業務内容|採用予定(?:人数|人員|数)|募集人員"
REGULAR = r"正規職員|正職員|任期の定め(?:が)?(?:ない|なし|のない)|無期雇用"
PROBATION = r"条件付(?:き)?採用|正式採用"
QUAL = r"受験資格|応募資格|応募要件|受験要件|採用資格"
EMPLOYMENT_FIELD = r"雇用形態|任用形態|職員区分|採用形態|任用区分"
FIXED = r"会計年度(?:任用)?職員|会計年度任用|非常勤|臨時職員|任期付(?:き)?職員|任期の定め(?:が)?ある|地域おこし協力隊|契約社員|パート(?:タイム)?"
CLOSED = r"(?:募集|受付|応募|申込(?:み)?)(?:期間)?(?:は|を|が)?(?:終了(?!後|前|予定|時|まで)|締め切りました|締切済)|募集を終了"
RESULT = r"合格者(?:一覧|受験番号|発表|数)|合格発表|試験結果|採用試験実施状況|受験状況|申込(?:み)?状況|競争率|受験者数|採用状況"
FORM = r"誓約書|エントリーシート|履歴書|受験票|作文用紙|職務経歴書|申込書|面接カード"
OTHER = r"土木(?:技師|技術)|建築(?:技師|技術)|保健師|保育士|看護師|薬剤師|介護支援専門員|消防(?:吏員|職)|栄養士|一般事務(?!\s*\()|一般行政職|行政職"
DATE = r"(?:(?:(?:昭和|平成|令和)\s*(?:元|\d{1,2})\s*年|(?:19|20)\d{2}\s*年)\s*\d{1,2}\s*月\s*\d{1,2}\s*日|(?:19|20)\d{2}-\d{1,2}-\d{1,2})"
DATE_RE = re.compile(DATE)
DEADLINE = r"応募締切(?:日)?|募集締切(?:日)?|申込(?:み)?締切(?:日)?|申込(?:み)?期限|応募期限|申込受付期間|受付期間|募集期間|申込(?:み)?期間|応募期間|受付締切(?:日)?|受付期限|締切日|受付日時"
AGE_D = re.compile(DATE + r"\s*(?:以降|以後|以前|まで|から|に生まれ|生まれ)")
ALERT = ("応募条件適合候補", "重要・本人確認")
def norm(s):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", s or "")).strip()
def day(s):
    s=norm(s)
    m=re.fullmatch(r"(昭和|平成|令和)\s*(元|\d+)\s*年\s*(\d+)\s*月\s*(\d+)\s*日",s)
    try:
        if m: return date({"昭和":1925,"平成":1988,"令和":2018}[m[1]]+(1 if m[2]=="元" else int(m[2])),int(m[3]),int(m[4]))
        a=list(map(int,re.findall(r"\d+",s)))
        return date(*a) if len(a)==3 else None
    except ValueError: return None

def profile_from(args, path):
    p=json.loads(Path(path).read_text(encoding="utf-8"))
    p["birth_year"]=args.birth_year
    bd=getattr(args,"birth_date",None)
    p["birth_date"]=bd.isoformat() if bd else ""
    return p

def time_window(text, clock):
    """受付ラベルの近傍だけから受付開始・終了を抽出。試験日/採用日と混同しない。"""
    spans=[]
    rolling=False
    for m in re.finditer(DEADLINE,text):
        tail=text[m.end():m.end()+150]
        tail=re.split(r"採用予定日|採用年月日|試験日|試験実施|試験会場|受験資格|応募資格|提出書類|選考方法|"+DEADLINE,tail,maxsplit=1)[0]
        if re.match(r"^[\s:：]*(?:随時|採用(?:者)?決定|充足|定員に達|合格者が)",tail):
            rolling=True; continue
        dates=[(x,day(x.group())) for x in DATE_RE.finditer(tail)]
        dates=[(x,v) for x,v in dates if v]
        if not dates: continue
        first=dates[0][1]
        # Only a connected date pair constitutes a range. A later test/publication date is not the deadline.
        dates=dates[:2]
        if len(dates)>1 and not re.search(r"[~〜～–−-]|から|より",tail[dates[0][0].end():dates[1][0].start()]):
            dates=dates[:1]
        last=dates[-1][1]
        endtail=tail[dates[-1][0].end():]
        short=re.match(r"\s*(?:\([^)]{1,4}\))?\s*(?:[~〜～–−-]|から|より)\s*(?:(\d{1,2})\s*月\s*)?(\d{1,2})\s*日",endtail)
        if short:
            try:
                mo=int(short[1]) if short[1] else last.month
                last=date(last.year+int(mo<last.month),mo,int(short[2]))
                endtail=endtail[short.end():]
            except ValueError: continue
        start=first if len(dates)>1 or short else None
        endtail=DATE_RE.split(endtail,maxsplit=1)[0]
        mt=re.search(r"(午前|午後)?\s*(\d{1,2})\s*時(?:\s*(\d{1,2})\s*分)?|(?<!\d)(\d{1,2}):(\d{2})(?!\d)",endtail[:35])
        t=None
        if mt:
            h=int(mt[2] or mt[4]); mi=int(mt[3] or mt[5] or 0)
            if mt[1]=="午後" and h<12: h+=12
            elif mt[1]=="午前" and h==12: h=0
            try: t=time(h,mi)
            except ValueError: pass
        spans.append((start,last,t))
    if spans:
        if len({x[1] for x in spans})!=1 or rolling: return {"window":"unknown","deadline":"","expires":"","start":"","deadline_evidence":"複数の受付期日"}
        start=min((x[0] for x in spans if x[0]),default=None); last=spans[0][1]
        hh=min((x[2] for x in spans if x[2]),default=None)
        # 時間不明の締切当日は確定通知を抑制し、原本確認へ。
        expires=datetime.combine(last,hh or time(23,59,59),JST)
        state="expired" if clock>=expires else "future" if start and clock.date()<start else "open" if hh or clock.date()<last else "today_unknown"
        return {"window":state,"deadline":last.isoformat()+(" "+hh.strftime("%H:%M") if hh else ""), "expires":expires.isoformat(),"start":start.isoformat() if start else "","deadline_evidence":"受付欄抽出"}
    return {"window":"rolling" if rolling else "unknown","deadline":"随時（充足まで・最新状況要確認）" if rolling else "", "expires":"","start":"","deadline_evidence":"受付欄の随時表記" if rolling else "受付期日未確定"}

def age_status(text,p,clock):
    lo=hi=None; evidence=[]
    if re.search(r"年齢不問|年齢制限なし|年齢の制限はありません",text):
        return "適合",["年齢不問"]
    # 生年月日範囲（昭和…から平成…まで）を両端まで解析する。
    for m in re.finditer(r"("+DATE+r")\s*から\s*("+DATE+r")\s*まで(?:の間)?(?:に)?\s*(?:生まれ|出生)",text):
        lo,hi=day(m[1]),day(m[2]); evidence.append(m.group())
    for m in AGE_D.finditer(text):
        s=m.group(); d=day(DATE_RE.search(s).group()); tail=text[m.end():m.end()+15]
        if not d or not re.search(r"生まれ|出生",s+tail): continue
        if re.search(r"以降|以後",s): lo=max(lo or d,d); evidence.append(s+tail[:8])
        elif re.search(r"以前",s): hi=min(hi or d,d); evidence.append(s+tail[:8])
    if lo or hi:
        if lo and hi and lo>hi: return "要確認",evidence
        birth=p.get("birth_date")
        a=b=date.fromisoformat(birth) if birth else None
        if not a: a=date(p["birth_year"],1,1); b=date(p["birth_year"],12,31)
        if (lo and b<lo) or (hi and a>hi):
            return ("相談可" if re.search(r"年齢.{0,40}(?:相談|弾力|例外)",text) else "対象外"),evidence
        return ("適合" if (not lo or a>=lo) and (not hi or b<=hi) else "生年月日要確認"),evidence
    both=re.search(r"(?:満\s*)?(\d{2})\s*(?:歳)?\s*(?:以上\s*(?:かつ\s*)?|[~〜～–−-])\s*(?:満\s*)?(\d{2})\s*歳\s*(以下|未満|まで)?",text)
    upper_match=re.search(r"(?:満\s*)?(\d{2})\s*歳\s*(以下|未満|まで)",text)
    lower_match=re.search(r"(?:満\s*)?(\d{2})\s*歳\s*以上",text)
    if both or upper_match or lower_match:
        lower=int(both[1]) if both else int(lower_match[1]) if lower_match else None
        upper=int(both[2])-int(both[3]=="未満") if both else int(upper_match[1])-int(upper_match[2]=="未満") if upper_match else None
        evidence=[m.group() for m in (both or upper_match,lower_match) if m]
        dates=[day(x[1]) for x in re.finditer(r"("+DATE+r")\s*(?:現在|時点|を基準)",text)]
        dates=list(dict.fromkeys(d for d in dates if d))
        if len(dates)==1:
            ref=dates[0]
            birth=p.get("birth_date")
            first=last=date.fromisoformat(birth) if birth else None
            if not first: first=date(p["birth_year"],1,1); last=date(p["birth_year"],12,31)
            def age_on(d): return ref.year-d.year-((ref.month,ref.day)<(d.month,d.day))
            youngest,oldest=age_on(last),age_on(first)
            evidence.append("基準日 "+ref.isoformat())
        else:
            # 基準日不明の境界では断定しない（現在年～採用予定年の幅を考慮）。
            y=clock.year-p["birth_year"]; youngest,oldest=y-1,y+1
        if (upper is not None and youngest>upper) or (lower is not None and oldest<lower):
            return ("相談可" if re.search(r"年齢.{0,40}相談",text) else "対象外"),evidence
        if (upper is None or oldest<=upper) and (lower is None or youngest>=lower):
            return "適合",evidence
        return ("生年月日要確認" if len(dates)==1 else "基準日要確認"),evidence
    return "要確認",[]

def table_blocks(page, role):
    """行と列の境界が残る資料だけ、職種欄と同じ行の受験条件を使う。
    資格の中に現れる別職種の名前や、列の対応が不明なテキストは採用区分にしない。
    """
    layout=getattr(page,"layout_text","") or ""
    if not layout or not re.search(QUAL, norm(layout)): return []
    blocks=[]
    for raw in layout.splitlines():
        line=unicodedata.normalize("NFKC",raw).strip()
        cells=[norm(c) for c in re.split(r"\t+| {2,}|\s*\|\s*",line) if norm(c)]
        if len(cells)<2: continue
        for i in range(min(2,len(cells)-1)):
            label=cells[i]
            if i and not re.fullmatch(r"\d+[.)]?|[A-Z]|[①-⑳]",cells[0]): continue
            match=re.fullmatch(r"(?:一般事務\s*\()?"+re.escape(role)+r"(?:\s*\))?\s*(?:(II|I|[12]))?\s*(?:\(職務経験者\))?",label)
            if not match: continue
            part=" ".join(cells[i+1:])
            # 同一行に別職種の条件が入り込む場合は列ずれとして扱う。
            if re.search(OTHER,part) or not re.search(DATE+r"|年齢不問|\d{2}\s*歳",part): continue
            blocks.append((match[1] or "",part))
    return list(dict.fromkeys(blocks))

def structured_role_labels(page):
    layout=getattr(page,"layout_text","") or ""
    labels=set()
    if not re.search(QUAL,norm(layout)): return labels
    for raw in layout.splitlines():
        cells=[norm(c) for c in re.split(r"\t+| {2,}|\s*\|\s*",unicodedata.normalize("NFKC",raw).strip()) if norm(c)]
        for i,label in enumerate(cells[:2]):
            if i and not re.fullmatch(r"\d+[.)]?|[A-Z]",cells[0]): continue
            m=re.fullmatch(r"一般事務\s*\(("+CORE+r")\)\s*(?:II|I|[12])?\s*(?:\(職務経験者\))?",label) or re.fullmatch(r"("+ROLE+r")\s*(?:II|I|[12])?\s*(?:\(職務経験者\))?",label)
            if m and len(cells)>i+1: labels.add(m[1])
    return labels

def old_heading(head,clock):
    years=[2018+int(x) for x in re.findall(r"令和\s*(\d{1,2})\s*年度",head)]
    years += [int(x) for x in re.findall(r"(?<!\d)(20\d{2})\s*年度",head)]
    return bool(years and max(years)<clock.year-(clock.month<4))

def fixed_employment(text,title,explicit):
    if re.search(FIXED,title): return True
    if re.search(EMPLOYMENT_FIELD+r"\s*[:：]?\s*(?:"+FIXED+r")",text): return True
    if re.search(r"(?:"+FIXED+r")\s*(?:として(?:採用|任用)|を募集|の募集|採用試験|募集要項)",text): return True
    if re.search(r"(?:雇用|任用|契約)期間\s*[:：]?\s*"+DATE+r"\s*(?:\([^)]{1,4}\))?\s*[~〜～−-]\s*"+DATE,text): return True
    if re.search(r"任期\s*[:：]?\s*\d+\s*年",text): return True
    return bool(not explicit and re.search(FIXED,text))

def evaluate(page, origin, profile, clock, text=None):
    """現取得本文のみ。リンク名のみ・試験会場・受験書式は求人としない。"""
    s=norm(page.text if text is None else text)
    title=norm(page.title); head=norm((s[:260] if page.pdf else title))
    titlefirst=re.split(r"\s*[|｜]\s*|\s+/\s+",title)[0]
    if re.search(RESULT,titlefirst) or re.search(CLOSED,titlefirst): return []
    if page.pdf and (re.search(RESULT,s[:100]) and not re.search(r"募集要項|募集要領|試験案内|受験案内",s[:100])): return []
    if re.search(FORM,head[:120]) and not re.search(r"募集要(?:項|領)|受験案内|試験案内",head[:120]): return []
    if not (re.search(HIRING,head+" "+s[:400]) or re.search(r"(?:"+ROLE+r")\s*(?:の)?募集",head)) or not re.search(DETAIL,s): return []
    if re.search(r"/(?:search|tag|tags)(?:[/?.-]|$)",urlsplit(page.url).path): return []
    # タイトルの職種、または採用区分の役割名＋人数、社会教育士採用区分の括弧表記が必要。
    roles=[]
    for m in re.finditer(ROLE,s):
        role=m.group(); around=s[max(0,m.start()-35):m.end()+60]
        if re.search(r"(?:試験会場|会場|集合場所)\s*[^。]{0,35}"+re.escape(role),around): continue
        if re.match(r"\s*(?:の|としての)?(?:任用)?資格|\s*になりうる資格|\s*の称号",s[m.end():]): continue
        if (re.search(re.escape(role),titlefirst) and re.search(r"募集|採用|任用",titlefirst)
                or page.pdf and m.start()<260 and re.search(HIRING,head)
                or re.search(re.escape(role)+r"\s*[)）]?(?:\s*(?:II|I|[12])\s*)?(?:\s*\(職務経験者\))?\s*(?:若干名|\d+\s*名)",around)
                or re.search(r"一般事務\s*\("+re.escape(role)+r"\)",around)):
            if role not in roles: roles.append(role)
    layout_roles=structured_role_labels(page)
    for role in sorted(layout_roles):
        if role not in roles: roles.append(role)
    if layout_roles:
        # 異なる職種名が資格欄だけに現れる場合に、求人として新設しない。
        roles=[r for r in roles if r in layout_roles or re.search(re.escape(r),titlefirst)]
    if not roles: return []
    # 一般の採用ページに固有の募集案内リンクしかない場合、個別募集を優先する。
    if not page.pdf and not re.search(ROLE,titlefirst):
        links=page.main_links if page.main_links is not None else page.links
        if any(re.search(ROLE,l) and re.search(r"募集|採用|試験案内",l) for l,u in links) and not re.search(r"(?:受付期間|申込期間|応募期間)",s): return []
    deadline=time_window(s,clock)
    if deadline["window"] in ("expired","future"): return []
    if deadline["window"]=="unknown" and old_heading(head,clock): return []
    if re.search(CLOSED,s[:500]) and not re.search(OTHER,s[:500]): return []
    output=[]
    for role in roles:
        # 混合募集は職種別の受験資格欄を探す。別職種の年齢・雇用条件は借用しない。
        # PDF段組みで対応関係が壊れた場合は本人確認止まり。
        mixed=bool(re.search(OTHER,head+" "+s[:600]+" "+(getattr(page,"layout_text","") or ""))) or len(roles)>1
        qual=s
        structured=table_blocks(page,role) if mixed else []
        if mixed:
            blocks=[]
            for qm in re.finditer(r"受験資格|応募資格|応募要件|受験要件",s):
                area=s[qm.end():qm.end()+2400]
                area=re.split(r"試験方法|試験日程|選考方法|受付手続|申込方法|申込手続|給与等|勤務条件",area,maxsplit=1)[0]
                for rm in re.finditer(r"(?:一般事務\s*\()?"+re.escape(role)+r"(?!\s*(?:の)?(?:任用)?資格|\s*になりうる|\s*の称号)(?:\s*\))?(?:\s*(II|I|[12]))?(?:\s*\(職務経験者\))?",area):
                    part=area[rm.end():rm.end()+650]
                    cut=re.search(OTHER+r"|(?:一般事務\s*\()?"+re.escape(role)+r"\s*\)\s*(?:II|I|[12])",part)
                    if cut: part=part[:cut.start()]
                    if re.search(DATE+r"|年齢不問|\d{2}\s*歳",part): blocks.append((rm[1] or "",part))
            # 区分 I/II は別々に判定（経験者区分を優先）。混在した年齢は安全側に倒す。
            if structured:
                # 同一の区分に別の条件が現れる資料は、年齢を断定しない。
                by_variant={}
                for variant,part in structured: by_variant.setdefault(variant,[]).append(part)
                blocks=[(variant,parts[0] if len(parts)==1 else "") for variant,parts in by_variant.items()]
            if blocks:
                unique=list(dict.fromkeys(blocks))
                records=[(role+(" "+variant if variant else ""),part,True) for variant,part in unique]
            else: records=[(role,"",False)]
        else: records=[(role,qual,True)]
        for label,part,scoped in records:
            age,age_ev=age_status(part,profile,clock) if scoped else ("要確認",[])
            # 範囲のある求人で年齢対象外は通知しない。
            if age=="対象外": continue
            scope=part if mixed else s
            explicit=bool(re.search(r"(?:"+REGULAR+r")(?!と同等|に準じ)",scope if mixed else titlefirst+" "+scope))
            # 採用区分に明示されない混合資料は、正規専用の表題・対応行があるときだけ共通条件を利用。
            # 会計年度任用等が混在する資料では借用しない。
            if mixed and structured and re.search(REGULAR,head) and not re.search(FIXED,s): explicit=True
            if fixed_employment(scope,titlefirst if mixed else titlefirst+" "+re.split(QUAL,head[:100],maxsplit=1)[0],explicit): continue
            implicit=bool(not mixed and re.search(r"職員採用(?:資格)?試験|職員.{0,20}採用選考",head+" "+s[:300]) and re.search(r"採用日|採用期日|採用予定日|年月日任用|月\s*\d+\s*日任用",s) and re.search(r"初任給|期末.{0,6}勤勉手当|条件付採用|給料|正式採用",s))
            probation=bool(implicit and re.search(PROBATION,s) and not re.search(FIXED,s))
            # 正規の根拠がなければ、社会教育主事の本物の募集だけを本人確認枠に残す。
            if not (explicit or implicit or re.search(CORE,role)): continue
            # 一般事務・無関係職種の資格保有例や試験会場のみは採用区分として認めない。
            if not scoped and not re.search(CORE,role): continue
            reasons=[]
            if not explicit: reasons.append("条件付・正式採用の記載あり（正規雇用の原本確認）" if probation else "正規職員の明示なし（採用要項の雇用形態確認）")
            if mixed: reasons.append("職種別表で照合・原本の対応を確認" if structured else "複数職種の条件・原本の表を確認")
            if age!="適合": reasons.append("年齢："+age)
            if deadline["window"]!="open": reasons.append("募集期間："+deadline["window"])
            if getattr(page,"text_source","native")=="ocr": reasons.append("OCR原本を目視確認")
            # 既知資格と未確認資格・勤務経験を分ける。称号のみ要求の場合は留保。
            if role=="社会教育士" and not re.search(r"社会教育主事.{0,15}(?:任用)?資格",part): reasons.append("社会教育士称号要確認")
            if re.search(r"社会教育主事(?:の|としての)?(?:任用)?資格|社会教育主事になりうる資格",part) and not profile.get("social_education_qualification"): reasons.append("社会教育主事任用資格要確認")
            if re.search(r"学芸員|図書館司書",role): reasons.append("別資格要確認")
            if re.search(r"自動車運転免許|普通免許",part) and not profile.get("driving_license"): reasons.append("運転免許要確認")
            if re.search(r"教育職員免許|教員免許|教諭免許|司書資格|学芸員資格",part): reasons.append("追加資格要確認")
            for ym in re.finditer(r"(大学卒業後の|大学卒業後|卒業後の|卒業後)?[^。]{0,35}?(?:職務経験|実務経験|勤務経験|勤務歴)(?:が|を)?\s*(\d{1,2})\s*年\s*以上",part):
                years=int(ym[2]); key="post_degree_work_years" if re.search(r"卒業後",ym.group()) else "work_years"
                actual=profile.get(key)
                if actual is not None and actual<years: reasons.append("経験年数条件未達")
                elif actual is None: reasons.append(f"経験年数 {years}年以上を要確認")
            if "経験年数条件未達" in reasons: continue
            # 職務経験等が抽出できない表も確認止まり。条件が明確な単独募集のみ適合候補。
            if not re.search(r"受験資格|応募資格|応募要件|受験要件",s): reasons.append("資格欄要確認")
            if re.search(r"居住できる|居住すること|居住を要|市内在住|町内在住",part): reasons.append("居住要件要確認")
            if re.search(r"職務経験|実務経験|勤務経験|管理職経験|教職経験",part):
                for ym in re.finditer(r"(\d{1,2})\s*年\s*以上[^。]{0,90}?(?:職務経験|実務経験|勤務経験|管理職経験|教職経験)",part):
                    years=int(ym[1]); actual=profile.get("work_years")
                    if actual is not None and actual<years: reasons.append("経験年数条件未達")
                    elif actual is None: reasons.append(f"経験年数 {years}年以上を要確認")
                if not any("経験年数" in x for x in reasons) and profile.get("work_years") is None: reasons.append("経験要件要確認")
            if "経験年数条件未達" in reasons: continue
            if re.search(r"大学院|修士|博士|専門学校卒業|特定の課程|教諭として|学校長|校長経験|職務経験者",part) and not re.search(r"以下の(?:いずれか|資格)",part): reasons.append("学歴・職務等の個別要件を確認")
            if deadline["window"]=="unknown":
                # 期日・受付状態のない過去結果やページは報告のみ。
                current_year=clock.year-2018
                if not mixed and explicit and re.search(ROLE,head) and re.search(HIRING,head) and re.search(r"令和\s*(?:"+str(current_year)+"|"+str(current_year-1)+r")\s*年度|"+str(clock.year)+r"年度",head) and re.search(r"採用予定(?:人員|人数|数)|募集人員|募集人数|若干名|\d+\s*名",s):
                    status="重要・本人確認"
                else: status="原本調査待ち"
            else: status="重要・本人確認" if reasons else "応募条件適合候補"
            # 役割名が明確な原本でも、年度のない随時掲載は古い可能性がある。
            if deadline["window"]=="rolling" and not re.search(r"令和\s*"+str(clock.year-2018)+r"\s*年度|令和\s*"+str(clock.year-2019)+r"\s*年度|"+str(clock.year)+r"年度",head+s[:300]):
                status="原本調査待ち"
            output.append({"role":label,"url":page.url,"title":title,"status":status,"age":age,"age_evidence":age_ev,
                           "employment":"正規職員の記載あり" if explicit else "条件付・正式採用の記載あり" if probation else "正規要確認",
                           **deadline,"reasons":list(dict.fromkeys(reasons)),
                           "evidence":part[:500] if mixed else s[:500],"source":"自動取得","checked":clock.isoformat()})
    return output

def evaluate_documents(documents, profile, clock, normalize_pdf):
    """同一巡回で取得した、職種を特定できる募集案内と直リンク別紙のみ照合。
    HTMLやPDFの年齢・締切条件が矛盾する場合は統合しない。
    """
    by_url={page.url:(page,origin) for page,origin in documents}
    found={page.url:evaluate(page,origin,profile,clock,normalize_pdf(page.text) if page.pdf else page.text)
           for page,origin in documents}
    blocked=set()
    def conflict(parent_url,child_url,role,reason):
        for u in (parent_url,child_url):
            found[u]=[{**c,"status":"原本調査待ち","reasons":list(dict.fromkeys(c["reasons"]+[reason]))} if c["role"]==role else c for c in found.get(u,[])]
    for parent,origin in documents:
        if parent.pdf: continue
        title=norm(parent.title).split(" / ")[0]
        labels=list(dict.fromkeys(m.group() for m in re.finditer(ROLE,title)))
        if len(labels)!=1 or not re.search(r"採用|募集|任用",title) or re.search(OTHER,title): continue
        role=labels[0]
        parent_text=norm(parent.text)
        window=time_window(parent_text,clock)
        parent_closed=bool(re.search(CLOSED,title+" "+parent_text[:500]) or window["window"] in ("expired","future"))
        if parent_closed: blocked.add(parent.url)
        for label,url in (parent.main_links if parent.main_links is not None else parent.links):
            label=norm(label)
            if not re.search(r"募集要(?:項|領)|試験案内|受験案内|採用案内|選考案内|別紙|"+ROLE,label): continue
            if re.search(RESULT+"|"+FORM,label) and not re.search(r"募集要(?:項|領)|受験案内",label): continue
            if parent_closed:
                blocked.add(parent.url); blocked.add(url)
                continue
            child_pair=by_url.get(url)
            if not child_pair or not child_pair[0].pdf: continue
            child,_=child_pair
            text=normalize_pdf(child.text)
            head=text[:400]
            # 別職種の表や異なる採用区分、別時期のPDFを誤って統合しない。
            if re.search(OTHER,head) or (role not in head and role not in label): continue
            if re.search(FIXED,title+" "+head) or re.search(CLOSED,head): continue
            child_window=time_window(text,clock)
            if child_window["window"] in ("expired","future"):
                blocked.add(url)
                conflict(parent.url,url,role,"募集案内と別紙の受付期間が不一致・要確認")
                continue
            p_date=window["deadline"][:10]; c_date=child_window["deadline"][:10]
            if p_date and c_date and p_date!=c_date:
                conflict(parent.url,url,role,"募集案内と別紙の受付期日が不一致")
                continue
            p_age,p_ev=age_status(parent_text,profile,clock); c_age,c_ev=age_status(text,profile,clock)
            if p_age=="対象外" or c_age=="対象外":
                blocked.add(parent.url); blocked.add(url); continue
            if p_ev and c_ev and p_age!=c_age:
                conflict(parent.url,url,role,"募集案内と別紙の年齢条件が不一致")
                continue
            # PDFに募集名称・資格、親に受付期間がある（又は逆）場合のみ同一の原本組にする。
            synthetic=replace(child,title=parent.title,text=title+" "+text+" "+parent_text)
            merged=evaluate(synthetic,label,profile,clock,synthetic.text)
            merged=[{**c,"source_url":parent.url,"related_urls":[parent.url,url],
                      "source":"自動取得（募集案内・別紙照合）","evidence_basis":"直接リンク別紙と募集案内"} for c in merged if c["role"]==role]
            if not merged: continue
            found[url]=merged
            # 統合結果と同じ職種・締切のHTML側重複や期限不明の候補を抑止。
            found[parent.url]=[c for c in found[parent.url] if c["role"]!=role]
    return [c for u,items in found.items() if u not in blocked for c in items],blocked


def external_record(c, profile, clock):
    """外部照合は自動取得と混同しない。有効期限内に一度だけ重要確認として通知。"""
    close=datetime.combine(date.fromisoformat(c["deadline"]),time(23,59,59),JST)
    if clock>=close: return None
    age,ev=age_status(c["note"],profile,clock)
    if age=="対象外": return None
    return {"role":c["role"],"url":c["detail_url"],"title":c["role"],"name":c["name"],"code":c["code"],"prefecture":c["prefecture"],
            "status":"重要・本人確認","age":age,"age_evidence":ev,"employment":"外部照合・原本再確認",
            "window":"open" if clock.date()<close.date() else "today_unknown","start":"","deadline":c["deadline"],"expires":close.isoformat(),
            "deadline_evidence":"外部照合","reasons":["自動取得不能・最新の募集継続を公式原本で確認","年齢："+age],
            "source":"外部照合（"+c["as_of"]+"）","checked":clock.isoformat(),"evidence":c["note"],"source_url":c["url"]}

def setup(db):
    db.executescript("""
      CREATE TABLE IF NOT EXISTS job_assessments(code TEXT,url TEXT,role TEXT,data TEXT,at TEXT,PRIMARY KEY(code,url,role));
      CREATE TABLE IF NOT EXISTS job_delivery(id TEXT PRIMARY KEY,code TEXT,url TEXT,data TEXT,accepted INTEGER DEFAULT 0);
      CREATE TABLE IF NOT EXISTS legacy_unsent(id TEXT PRIMARY KEY,message TEXT,archived_at TEXT);
    """)
def key(c):
    # 同一自治体・職種・期限・判定区分の HTML/PDF 二重通知を防止。期限延長/適合確定は再通知。
    raw="|".join([c["code"],c["role"],c["deadline"],c["status"]])
    return "job-v11-"+hashlib.sha256(raw.encode()).hexdigest()

def prepare(db, results, external, profile, clock, notify, reset=True):
    """今回確認分だけ通知キューに置く。旧未送信通知は保全し停止。取得失敗は再確認台帳に残す。"""
    if reset: setup(db)
    if reset and notify:
        db.execute("INSERT OR IGNORE INTO legacy_unsent SELECT id,message,? FROM outbox WHERE sent=0 AND id NOT LIKE 'job-v11-%' AND id NOT LIKE 'job-v12-reminder-%'",(clock.isoformat(),))
        db.execute("DELETE FROM outbox WHERE sent=0 AND id NOT LIKE 'job-v11-%' AND id NOT LIKE 'job-v12-reminder-%'")
    # 前回未送信の求人通知は一律取り下げ、今回の原本再確認に成功したものだけ再登録。
    db.execute("UPDATE job_delivery SET accepted=1 WHERE id IN (SELECT id FROM outbox WHERE sent=1)")
    if reset and notify: db.execute("DELETE FROM outbox WHERE sent=0 AND (id LIKE 'job-v11-%' OR id LIKE 'job-v12-reminder-%')")
    observed=[]
    for r in results:
        blocked=set(r.get("closed_job_urls",[]))
        if blocked:
            for u,role,raw in db.execute("SELECT url,role,data FROM job_assessments WHERE code=?",(r["code"],)).fetchall():
                previous=json.loads(raw)
                if blocked.intersection([u,previous.get("source_url",""),*previous.get("related_urls",[])]):
                    db.execute("DELETE FROM job_assessments WHERE code=? AND url=? AND role=?",(r["code"],u,role))
        fetched={p["url"] for p in r.get("pages",[]) if p.get("text_source","native")!="ocr"}|set(r.get("closed_job_urls",[]))
        for u in fetched:
            db.execute("DELETE FROM job_assessments WHERE code=? AND url=?",(r["code"],u))
        for c in r.get("job_assessments",[]):
            c={**c,"code":r["code"],"name":r["name"],"prefecture":r["prefecture"]}
            db.execute("INSERT OR REPLACE INTO job_assessments VALUES (?,?,?,?,?)",(c["code"],c["url"],c["role"],json.dumps(c,ensure_ascii=False),clock.isoformat()))
            observed.append(c)
    for c in external:
        # 最新の同一原本評価があれば外部データで上書きしない。取得失敗は外部照合として残す。
        existing=next((r for r in results if r["code"]==c["code"]),{})
        if c["detail_url"] in set(existing.get("closed_job_urls",[])) or c["detail_url"] in {p["url"] for p in existing.get("pages",[]) if p.get("text_source","native")!="ocr"}: continue
        was_closed=False
        for table in ("checks","monitor_checks"):
            row=db.execute(f"SELECT result FROM {table} WHERE code=?",(c["code"],)).fetchone()
            if row:
                last=json.loads(row[0])
                if {c["url"],c["detail_url"]}.intersection(last.get("closed_job_urls",[])): was_closed=True
        if was_closed: continue
        rec=external_record(c,profile,clock)
        if rec: observed.append(rec)
    # 自動取得を優先し、同一役割・締切はより確かな判定を優先。レビューと適合を同時送信しない。
    unique={}
    for c in sorted(observed,key=lambda x:(x["status"]!="応募条件適合候補",not x["source"].startswith("自動取得"),not bool(x.get("related_urls")),not bool(re.search(r"\d{2}:\d{2}",x["deadline"])),not x["url"].endswith(".pdf"))):
        g=(c["code"],c["role"],c["deadline"].split(" ")[0])
        unique.setdefault(g,c)
    records=list(unique.values())
    queued=[]
    for c in records:
        if c["status"] not in ALERT: continue
        if c["expires"] and datetime.fromisoformat(c["expires"])<=clock: continue
        rid=key(c)
        old=db.execute("SELECT accepted,data FROM job_delivery WHERE id=?",(rid,)).fetchone()
        reminder=None
        if old and old[0]:
            # 直近の原本再取得がある、明示締切の求人に限る。通知済みの日は重複させない。
            if not c.get("expires") or not c["source"].startswith(("自動取得","外部照合")): continue
            remaining=(datetime.fromisoformat(c["expires"]).date()-clock.date()).days
            if not 0<=remaining<=3: continue
            reminder=1 if remaining<=1 else 3
            try:
                initial=json.loads(old[1]); previous=datetime.fromisoformat(initial["checked"]).date()
                if previous>=clock.date(): continue
            except (KeyError,ValueError,TypeError): continue
            rid="job-v12-reminder-"+str(reminder)+"-"+rid.removeprefix("job-v11-")
            if db.execute("SELECT 1 FROM job_delivery WHERE id=? AND accepted=1",(rid,)).fetchone(): continue
            # 1日段階を送った後に3日段階を送らない。
            if reminder==3 and db.execute("SELECT 1 FROM job_delivery WHERE id=? AND accepted=1",(rid.replace("reminder-3-","reminder-1-"),)).fetchone(): continue
            c={**c,"notification_type":"締切リマインド","reminder_stage":reminder}
        if c["status"]==ALERT[1] and db.execute("SELECT 1 FROM job_delivery WHERE id=? AND accepted=1",(key({**c,"status":ALERT[0]}),)).fetchone(): continue
        if not notify: continue
        message=(f"【{'応募条件適合候補' if c['status']==ALERT[0] else '重要：応募可否を確認'}】\n"
                 f"{c['prefecture']} {c['name']}｜{c['role']}\n受付期限：{c['deadline'] or '要確認'}\n"
                 f"年齢：{c['age']}｜{c['employment']}\n"
                 f"確認事項：{' / '.join(c['reasons']) or '原本で全受験資格・職務内容を最終確認'}\n"
                 f"情報：{c['source']}\n{c['url']}")
        if reminder:
            message=f"【締切間近・あと{remaining}日】\n"+message
            if c["source"].startswith("外部照合"): message+="\n※外部照合時点の期限。現在の募集継続は公式原本を確認してください。"
        if c.get("source_url"): message+="\n"+c["source_url"]
        db.execute("INSERT OR REPLACE INTO job_delivery VALUES (?,?,?,?,0)",(rid,c["code"],c["url"],json.dumps(c,ensure_ascii=False)))
        db.execute("INSERT OR REPLACE INTO outbox(id,message,sent) VALUES (?,?,0)",(rid,message))
        queued.append(c)
    return records,queued

def expire_pending(db,clock):
    # LINE API直前にも締切を再確認する。
    for rid,raw in db.execute("SELECT j.id,j.data FROM job_delivery j JOIN outbox o ON o.id=j.id WHERE o.sent=0").fetchall():
        c=json.loads(raw)
        if c.get("expires") and datetime.fromisoformat(c["expires"])<=clock:
            db.execute("DELETE FROM outbox WHERE id=?",(rid,))

def report_lines(records,queued):
    eligible=[c for c in records if c["status"]==ALERT[0]]
    review=[c for c in records if c["status"]==ALERT[1]]
    research=[c for c in records if c["status"] not in ALERT]
    lines=["## 応募資格・募集期間の独立照合（LINE通知判定）","",
        f"- 今回取得資料・外部照合から：応募条件適合候補 {len(eligible)} / 重要・本人確認 {len(review)} / 原本調査待ち {len(research)}",
        f"- 今回の新規／再送キュー {len(queued)} 件（うち締切リマインド {sum(c.get('notification_type')=='締切リマインド' for c in queued)} 件。送信成功とは別）",
        "- 適合候補も募集要項全条件の最終確認が必要。未取得・未確認範囲は求人なしとしない。",""]
    for c in records:
        lines += [f"- {c['status']}｜{c['prefecture']} {c['name']}｜{c['role']}｜期限 {c['deadline'] or '未確定'}｜年齢 {c['age']}｜{c['source']}",
                  f"  - {c['employment']} / {' / '.join(c['reasons']) or '原本最終確認'}",f"  - {c['url']}",f"  - 年齢根拠: {' / '.join(c.get('age_evidence',[])) or '抽出なし'}"]
        if c.get("source_url"): lines.append("  - 照合元: "+c["source_url"])
    return lines+[""]

def write_csv(db,out,scope,clock,started=None):
    with (out/"application_candidates.csv").open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.writer(f); w.writerow(["code","自治体","職種","判定（過去取得含む）","締切","年齢","確認事項","最終取得","今回再確認","公式URL","照合元URL"])
        for code,url,role,raw,at in db.execute("SELECT code,url,role,data,at FROM job_assessments ORDER BY at DESC"):
            c=json.loads(raw)
            if scope!="all" and c["prefecture"]!=scope: continue
            status=c["status"]
            if c.get("expires") and datetime.fromisoformat(c["expires"])<=clock: status="期限経過"
            w.writerow([code,c["name"],role,status,c["deadline"],c["age"]," / ".join(c["reasons"]),at,"今回" if at>=(started or clock).isoformat() else "過去・未確認",url,c.get("source_url","")])
