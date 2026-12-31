import argparse
import csv
import json
import os
import tempfile
import sqlite3
import unittest
from unittest.mock import patch
import httpx
from datetime import date, datetime
from pathlib import Path
from monitor import (BASE, Page, age_label, candidate, crawl, decode_page,
                     read_registry, record, select_batch, setup, priority, parse_deadline, VERSION, JST, write_report, blocked_reason, Fetcher, ACTION_TAGS, CONSULT_TAG, entry_kind, notify_outbox, line_test, pdf_text, exclusion_reason, canonical, entry_label, reclassify_findings, NONJOB_TAG, archive_variant, fiscal_priority, entry_path_kind, ocr_candidate)

class MonitorTests(unittest.TestCase):
    def test_registry(self):
        rows = read_registry(BASE/"data"/"municipalities.csv",1741)
        self.assertEqual(179,sum(r["prefecture"]=="北海道" for r in rows))
        self.assertEqual(23,sum(r["prefecture"]=="東京都" and r["name"].endswith("区") for r in rows))
        self.assertEqual("札幌市",rows[0]["name"])
        self.assertEqual(47,len(read_registry(BASE/"data"/"prefectures.csv",47)))

    def test_candidate_and_age(self):
        p=Page("https://city.example/recruit","正職員 社会教育主事募集",
               "社会教育主事 正職員 採用予定日 随時。応募資格 満45歳以下 社会教育主事任用資格。業務内容 町民講座の企画運営。締切日 2027年1月20日。給料月額 230000円",[])
        hit=candidate(p,"",1982,45)
        self.assertEqual("年齢条件適合の可能性",hit["age_status"])
        self.assertEqual("2027-01-20",hit["deadline"])
        self.assertIn("正規",hit["employment"])
        self.assertEqual("年齢上限対象外の可能性",age_label(["満40歳以下"],1982,45))
        self.assertEqual("年齢の基準日要確認",age_label(["満44歳以下"],1982,45))
        self.assertEqual("生年月日・基準日要照合",age_label(["昭和57年4月2日以降"],1982,45))
        self.assertEqual("年齢条件適合の可能性",age_label(["昭和57年4月2日以降"],1982,45,date(1982,5,1)))

    def test_fixed_and_no_hiring(self):
        p=Page("https://city.example/a","会計年度任用職員 社会教育指導員 募集","社会教育指導員 会計年度任用職員 募集",[])
        self.assertEqual("除外候補",candidate(p,"",1982,45)["tag"])
        p=Page("https://city.example/b","社会教育事業","社会教育事業による公民館の地域づくり",[])
        self.assertIsNone(candidate(p,"",1982,45))

    def test_parse_html(self):
        p=decode_page("https://city.example/", '<html><head><meta charset="UTF-8"><title>町役場</title></head><body><main><h1>新着情報</h1><a href="/jobs">職員採用</a><div>住民向け情報をここで案内しています。</div></main></body></html>'.encode(),"text/html; charset=utf-8")
        self.assertIn(("職員採用","https://city.example/jobs"),p.links)
        self.assertIn("新着情報",p.title)

    def test_crawl_with_fixture(self):
        home="https://city.example/"
        class Fake:
            def __init__(self,*a): pass
            def close(self): pass
            def get(self,u):
                if u==home: return Page(u,"公式ホーム","町の情報",[("職員採用",home+"recruit"),("教育委員会",home+"edu"),("新着情報",home+"news")])
                if u.endswith("recruit"): return Page(u,"職員採用","採用について",[("社会教育主事 正職員募集",home+"detail")])
                if u.endswith("detail"): return Page(u,"社会教育主事 正職員募集","社会教育主事 正職員 採用 満45歳以下 応募資格",[])
                if u.endswith("edu"): return Page(u,"教育委員会","生涯学習事業",[])
                return Page(u,"新着情報","新着のお知らせ",[])
        a=argparse.Namespace(delay=1,allow_http=False,max_pages=10,depth=3,birth_year=1982,target_age=45,birth_date=None)
        r=crawl({"code":"011002","prefecture":"北海道","name":"札幌市","homepage":home},[],[],a,Fake)
        self.assertEqual("確認範囲充足",r["status"])
        self.assertEqual(1,len(r["hits"]))
        db=sqlite3.connect(":memory:");setup(db)
        self.assertEqual(1,len(record(db,r)))
        self.assertEqual(0,len(record(db,r)))
        r["hits"][0]["digest"]="changed"
        self.assertEqual("更新",record(db,r)[0]["type"])
        a.max_pages=1
        first=crawl({"code":"011002","prefecture":"北海道","name":"札幌市","homepage":home},[],[],a,Fake)
        self.assertEqual("部分確認",first["status"])
        self.assertGreater(first["queue_remaining"],0)
        a.max_pages=10
        continued=crawl({"code":"011002","prefecture":"北海道","name":"札幌市","homepage":home},[],[],a,Fake,resume=first)
        self.assertEqual("確認範囲充足",continued["status"])
        self.assertIn(home,[p["url"] for p in continued["pages"]])
        self.assertEqual(1,len(continued["hits"]))

    def test_cursor_wrap_and_retry(self):
        db=sqlite3.connect(":memory:");setup(db)
        rows=[{"code":x} for x in ("001","002","003","004")]
        db.execute("INSERT INTO cursor VALUES (?,?)",("all","003"))
        db.execute("INSERT INTO checks VALUES (?,?,?,?)",("002","old","未確認","{}"))
        batch,retry,pri=select_batch(db,rows,"all",2,1,["003"])
        self.assertEqual(["004","001"],[r["code"] for r in batch])
        self.assertEqual(["002"],[r["code"] for r in retry])
        self.assertEqual(["003"],[r["code"] for r in pri])

    def test_result_and_teacher_pages(self):
        u="https://city.example/"
        for title in ("令和8年度学芸員採用試験の最終合格者について", "教員採用試験"):
            p=Page(u,title,"社会教育主事 職員募集 採用予定者数",[])
            self.assertIsNone(candidate(p,"",1982,45))
            self.assertEqual(0,priority(title,u,"採用"))
        self.assertEqual(0,priority("保育士募集要領",u+"a.pdf","採用"))
        self.assertEqual(0,priority("職務経歴書",u+"a.docx","採用"))
        self.assertGreater(priority("社会教育主事募集要領",u+"a.pdf","採用"),priority("職員採用",u,""))

    def test_akkeshi_regression(self):
        u="https://city.example/"
        p=Page(u+"syakaikyouikushuji.pdf","syakaikyouikushuji.pdf",
               "年齢要件 満40歳以下 北海道厚岸町 職員募集要領〔正職員/社会教育主事〕 募集開始日 令和6年10月4日 募集締切日 合格者が採用予定者数に達するまで 社会教育主事の資格",[],True)
        h=candidate(p,"社会教育主事募集要領",1982,45)
        self.assertEqual("年齢要件に注意",h["tag"])
        self.assertIn("随時",h["deadline"])
        p=Page(u+"gakugeiin.pdf","gakugeiin.pdf",
               "学芸員となる資格 満45歳以下 北海道厚岸町 職員募集要領〔学芸員・天文〕 募集締切日 合格者が採用予定者数に達するまで 正職員 生涯学習",[],True)
        h=candidate(p,"学芸員募集要領",1982,45)
        self.assertEqual("別資格要確認",h["tag"])

    def test_deadline_closed_and_dates(self):
        self.assertEqual("2026-12-14",parse_deadline("申込期間 令和8年12月1日(月)～12月14日(月)"))
        self.assertEqual("2027-01-10",parse_deadline("受付期間 令和8年12月20日~1月10日"))
        self.assertEqual("",parse_deadline("募集締切日 合格者が採用予定者数に達するまで 応募期限 2027年1月10日"))
        self.assertEqual("年齢上限対象外の可能性",age_label(["昭和58年4月2日以降"],1982,45))
        self.assertEqual("年齢条件適合の可能性",age_label(["1981年4月2日以降"],1982,45))
        self.assertEqual("生年月日・基準日要照合",age_label(["昭和57年4月2日以降"],1982,45))
        self.assertEqual("年齢条件適合の可能性",age_label(["41～55歳"],1982,45))
        p=Page("https://city.example/closed","正職員 社会教育主事募集",
               "正職員 社会教育主事募集 受付期間 令和4年12月1日～12月14日 受付は終了いたしました。",[])
        self.assertEqual("終了日候補あり",candidate(p,"",1982,45)["tag"])

    def test_mixed_and_dedup(self):
        u="https://city.example/"
        links=[("社会教育主事募集要領",u+"a.pdf"),("学芸員募集要領",u+"b.pdf")]
        index=Page(u+"recruit","職員採用情報",
                   "正職員 社会教育主事募集要領 学芸員募集要領 土木技師募集要領",links)
        a=Page(u+"a.pdf","a.pdf","正職員 社会教育主事 募集要領 満40歳以下 募集締切日 合格者が採用予定者数に達するまで",[],True)
        # Same content at different URL must not create another candidate.
        alias=Page(u+"alias.pdf","alias.pdf",a.text,[],True)
        hits=[candidate(x, "",1982,45) for x in (index,a,alias)]
        self.assertEqual("募集一覧（詳細リンク参照）",hits[0]["tag"])
        db=sqlite3.connect(":memory:");setup(db)
        result={"code":"016624","name":"厚岸町","prefecture":"北海道","at":"now","status":"部分確認","hits":hits}
        changes=record(db,result)
        self.assertEqual(2,len(changes))
        self.assertEqual({"募集一覧（詳細リンク参照）","年齢要件に注意"},{x["tag"] for x in changes})
        self.assertEqual([],record(db,result))
        # 一覧だけ取得した場合、社会教育主事募集は見逃さず要確認にする。
        other=sqlite3.connect(":memory:");setup(other)
        result["hits"]=[hits[0]]
        changes=record(other,result)
        self.assertEqual("社会教育主事等・要詳細確認",changes[0]["tag"])

    def test_heading_not_contaminated(self):
        p=decode_page("https://city.example/","<html><head><title>職員採用情報</title></head><body><main><h1>職員採用情報</h1><h2>最終合格者について</h2><p>社会教育主事募集要領を掲載します。</p></main></body></html>".encode(),"text/html; charset=utf-8")
        self.assertNotIn("合格者",p.title)

    def test_old_resume_migrates(self):
        u="https://city.example/"
        visited=[]
        class Fake:
            def __init__(self,*args): pass
            def close(self): pass
            def get(self,url):
                visited.append(url)
                return Page(url,"職員採用情報","職員採用情報のページ",[])
        a=argparse.Namespace(delay=1,allow_http=False,max_pages=10,depth=2,birth_year=1982,target_age=45,birth_date=None)
        row={"code":"011002","name":"札幌市","prefecture":"北海道","homepage":u}
        previous={"done_urls":[u],"coverage":["採用"],"pending":[{"url":u+"old","label":"合格者発表","score":90,"depth":1}]}
        r=crawl(row,[u+"recruit"],[],a,Fake,resume=previous)
        self.assertIn(u,visited)
        self.assertIn(u+"recruit",visited)
        self.assertNotIn(u+"old",visited)
        self.assertEqual(VERSION,r["version"])

    def test_v3_redirect_and_entrypoints(self):
        u="https://city.example/"
        calls=[]
        class Fake:
            def __init__(self,*a): pass
            def close(self): pass
            def get(self,url):
                calls.append(url)
                if url==u:
                    return Page(u,"公式ホーム","本文情報",[
                        ("職員採用",u+"jobs"),("職員採用",u+"alias"),("教育委員会",u+"education"),
                        ("新着情報",u+"news"),("職員採用情報",u+"rss/10.xml")])
                if url.endswith(("jobs","alias")):
                    return Page(u+"jobs","職員採用","採用情報の本文",[])
                if url.endswith("education"): return Page(url,"教育委員会","教育情報の本文",[])
                return Page(url,"新着情報","新着情報の本文",[])
        a=argparse.Namespace(delay=1,allow_http=False,max_pages=10,depth=2,birth_year=1982,target_age=45,birth_date=None)
        row={"code":"011002","name":"札幌市","prefecture":"北海道","homepage":u}
        r=crawl(row,[],[],a,Fake,entries={"採用":[u+"jobs"]})
        self.assertEqual(len({p["url"] for p in r["pages"]}),len(r["pages"]))
        self.assertEqual(1,r["duplicates"])
        self.assertEqual({"採用","教育","新着"},set(r["current_coverage"]))
        self.assertNotIn(u+"rss/10.xml",calls)
        self.assertEqual("確認範囲充足",r["status"])
        db=sqlite3.connect(":memory:");setup(db);record(db,r)
        self.assertEqual(3,db.execute("SELECT count(*) FROM entrypoints").fetchone()[0])

    def test_v3_interview_and_hiring_date(self):
        u="https://city.example/"
        p=Page(u+"interview","夕張市で実際に働いている職員の様子4","社会教育主事として学習講座を実施。正職員採用試験を受験。",[])
        self.assertIsNone(candidate(p,"職員採用情報",1982,45))
        p=Page(u+"job","社会教育主事募集","正職員 社会教育主事募集 令和9年1月1日以降採用予定 募集要領",[])
        h=candidate(p,"",1982,45)
        self.assertEqual([],h["age"])
        p.text="正職員 社会教育主事募集 応募資格 生年月日 昭和58年4月2日以降に生まれた人"
        self.assertEqual("年齢上限対象外の可能性",candidate(p,"",1982,45)["age_status"])
        self.assertEqual(0,priority("採用試験情報",u+"rss/list.xml","採用"))
        self.assertEqual(0,priority("過去の採用試験",u+"kako/","採用"))

    def test_v4_separate_lanes_and_noise(self):
        u="https://city.example/"
        calls=[]
        junk=[("行政情報",u+"nav"+str(i)) for i in range(110)]
        target=("社会教育主事 正職員募集",u+"detail")
        class Fake:
            def __init__(self,*a): pass
            def close(self): pass
            def get(self,url):
                calls.append(url)
                if url==u:
                    return Page(u,"公式ホーム","町の情報",junk+[("職員採用",u+"recruit"),("教育委員会",u+"edu"),("新着情報",u+"news")])
                if url.endswith("recruit"): return Page(url,"職員採用","採用情報",[target]+junk,main_links=[target])
                if url.endswith("detail"): return Page(url,"社会教育主事 正職員募集","社会教育主事 正職員 募集 満45歳以下 応募資格",[])
                if url.endswith("edu"): return Page(url,"教育委員会","社会教育情報",[])
                if url.endswith("news"): return Page(url,"新着情報","新着情報",[])
                return Page(url,"行政情報","行政情報",[])
        a=argparse.Namespace(delay=1,allow_http=False,max_pages=5,basic_pages=4,depth=3,birth_year=1982,target_age=45,birth_date=None)
        row={"code":"011002","name":"札幌市","prefecture":"北海道","homepage":u}
        r=crawl(row,[],[],a,Fake)
        self.assertIn(u+"detail",calls)
        self.assertTrue(r["basic_complete"])
        self.assertEqual("詳細候補確認済",r["detail_status"])
        self.assertGreater(r["omitted_discovery"],0)
        self.assertLessEqual(r["basic_remaining"],18)
        self.assertEqual("部分確認",r["status"])
        self.assertEqual(1,r["lane_counts"]["detail"])

    def test_v4_fingerprints_and_ledger(self):
        u="https://city.example/"
        row={"code":"011002","name":"札幌市","prefecture":"北海道","homepage":u}
        class Fake:
            def __init__(self,*a): pass
            def close(self): pass
            def get(self,url):
                if url.endswith("blocked"):
                    raise RuntimeError("403 Forbidden")
                return Page(url,"新着情報","市の新着情報",[])
        a=argparse.Namespace(delay=1,allow_http=False,max_pages=5,basic_pages=3,depth=3,birth_year=1982,target_age=45,birth_date=None)
        db=sqlite3.connect(":memory:");setup(db)
        db.execute("INSERT INTO cursor VALUES (?,?)",("北海道","012254"))
        first=crawl(row,[],[],a,Fake)
        record(db,first)
        fp=dict(db.execute("SELECT url,digest FROM fingerprints WHERE code=?",(row["code"],)))
        second=crawl(row,[u+"blocked"],[],a,Fake,fingerprints=fp)
        self.assertEqual(1,second["diff_counts"]["変更なし"])
        self.assertTrue(second["errors"][0]["manual"])
        self.assertTrue(blocked_reason("robots.txtで対象外"))
        record(db,second)
        self.assertEqual("012254",db.execute("SELECT code FROM cursor WHERE scope='北海道'").fetchone()[0])
        with tempfile.TemporaryDirectory() as t:
            out=Path(t)
            report,_=write_report([second],[],"012262 北海道砂川市","北海道",out,db)
            self.assertIn("v0.12",report)
            self.assertIn("基本巡回完了",report)
            with (out/"municipality_status.csv").open(encoding="utf-8-sig",newline="") as f:
                rows=list(csv.DictReader(f))
            self.assertEqual(179,len(rows))
            self.assertEqual(178,sum(r["status"]=="未巡回" for r in rows))
            with (out/"manual_review.csv").open(encoding="utf-8-sig",newline="") as f:
                manual=list(csv.DictReader(f))
            self.assertEqual(1,len(manual))
            self.assertEqual(u+"blocked",manual[0]["url"])

    def test_v4_main_links_and_pending_detail(self):
        u="https://city.example/"
        p=decode_page(u,('<html><head><title>職員採用</title></head><body><nav><a href="/nav">人事情報</a></nav><main><p>詳細募集案内です。職員採用を実施しています。</p><a href="/apply.pdf">社会教育主事募集要領</a></main></body></html>').encode(),"text/html; charset=utf-8")
        self.assertIn(("人事情報",u+"nav"),p.links)
        self.assertNotIn(("人事情報",u+"nav"),p.main_links)
        self.assertIn(("社会教育主事募集要領",u+"apply.pdf"),p.main_links)
        class Fake:
            def __init__(self,*a): pass
            def close(self): pass
            def get(self,url):
                return Page(url,"公式ホーム","案内情報",[("社会教育主事募集要領",u+"apply.pdf")])
        a=argparse.Namespace(delay=1,allow_http=False,max_pages=1,basic_pages=1,depth=0,birth_year=1982,target_age=45,birth_date=None)
        row={"code":"011002","name":"札幌市","prefecture":"北海道","homepage":u}
        r=crawl(row,[],[],a,Fake)
        self.assertEqual(1,r["detail_remaining"])
        self.assertEqual("詳細未完了",r["detail_status"])
        self.assertEqual("detail",r["pending"][0]["lane"])


    def test_v5_rebun_age_exception(self):
        p=Page("https://city.example/rebun.pdf","rebun.pdf",
               "1 採用区分 社会教育主事、社会教育士 2 採用人員 1名 3 業務内容 社会教育事業 "
               "4 応募要件 社会教育主事任用資格及び社会教育士資格を有する方 "
               "上記いずれかを満たす方で満40歳以下の方(採用日現在) (年齢が該当しない場合はご相談ください) "
               "8 採用年月日 随時 12 募集期間 随時(採用者決定まで)",[],True)
        h=candidate(p,"既知の公式募集要領",1982,45)
        self.assertEqual(CONSULT_TAG,h["tag"])
        self.assertIn(h["tag"],ACTION_TAGS)
        self.assertEqual(["満40歳以下"],h["age"])
        self.assertIn("応募可否未確定",h["age_status"])
        self.assertIn("年齢が該当しない場合",h["age_exception_evidence"][0])
        self.assertIn("随時",h["deadline"])
        p.text=p.text.replace("年齢が該当しない場合はご相談ください","年齢条件 満40歳以下 勤務地についてご相談ください")
        self.assertEqual("年齢要件に注意",candidate(p,"既知の公式募集要領",1982,45)["tag"])

    def test_v5_abira_closed_and_fixed(self):
        u="https://city.example/"
        p=Page(u+"closed","安平町職員採用試験 独自試験【終了】",
                "募集職種 一般事務職 土木職 保健師 社会教育主事 受付期間 7月1日~8月14日 募集要項",
                [("社会教育主事募集要項",u+"old.pdf")])
        h=candidate(p,"職員採用",1982,45)
        self.assertEqual("終了日候補あり",h["tag"])
        child=Page(u+"old.pdf","old.pdf","社会教育主事 正職員 募集要項 満50歳以下",[],True)
        db=sqlite3.connect(":memory:"); setup(db)
        result={"code":"015857","name":"安平町","prefecture":"北海道","at":"now","status":"部分確認","hits":[h,candidate(child,"社会教育主事募集要項",1982,45)]}
        self.assertFalse(any(c["tag"] in ACTION_TAGS for c in record(db,result)))
        p=Page(u+"fixed","集落支援員(地域学校協働コーディネーター)募集のお知らせ",
               "採用情報 会計年度職員 集落支援員(地域学校協働コーディネーター)を募集 雇用期間 令和9年4月1日~令和10年3月31日",[])
        self.assertEqual("除外候補",candidate(p,"",1982,45)["tag"])
        p.text=p.text.replace("会計年度職員 ","")
        self.assertEqual("除外候補",candidate(p,"",1982,45)["tag"])

    def test_v5_closed_and_mixed_consultation(self):
        u="https://city.example/"
        p=Page(u+"closed","社会教育主事募集","正職員 社会教育主事 募集期間終了 年齢要件 満40歳以下 年齢が該当しない場合はご相談ください",[])
        self.assertEqual("終了日候補あり",candidate(p,"",1982,45)["tag"])
        p=Page(u+"mixed","社会教育主事・保健師募集","採用 応募要件 保健師 年齢が該当しない場合はご相談ください 社会教育主事 募集要項",[])
        self.assertEqual("複数職種・要照合",candidate(p,"",1982,45)["tag"])
        p=Page(u+"active","社会教育主事募集","正職員 社会教育主事 応募資格 満45歳以下 受付終了後に書類を送付します",[])
        self.assertEqual("優先確認",candidate(p,"",1982,45)["tag"])

    def test_v5_priority_pdf_and_migration(self):
        u="https://city.example/"
        calls=[]
        class Fake:
            def __init__(self,*a): pass
            def close(self): pass
            def get(self,url):
                calls.append(url)
                if url==u:
                    return Page(u,"公式ホーム","町の情報",[("職員採用",u+"jobs")])
                if url.endswith("jobs"):
                    return Page(url,"職員を募集します","正職員採用一覧",[(f"学芸員募集要領{i}",u+f"other{i}.pdf") for i in range(20)]+[("社会教育主事 及び 社会教育士 (359.1KB)",u+"core.pdf")])
                return Page(url,"募集要領","社会教育主事 正職員 募集要項 満45歳以下",[],True)
        a=argparse.Namespace(delay=1,allow_http=False,max_pages=4,basic_pages=2,depth=3,birth_year=1982,target_age=45,birth_date=None)
        row={"code":"015172","name":"礼文町","prefecture":"北海道","homepage":u}
        r=crawl(row,[u+"direct.pdf"],[],a,Fake,resume={"version":4,"pending":[{"url":u+"retry.pdf","label":"社会教育主事募集要領","lane":"detail","score":160,"depth":2}]})
        self.assertEqual([u+"direct.pdf",u+"retry.pdf"],calls[2:4])
        self.assertTrue(any(x["url"]==u+"core.pdf" for x in r["pending"]))
        calls.clear()
        r=crawl(row,[],[],a,Fake)
        self.assertEqual(u+"core.pdf",calls[2])
        self.assertEqual("採用",entry_kind("職員を募集します"))

    def test_v5_transient_pdf_retry(self):
        f=Fetcher({"city.example"})
        try:
            with patch.object(f,"raw",side_effect=[httpx.RemoteProtocolError("disconnect"),("https://city.example/a.pdf",b"ok","application/pdf")]) as raw, patch("monitor.decode_page",return_value="ok"), patch("monitor.time.sleep"):
                self.assertEqual("ok",f.get("https://city.example/a.pdf"))
                self.assertEqual(2,raw.call_count)
            with patch.object(f,"raw",side_effect=ValueError("robots.txtで対象外")) as raw:
                with self.assertRaises(ValueError): f.get("https://city.example/a.pdf")
                self.assertEqual(1,raw.call_count)
        finally:
            f.close()


    def test_v6_split_pdf_fields_rebun(self):
        p=Page("https://city.example/job.pdf","job.pdf",
              "礼文町職員募集のお知らせ 1 採用区 分 社会教育 主事、社会教育士 "
              "3 業務 内 容 社会教育事業の企画 4 応募 要 件 満40歳以下 "
              "年齢が該当しない場合はご相談ください 12 募 集 期 間 随時(採用者決定まで)",[],True)
        h=candidate(p,"既知の公式募集要領",1982,45)
        self.assertEqual(CONSULT_TAG,h["tag"])
        self.assertIn("随時",h["deadline"])
        self.assertTrue(h["job_evidence"])
        self.assertTrue(h["qualification_evidence"])
        self.assertIn("社会教育主事",h["terms"])

    def test_v6_hamanaka_deadline_and_age(self):
        p=Page("https://city.example/job.pdf","job.pdf",
             "令和9年度 浜中町職員採用資格試験案内 社会教育 主事 "
             "受 付 期 間 令和8年12月25日(金)～令和9年1月21日(木) 試 験 日 令和9年1月30日 "
             "受 験 資 格 昭和57年4月2日以降に 生まれた方 社会教育主事になりうる資格 "
             "業務内容 社会教育行政の推進 受付期間 令和8年12月25日(金)～令和9年1月21日(木) "
             "給 与 初任給 大 卒 241,500円",[],True)
        h=candidate(p,"社会教育主事試験案内",1982,45)
        self.assertEqual("2027-01-21",h["deadline"])
        self.assertEqual("生年月日・基準日要照合",h["age_status"])
        self.assertIn(h["tag"],ACTION_TAGS)
        self.assertTrue(h["salary_evidence"])

    def test_v6_regular_source_provenance(self):
        u="https://city.example/"
        parent=Page(u+"index","資格を活かそう(正職員の募集)",
                    "職員募集 保健師 社会教育主事 社会教育士", [("社会教育主事募集要領",u+"alias.pdf")])
        child=Page(u+"job.pdf","job.pdf","社会教育主事 募集要領 応募資格 満45歳以下",[],True)
        hits=[candidate(parent,"",1982,45),candidate(child,"",1982,45)]
        result={"code":"015172","name":"礼文町","prefecture":"北海道","at":"now","status":"部分確認",
                "hits":hits,"aliases":{u+"alias.pdf":u+"job.pdf"}}
        db=sqlite3.connect(":memory:");setup(db)
        changes=record(db,result)
        detail=next(c for c in changes if c["url"]==u+"job.pdf")
        self.assertEqual("正規の可能性（公式一覧と照合）",detail["employment"])
        self.assertEqual(u+"index",detail["employment_source"])
        self.assertEqual("優先確認",detail["tag"])
        self.assertEqual([],record(db,result))
        child.text="社会教育主事 会計年度職員 募集要領 応募資格 満45歳以下"
        result["hits"][1]=candidate(child,"",1982,45)
        detail=next(c for c in record(db,result) if c["url"]==u+"job.pdf")
        self.assertEqual("除外候補",detail["tag"])
        self.assertNotIn("employment_source",detail)

    def test_v6_notify_queue_nonconfigured_accepted_and_failed(self):
        db=sqlite3.connect(":memory:");setup(db)
        db.execute("INSERT INTO outbox(id,message) VALUES ('one','test')")
        with patch.dict(os.environ,{},clear=True):
            s=notify_outbox(db)
            self.assertEqual("認証情報未設定",s["result"])
            self.assertEqual(1,s["pending"])
        with patch.dict(os.environ,{"LINE_CHANNEL_ACCESS_TOKEN":"token","LINE_USER_ID":"uid"}), patch("monitor.httpx.Client") as client:
            post=client.return_value.__enter__.return_value.post
            post.return_value=httpx.Response(401)
            s=notify_outbox(db)
            self.assertEqual(1,s["failed"])
            self.assertEqual(1,s["pending"])
            self.assertEqual(401,s["http_status"])
            post.return_value=httpx.Response(200)
            s=notify_outbox(db)
            self.assertEqual(1,s["accepted"])
            self.assertEqual(0,s["pending"])
            db.execute("INSERT INTO outbox(id,message) VALUES ('two','test')")
            post.return_value=httpx.Response(409)
            self.assertEqual(1,notify_outbox(db)["pending"])
            post.return_value=httpx.Response(409,headers={"x-line-accepted-request-id":"id"})
            self.assertEqual(0,notify_outbox(db)["pending"])

    def test_v6_line_test_only(self):
        with patch.dict(os.environ,{"LINE_CHANNEL_ACCESS_TOKEN":"token","LINE_USER_ID":"uid"}), patch("monitor.httpx.Client") as client:
            client.return_value.__enter__.return_value.post.return_value=httpx.Response(200)
            line_test()
            self.assertEqual(1,client.return_value.__enter__.return_value.post.call_count)

    def test_v6_migration_from_v5_and_seeds(self):
        u="https://city.example/"
        calls=[]
        class Fake:
            def __init__(self,*a): pass
            def close(self): pass
            def get(self,url):
                calls.append(url)
                return Page(url,"公式ページ","公式本文",[])
        a=argparse.Namespace(delay=1,allow_http=False,max_pages=5,basic_pages=2,depth=3,birth_year=1982,target_age=45,birth_date=None)
        row={"code":"016632","name":"浜中町","prefecture":"北海道","homepage":u}
        r=crawl(row,[u+"index"],[],a,Fake,resume={"version":5,"pending":[{"url":u+"detail.pdf","label":"社会教育主事募集要領","lane":"detail","score":160,"depth":2}]})
        self.assertIn(u+"detail.pdf",calls)
        r=crawl(row,[u+"index"],[],a,Fake,resume={"version":6,"pending":[{"url":u+"detail.pdf","label":"社会教育主事募集要領","lane":"detail","score":160,"depth":2}],"done_urls":[u+"index"]})
        self.assertIn(u+"index",[p["url"] for p in r["pages"]])

    def test_v7_non_recruit_documents_and_generic_requirements(self):
        u="https://city.example/"
        for label,path in [
            ("教育委員会会議録", "R8/R810kyouikuiinkaigi.pdf"),
            ("平成30年度点検・評価", "h30_tenkenhyoka.pdf"),
            ("社会教育中期推進計画", "plan.pdf"),
            ("町内事業者の求人", "job.pdf"),
            ("募集要領", "shite_kan/yoko/park.pdf"),
            ("PDF", "kaigiroku/20180122kaigiroku.pdf"),
            ("新着図書案内", "library.pdf"),
        ]:
            self.assertTrue(exclusion_reason(label,u+path))
            self.assertEqual(0,priority(label,u+path,"採用"))
        self.assertGreater(priority("募集要項",u+"20261231.pdf","採用"),0)
        self.assertGreater(priority("PDF",u+"20261231.pdf","採用"),0)
        self.assertGreater(priority("社会教育主事及び社会教育士 (359KB)",u+"a.pdf","採用"),150)
        self.assertGreater(priority("PDF",u+"syakaisyuji.pdf","教育"),150)
        self.assertTrue(exclusion_reason("PDF",u+"a.pdf","教育委員会議事録"))
        self.assertFalse(exclusion_reason("社会教育主事募集",u+"a.pdf","教育委員会議事録"))

    def test_v7_migration_preserves_recruit_and_prunes_noise(self):
        u="https://city.example/"
        calls=[]
        class Fake:
            def __init__(self,*a): pass
            def close(self): pass
            def get(self,url):
                calls.append(url)
                if url==u:
                    return Page(url,"公式ホーム","町の情報",[("職員採用情報",u+"jobs"),("教育委員会",u+"edu"),("新着情報",u+"news")])
                if url==u+"jobs": return Page(url,"職員採用情報","職員採用情報のページ",[("募集要項",u+"new.pdf"),("PDF",u+"20261231.pdf")])
                if url==u+"edu": return Page(url,"教育委員会","教育情報",[("教育委員会会議録",u+"kaigiroku.pdf"),("社会教育計画",u+"plan.pdf")])
                if url==u+"news": return Page(url,"新着情報","新着情報の本文",[])
                return Page(url,"募集要項","社会教育主事 正職員 募集要項 満45歳以下",[],True)
        a=argparse.Namespace(delay=1,allow_http=False,max_pages=12,basic_pages=4,depth=3,birth_year=1982,target_age=45,birth_date=None)
        row={"code":"014567","name":"愛別町","prefecture":"北海道","homepage":u}
        prior={"version":6,"done_urls":[u,u+"jobs"],"pending":[
            {"url":u+"R810kyouikuiinkaigi.pdf","label":"PDF","lane":"detail","score":190,"depth":2},
            {"url":u+"old.pdf","label":"社会教育主事募集要領","lane":"detail","score":190,"depth":2}]}
        r=crawl(row,[],[],a,Fake,resume=prior)
        self.assertTrue(r["basic_complete"])
        self.assertGreaterEqual(r["excluded_nonrecruit"],3)
        self.assertNotIn(u+"R810kyouikuiinkaigi.pdf",calls)
        self.assertNotIn(u+"kaigiroku.pdf",calls)
        self.assertIn(u+"old.pdf",calls)
        self.assertIn(u+"new.pdf",calls)
        self.assertIn(u+"20261231.pdf",calls)

    def test_v7_refresh_and_manual_review(self):
        u="https://city.example/"
        calls=[]
        class Fake:
            def __init__(self,*a): pass
            def close(self): pass
            def get(self,url):
                calls.append(url)
                if url==u: return Page(url,"公式ホーム","町の情報",[("職員採用情報",u+"jobs"),("教育委員会",u+"edu"),("新着情報",u+"news")])
                if url==u+"jobs": return Page(url,"職員採用情報","採用の案内",[("社会教育主事募集要項",u+"job.pdf")])
                if url==u+"edu": return Page(url,"教育委員会","教育情報",[])
                if url==u+"news": return Page(url,"新着情報","新着情報",[])
                raise ValueError("PDFの文字抽出不能（画像PDF等、手動確認）")
        a=argparse.Namespace(delay=1,allow_http=False,max_pages=10,basic_pages=4,depth=3,birth_year=1982,target_age=45,birth_date=None)
        row={"code":"011002","name":"札幌市","prefecture":"北海道","homepage":u}
        prior={"version":VERSION,"done_urls":[u+"jobs",u+"job.pdf"],"pending":[{"url":u+"edu","label":"教育委員会","lane":"basic","score":132,"depth":1}]}
        r=crawl(row,[],[],a,Fake,resume=prior)
        self.assertIn(u+"jobs",calls)
        self.assertIn(u+"job.pdf",calls)
        self.assertTrue(r["errors"][0]["manual"])
        self.assertEqual("詳細未完了",r["detail_status"])
        self.assertTrue(blocked_reason("ページ本文が空または動的レンダリング依存"))
        self.assertEqual("",entry_label(Page(u+"senkyo/oshirase/","お知らせ","選挙情報",[]),"お知らせ"))
        self.assertEqual(u+"%E5%85%AC",canonical(u+"%e5%85%ac"))

    def test_v7_active_candidates_report(self):
        db=sqlite3.connect(":memory:"); setup(db)
        u="https://city.example/"
        h=candidate(Page(u+"active","社会教育主事募集","正職員 社会教育主事募集 応募資格 年齢不問",[]),"",1982,45)
        r={"code":"011002","name":"札幌市","prefecture":"北海道","at":"2026-12-31T19:42:00+09:00","status":"部分確認","hits":[h],"pages":[],"errors":[],"coverage":[],"queue_remaining":0}
        record(db,r)
        with tempfile.TemporaryDirectory() as t:
            out=Path(t)
            report,_=write_report([r],[],"012025 北海道函館市","北海道",out,db)
            self.assertIn("継続確認候補",report)
            with (out/"active_candidates.csv").open(encoding="utf-8-sig",newline="") as f:
                rows=list(csv.DictReader(f))
            self.assertEqual(1,len(rows))
            self.assertEqual(u+"active",rows[0]["url"])
            self.assertIn("要確認",rows[0]["status"])

    def test_v8_direct_and_fallback(self):
        u="https://city.example/"
        calls=[]
        class Fake:
            def __init__(self,*a): pass
            def close(self): pass
            def get(self,url):
                calls.append(url)
                if url==u: return Page(url,"公式ホーム","町の情報",[("職員採用",u+"jobs"),("教育委員会",u+"edu")])
                if url==u+"jobs": return Page(url,"職員採用","採用案内",[("社会教育主事募集",u+"job.pdf"),("採用試験案内",u+"new.pdf")])
                if url==u+"edu": return Page(url,"教育委員会","教育情報",[])
                if url==u+"news": return Page(url,"新着情報","新着情報",[])
                return Page(url,"募集要領","社会教育主事 正職員 募集 応募資格 年齢不問",[],True)
        a=argparse.Namespace(delay=1,allow_http=False,max_pages=18,monitor_pages=10,basic_pages=10,depth=3,birth_year=1982,target_age=45,birth_date=None,mode="monitor")
        row={"code":"011002","name":"札幌市","prefecture":"北海道","homepage":u}
        entries={"採用":[u+"jobs"],"教育":[u+"edu"],"新着":[u+"news"]}
        r=crawl(row,[],[],a,Fake,entries=entries,verified_recruit=True,fingerprints={u+"job.pdf":"old"})
        self.assertEqual("direct",r["strategy"])
        self.assertNotIn(u,calls)
        self.assertIn(u+"job.pdf",calls)
        self.assertIn(u+"new.pdf",calls)
        self.assertLessEqual(r["fetch_count"],10)
        self.assertNotEqual("確認範囲充足",r["status"])
        calls.clear()
        r=crawl(row,[],[],a,Fake,entries=entries)
        self.assertEqual("bootstrap",r["strategy"])
        self.assertIn(u,calls)
        class Failed(Fake):
            def get(self,url):
                if url==u+"jobs": raise ValueError("403 Forbidden")
                return super().get(url)
        calls.clear()
        r=crawl(row,[],[],a,Failed,entries=entries,verified_recruit=True)
        self.assertIn(u,calls)
        self.assertNotIn("採用",r["current_coverage"])

    def test_v8_mode_state_and_cursor(self):
        db=sqlite3.connect(":memory:");setup(db)
        r={"code":"001","name":"試験町","prefecture":"北海道","at":"2026-12-31T09:00:00+09:00","status":"部分確認","pages":[],"hits":[],"errors":[],"pending":[{"url":"https://city.example/job.pdf","lane":"detail"}]}
        record(db,r)
        record(db,{**r,"mode":"monitor","pending":[]})
        self.assertIn("job.pdf",db.execute("SELECT result FROM checks").fetchone()[0])
        self.assertNotIn("job.pdf",db.execute("SELECT result FROM monitor_checks").fetchone()[0])
        db.execute("INSERT INTO cursor VALUES (?,?)",("all","002"))
        db.execute("INSERT INTO cursor VALUES (?,?)",("monitor:all","001"))
        rows=[{"code":x} for x in ("001","002","003")]
        self.assertEqual("003",select_batch(db,rows,"all",1,0,[])[0][0]["code"])
        self.assertEqual("002",select_batch(db,rows,"all",1,0,[],mode="monitor")[0][0]["code"])

    def test_v8_manual_queue_both_modes(self):
        db=sqlite3.connect(":memory:");setup(db)
        u="https://city.example/job.pdf"
        r={"code":"011002","name":"札幌市","prefecture":"北海道","at":"2026-12-30T09:00:00+09:00","status":"部分確認","pages":[],"hits":[],"coverage":[],"queue_remaining":0,"errors":[{"url":u,"reason":"PDFの文字抽出不能","manual":True}]}
        record(db,r)
        m={**r,"mode":"monitor","at":"2026-12-31T09:00:00+09:00","errors":[]}
        record(db,m)
        with tempfile.TemporaryDirectory() as t:
            out=Path(t)
            write_report([],[],"","北海道",out,db,mode="monitor")
            self.assertIn(u,(out/"manual_review.csv").read_text(encoding="utf-8-sig"))
            self.assertIn(r["at"],(out/"manual_review.csv").read_text(encoding="utf-8-sig"))
            record(db,{**m,"pages":[{"url":u,"title":"募集要領"}]})
            write_report([],[],"","北海道",out,db,mode="monitor")
            self.assertNotIn(u,(out/"manual_review.csv").read_text(encoding="utf-8-sig"))

    def test_v8_support_role_reference(self):
        u="https://city.example/support"
        h=candidate(Page(u,"集落支援員（地域学校協働コーディネーター）募集","集落支援員 地域学校協働コーディネーター 募集 応募資格 年齢不問",[]),"",1982,45)
        self.assertIsNotNone(h)
        self.assertNotIn(h["tag"],ACTION_TAGS)
        self.assertEqual("雇用形態要確認（参考）",h["tag"])
        h=candidate(Page(u,"正職員 集落支援員（地域学校協働コーディネーター）募集","正職員 集落支援員 地域学校協働コーディネーター 募集 応募資格 年齢不問",[]),"",1982,45)
        self.assertIn(h["tag"],ACTION_TAGS)

    def test_v8_entry_path_and_robots(self):
        self.assertEqual("",exclusion_reason("教育委員会 会議録 点検評価", "https://city.example/kosodate/kyoikuiinkai"))
        f=Fetcher({"city.example"},0,False)
        try:
            with patch.object(f,"raw",side_effect=ValueError("403 Forbidden")) as raw:
                for path in ("a","b"):
                    with self.assertRaisesRegex(ValueError,"robots.txt取得不能"):
                        f.check_robots("https://city.example/"+path)
                self.assertEqual(1,raw.call_count)
        finally: f.close()

    def test_v8_recheck_no_false_closure(self):
        db=sqlite3.connect(":memory:");setup(db)
        u="https://city.example/job"
        h=candidate(Page(u,"社会教育主事募集","正職員 社会教育主事募集 応募資格 年齢不問",[]),"",1982,45)
        r={"code":"011002","name":"札幌市","prefecture":"北海道","at":"2026-12-31T09:00:00+09:00","status":"部分確認","pages":[],"hits":[h],"errors":[]}
        record(db,r)
        retry={**r,"mode":"monitor","hits":[],"errors":[{"url":u,"reason":"403 Forbidden"}]}
        self.assertEqual([],record(db,retry))
        changes=record(db,{**retry,"errors":[],"pages":[{"url":u}]})
        self.assertEqual(1,len(changes))
        self.assertEqual("再確認時に候補根拠なし（要手動確認）",changes[0]["tag"])

    def test_v9_hakodate_naming_rights_pdf(self):
        u="https://www.city.hakodate.hokkaido.jp/docs/2025072300016/file_contents/file_202699315738_1.pdf"
        p=Page(u,"file_202699315738_1.pdf","(提案募集型)函館市公民館ネーミングライツパートナー募集要領 募集期間 提案は随時受け付ける。応募資格を有する者は法人または法人により構成されたグループとします。",[],True)
        self.assertIsNone(candidate(p,"既知の公式募集要領",1982,45))
        self.assertTrue(exclusion_reason("募集要領",u,"函館市公民館ネーミングライツパートナー募集"))

    def test_v9_hakodate_leader_bank(self):
        u="https://www.city.hakodate.hokkaido.jp/docs/2014031300549/"
        p=Page(u,"生涯学習リーダーバンク登録者および体験講座指導講師募集について | 函館市","生涯学習リーダーバンクは、個人やグループに登録していただく指導者登録制度です。交通費程度の謝礼。",[])
        self.assertIsNone(candidate(p,"生涯学習",1982,45))
        self.assertEqual(0,priority(p.title,u,"教育"))

    def test_v9_job_not_confused_with_program(self):
        p=Page("https://city.example/jobs/1","公民館正規職員募集","公民館正規職員募集 応募資格 年齢不問 業務内容 リーダーバンクの運営 給料月額 250000円",[])
        self.assertIn(candidate(p,"",1982,45)["tag"],ACTION_TAGS)
        p=Page("https://city.example/jobs/2","公民館募集","公民館募集 応募資格 申込期間 交通費程度の謝礼",[])
        self.assertEqual("雇用根拠要確認（参考）",candidate(p,"",1982,45)["tag"])

    def test_v9_hospital_and_fire_entries(self):
        for path in ("hospital/saiyo/","byoin/bosyu/","shobohonbu/saiyo/"):
            u="https://city.example/"+path
            self.assertTrue(exclusion_reason("職員採用",u))
            self.assertEqual("",entry_label(Page(u,"職員採用","職員採用",[]),"職員採用"))
        self.assertEqual("",exclusion_reason("社会教育主事募集","https://city.example/hospital/job"))
        self.assertEqual("",entry_label(Page("https://city.example/museum/oshirase/","お知らせ","博物館のお知らせ",[]),"お知らせ"))
        self.assertEqual("採用",entry_label(Page("https://city.example/shisei/shokuin/saiyo/index.html","職員採用について","職員採用について",[]),"採用"))

    def test_v9_v8_queue_and_poisoned_entries(self):
        u="https://city.example/"
        calls=[]
        class Fake:
            def __init__(self,*a): pass
            def close(self): pass
            def get(self,url):
                calls.append(url)
                if url==u: return Page(url,"公式トップ","市の情報",[])
                if url.endswith("recruit/"): return Page(url,"職員採用","職員採用",[])
                return Page(url,"社会教育主事募集","正職員 社会教育主事募集",[])
        a=argparse.Namespace(delay=0,allow_http=False,max_pages=6,basic_pages=3,depth=3,birth_year=1982,target_age=45,birth_date=None,mode="monitor",monitor_pages=6)
        row={"code":"011002","name":"札幌市","prefecture":"北海道","homepage":u}
        resume={"version":8,"pending":[{"url":u+"job.pdf","label":"社会教育主事募集","lane":"detail","score":160,"depth":1},{"url":u+"hospital/job","label":"採用情報","lane":"detail","score":200,"depth":1}]}
        r=crawl(row,[],[],a,Fake,resume=resume,entries={"採用":[u+"hospital/saiyo/",u+"recruit/"]},verified_recruit=True)
        self.assertEqual("direct",r["strategy"])
        self.assertEqual(u+"recruit/",calls[0])
        self.assertIn(u+"job.pdf",calls)
        self.assertFalse(any("/hospital/" in x for x in calls))

    def test_v9_old_candidates_reclassified_without_losing_history(self):
        db=sqlite3.connect(":memory:");setup(db)
        u="https://city.example/"
        base=candidate(Page(u+"good","公民館正規職員募集","公民館正規職員募集 年齢不問",[]),"",1982,45)
        bad={**base,"url":u+"bad","title":"file.pdf","terms":["公民館"],"tag":"要確認","evidence":["函館市公民館ネーミングライツパートナー募集要領 応募資格を有する者は法人"],"digest":"bad"}
        row={"code":"012025","name":"函館市","prefecture":"北海道"}
        for h in (base,bad):
            db.execute("INSERT INTO findings VALUES (?,?,?,?,?,?)",(row["code"],h["url"],h["digest"],"first","last",json.dumps(h,ensure_ascii=False)))
        db.execute("INSERT INTO entrypoints VALUES (?,?,?,?)",(row["code"],"採用",u+"hospital/saiyo/","now"))
        changes=reclassify_findings(db,[row])
        self.assertEqual(1,len(changes))
        self.assertEqual(NONJOB_TAG,changes[0]["tag"])
        self.assertEqual(("first","last"),db.execute("SELECT first_seen,last_seen FROM findings WHERE url=?",(bad["url"],)).fetchone())
        self.assertIn(json.loads(db.execute("SELECT data FROM findings WHERE url=?",(base["url"],)).fetchone()[0])["tag"],ACTION_TAGS)
        self.assertEqual(0,db.execute("SELECT count(*) FROM entrypoints").fetchone()[0])
        self.assertEqual([],reclassify_findings(db,[row]))


    def test_v10_entry_evidence_and_false_positive(self):
        u="https://city.example/"
        # CMSのタイトルが自治体名だけでも、登録URLと本文の見出し・一覧から判定。
        for path,k,links,heading in [
            ("shisei/shokuin/saiyo/index.html","採用",[("正規職員採用",u+"a"),("職員募集情報",u+"b")],""),
            ("bunka/shakaikyoiku/index.html","教育",[("社会教育事業",u+"a"),("公民館",u+"b")],""),
            ("soshiki/list1-1.html","新着",[],"新着情報"),
        ]:
            page=Page(u+path,"市公式ホームページ","本文情報",links,sections=(heading,),main_links=links)
            self.assertEqual(k,entry_label(page,k,k))
        page=Page(u+"recruit/","市公式ホームページ","ただのページ",[("職員募集",u+"a"),("職員採用",u+"b")],main_links=[])
        self.assertEqual("",entry_label(page,"職員採用","採用"))
        self.assertEqual("",entry_label(Page(u+"recruit/","令和9年度社会教育主事募集","社会教育主事募集",[]),"職員採用","採用"))
        self.assertEqual("採用",entry_path_kind(u+"chosei/jinji_shokuin/index.html"))

    def test_v10_missing_entrances_and_archive_flood(self):
        u="https://city.example/"; calls=[]
        class Fake:
            def __init__(self,*a): pass
            def close(self): pass
            def get(self,url):
                calls.append(url)
                if url==u:
                    return Page(url,"公式ホーム","町の情報",[("新着情報",u+"news/"),("行政情報",u+"chosei/")])
                if url==u+"news/":
                    return Page(url,"新着情報","お知らせ",[("新着情報",u+"news/?d=2026"+str(i)) for i in range(1,13)]+[("新着情報",u+"news/?c="+str(i)) for i in range(10)])
                if url==u+"chosei/":
                    return Page(url,"行政情報","行政情報",[("職員採用情報",u+"jobs/"),("教育委員会",u+"edu/")])
                if url==u+"jobs/":
                    return Page(url,"職員採用情報","採用情報",[("社会教育主事募集",u+"job.pdf")])
                if url==u+"edu/": return Page(url,"教育委員会","教育委員会",[])
                return Page(url,"募集要領","社会教育主事 正職員 募集要項 年齢不問",[],True)
        a=argparse.Namespace(delay=0,allow_http=False,max_pages=7,basic_pages=6,depth=3,birth_year=1982,target_age=45,birth_date=None)
        row={"code":"011002","name":"札幌市","prefecture":"北海道","homepage":u}
        r=crawl(row,[],[],a,Fake)
        self.assertTrue(r["basic_complete"])
        self.assertIn(u+"job.pdf",calls)
        self.assertFalse(any("?d=" in x or "?c=" in x for x in calls))
        self.assertGreater(r["omitted_discovery"],0)
        self.assertEqual("",archive_variant(u+"news/detail.html?content=123"))

    def test_v10_v9_pending_fresh_detail_priority(self):
        u="https://city.example/"; calls=[]
        class Fake:
            def __init__(self,*a): pass
            def close(self): pass
            def get(self,url):
                calls.append(url)
                if url==u: return Page(url,"公式ホーム","町の情報",[("職員採用",u+"jobs")])
                if url==u+"jobs": return Page(url,"職員採用","採用情報",[("採用試験案内",u+"old.pdf"),("採用試験案内",u+"new.pdf")])
                return Page(url,"募集要領","職員採用 募集要項",[],True)
        a=argparse.Namespace(delay=0,allow_http=False,max_pages=3,basic_pages=2,depth=3,birth_year=1982,target_age=45,birth_date=None)
        row={"code":"011002","name":"札幌市","prefecture":"北海道","homepage":u}
        resume={"version":9,"pending":[{"url":u+"new.pdf","label":"採用試験案内","lane":"detail","score":110,"depth":3}],"done_urls":[u+"old.pdf"]}
        r=crawl(row,[],[],a,Fake,resume=resume,fingerprints={u+"old.pdf":"old"})
        self.assertIn(u+"new.pdf",calls)
        self.assertNotIn(u+"old.pdf",calls)
        self.assertTrue(any(x["url"]==u+"old.pdf" for x in r["pending"]))
        self.assertGreater(fiscal_priority("令和9年度採用試験","https://city.example/reiwa9fuyu.html"),fiscal_priority("令和7年度採用試験","https://city.example/reiwa7fuyu.html"))

    def test_v10_blocked_pdf_cooldown_and_preservation(self):
        u="https://city.example/"; calls=[]
        class Fake:
            def __init__(self,*a): pass
            def close(self): pass
            def get(self,url):
                calls.append(url)
                if url==u: return Page(url,"公式ホーム","町の情報",[])
                raise ValueError("robots.txtで対象外")
        a=argparse.Namespace(delay=0,allow_http=False,max_pages=5,basic_pages=3,depth=3,birth_year=1982,target_age=45,birth_date=None)
        row={"code":"011002","name":"札幌市","prefecture":"北海道","homepage":u}
        e={"url":u+"blocked.pdf","label":"募集要項","lane":"detail","reason":"robots.txtで対象外","manual":True,"last_error_at":datetime.now(JST).isoformat()}
        r=crawl(row,[],[],a,Fake,resume={"version":9,"errors":[e],"pending":[{"url":e["url"],"label":e["label"],"lane":"detail","score":100,"depth":2}]})
        self.assertNotIn(e["url"],calls)
        self.assertTrue(r["errors"][0]["deferred"])
        self.assertEqual("詳細未完了",r["detail_status"])

    def test_v10_ocr_opt_in_and_guard(self):
        import io
        from pypdf import PdfWriter
        w=PdfWriter(); w.add_blank_page(width=200,height=200); buf=io.BytesIO(); w.write(buf)
        with self.assertRaisesRegex(ValueError,"文字抽出不能"):
            decode_page("https://city.example/job.pdf",buf.getvalue(),"application/pdf")
        with patch("monitor.ocr_pdf",return_value="社会教育主事 正職員募集 年齢不問 応募資格等は原本確認"):
            p=decode_page("https://city.example/job.pdf",buf.getvalue(),"application/pdf",ocr=True)
            self.assertEqual("ocr",p.text_source)
            self.assertIn("社会教育主事",p.text)
        from monitor import ocr_pdf
        with self.assertRaisesRegex(ValueError,"OCR対象外"):
            ocr_pdf(b"not used",5)

    def test_v10_ocr_empty_candidate_does_not_close_existing(self):
        db=sqlite3.connect(":memory:");setup(db)
        u="https://city.example/job.pdf"
        h=candidate(Page(u,"社会教育主事募集","正職員 社会教育主事募集 応募資格 年齢不問",[]),"",1982,45)
        r={"code":"011002","name":"札幌市","prefecture":"北海道","at":"2026-12-31T09:00:00+09:00","status":"部分確認","pages":[],"hits":[h],"errors":[]}
        record(db,r)
        self.assertEqual([],record(db,{**r,"hits":[],"pages":[{"url":u,"text_source":"ocr"}]}))
        self.assertIn(json.loads(db.execute("SELECT data FROM findings").fetchone()[0])["tag"],ACTION_TAGS)

    def test_v11_ambiguous_entry_keeps_verified_history(self):
        db=sqlite3.connect(":memory:"); setup(db)
        u="https://city.example/jobs/"
        db.execute("INSERT INTO entrypoints VALUES (?,?,?,?)",("011002","採用",u,"old"))
        r={"code":"011002","name":"札幌市","prefecture":"北海道","at":"2026-12-31T23:30:00+09:00","status":"部分確認","pages":[{"url":u,"title":"市公式ホームページ","entry":"","kind":"採用","expected_entry":"採用"}],"hits":[]}
        record(db,r)
        self.assertEqual(("old",),db.execute("SELECT at FROM entrypoints").fetchone())
        record(db,{**r,"pages":[{"url":u,"title":"病院職員募集","kind":"対象外","expected_entry":"採用"}]})
        self.assertEqual(0,db.execute("SELECT count(*) FROM entrypoints").fetchone()[0])

    def test_v11_active_priority_and_v10_migration(self):
        u="https://city.example/"; calls=[]
        class Fake:
            def __init__(self,*a): pass
            def close(self): pass
            def get(self,url):
                calls.append(url)
                if url==u: return Page(url,"公式ホーム","町の情報",[( "職員採用",u+"jobs/")])
                if url==u+"active": return Page(url,"社会教育主事募集","社会教育主事 正職員募集 年齢不問",[])
                if url==u+"jobs/": return Page(url,"職員採用","採用情報",[("社会教育主事募集",u+"pending.pdf")])
                return Page(url,"募集要項","職員採用 募集要項",[],True)
        a=argparse.Namespace(delay=0,allow_http=False,max_pages=4,basic_pages=3,depth=3,birth_year=1982,target_age=45,birth_date=None)
        row={"code":"011002","name":"札幌市","prefecture":"北海道","homepage":u}
        resume={"version":10,"pending":[{"url":u+"pending.pdf","label":"社会教育主事募集","lane":"detail"}]}
        r=crawl(row,[],[u+"active"],a,Fake,resume=resume)
        self.assertEqual(u+"active",calls[0])
        self.assertEqual("本文取得",r["active_checks"][0]["status"])
        self.assertIn(u+"pending.pdf",calls)
        self.assertEqual(4,r["fetch_count"])

    def test_v11_archive_and_unrelated_jobs(self):
        u="https://city.example/"
        self.assertEqual(archive_variant(u+"saiyo/more@docs_3.html"),archive_variant(u+"saiyo/more@docs_3.p2.html"))
        self.assertEqual("",archive_variant(u+"news/detail.html?content=55"))
        p=Page(u+"kaizoe.html","介添員募集","介添員募集 応募資格 教育委員会 生涯学習 図書館司書 学芸員",[])
        self.assertIsNone(candidate(p,"職員採用",1982,45))
        p=Page(u+"saiyo/more@docs_3.p2.html","職員採用情報","学芸員募集 応募資格",[])
        self.assertIsNone(candidate(p,"職員採用",1982,45))
        self.assertTrue(exclusion_reason("申込書",u+"moushikomisyo.pdf"))
        self.assertFalse(exclusion_reason("社会教育主事 募集要領・申込書",u+"application.pdf"))

    def test_v11_ocr_backlog_retry_and_robots_preserved(self):
        u="https://city.example/"; calls=[]
        class Fake:
            def __init__(self,*a): pass
            def close(self): pass
            def get(self,url):
                calls.append(url)
                if url==u: return Page(url,"公式ホーム","町の情報",[])
                return Page(url,"募集要項","社会教育主事 正職員 募集要項",[],True)
        a=argparse.Namespace(delay=0,allow_http=False,max_pages=4,basic_pages=2,depth=3,birth_year=1982,target_age=45,birth_date=None,mode="discover",ocr=True)
        row={"code":"011002","name":"札幌市","prefecture":"北海道","homepage":u}
        e={"url":u+"job.pdf","label":"募集要項","lane":"detail","reason":"PDFの文字抽出不能（画像PDF等、手動確認）","manual":True,"last_error_at":datetime.now(JST).isoformat()}
        robots={**e,"url":u+"blocked.pdf","reason":"robots.txtで対象外"}
        r=crawl(row,[],[],a,Fake,resume={"version":10,"errors":[e,robots]})
        self.assertIn(e["url"],calls)
        self.assertNotIn(robots["url"],calls)
        self.assertTrue(r["errors"][0]["deferred"])

    def test_v11_cms_main_and_registered_path_evidence(self):
        u="https://city.example/"
        p=decode_page(u+"saiyo/index.html",("<html><head><title>市公式サイト</title></head><body><main>補助</main><div id='contents'><h1>採用について</h1><p>採用に関する案内はこちらです。</p><a href='job.pdf'>職員募集要項</a></div></body></html>").encode(),"text/html; charset=utf-8")
        self.assertIn("職員募集要項",p.text)
        self.assertEqual("採用",entry_label(p,"採用","採用"))

    def test_v12_reviewed_registry_complete_and_scoped(self):
        from monitor import entry_scope_ok
        review=json.loads((BASE/"data"/"official_review.json").read_text(encoding="utf-8"))
        with (BASE/"data"/"hokkaido_official_review.csv").open(encoding="utf-8-sig") as f:
            audit=list(csv.DictReader(f))
        self.assertEqual(179,len(audit))
        self.assertEqual(179,len({r["code"] for r in audit}))
        self.assertEqual(123,sum("採用" in item for item in review["entries"].values()))
        self.assertEqual(34,sum("採用" in r["previous_missing"] and "採用" in review["entries"].get(r["code"],{}) for r in audit))
        for k,entries in review["entries"].items():
            for kind,items in entries.items():
                for x in items:
                    self.assertTrue(entry_scope_ok(kind,x["url"]))
                    self.assertFalse(exclusion_reason("",x["url"]))

    def test_v12_reviewed_title_requires_current_page_evidence(self):
        u="https://city.example/jobs/"
        page=Page(u,"自治体ホームページ","採用の情報",[],sections=("自治体の職員を探す",),main_links=[])
        self.assertEqual("採用",entry_label(page,"採用","採用","自治体の職員を探す"))
        self.assertEqual("",entry_label(page,"採用","採用","採用一覧に大きな変更"))
        closed=Page(u,"募集終了","募集終了",[],sections=("自治体の職員を探す",))
        self.assertEqual("",entry_label(closed,"採用","採用","自治体の職員を探す"))

    def test_v12_curated_urls_are_not_preconfirmed(self):
        u="https://city.example/"; job=u+"list/"
        class Fake:
            def __init__(self,*a): pass
            def close(self): pass
            def get(self,url):
                if url==job: raise ValueError("robots.txtで対象外")
                return Page(url,"公式ホーム","町の情報",[])
        args=argparse.Namespace(delay=0,allow_http=False,max_pages=4,basic_pages=3,depth=2,birth_year=1982,target_age=45,birth_date=None,mode="discover",ocr=False)
        row={"code":"012190","name":"紋別市","prefecture":"北海道","homepage":u}
        r=crawl(row,[],[],args,Fake,entries={"採用":[job]},reviewed_entries={job:"採用情報（職員）"})
        self.assertNotIn("採用",r["current_coverage"])
        self.assertEqual("部分確認",r["status"])
        self.assertTrue(any(e["url"]==job for e in r["errors"]))

    def test_v12_entry_labels_and_ocr_filename(self):
        self.assertEqual("採用",entry_kind("採用情報（職員）"))
        self.assertEqual("採用",entry_kind("真狩村職員の募集一覧"))
        self.assertEqual("採用",entry_kind("帯広市職員の採用情報"))
        self.assertEqual("新着",entry_kind("新着更新情報"))
        self.assertEqual("教育",entry_kind("教育委員会・社会教育部"))
        self.assertTrue(ocr_candidate("https://city.example/files/r9saiyou_1.pdf","PDF",""))
        self.assertFalse(ocr_candidate("https://city.example/files/r9saiyou_1.pdf","申込書",""))
        self.assertFalse(ocr_candidate("https://city.example/files/2020.pdf","施設案内",""))

if __name__=="__main__": unittest.main()
