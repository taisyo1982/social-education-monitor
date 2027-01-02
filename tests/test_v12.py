"""v1.2: 原本表・親子照合、期限通知、重点再調査・実行予算の回帰検証。"""
import argparse
import contextlib
import csv
from datetime import datetime
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import job_alerts as j
from monitor import BASE, Page, VERSION, crawl, decode_page, pdf_text, repair_targets, run, setup
from test_application import CLOCK, POSITIVE, PROFILE, URL, assess, result

class V12Tests(unittest.TestCase):
    def test_layout_role_age_boundaries(self):
        text="令和9年度 職員採用試験 正規職員 受験資格 一般事務 土木技師 社会教育士 1名 受付期間 令和8年12月25日～令和9年1月21日"
        table=("試験区分     受験資格     採用人数\n"
               "一般事務(社会教育士) I    平成10年4月2日以降に生まれた人    1名\n"
               "一般事務(社会教育士) II    昭和61年4月2日から平成10年4月1日までに生まれた者    1名\n"
               "土木技師    昭和50年4月2日以降に生まれた人    1名")
        p=Page(URL,"guide.pdf",text,[],True,layout_text=table)
        self.assertEqual([],j.evaluate(p,"募集要項",PROFILE,CLOCK))
        p.layout_text=table.replace("昭和61年","昭和50年")
        records=j.evaluate(p,"募集要項",PROFILE,CLOCK)
        self.assertEqual(["社会教育士 II"],[r["role"] for r in records])
        self.assertEqual("適合",records[0]["age"])
        self.assertIn("職種別表",records[0]["reasons"][0])
    def test_html_table(self):
        html="""<html><head><title>令和9年度 正規職員採用試験</title></head><body><main>
        <p>受付期間 令和8年12月25日～令和9年1月21日</p>
        <table><tr><th>募集職種</th><th>受験資格</th><th>採用人員</th></tr>
        <tr><td>社会教育主事</td><td>平成元年4月2日以降に生まれた方</td><td>1名</td></tr>
        <tr><td>土木技師</td><td>昭和50年4月2日以降に生まれた方</td><td>1名</td></tr>
        </table></main></body></html>"""
        p=decode_page("https://town.example/rec",html.encode(),"text/html; charset=utf-8")
        self.assertIn("社会教育主事 | 平成元年",p.layout_text)
        self.assertEqual([],j.evaluate(p,"採用",PROFILE,CLOCK))
    def test_known_reference_age(self):
        text="令和9年4月1日現在 満44歳以下"
        self.assertEqual("対象外",j.age_status(text,{**PROFILE,"birth_date":"1982-03-01"},CLOCK)[0])
        self.assertEqual("適合",j.age_status(text,{**PROFILE,"birth_date":"1982-07-01"},CLOCK)[0])
        self.assertEqual("生年月日要確認",j.age_status(text,PROFILE,CLOCK)[0])
    def test_short_deadline_from(self):
        self.assertEqual("2027-01-21",j.time_window("受付期間 令和8年12月25日から1月21日午後5時",CLOCK)["deadline"][:10])
    def test_parent_child_merge(self):
        parent=Page("https://town.example/recruit","社会教育主事採用募集","社会教育主事採用募集 正規職員 受付期間 令和8年12月25日～令和9年1月21日",[("募集要項",URL)])
        child=Page(URL,"guide.pdf","社会教育主事職員採用試験 受験資格 昭和55年4月2日以降に生まれた方 社会教育主事任用資格 1名",[],True)
        rec,blocked=j.evaluate_documents([(parent,""),(child,"募集要項")],PROFILE,CLOCK,pdf_text)
        self.assertEqual(1,len(rec)); self.assertEqual(j.ALERT[0],rec[0]["status"])
        self.assertEqual(parent.url,rec[0]["source_url"]); self.assertEqual(set(),blocked)
        self.assertEqual({parent.url,child.url},set(rec[0]["related_urls"]))
    def test_no_unlinked_merge(self):
        parent=Page("https://town.example/recruit","社会教育主事採用募集","社会教育主事採用募集 正規職員 受付期間 令和8年12月25日～令和9年1月21日",[])
        child=Page(URL,"guide.pdf","社会教育主事職員採用試験 受験資格 昭和55年4月2日以降に生まれた方 社会教育主事任用資格 1名",[],True)
        rec,_=j.evaluate_documents([(parent,""),(child,"募集要項")],PROFILE,CLOCK,pdf_text)
        self.assertFalse(any(r["status"]==j.ALERT[0] for r in rec))
    def test_closed_parent_blocks_attachment(self):
        parent=Page("https://town.example/recruit","社会教育主事募集終了","受付終了",[("募集要項",URL)])
        child=Page(URL,"guide.pdf",POSITIVE,[],True)
        rec,blocked=j.evaluate_documents([(parent,""),(child,"募集要項")],PROFILE,CLOCK,pdf_text)
        self.assertEqual([],rec); self.assertIn(URL,blocked)
    def test_conflicting_current_deadlines_are_not_alerted(self):
        parent=Page("https://town.example/recruit","社会教育主事正職員募集",POSITIVE.replace("1月21日","1月15日"),[("募集要項",URL)])
        child=Page(URL,"guide.pdf",POSITIVE,[],True)
        rec,_=j.evaluate_documents([(parent,""),(child,"募集要項")],PROFILE,CLOCK,pdf_text)
        self.assertTrue(rec)
        self.assertFalse(any(r["status"] in j.ALERT for r in rec))
    def test_probation_not_fixed(self):
        text=POSITIVE.replace("正職員募集","職員採用試験")+" 令和9年4月1日採用予定日 条件付採用の期間は6か月 給料"
        c=assess(text)[0]
        self.assertIn("条件付",c["employment"]); self.assertEqual(j.ALERT[1],c["status"])
        self.assertEqual([],assess(text.replace("条件付採用の期間は6か月","任期6年 条件付採用")))
    def test_old_year_no_notice(self):
        text=POSITIVE.replace("令和9年度","令和6年度").split("受付期間")[0]
        self.assertEqual([],assess(text))
    def test_reminders_with_v11_history(self):
        db=sqlite3.connect(":memory:"); setup(db); j.setup(db)
        _,q=j.prepare(db,[result(assess(POSITIVE))],[],PROFILE,CLOCK,True)
        self.assertEqual(1,len(q))
        db.execute("UPDATE outbox SET sent=1")
        def replay(day):
            at=CLOCK.replace(day=day)
            return j.prepare(db,[result(assess(POSITIVE,clock=at))],[],PROFILE,at,True)[1]
        self.assertEqual([],replay(17))
        q=replay(18); self.assertEqual(1,len(q)); self.assertEqual(3,q[0]["reminder_stage"])
        self.assertTrue(db.execute("SELECT 1 FROM outbox WHERE id LIKE 'job-v12-reminder-3-%' AND sent=0").fetchone())
        db.execute("UPDATE outbox SET sent=1")
        self.assertEqual([],replay(19))
        q=replay(20); self.assertEqual(1,len(q)); self.assertEqual(1,q[0]["reminder_stage"])
        db.execute("UPDATE outbox SET sent=1")
        self.assertEqual([],replay(21)); self.assertEqual([],replay(22))
    def test_baseline_and_repair_rotation(self):
        with (BASE/"data"/"national_monitor_baseline_20270102.csv").open(encoding="utf-8-sig") as f: rows=list(csv.DictReader(f))
        self.assertEqual(1741,len(rows)); self.assertEqual(220,sum(r["route_state"]=="本文未取得" for r in rows))
        self.assertEqual(785,sum(any(int(r[k]) for k in ("important_pending","important_errors","active_gaps")) for r in rows))
        db=sqlite3.connect(":memory:"); setup(db)
        got=repair_targets(db,rows,60); self.assertEqual(60,len({r["code"] for r in got}))
        one=got[0]; fresh={"pages":[{"url":"https://example.com"}],"current_coverage":["採用"],"pending":[],"errors":[]}
        db.execute("INSERT INTO monitor_checks VALUES (?,?,?,?)",(one["code"],"2027-01-03T08:00:00+09:00","部分確認",json.dumps(fresh)))
        self.assertNotIn(one["code"],[r["code"] for r in repair_targets(db,rows,60)])
    def test_budget_incomplete_retains_cursor(self):
        def fixture(row,*a,**kw):
            return {"version":VERSION,"mode":"monitor","strategy":"direct","code":row["code"],"name":row["name"],"prefecture":row["prefecture"],"status":"部分確認","coverage":["採用"],"current_coverage":["採用"],"pages":[],"hits":[],"errors":[],"queue_remaining":0,"job_assessments":[],"at":CLOCK.isoformat()}
        # one thread; only the first new submission fits the controlled soft time budget.
        with tempfile.TemporaryDirectory() as d,patch("monitor.crawl",side_effect=fixture),patch("monitor.time.monotonic",side_effect=[0,1,61,61,61,61,61,61]),contextlib.redirect_stdout(io.StringIO()):
            a=argparse.Namespace(scope="東京都",mode="monitor",state=Path(d),batch=5,retry=0,workers=1,prefectures=False,notify=False,birth_year=1982,birth_date=None,budget_minutes=1,repair_quota=0)
            run(a)
            progress=json.loads((a.state/"progress.json").read_text())
            self.assertEqual(1,progress["completed"]); self.assertFalse(progress["complete"])
            data=json.loads((a.state/"latest.json").read_text()); self.assertEqual(5,data["cycle"]["planned"])
            db=sqlite3.connect(a.state/"monitor.sqlite3")
            self.assertEqual(data["results"][0]["code"],db.execute("SELECT code FROM cursor WHERE scope='monitor:東京都'").fetchone()[0])
            db.close()
if __name__=="__main__": unittest.main()
