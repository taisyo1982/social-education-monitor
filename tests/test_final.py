"""v1.0 completion regressions: previous-run coverage is not current verification."""
import argparse
import contextlib
import io
import csv
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from monitor import (BASE, Page, VERSION, RELEASE, crawl, candidate, priority, task_lane,
                     setup, record, write_report, route_assessment, external_candidates,
                     load_route_plan, read_registry, decode_page, Fetcher, ACTION_TAGS, run)

ROOT="https://city.example/"
ROW={"code":"011002","name":"札幌市","prefecture":"北海道","homepage":ROOT}
def args(**kw):
    a=dict(delay=0,allow_http=False,max_pages=12,basic_pages=5,depth=3,birth_year=1982,
           target_age=45,birth_date=None,mode="discover",monitor_pages=10,ocr=False)
    a.update(kw)
    return argparse.Namespace(**a)
def fake(pages,calls):
    class Fake:
        def __init__(self,*a): pass
        def close(self): pass
        def get(self,u):
            calls.append(u)
            p=pages.get(u)
            if isinstance(p,Exception): raise p
            if p is None: raise ValueError("未取得のfixture: "+u)
            return p
    return Fake

class FinalTests(unittest.TestCase):
    def test_baseline_all_179_and_route_scope(self):
        plan=load_route_plan()
        rows={x["code"]:x for x in read_registry(BASE/"data"/"municipalities.csv",1741) if x["prefecture"]=="北海道"}
        self.assertEqual(set(rows),set(plan))
        self.assertEqual(158,sum(x["baseline_body_pages"]>0 for x in plan.values()))
        self.assertEqual(21,sum(x["baseline_body_pages"]==0 for x in plan.values()))
        self.assertEqual([117,137,147], [sum(k in x["baseline_entries"] for x in plan.values()) for k in ("採用","教育","新着")])
        self.assertEqual(100,sum(len(set(x["baseline_entries"]))==3 for x in plan.values()))
        self.assertEqual(45,sum(len(x["routes"]) for x in plan.values()))
        self.assertEqual(2,sum(x["role"]=="個別募集" for x in plan["016632"]["routes"]))
        with (BASE/"data"/"hokkaido_monitor_baseline.csv").open(encoding="utf-8-sig") as f:
            self.assertEqual(set(plan),{x["code"] for x in csv.DictReader(f)})

    def test_mixed_index_discovers_core_without_learning_portal(self):
        index=ROOT+"work/"; job=ROOT+"detail/123"
        routes=[{"url":index,"role":"補助入口","label":"仕事・求人情報","source":"外部照合"}]
        pages={ROOT:Page(ROOT,"公式トップ","自治体の案内",[]),
               index:Page(index,"仕事・求人情報","職員採用及び民間の情報",[
                ("社会教育主事試験案内",job)],main_links=[("社会教育主事試験案内",job)]),
               job:Page(job,"社会教育主事採用試験","社会教育主事 正職員 募集要項 応募資格 年齢不問",[])}
        calls=[]
        result=crawl(ROW,[],[],args(),fake(pages,calls),watch_routes=routes)
        self.assertIn(job,calls)
        self.assertEqual("採用補助経路取得（範囲限定）",route_assessment(result)["route_state"])
        self.assertNotIn("採用",result["current_coverage"])
        self.assertTrue(any(h["tag"] in ACTION_TAGS and h["url"]==job for h in result["hits"]))

    def test_route_fails_closed_and_ambiguous_nonhiring(self):
        index=ROOT+"work/"; evil="https://unregistered.example/jobs"
        routes=[{"url":index,"role":"補助入口","label":"仕事の案内"},
                {"url":evil,"role":"補助入口","label":"採用案内"}]
        root=Page(ROOT,"公式トップ","自治体の利用案内",[])
        calls=[]
        result=crawl(ROW,[],[],args(),fake({ROOT:root,index:ValueError("robots.txt取得不能: 403 Forbidden")},calls),watch_routes=routes)
        self.assertNotIn(evil,calls)
        self.assertEqual("未取得",result["watch_checks"][0]["status"])
        self.assertEqual("本文取得・監視経路未確認",route_assessment(result)["route_state"])
        result=crawl(ROW,[],[],args(),fake({ROOT:root,index:Page(index,"町の仕事","町内事業者の情報",[])},[]),watch_routes=routes)
        self.assertNotIn("採用",result["current_coverage"])
        self.assertNotEqual("採用補助経路取得（範囲限定）",route_assessment(result)["route_state"])

    def test_core_exam_link_from_news_and_joint_attachment(self):
        job=ROOT+"detail/42"
        self.assertEqual("detail",task_lane("社会教育主事試験案内",job,"新着"))
        self.assertGreaterEqual(priority("社会教育主事試験案内",job,"新着"),160)
        self.assertGreater(priority("募集要項・申込書",ROOT+"guide.pdf","採用"),0)
        pages={ROOT:Page(ROOT,"町公式","自治体案内",[("職員採用",ROOT+"jobs"),("教育委員会",ROOT+"edu"),("新着情報",ROOT+"news")]),
               ROOT+"jobs":Page(ROOT+"jobs","職員採用","職員採用情報",[]),
               ROOT+"edu":Page(ROOT+"edu","教育委員会","社会教育事業",[]),
               ROOT+"news":Page(ROOT+"news","新着情報","新着情報",[("社会教育主事試験案内",job)]),
               job:Page(job,"社会教育主事採用試験","社会教育主事 正規職員 応募資格 年齢不問",[])}
        r=crawl(ROW,[],[],args(),fake(pages,[]))
        self.assertTrue(any(h["url"]==job and h["tag"] in ACTION_TAGS for h in r["hits"]))

    def test_version12_queue_migration_and_gap_not_lost(self):
        u=ROOT+"job.pdf"
        resume={"version":12,"pending":[{"url":u,"label":"社会教育主事試験案内","lane":"detail","score":180,"depth":1}],"coverage":["採用"]}
        p=Page(ROOT,"町公式","町の案内",[])
        result=crawl(ROW,[],[],args(max_pages=1),fake({ROOT:p},[]),resume=resume)
        self.assertEqual(VERSION,result["version"])
        self.assertTrue(any(x["url"]==u for x in result["pending"]))
        self.assertEqual(1,route_assessment(result)["important_pending"])
        self.assertNotIn("採用",result["current_coverage"])
        self.assertTrue(route_assessment(result)["critical_open"])

    def test_external_only_data_deadline_and_scope(self):
        self.assertEqual([],external_candidates("東京都","2027-01-01"))
        self.assertEqual([],external_candidates("北海道","2027-01-22"))
        self.assertEqual([],external_candidates("北海道","2026-12-31"))
        self.assertEqual("016632",external_candidates("北海道","2027-01-21")[0]["code"])
        db=sqlite3.connect(":memory:"); setup(db)
        r={"code":"016632","name":"浜中町","prefecture":"北海道","status":"未確認","at":"2027-01-01T00:29:00+09:00",
           "current_coverage":[],"coverage":[],"pages":[],"hits":[],"queue_remaining":0,"errors":[{"url":"https://www.townhamanaka.jp/","reason":"robots.txt取得不能","manual":True}]}
        self.assertEqual([],record(db,r))
        with tempfile.TemporaryDirectory() as tmp, patch("monitor.external_candidates",return_value=external_candidates("北海道","2027-01-01")):
            path=Path(tmp)
            report,_=write_report([r],[],"次回","北海道",path,db)
            self.assertIn("外部照合で判明した求人",report)
            self.assertIn("浜中町｜社会教育主事｜応募期限 2027-01-21",report)
            self.assertIn("通知対象の新規・更新候補: 0",report)
            self.assertEqual(0,db.execute("SELECT count(*) FROM findings").fetchone()[0])
            with (path/"monitor_routes.csv").open(encoding="utf-8-sig") as f:
                rows=list(csv.DictReader(f))
            self.assertEqual(179,len(rows))
            self.assertEqual("本文未取得",next(x for x in rows if x["code"]=="016632")["route_state"])
            self.assertEqual("未巡回",next(x for x in rows if x["code"]=="011002")["route_state"])

    def test_legacy_cms_actual_body_heading(self):
        p=decode_page(ROOT+"portal",b'<html><head><title>Town</title></head><body><header>HEADER</header><div id="mainContents"><h2>Recruits</h2><p>Actual recruitment information available here.</p></div></body></html>',"text/html; charset=utf-8")
        self.assertIn("Recruits",p.sections)
        self.assertNotIn("HEADER",p.text)

    def test_venue_not_occupation_and_actual_hamanaka_pattern(self):
        p=Page(ROOT+"general","一般事務職員採用試験","一般事務職員 採用 試験会場 釧路町公民館\n受付期間 令和8年7月1日～令和8年7月23日\n受験資格 令和9年高校卒業",[])
        self.assertIsNone(candidate(p,"",1982,45))
        p=Page(ROOT+"syakaisyuji.pdf","syakaisyuji.pdf","令和9年度 浜中町職員採用資格試験案内 社会教育主事 受付期間 令和8年12月25日～令和9年1月21日 応募資格 昭和57年4月2日以降に生まれた方 社会教育主事任用資格 自動車運転免許",[],True)
        h=candidate(p,"社会教育主事試験案内",1982,45)
        self.assertEqual("2027-01-21",h["deadline"])
        self.assertIn(h["tag"],ACTION_TAGS)

    def test_offline_full_hokkaido_execution_and_history(self):
        # 179自治体＋北海道庁を通す実行経路。本文は人工fixtureであり、実ウェブ取得の検証ではない。
        real_crawl=crawl
        def fixture(row,seeds,previous,a,**kw):
            entries=kw.get("entries",{})
            titles={u:{"採用":"職員採用","教育":"教育委員会","新着":"新着情報"}[k] for k,urls in entries.items() for u in urls}
            class Site:
                def __init__(self,*a): pass
                def close(self): pass
                def get(self,u):
                    if u==row["homepage"]:
                        return Page(u,"公式トップ","自治体の案内",[])
                    return Page(u,titles.get(u,"公式関連ページ"),"自治体のお知らせ・案内",[])
            return real_crawl(row,seeds,previous,a,fetcher_factory=Site,**kw)
        with tempfile.TemporaryDirectory() as tmp, patch("monitor.crawl", side_effect=fixture), contextlib.redirect_stdout(io.StringIO()):
            state=Path(tmp)
            a=args(scope="北海道",state=state,batch=179,retry=8,workers=6,prefectures=True,notify=False)
            run(a)
            first=json.loads((state/"latest.json").read_text())
            self.assertEqual(180,len(first["results"]))
            self.assertEqual(179,len([r for r in first["results"] if r["code"].startswith("0")]))
            self.assertTrue(all(r["version"]==VERSION for r in first["results"]))
            self.assertTrue(all("route_state" in r for r in first["results"]))
            a.mode="monitor"; a.batch=3
            run(a)
            con=sqlite3.connect(state/"monitor.sqlite3")
            self.assertEqual(180,con.execute("SELECT count(*) FROM checks").fetchone()[0])
            self.assertGreater(con.execute("SELECT count(*) FROM monitor_checks").fetchone()[0],0)
            self.assertEqual(2,con.execute("SELECT count(*) FROM cursor").fetchone()[0])
            con.close()
            self.assertTrue((state/"latest_discover.json").is_file())
            self.assertTrue((state/"latest_monitor.json").is_file())
            self.assertTrue((state/"monitor_routes.csv").is_file())


if __name__=="__main__":
    unittest.main()
