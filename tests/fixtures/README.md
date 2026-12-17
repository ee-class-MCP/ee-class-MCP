# 測試用靜態 HTML

2026-11-26 從 `https://ncueeclass.ncu.edu.tw` 抓取的伺服器原始回應（未執行 JavaScript，和 `httpx` 拿到的一致）。
檔名依 `scripts/capture_fixtures.py`（#9）的規則，由網址路徑產生。

| 檔案 | 路徑 | 內容 |
|---|---|---|
| `dashboard_latestEvent.html` | `/dashboard/latestEvent` | 近期事件（作業與期限） |
| `dashboard_latestEvent_empty.html` | `/dashboard/latestEvent` | 近期事件（沒有資料）。依 ee-class 空表格慣例（參考 `course_homeworkList_42511.html`）由上一檔推導，不是實際擷取；取得真實空白頁後要替換 |
| `dashboard_latestEvent_exam.html` | `/dashboard/latestEvent` | 近期事件（作業與考試；最小化＋去識別化，見下） |
| `dashboard_latestBulletin.html` | `/dashboard/latestBulletin` | 最新公告 |
| `course_40286.html` | `/course/40286` | 課程首頁 |
| `course_examList_40286.html` | `/course/examList/40286` | 測驗列表（15 筆，分數含數字、`0`、`-`、小數，已縮減） |
| `course_exam_13556.html` | `/course/exam/13556` | 單一測驗頁（屬課程 40339，已縮減） |
| `course_material_40286.html` | `/course/material/40286` | 教材列表 |
| `media_doc_257408.html` | `/media/doc/257408` | 單一教材頁（多個附件） |
| `course_bulletin_40286.html` | `/course/bulletin/40286` | 課程公告列表 |
| `bulletin_content.html` | `/bulletin/content/?id=…` | 單一公告內容（公告列表的 `data-url`） |
| `course_discuss_40286.html` | `/course/discuss/40286` | 討論區列表（6 則課程討論＋1 則教材討論，已最小化） |
| `course_discuss_40286_type_homework.html` | `/course/discuss/40286?type=homework` | 作業留言分頁（沒有資料） |
| `course_courseDiscuss_286539.html` | `/course/courseDiscuss/286539` | 討論串（原 PO＋2 則回應，已最小化） |
| `course_homeworkList_40286.html` | `/course/homeworkList/40286` | 作業列表 |
| `course_homeworkList_42511.html` | `/course/homeworkList/42511` | 作業列表（沒有資料） |
| `course_homework_72152.html` | `/course/homework/72152` | 單一作業頁 |
| `course_homework_75575.html` | `/course/homework/75575` | 單一作業頁 |
| `course_homework_73959.html` | `/course/homework/73959` | 單一作業頁（已繳交，有附件） |
| `course_homework_75167.html` | `/course/homework/75167` | 單一作業頁（草稿） |
| `course_homework_76598.html` | `/course/homework/76598` | 單一作業頁（未繳交） |

`73959`、`75167`、`76598` 三頁於 2026-12-14 由另一帳號以瀏覽器 view-source 擷取，已依下方規則去識別化。

首頁 `dashboard.html`（`/dashboard`）由 #9 提供，這裡不重複放。
它和上面的檔案來自不同帳號，所以兩邊的課程清單不一定相同。

## 寫解析器時注意

- `/course/homeworkList/{課程代號}` 是實際存在的作業列表網址。
- 原始 HTML 的屬性多用單引號。
- 公告列表的連結是 `href='####'`，真正的網址在 `data-url`。

## 已替換的內容

只換內容，標籤與 class 未更動。

| 原內容 | 替換值 |
|---|---|
| 姓名 | `使用者NN` |
| 學號、手機 | `100000000`、`0900000000` |
| email | `redacted@example.com` |
| `userId` / `poster` / `ouid` | `0` |
| `ajaxAuth`、`auth`、`anticsrf`、`tempPath`、`evercamTempPath`、`nonce` | `REDACTED` |
| `/download/`、`/sysdata/` 路徑中的雜湊碼 | `0000000000000000` |
| 外部連結 | `https://example.com/link` |
| 等級、積分與作業批改分數 | `0`（或 `0 分`） |
| 小組名稱 | `第 1 組` |
| 學生繳交附件檔名與 `/filedownload/<id>` | `submission_<作業編號>.<副檔名>`、`/filedownload/900000N` |

公告標題、公告內文與作業說明已換成假文字（`測試公告 NN`、`測試公告內文 N`、`測試作業說明 N`）。
課程名稱、作業名稱與教材名稱保留原文。

`dashboard_latestEvent_exam.html` 由另一個帳號的 `/dashboard/latestEvent` 縮減而成：
只保留 `#recentEventTable` 整張表與最小 HTML 骨架，頁首、側欄、script、使用者名稱等全部移除。
事件標題換成 `測試作業 N`、`測試考試 N`，課名換成 `測試課程 A`～`D`（同一門課同一個假名）；
作業、考試、課程代號與日期時間保留原值。

## 測驗 fixture（#28）

`course_examList_40286.html` 與 `course_exam_13556.html` 由真實頁面縮減而成：

- 列表頁只保留 `#examListTable` 整張表與最小 HTML 骨架。單一測驗頁只保留 body class、麵包屑（含課程連結）、標題區與測驗資訊 `dl`。
- 頁首、側欄、script、style、meta、使用者名稱、token 與 `ajaxAuth` 等全部移除。
- 測驗標題換成 `測試測驗 N`，說明換成 `測試測驗說明 1`，課名換成 `測試課程 A`。
- 測驗與課程代號、日期時間、分數、成績比重、滿分與及格保留原值。

## 檔案下載錯誤頁

ee-class 有三種下載網址：

| 路徑 | 出現在哪裡 |
|---|---|
| `/media/docDownload/<id>/?auth=…` | 能在網頁即可展開看的pdf檔 |
| `/media/download/<id>/?auth=…` | 能在網頁即可展開看的ppt檔 |
| `/filedownload/<id>` | 作業或教材的附件位置，必須下載才能展開看 |

| 檔案 | 路徑 | 情況 | 狀態碼 | 內容 |
|---|---|---|---|---|
| `media_docDownload_not_found.html` | `/media/docDownload/99999999` | 媒體不存在 | 200 | 純文字 `媒體不存在` |
| `media_download_not_found.html` | `/media/download/99999999` | 媒體不存在 | 200 | 純文字 `媒體不存在` |
| `filedownload_not_found.html` | `/filedownload/99999999` | 檔案不存在 | 403 | 完整錯誤頁，`.errorMsg` 內為「檔案不存在」 |
| `media_docDownload_forbidden.html` | `/media/docDownload/257408/` | 權限不足 | 200 | 純文字 `您的權限無法閱讀此頁面` |
| `media_download_forbidden.html` | `/media/download/257408` | 權限不足 | 200 | 純文字 `此媒體未開放下載` |
| `filedownload_forbidden.html` | `/filedownload/2793904` | 權限不足 | 403 | 完整錯誤頁，`.errorMsg` 內為「權限不足」 |

### 寫下載程式時注意

- `/media/download`、`/media/docDownload` 出錯時回傳 `200 OK`、`Content-Type: text/html; charset=UTF-8`，內容只有一行純文字，沒有 HTML 標籤。**不能只靠狀態碼判斷下載是否成功**，否則會把錯誤訊息存成檔案。
- `/filedownload` 出錯時回傳 `403`，內容是完整的 ee-class 錯誤頁。「檔案不存在」和「權限不足」的頁面結構相同，`body` 的 class 都有 `body-layout-error`，只差在 `<title>` 與 `.errorMsg` 的文字。所以只看狀態碼分不出原因，要讀錯誤訊息。
- `/media/docDownload` 的網址帶有 `auth` 參數，屬於登入憑證，不可寫進 log、fixture 或 issue。

## 討論區 fixture（#27）

上面三個 `course_discuss*` / `course_courseDiscuss*` 檔案不是原始回應，是依真實頁面的結構重建的最小版本：

- 只保留解析器需要的區塊（麵包屑的課程連結、分頁計數、列表每一列、討論串每一樓的樓層／作者／時間／按讚數／內文／附件區），頁首、側欄、`<script>`、`<style>`、`<meta>`、回應表單與所有 token 都已刪除。
- 列表的列、討論串的 `.post` 沿用原本的 class 與屬性（`data-id`、`data-lastPostTime`、`data-sn`、`title` 等）。
- 姓名依出現順序換成 `使用者01`、`使用者02`…（同一人同一代號，三個檔案之間一致）。討論標題換成 `測試討論 N`、內文換成 `測試討論內文 N`（保留多行結構）、課名換成 `測試課程 A`。大頭貼已移除。
- 數字 ID、日期時間、回應數與按讚數保留原值。
- 討論串的原 PO 補了一個附件區塊（`測試附件 1.pdf`，`/filedownload/2809051`）。列表與討論串樣本本身沒有附件，這段結構取自同系統另一篇有附件的討論串（`.fs-filelist`），檔名與大小為假資料。
- 教材討論列（`/media/doc/{教材}#cmt{留言}`）的標題欄是留言內文片段，不是標題。
- 列表的相對時間（例如 `2 天前, …`）不會出現在這些檔案中，解析器改讀 `data-lastPostTime` 與 `title`。
- 小組留言分頁（`?type=team`）沒有真實樣本，解析器的判斷依據是推測，只用 inline HTML 測試。

## 繳交作業各狀態 fixture（#46）

2026-12-16 全部由瀏覽器手動另存真實頁面原始碼（`view-source` 與框架原始碼），再依上方規則完成去識別化；**13 份皆為真實頁面快照，無任何手工推導或合成之最小 HTML**。

| 檔案 | 頁面路徑 | 代表狀態 | 來源標註 |
|---|---|---|---|
| `course_homework_76640_not_submitted.html` | `/course/homework/76640` | 未繳交（含可點擊「交作業」入口） | 真實頁面另存去識別化 |
| `homework_editReport_76640_create.html` | `/homework/editReport/?homeworkId=76640&…` | 第一次交作業表單 iframe（FR-001） | 真實頁面另存去識別化 |
| `course_homework_76640_draft.html` | `/course/homework/76640` | 暫存中（含「(作業編輯中，尚未繳交)」與「檢視 / 修改我的作業」） | 真實頁面另存去識別化 |
| `homework_report_76640_draft.html` | `/homework/report/1898030/` | 暫存中（有「繳交」「編輯」「刪除」鍵） | 真實頁面另存去識別化 |
| `course_homework_73959_submitted.html` | `/course/homework/73959` | 已繳交（含「檢視 / 修改我的作業」連結） | 真實頁面另存去識別化 |
| `homework_report_73959_submitted.html` | `/homework/report/1850078/` | 已繳交（含「此作業已繳交」提示列與「收回作業」按鈕；該作業已批改，故按鈕帶 `disabled` 與 `title="作業已批改，無法收回"`） | 真實頁面另存去識別化 |
| `homework_report_76598_submitted.html` | `/homework/report/1896773/` | 已繳交且未批改（含「此作業已繳交」提示列與可點擊的「收回作業」按鈕，無「編輯」「刪除」） | 真實頁面另存去識別化 |
| `homework_report_76598_withdrawn.html` | `/homework/report/1896773/` | 收回後（含「作業編輯中，尚未繳交」、「繳交」「編輯」與保留附件，**沒有刪除鍵**） | 真實頁面另存去識別化 |
| `homework_editReport_76598_edit.html` | `/homework/editReport/?id=1896773&homeworkId=76598&…` | 編輯作業表單 iframe（FR-007） | 真實頁面另存去識別化 |
| `course_homework_75556_locked.html` | `/course/homework/75556` | 不可修改（連結文字為「檢視我的作業」） | 真實頁面另存去識別化 |
| `homework_report_75556_locked.html` | `/homework/report/1855108/` | 不可修改（無狀態提示列、無任何操作按鈕） | 真實頁面另存去識別化 |
| `course_homework_77063_non_leader.html` | `/course/homework/77063` | 分組作業非組長（「交作業」停用，註「此作業為小組作業，只有組長能夠繳交」） | 真實頁面另存去識別化 |
| `course_homework_74049_expired.html` | `/course/homework/74049` | 截止未交（額外樣本：已截止不允許遲交，「交作業」停用，註「這份作業設為不允許遲交，已經過了繳交期限，無法交作業」） | 真實頁面另存去識別化 |

### 實測結論與開發注意事項（#46）

以下為 2026-12-16 真實 ee-class 頁面實測確認之行為，供狀態判斷與表單操作開發對照：

- **A1 成立（第一次交作業表單與編輯表單相同）**：`homework_editReport_76640_create.html` 與 `homework_editReport_76598_edit.html` 皆使用同一張 `#media-edit-form` 表單，欄位（`title`、`content`、`files[]`、隱藏欄位 `action` 與 `anticsrf`）與按鈕（「繳交」「暫存」「取消」「上傳檔案」）完全相同。差異僅在：
  - 外層 modal 標題：第一次為「交作業」，編輯為「編輯作業」。
  - 預設標題：個人作業為「姓名_作業名」，分組作業為「組名_作業名」。
  - 表單 `action` 與上傳元件 `fetchUrl`：第一次 `id=` 為空、抓 `tempItems`（`tempPath`）；編輯帶既有 `id={report_id}`、抓 `attachItems`（`pageId=report.{report_id}`）。
- **A3 成立（刪除暫存與繳交、收回皆為瀏覽器原生確認視窗）**：
  - 繳交：`confirm("確定要送出繳交?")`（`report-submit-alert`）
  - 收回作業：`confirm("收回作業繼續修改?")`
  - 刪除暫存：`confirm("確定要刪除嗎?")`（`delete-alert`），確認後 POST `/ajax/sys.pages.homework_report/deleteReport/` 並回到 `/course/homework/{id}`（按鈕恢復為「交作業」）。
  - 使用 Playwright 操作上述按鈕前須先掛載 `page.on("dialog")` 接受確認視窗。
- **空表單不可暫存亦不可繳交**：內文（`content`）為空且附件數（`#media-edit-form_collapse_filelist li`）為 `0` 時，點擊「暫存」或「繳交」皆會跳出瀏覽器原生 `alert("無法送出，請填寫內容或上傳檔案")`（`course-homework-need-content`），不送出表單亦不建立暫存。
- **編輯表單既有內容與附件載入方式**：
  - `homework_editReport_76598_edit.html` 對應之實測作業僅有附件、未填正文，故 `textarea[name="content"]` 原本為空。
  - 伺服器原始 HTML 中的 `#media-edit-form_collapse_filelist` 初始為空；既有附件由前端 `uploadModal` 呼叫 `fetchUrl`（`/ajax/sys.pages.attach_get/attachItems/?pageId=report.{report_id}&fileSource=homework&...`）取得後，再由頁內 `renderlist()` 樣板渲染至 `#media-edit-form_collapse_filelist`，每個附件附有個別刪除鍵 `<button type='button' class='close' data-role='delete' data-id='{%= o.data.id %}'>&times;</button>`。
  - `uploadModal`／`uploadArea` 設定確認單檔上限 `maxFileSize` 為 `524288000` bytes（500 MiB），分塊上限 `maxChunkSize` 為 `10000000`。
- **已繳交與已批改差異**：`homework_report_73959_submitted.html` 雖具「此作業已繳交」提示列與「收回作業」按鈕，但因該作業已批改，按鈕帶有 `disabled` class 與 `title="作業已批改，無法收回"` 且點擊事件為空操作；未批改之已繳交頁則為可點擊的「收回作業」按鈕（無 `disabled`，見 `homework_report_76598_submitted.html`）。
- **收回後狀態**：收回作業後頁面回到「作業編輯中，尚未繳交」，原本上傳的附件保留（見 `homework_report_76598_withdrawn.html` 的 `.fs-filelist`），工具列僅留「編輯」而**不再顯示「刪除」**（重新整理後亦無）。
