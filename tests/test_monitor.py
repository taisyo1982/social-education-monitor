import argparse
import sqlite3
import unittest
from datetime import date
from pathlib import Path
from monitor import (BASE, Page, age_label, candidate, crawl, decode_page,
                     read_registry, record, select_batch, setup)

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
        self.assertNotIn(home,[p["url"] for p in continued["pages"]])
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

if __name__=="__main__": unittest.main()
