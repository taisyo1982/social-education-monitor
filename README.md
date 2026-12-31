# 全国自治体 社会教育系正規職員 採用監視 v0.3

2026年12月31日作成。個人用の求人調査支援システムです。応募可否は必ず自治体の最新の公式募集要項で確認します。

## v0.3 更新内容（既存v0.2への上書き）

更新用ZIPは5ファイル（monitor.py, data/seeds.json, data/entrypoints.json, tests/test_monitor.py, README.md）です。自治体台帳、state/、ワークフロー、LINE Secretsは変更しません。

- 公式採用・社会教育などの入口候補を15自治体・28 URL、その他既知の公式ページを含め23道内自治体に設定。全179自治体の手動登録完了ではありません。
- `data/entrypoints.json` は分類付き手動登録台帳。実際に取得して分類を確認できた入口だけをSQLiteに蓄積し、次回の巡回で優先する。
- `state/entrypoints.csv` は自動記録した入口URLの一覧。採用・教育・新着を個別に集計し、今回・探索累積の確認範囲を区別する。
- 入口と公式トップは再調査時も再取得し、探索残消化中の新着確認を継続する。登録入口は分類ごとに最大3件を自動追加する。
- 求人と無関係のRSS/XML、職員紹介、過年度アーカイブを抑制。追跡パラメータを除去し、リダイレクト先URLの二重計上を防ぐ。初回の未知の別名URLへの接続自体は発生しうる。
- 採用予定日を生年月日条件として抽出しないよう改善。条件の文脈が判別できない場合は要確認。
- 初回のv0.3再調査で旧探索キューを作り直す。巡回カーソル、過去の候補履歴、報告は残す。新しい判定の影響で再検出が起こる可能性あり。
- 確認範囲充足は設定された探索範囲内での入口確認と探索残・取得失敗の有無による。全サイトの全ページを保証するものではない。取得不可、画像PDF、動的ページは未確認とする。
- 14件の自動テスト合格。GitHubでの実動作は未検証。公式ページの到達性は実行時に確認する。

**既存環境への導入:** Actionsが停止中で、作業ツリーがクリーンなことを確認して `git pull --ff-only`。更新ZIPを現在のリポジトリ直下に展開し、次を実行。

```powershell
git add monitor.py data/seeds.json data/entrypoints.json tests/test_monitor.py README.md
git commit -m "Upgrade monitor to v0.3"
git push
```

pushがfetch firstで拒否された場合はActionsの終了を確認し、`git pull --rebase origin main`、成功後に`git push origin main`。強制pushしないでください。手動実行はscope=北海道、batch=10を推奨。

## v0.2 更新内容（過去の記録）

この更新用ZIPは、既存のv0.1に上書きするためのものです。含まれるファイルは本体、公式ページのシード、テスト、READMEのみです。台帳、state/、GitHub Actionsの設定、LINEのSecretsは変更しません。

1. GitHub Actionsの実行中でないことを確認する。
2. 既存リポジトリのPowerShellで `git status` を確認し、意図しない変更がある場合は立ち止まる。
3. `git pull --ff-only` でActionsが保存した巡回履歴を取り込む。エラーなら先に解決する。
4. 更新ZIPを既存リポジトリの直下へ展開して4ファイルを上書きする（新規フォルダを作らない）。
5. `git add monitor.py data/seeds.json tests/test_monitor.py README.md`、`git commit -m "Upgrade monitor to v0.2"`、`git push`。
6. ActionsのRun workflowから、scope=北海道、batch=5〜10で手動実行。前回カーソルが保存されていれば、その次から再開する。

主な変更:

- 合格発表、試験結果、教員採用、申込書類などを探索・候補から除外。
- 採用、教育委員会、新着の入口を先に探索。札幌、函館、小樽、旭川、室蘭の確認用公式URLを登録。
- 単一職種の募集要領から年齢上限、元号・西暦の生年月日条件、年だけ省略された期間末日、随時募集を抽出。
- 複数職種の募集一覧で他職種の年齢等を流用しない。社会教育主事の詳細が未取得なら、見落とさないために要確認として通知する。
- 学芸員・司書のみ、年齢上限対象外、終了日候補、有期などは別枠に保存して優先通知から除外する。
- 同一本文の重複と、個別募集まで取得した一覧ページの重複通知を抑制する。異なる文面の同一募集は完全には統合できない。
- 旧版の未完了探索キューは再調査時に一度作り直す。カーソル、SQLiteの既存記録は維持する。判定方式変更により、一部の求人が更新扱いになることがある。
- 未確認自治体の再調査は通常巡回・重点巡回でも引き継ぎ、累積台帳に巡回記録のある件数を表示する。

**未対応・注意:** TLS証明書やrobots.txtの制限を回避しない。アクセス不能URLは公式の移転先が確認できるまで未確認。OCR、動的ページ、検索エンジンの横断自動検索、主要都市の距離推定は未実装。求人判定は補助であり、通知がないことは求人なしを意味しない。GitHub上での実行は更新後に検証する。

## 何ができるか

- J-LISの自治体コード・公式サイト掲載ホストを突合した **1,741市区町村**（北海道179、東京都特別区23を含む）を固定順で巡回
- 47都道府県の公式サイトを横断チェック（検索エンジンの横断検索とは異なる）
- 公式サイトの採用、新着、社会教育・教育委員会関連のリンクを探索し、HTML・テキストPDFを抽出
- 社会教育主事・社会教育士、公民館、生涯学習、青少年教育、地域学校協働、文化・スポーツ等を候補抽出
- 正規／有期の可能性、年齢条件、締切・給与・職務の根拠を保存。昭和57年（1982年）生まれ・45歳前後を優先
- 検出内容をハッシュ化し、新規・変更だけを報告
- SQLiteで巡回位置、再確認対象、探索残、検出済み求人を保存
- 不達・PDF文字抽出不能・探索上限到達等を「未確認」または「部分確認」と明示。再確認枠で探索残と失敗URLを再開
- LINE Messaging API の設定があれば毎回通知。候補なしでも報告
- GitHub Actionsで定時実行、データ保存、失敗時の通知を構成

## 初期構成

| ファイル | 用途 |
|---|---|
| monitor.py | 巡回・候補抽出・報告・通知を行う本体 |
| data/municipalities.csv | 全国自治体コード、名称、公式ホームページ候補URL、出典 |
| data/prefectures.csv | 47都道府県のホームページ候補URL |
| data/seeds.json | 既知の採用・社会教育等の公式ページ（手動追加可） |
| data/entrypoints.json | 分類付き公式入口候補（採用・教育・新着） |
| .github/workflows/monitor.yml | 定時実行、手動実行、記録保存、失敗通知 |
| requirements.txt | 必要ライブラリ |
| tests/test_monitor.py | 14件の自動テスト（台帳、年齢、雇用区分、HTML、巡回再開、差分、誤検出対策） |
| state/ | 実行後にSQLite・報告書等が作成される |

## 導入手順（GitHub Actions、Windows利用想定）

既存の公民館ホームページ監視システムとは別の **非公開リポジトリ** を推奨します。
この版では Cloud Run・Firestore を新設せず、GitHub ActionsとSQLiteで先に検証します。既存のLINE通知アカウントを用いることもできますが、個人用と業務用を分離してください。

1. ZIPを展開します。
2. GitHubで新しいPrivateリポジトリ（例 social-education-monitor）を作成します。空のリポジトリとし、READMEの自動追加は不要です。
3. 展開した social-education-monitor フォルダで PowerShell を起動し、次を実行します。
   Gitが未導入の場合は先にGit for Windowsを導入してください。<YOUR_ACCOUNT> は自分のGitHubユーザー名に置き換えます。

   ```powershell
   git init
   git add .
   git commit -m "Initial recruitment monitor"
   git branch -M main
   git remote add origin https://github.com/<YOUR_ACCOUNT>/social-education-monitor.git
   git push -u origin main
   ```

   ※ PowerShellでは <YOUR_ACCOUNT> を実際のユーザー名に置き換えてから実行してください。
   ※ 既存のリポジトリへの上書きは想定していません。
4. GitHubの Settings → Actions → General でActionsが許可され、Workflow permissionsの内容書き込みがポリシー上許可されているか確認します。ワークフロー定義には contents: write を指定しています。保護ブランチ等の設定で状態ファイルをpushできない場合、運用を始める前に解決してください。
5. LINE通知を使う場合、Settings → Secrets and variables → Actions → New repository secret に次の二つを登録します。

   | Secret名 | 値 |
   |---|---|
   | LINE_CHANNEL_ACCESS_TOKEN | Messaging APIチャネルアクセストークン |
   | LINE_USER_ID | 自分のLINEユーザーID |

   トークンやユーザーIDはチャットやソースコードに貼らずSecretsに登録してください。
   LINE DevelopersのMessaging APIが有効で、送信先が受信できる設定であることを確認します。
   LINE未設定でも巡回とファイル保存は可能ですがLINE通知は行われません。
6. Actions → 社会教育採用監視 → Run workflow を開き、scope=北海道、batch=5 で試験実行します。重点自治体の追加チェックも行います。
7. 実行後に Actions のログと state/latest.md を確認します。北海道の数自治体でURL発見・PDF・年齢条件が実際に取得できるかを検証してください。
8. スケジュールは初期状態で毎日日本時間08:18ごろに全域を100自治体ずつ巡回する設定です。初回の北海道試験を終えるまで全国実行を開始したくない場合は、Actionsの画面でワークフローを無効化するか、日次実行設定を導入時に外してください。時刻はGitHubの負荷により遅延することがあります。

北海道試験と全国巡回のカーソルは別管理です。全国初回は札幌市から開始します。全国の通常巡回は1,741÷100で18回、別途重点・再確認・都道府県横断を実行します。未確認が残れば18回で完全確認とはなりません。

## PCで手動実行する場合

Python 3.12が利用できるPowerShellで、展開したフォルダに移動して実行します。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe monitor.py --scope 北海道 --batch 5 --max-pages 12 --state state-test
```

通常の実行例（全国、都道府県横断あり）:

```powershell
.\.venv\Scripts\python.exe monitor.py --scope all --batch 100 --prefectures
```

- `--retry 8`：前回部分・未確認自治体を最大8件追加
- `--max-pages 18`：自治体ごとの探索上限（robots.txtやリダイレクトは別）
- `--workers 6`：並行自治体数
- `--delay 1.2`：同一オリジンへの接続間隔
- `--birth-year 1982 --target-age 45`：年齢の初期値
- `--birth-date YYYY-MM-DD`：必要に応じて生年月日をローカル指定（同一年のみ、リポジトリ等に公開しない）
- `--notify`：環境変数にLINE認証情報が設定されている場合のみ送信
- `--allow-http`：HTTPだけの公式サイトにアクセスする場合の明示的な許可。既定はHTTPSのみ

## 出力の読み方

- `state/latest.md` ：今回の報告。自治体ごとの確認URL、未取得URL、候補根拠、次回開始コード。
- `state/latest.json` ：同じ結果の機械可読データ。
- `state/coverage.csv` ：各自治体の最新確認日時と状態。
- `state/monitor.sqlite3` ：巡回位置と候補履歴等。削除すると新規判定と巡回記録がリセットされます。

「確認範囲充足」＝採用・教育・新着の区分に相当するページを取得し、設定内の探索残と取得エラーがない状態。サイト全ページを読んだ保証ではありません。
「部分確認」＝本文取得は成功したが未取得・探索残・対象区分の不足等がある状態。
「未確認」＝本文取得なし。
「候補」＝公式ページ内のキーワード等から要確認情報を抽出したもの。求人がないことの保証ではありません。

## 制約と次の改善

- 全国台帳はJ-LIS掲載のホストからHTTPSのトップページ候補を組み立てたものです。1,741件の出典・名称・コードの対応は確認済みですが、すべてのURLの現時点の到達性、サイト移転、トップURLのパスは未検証です。
- 公式サイトへの実行環境からの接続はDNS制限により今回テストできませんでした。公開ネットワークにアクセスできるPCまたはGitHub Actionsで試験実行し、取得率を確認してください。
- サイトマップ、採用一覧等からのリンク探索方式です。JavaScript必須ページ、検索フォームのみの情報、画像PDF、暗号化PDF、深すぎる階層等は取りこぼす可能性があります。
- PDFやHTMLの複数職種が混在する場合、年齢・給与と職種の対応付けが不正確になり得ます。自動判断は候補抽出にとどめています。終了・有期・年齢対象外の候補も詳細報告に残ります。
- 47都道府県横断は公式サイトのリンク探索です。各都道府県内の自治体全件の再調査や、外部検索エンジンの検索APIは未実装です。
- robots.txtを尊重し、TLSを検証します。禁止・障害・非登録ドメインへの移転は要確認。明らかなアクセス制限は回避しません。
- URL移転が確認できた際は、信頼できる公式情報に基づき data/seeds.json に追加し、必要なら台帳ホームページを更新します。
- 年齢、締切、雇用形態の高度な解析、OCR、検索API利用、都道府県公式サイトの自治体採用リンクの抽出、専用ダッシュボードは次期段階です。
- GitHub Actionsの実行時間・利用枠、LINEの送信上限は契約により異なります。最初の試験実行時間と使用量を確認して巡回数を調整してください。
- ワークフローが実行されなかった場合の通知はこの仕組み単体では保証できません。独立した死活監視または既存のChatGPT定期タスクを併用してください。強制キャンセルやタイムアウト時には失敗通知ステップも実行されない場合があります。

## 台帳の根拠（2026年12月31日取得）

- J-LIS 全国自治体マップ検索: https://www.j-lis.go.jp/spd/map-search/cms_1069.html
- J-LIS 地方公共団体コード住所一覧: https://www.j-lis.go.jp/spd/code-address/jititai-code.html
- 全国町村会: https://www.zck.or.jp/ （市町村計1,718）
- 各自治体行の map_source / code_source 列に対応する出典を記録しています。

本システムは自治体の募集要項の公開情報を取得するための補助ツールです。求人の存在・応募資格・採用可能性を保証しません。
