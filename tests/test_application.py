import argparse
import tempfile
import contextlib
import io
from datetime import datetime, date
import json
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import patch
import job_alerts as j
from monitor import Page, pdf_text, setup, external_candidates, notify_outbox, crawl, BASE, VERSION, run

CLOCK=datetime(2027,1,1,13,tzinfo=j.JST)
PROFILE={"birth_year":1982,"birth_date":"","social_education_qualification":True,"driving_license":True,"work_years":None,"post_degree_work_years":None}
URL="https://town.example/recruit.pdf"
HAMANAKA="令和9年度 浜中町職員採用資格試験案内 社会教育主事 受付期間 令和8年12月25日～令和9年1月21日 試験日 令和9年1月30日 令和9年4月1日任用 試験区分 採用予定数 受験資格 社会教育主事 1名 昭和57年4月2日以降に生まれた方 社会教育主事になりうる資格を有する者 自動車運転免許 初任給 241500円"
TOKYO="東京都職員（社会教育主事）採用選考案内 令和9年4月1日採用予定日 正規職員 受験資格 大学卒業後の職務経験が10年以上あり、かつ、社会教育主事の資格を有しており、昭和40年4月2日以降に生まれた人 申込期間 令和8年12月15日から令和9年1月11日17時まで"
HIOKI="令和8年度 日置市職員採用試験案内 一般事務（社会教育士）Ⅰ、土木技師Ⅰ 一般事務（社会教育士）Ⅱ（職務経験者）、土木技師Ⅱ 受付期間 令和8年12月15日～令和9年1月3日午後5時 試験区分 一般事務（社会教育士）Ⅰ 若干名 一般事務（社会教育士）Ⅱ（職務経験者） 若干名 受験資格 一般事務（社会教育士）Ⅰ 平成10年4月2日以後に生まれた者 社会教育士の称号又は社会教育主事の任用資格を有すること 土木技師Ⅰ 一般事務（社会教育士）Ⅱ（職務経験者） 昭和61年4月2日から平成10年4月1日までに生まれた者 社会教育士の称号又は社会教育主事の任用資格を有しており、5年以上の行政機関や民間企業等における職務経験を有すること 土木技師Ⅱ 試験方法"
POSITIVE="令和9年度 社会教育主事正職員募集 採用予定人数 1名 受験資格 昭和55年4月2日以降に生まれた方 社会教育主事任用資格 自動車運転免許 受付期間 令和8年12月25日～令和9年1月21日"

def assess(text,profile=PROFILE,clock=CLOCK,url=URL,ocr=False):
    page=Page(url,"recruit.pdf",text,[],True,text_source="ocr" if ocr else "native")
    return j.evaluate(page,"募集要項",profile,clock,pdf_text(text))
def result(items, code="016632"):
    return {"code":code,"name":"浜中町","prefecture":"北海道","pages":[{"url":c["url"],"text_source":"native"} for c in items],"job_assessments":items}
class ApplicationTests(unittest.TestCase):
    def test_hamanaka_exact_cutoff(self):
        c=assess(HAMANAKA)[0]
        self.assertEqual("生年月日要確認",c["age"])
        self.assertEqual("2027-01-21",c["deadline"])
        self.assertEqual(j.ALERT[1],c["status"])
        self.assertEqual([],assess(HAMANAKA,{**PROFILE,"birth_date":"1982-04-01"}))
        self.assertEqual("適合",assess(HAMANAKA,{**PROFILE,"birth_date":"1982-04-02"})[0]["age"])
    def test_tokyo_degree_experience(self):
        c=assess(TOKYO)[0]
        self.assertEqual("適合",c["age"])
        self.assertIn("経験年数 10年以上を要確認",c["reasons"])
        self.assertEqual([],assess(TOKYO,{**PROFILE,"post_degree_work_years":1}))
    def test_hioki_mixed_role_age_never_alert(self):
        self.assertEqual([],assess(HIOKI))
    def test_positive(self):
        c=assess(POSITIVE)[0]
        self.assertEqual(j.ALERT[0],c["status"])
        self.assertEqual("適合",c["age"])
        self.assertEqual(j.ALERT[1],assess(POSITIVE,ocr=True)[0]["status"])
    def test_age_upper_and_unknown(self):
        self.assertEqual("対象外",j.age_status("満40歳以下",PROFILE,CLOCK)[0])
        self.assertEqual("基準日要確認",j.age_status("満45歳以下",PROFILE,CLOCK)[0])
        self.assertEqual("適合",j.age_status("昭和45年4月2日以降に生まれた者",PROFILE,CLOCK)[0])
    def test_deadline_times_and_future(self):
        self.assertEqual("expired",j.time_window("受付期間 令和8年12月15日～令和9年1月1日午後5時",CLOCK.replace(hour=17))["window"])
        self.assertEqual("open",j.time_window("受付期間 令和8年12月15日～令和9年1月1日午後5時",CLOCK)["window"])
        self.assertEqual("today_unknown",j.time_window("応募期限 令和9年1月1日",CLOCK)["window"])
        self.assertEqual("future",j.time_window("受付期間 令和9年1月5日～令和9年1月10日",CLOCK)["window"])
        self.assertEqual("unknown",j.time_window("採用予定日 令和9年4月1日 試験日 令和9年1月20日",CLOCK)["window"])
        self.assertEqual("2027-01-21",j.time_window("受付期間 令和9年1月10日～21日",CLOCK)["deadline"])
    def test_form_result_venue_fixed_and_old(self):
        for s in [
            "誓約書 社会教育指導員採用選考 受験資格",
            "採用試験実施状況 社会教育主事 応募者数 合格者数 受験資格",
            "一般事務職正職員採用試験 受験資格 試験会場 生涯学習館・中央公民館 受付期間 令和9年1月21日",
            POSITIVE.replace("正職員","会計年度任用職員"),
            POSITIVE.replace("令和9年1月21日","令和8年12月31日"),
            POSITIVE.replace("受験資格","募集終了 受験資格")]:
            self.assertEqual([],assess(s),s)
    def test_external_expiry_and_birth(self):
        c=external_candidates("北海道","2027-01-01")[0]
        self.assertEqual(j.ALERT[1],j.external_record(c,PROFILE,CLOCK)["status"])
        self.assertEqual("生年月日要確認",j.external_record(c,PROFILE,CLOCK)["age"])
        self.assertIsNone(j.external_record(c,{**PROFILE,"birth_date":"1982-01-01"},CLOCK))
        self.assertIsNone(j.external_record(c,PROFILE,CLOCK.replace(day=22)))
    def test_dedupe_delivery_recheck_and_legacy_queue(self):
        db=sqlite3.connect(":memory:"); setup(db); j.setup(db)
        db.execute("INSERT INTO outbox VALUES ('old','古い誤検出',0)")
        c=assess(POSITIVE)[0]
        r=result([c,{**c,"url":"https://town.example/html"}])
        rec,queued=j.prepare(db,[r],[],PROFILE,CLOCK,True)
        self.assertEqual(1,len(queued)); self.assertEqual(1,db.execute("SELECT count(*) FROM legacy_unsent").fetchone()[0])
        self.assertEqual(1,db.execute("SELECT count(*) FROM outbox WHERE sent=0").fetchone()[0])
        # failed delivery: no fresh body -- stop stale message, preserve review data.
        rec,queued=j.prepare(db,[{"code":"016632","name":"浜中町","prefecture":"北海道","pages":[]}],[],PROFILE,CLOCK,True)
        self.assertEqual([],queued); self.assertEqual(0,db.execute("SELECT count(*) FROM outbox WHERE sent=0").fetchone()[0])
        self.assertEqual(2,db.execute("SELECT count(*) FROM job_assessments").fetchone()[0])
        _,queued=j.prepare(db,[r],[],PROFILE,CLOCK,True)
        self.assertEqual(1,len(queued))
        db.execute("UPDATE outbox SET sent=1")
        _,queued=j.prepare(db,[r],[],PROFILE,CLOCK,True)
        self.assertEqual([],queued)
        # same URL, genuinely extended deadline -> new notification.
        _,queued=j.prepare(db,[result(assess(POSITIVE.replace("1月21日","1月25日")))],[],PROFILE,CLOCK,True)
        self.assertEqual(1,len(queued))
    def test_expiry_before_api(self):
        db=sqlite3.connect(":memory:"); setup(db); j.setup(db)
        _,queued=j.prepare(db,[result(assess(POSITIVE))],[],PROFILE,CLOCK,True)
        self.assertEqual(1,len(queued))
        j.expire_pending(db,CLOCK.replace(day=22))
        self.assertEqual(0,db.execute("SELECT count(*) FROM outbox WHERE sent=0").fetchone()[0])
    def test_national_execution_early_delivery_and_reports(self):
        delivered=[]
        def fixture(row,*a,**kw):
            jobs=assess(POSITIVE) if row["code"]=="011002" else []
            return {"version":VERSION,"mode":"monitor","strategy":"direct","code":row["code"],"name":row["name"],"prefecture":row["prefecture"],"status":"部分確認","coverage":["採用"],"current_coverage":["採用"],"pages":[{"url":c["url"],"kind":"その他","text_source":"native"} for c in jobs],"hits":[],"errors":[],"queue_remaining":0,"job_assessments":jobs,"at":CLOCK.isoformat()}
        def delivery(db,**kw):
            rows=db.execute("SELECT id,message FROM outbox WHERE sent=0").fetchall()
            delivered.extend(rows)
            db.execute("UPDATE outbox SET sent=1 WHERE sent=0")
            db.commit()
            return {"accepted":len(rows),"failed":0,"token_configured":True,"user_id_configured":True,"pending":0,"result":"API受理（fixture）","http_status":200}
        with tempfile.TemporaryDirectory() as directory, patch("monitor.crawl",side_effect=fixture), patch("monitor.notify_outbox",side_effect=delivery), contextlib.redirect_stdout(io.StringIO()):
            state=Path(directory)
            a=argparse.Namespace(scope="all",mode="monitor",state=state,batch=2000,retry=8,workers=12,prefectures=True,notify=True,birth_year=1982,birth_date=None)
            run(a)
            report=json.loads((state/"latest.json").read_text())
            self.assertEqual(1788,len(report["results"]))
            self.assertTrue(any(c["status"]==j.ALERT[0] and c["code"]=="011002" for c in report["application_candidates"]))
            self.assertTrue(any("応募条件適合候補" in msg for _,msg in delivered))
            self.assertTrue(json.loads((state/"progress.json").read_text())["complete"])
            self.assertTrue((state/"application_candidates.csv").is_file())
            self.assertGreaterEqual(report["line_status"]["early_accepted"],1)
            # Re-run same state: no duplicated job-specific notifications.
            delivered.clear()
            run(a)
            self.assertFalse(any(rid.startswith("job-v11-") for rid,_ in delivered))
    def test_direct_current_body_and_not_legacy_tag(self):
        root="https://town.example/"
        row={"code":"016632","name":"浜中町","prefecture":"北海道","homepage":root}
        pages={root:Page(root,"公式トップ","町の案内",[("社会教育主事採用試験案内",URL)]),URL:Page(URL,"recruit.pdf",POSITIVE,[],True)}
        class F:
            def __init__(self,*args): pass
            def close(self): pass
            def get(self,u): return pages[u]
        a=argparse.Namespace(mode="monitor",delay=0,allow_http=False,max_pages=6,basic_pages=2,depth=3,birth_year=1982,target_age=45,birth_date=None,ocr=False,applicant_profile=PROFILE)
        with patch("monitor.datetime") as dt:
            dt.now.return_value=CLOCK
            r=crawl(row,[],[],a,fetcher_factory=F)
        self.assertEqual(j.ALERT[0],r["job_assessments"][0]["status"])

if __name__=="__main__": unittest.main()
