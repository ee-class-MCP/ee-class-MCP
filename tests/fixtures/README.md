# 測試用靜態 HTML

2026-11-26 從 `https://ncueeclass.ncu.edu.tw` 抓取的伺服器原始回應（未執行 JavaScript，和 `httpx` 拿到的一致）。
檔名依 `scripts/capture_fixtures.py`（#9）的規則，由網址路徑產生。

| 檔案 | 路徑 | 內容 |
|---|---|---|
| `dashboard_latestEvent.html` | `/dashboard/latestEvent` | 近期事件（作業與期限） |
| `dashboard_latestBulletin.html` | `/dashboard/latestBulletin` | 最新公告 |
| `course_40286.html` | `/course/40286` | 課程首頁 |
| `course_material_40286.html` | `/course/material/40286` | 教材列表 |
| `media_doc_257408.html` | `/media/doc/257408` | 單一教材頁（多個附件） |
| `course_bulletin_40286.html` | `/course/bulletin/40286` | 課程公告列表 |
| `bulletin_content.html` | `/bulletin/content/?id=…` | 單一公告內容（公告列表的 `data-url`） |
| `course_homeworkList_40286.html` | `/course/homeworkList/40286` | 作業列表 |
| `course_homeworkList_42511.html` | `/course/homeworkList/42511` | 作業列表（沒有資料） |
| `course_homework_72152.html` | `/course/homework/72152` | 單一作業頁 |
| `course_homework_75575.html` | `/course/homework/75575` | 單一作業頁 |
| `course_discuss_40286.html` | `/course/discuss/40286` | 討論區列表（6 則課程討論＋1 則教材討論，已最小化） |
| `course_discuss_40286_type_homework.html` | `/course/discuss/40286?type=homework` | 作業留言分頁（沒有資料） |
| `course_courseDiscuss_286539.html` | `/course/courseDiscuss/286539` | 討論串（原 PO＋2 則回應，已最小化） |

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
| `ajaxAuth`、`auth`、`anticsrf` | `REDACTED` |
| `/download/`、`/sysdata/` 路徑中的雜湊碼 | `0000000000000000` |
| 外部連結 | `https://example.com/link` |
| 等級與積分 | `0` |

公告標題、公告內文與作業說明已換成假文字（`測試公告 NN`、`測試公告內文 N`、`測試作業說明 N`）。
課程名稱、作業名稱與教材名稱保留原文。

## 討論區 fixture（#17）

上面三個 `course_discuss*` / `course_courseDiscuss*` 檔案不是原始回應，是依真實頁面的結構重建的最小版本：

- 只保留解析器需要的區塊（麵包屑的課程連結、分頁計數、列表每一列、討論串每一樓的樓層／作者／時間／按讚數／內文／附件區），頁首、側欄、`<script>`、`<style>`、`<meta>`、回應表單與所有 token 都已刪除。
- 列表的列、討論串的 `.post` 沿用原本的 class 與屬性（`data-id`、`data-lastPostTime`、`data-sn`、`title` 等）。
- 姓名依出現順序換成 `使用者01`、`使用者02`…（同一人同一代號，三個檔案之間一致）；討論標題換成 `測試討論 N`、內文換成 `測試討論內文 N`（保留多行結構）、課名換成 `測試課程 A`。大頭貼已移除。
- 數字 ID、日期時間、回應數與按讚數保留原值。
- 討論串的原 PO 補了一個附件區塊（`測試附件 1.pdf`，`/filedownload/2809051`）。列表與討論串樣本本身沒有附件，這段結構取自同系統另一篇有附件的討論串（`.fs-filelist`），檔名與大小為假資料。
- 教材討論列（`/media/doc/{教材}#cmt{留言}`）的標題欄是留言內文片段，不是標題。
- 列表的相對時間（例如 `2 天前, …`）不會出現在這些檔案中；解析器改讀 `data-lastPostTime` 與 `title`。
- 小組留言分頁（`?type=team`）沒有真實樣本，解析器的判斷依據是推測，只用 inline HTML 測試。
