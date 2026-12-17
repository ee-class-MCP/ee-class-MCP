---
name: eeclass-homework-pipeline
description: >-
  End-to-end NCU ee-class homework pipeline via eeclass-mcp tools: authenticate,
  list courses and assignments, read assignment prompt and download attachments,
  complete the homework, confirm with the user, and save draft or submit.
---

# NCU ee-class 一條龍作業 Pipeline

當使用者要求「自動查作業、抓題目與附件、寫完並繳交（或存草稿）」時，嚴格依下列步驟執行：

## 1. 確認登入狀態
1. 呼叫 `get_auth_status`。
2. 若 `authenticated` 為 `false`，呼叫 `login`（不帶任何參數；帳密由伺服器端 `.env` 讀取）。
3. 絕不在對話中向使用者索取或接收學號、密碼或 Cookie。

## 2. 尋找目標作業
1. 呼叫 `list_current_courses`（可依課程名稱過濾 `title`）取得 `course_id`。
2. 呼叫 `get_course_assignments(course_id)` 列出該課程所有作業與 `status`（`not_submitted`、`drafted`、`submitted`、`graded`）。
3. 若有多個未繳交作業或使用者未指定明確作業，先列出清單請使用者確認要處理哪一個 `assignment_id`。

## 3. 讀取題目說明與下載附件
1. 呼叫 `get_assignment_detail(assignment_id)` 取得完整作業說明（`content` Markdown）、截止時間與 `attachments`。
2. 若 `attachments` 非空，針對每個附件呼叫 `download_attachment(download_url, filename)` 下載至本機 `EECLASS_DOWNLOAD_DIR`。
3. 讀取下載下來的檔案（程式碼、文件、說明書等）以取得完整題目要求。

## 4. 撰寫與產出作業內容
1. 依題目要求完成作答：
   - 純文字／問答型作業：整理清楚結構化的 `title` 與 `content`。
   - 需附檔／程式／報告型作業：將產出檔案儲存在本機工作目錄或下載資料夾並驗證內容正確無誤（若為程式碼應盡可能執行測試確認無誤）。

## 5. 預覽確認與送出
1. 在呼叫正式寫入前，向使用者簡要展示預計送出的內容摘要：
   - 目標作業名稱與 ID
   - 標題（`title`）與內文（`content`）摘要
   - 預計上傳的本機檔案路徑（`file_paths`）
2. 若該作業已處於 `submitted` 狀態，必須先詢問是否要先呼叫 `withdraw_assignment(assignment_id)` 收回再修改。
3. 若該作業已有舊附件且本次要上傳新檔案，**必須明確設定 `existing_attachment_policy`**（通常用 `"keep_and_add"` 保留既有附件；僅在使用者確認要覆蓋時才用 `"replace_all"`）。
4. 經使用者確認後（或使用者一開始即明確指示直接繳交時）：
   - 要正式送出：呼叫 `submit_assignment(...)`
   - 要先暫存檢查：呼叫 `save_assignment_draft(...)`

## 6. 收尾
- 回報 `AssignmentSubmissionResult` 的最終 `status`、`report_id` 與附件清單。
- 只有在使用者要求登出時才呼叫 `logout()`。
