"""Offline structural and de-identification checks for Issue #46 HTML fixtures."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from bs4 import BeautifulSoup

from eeclass_mcp.models.assignment import AssignmentStatus
from eeclass_mcp.parsers import parse_assignment_detail

FIXTURES_DIR = Path(__file__).parent / "fixtures"

NEW_FIXTURES: tuple[str, ...] = (
    "course_homework_76640_not_submitted.html",
    "homework_editReport_76640_create.html",
    "course_homework_76640_draft.html",
    "homework_report_76640_draft.html",
    "course_homework_73959_submitted.html",
    "homework_report_73959_submitted.html",
    "homework_report_76598_submitted.html",
    "homework_report_76598_withdrawn.html",
    "homework_editReport_76598_edit.html",
    "course_homework_75556_locked.html",
    "homework_report_75556_locked.html",
    "course_homework_77063_non_leader.html",
    "course_homework_74049_expired.html",
)


def _load(name: str) -> str:
    return (FIXTURES_DIR / name).read_text(encoding="utf-8")


def _soup(name: str) -> BeautifulSoup:
    return BeautifulSoup(_load(name), "html.parser")


def _main_hw_button(soup: BeautifulSoup):
    btn = soup.select_one(".app-course_homework-show a.btn")
    assert btn is not None, "Expected main action link button on homework page"
    return btn


def _form_buttons(form) -> dict[str, list]:
    by_text: dict[str, list] = {}
    for btn in form.select("button"):
        label = btn.get_text(" ", strip=True)
        if label:
            by_text.setdefault(label, []).append(btn)
    return by_text


# ---------------------------------------------------------------------------
# FR-001: 未繳交（作業頁 + 第一次交作業表單 iframe）
# ---------------------------------------------------------------------------


def test_fr001_not_submitted_homework_page():
    html = _load("course_homework_76640_not_submitted.html")
    detail = parse_assignment_detail(html, "76640")
    assert detail.id == "76640"
    assert detail.course_id == "40327"
    assert detail.title == "Final Project: Implementation"
    assert detail.status == AssignmentStatus.NOT_SUBMITTED

    soup = BeautifulSoup(html, "html.parser")
    btn = _main_hw_button(soup)
    assert btn.get_text(" ", strip=True) == "交作業"
    assert "disabled" not in btn.get("class", [])
    assert btn.get("data-modal-title") == "交作業"
    assert btn.get("data-toggle") == "modal"
    assert btn.get("data-target") == "#lgIframeModalId"
    data_url = btn.get("data-url", "")
    assert data_url.startswith("/homework/editReport/?homeworkId=76640")
    assert "ajaxAuth=REDACTED" in data_url


def test_fr001_first_submit_form_structure():
    html = _load("homework_editReport_76640_create.html")
    soup = BeautifulSoup(html, "html.parser")

    form = soup.find("form", id="media-edit-form")
    assert form is not None
    action = form.get("action", "")
    assert action.startswith("/homework/editReport/?id=&homeworkId=76640")

    action_input = form.find("input", {"name": "action", "type": "hidden"})
    assert action_input is not None
    assert action_input.get("value") == "submit"

    csrf_input = form.find("input", {"name": "anticsrf", "type": "hidden"})
    assert csrf_input is not None
    assert csrf_input.get("value") == "REDACTED"

    title_input = form.find("input", {"name": "title", "type": "text"})
    assert title_input is not None
    assert title_input.get("value") == "第 1 組_Final Project: Implementation"

    content_ta = form.find("textarea", {"name": "content"})
    assert content_ta is not None

    file_input = form.find("input", {"name": "files[]", "type": "file"})
    assert file_input is not None

    buttons = _form_buttons(form)
    for label in ("繳交", "暫存", "取消", "上傳檔案"):
        assert label in buttons, f"Missing button {label!r} in create form"
    assert buttons["繳交"][0].get("type") == "submit"
    assert buttons["暫存"][0].get("type") == "button"
    assert buttons["取消"][0].get("type") == "button"

    assert "course-homework-need-content" in html
    m = re.search(r'\.uploadModal\(\s*JSON\.parse\("((?:\\.|[^"\\])*)"\)', html)
    assert m is not None
    upload_cfg = json.loads(json.loads('"' + m.group(1) + '"'))
    assert int(upload_cfg["maxFileSize"]) == 524288000


# ---------------------------------------------------------------------------
# FR-002: 暫存中（有刪除鍵）
# ---------------------------------------------------------------------------


def test_fr002_draft_homework_page():
    html = _load("course_homework_76640_draft.html")
    detail = parse_assignment_detail(html, "76640")
    assert detail.id == "76640"
    assert detail.status == AssignmentStatus.DRAFTED

    soup = BeautifulSoup(html, "html.parser")
    btn = _main_hw_button(soup)
    assert btn.get_text(" ", strip=True) == "檢視 / 修改我的作業"
    assert btn.get("href") == "/homework/report/1898030/?ajaxAuth=REDACTED"

    notice = soup.select_one(".app-course_homework-show .fs-text-notice.text-center")
    assert notice is not None
    assert "作業編輯中，尚未繳交" in notice.get_text(" ", strip=True)


def test_fr002_draft_report_page_with_delete():
    html = _load("homework_report_76640_draft.html")
    soup = BeautifulSoup(html, "html.parser")

    alert = soup.select_one(".app-homework_report-xbox_alert .alert")
    assert alert is not None
    assert "作業編輯中，尚未繳交" in alert.get_text(" ", strip=True)

    submit_btn = alert.find("button")
    assert submit_btn is not None
    assert submit_btn.get_text(" ", strip=True) == "繳交"
    assert "disabled" not in submit_btn.get("class", [])

    tool_labels = [a.get_text(" ", strip=True) for a in soup.select(".fs-page-header .fs-tools a")]
    assert "編輯" in tool_labels
    assert "刪除" in tool_labels

    # Confirms submit & delete dialog/AJAX wiring is preserved in fixture
    assert "report-submit-alert" in html
    assert "delete-alert" in html
    assert "/ajax/sys.pages.homework_report/deleteReport/" in html


# ---------------------------------------------------------------------------
# FR-003: 已繳交
# ---------------------------------------------------------------------------


def test_fr003_submitted_homework_page():
    html = _load("course_homework_73959_submitted.html")
    detail = parse_assignment_detail(html, "73959")
    assert detail.id == "73959"
    assert detail.course_id == "42185"
    assert detail.status == AssignmentStatus.SUBMITTED

    soup = BeautifulSoup(html, "html.parser")
    btn = _main_hw_button(soup)
    assert btn.get_text(" ", strip=True) == "檢視 / 修改我的作業"
    assert btn.get("href") == "/homework/report/1850078/?ajaxAuth=REDACTED"


def test_fr003_submitted_report_page():
    soup = _soup("homework_report_73959_submitted.html")

    alert = soup.select_one(".app-homework_report-xbox_alert .alert")
    assert alert is not None
    assert "此作業已繳交" in alert.get_text(" ", strip=True)

    withdraw_btn = alert.find("button")
    assert withdraw_btn is not None
    assert withdraw_btn.get_text(" ", strip=True) == "收回作業"
    # Real snapshot is already graded, so the withdraw button is disabled with reason tooltip
    assert "disabled" in withdraw_btn.get("class", [])
    assert withdraw_btn.get("title") == "作業已批改，無法收回"

    assert soup.select(".fs-page-header .fs-tools a") == []
    attach_links = soup.select(".app-homework_report-xbox_doc_attachList .fs-filelist a")
    assert len(attach_links) == 1
    assert attach_links[0].get("href") == "/filedownload/9000001"
    assert "submission_73959.pdf" in attach_links[0].get_text(" ", strip=True)


# ---------------------------------------------------------------------------
# FR-004: 收回後（沒有刪除鍵，保留附件）
# ---------------------------------------------------------------------------


def test_fr004_withdrawn_report_page_without_delete():
    html = _load("homework_report_76598_withdrawn.html")
    soup = BeautifulSoup(html, "html.parser")

    alert = soup.select_one(".app-homework_report-xbox_alert .alert")
    assert alert is not None
    assert "作業編輯中，尚未繳交" in alert.get_text(" ", strip=True)

    submit_btn = alert.find("button")
    assert submit_btn is not None
    assert submit_btn.get_text(" ", strip=True) == "繳交"
    assert "disabled" not in submit_btn.get("class", [])

    desktop_tools = [
        a.get_text(" ", strip=True) for a in soup.select(".fs-page-header .fs-tools a")
    ]
    mobile_tools = [a.get_text(" ", strip=True) for a in soup.select(".fs-mobile-tools a")]
    assert "編輯" in desktop_tools
    assert "刪除" not in desktop_tools
    assert "刪除" not in mobile_tools
    assert "/ajax/sys.pages.homework_report/deleteReport/" not in html

    attach_links = soup.select(".app-homework_report-xbox_doc_attachList .fs-filelist a")
    assert len(attach_links) == 1
    assert attach_links[0].get("href") == "/filedownload/9000003"
    assert "submission_76598.zip" in attach_links[0].get_text(" ", strip=True)


# ---------------------------------------------------------------------------
# FR-005: 不可修改（已截止或組員已交）
# ---------------------------------------------------------------------------


def test_fr005_locked_homework_page():
    html = _load("course_homework_75556_locked.html")
    detail = parse_assignment_detail(html, "75556")
    assert detail.id == "75556"
    assert detail.course_id == "40285"
    assert detail.title == "Group Review 1"

    soup = BeautifulSoup(html, "html.parser")
    btn = _main_hw_button(soup)
    assert btn.get_text(" ", strip=True) == "檢視我的作業"
    assert btn.get("href") == "/homework/report/1855108/?ajaxAuth=REDACTED"


def test_fr005_locked_report_page_has_no_alert_or_actions():
    soup = _soup("homework_report_75556_locked.html")

    alert_mod = soup.select_one(".app-homework_report-xbox_alert")
    assert alert_mod is not None
    assert alert_mod.select(".alert") == []
    assert alert_mod.select("button") == []

    assert soup.select(".fs-page-header .fs-tools a") == []
    assert soup.select(".fs-mobile-tools a") == []

    attach_links = soup.select(".app-homework_report-xbox_doc_attachList .fs-filelist a")
    assert len(attach_links) == 1
    assert attach_links[0].get("href") == "/filedownload/9000002"
    assert "submission_75556.md" in attach_links[0].get_text(" ", strip=True)


# ---------------------------------------------------------------------------
# FR-006: 分組作業非組長（及額外樣本：截止未交）
# ---------------------------------------------------------------------------


def test_fr006_non_leader_homework_page():
    html = _load("course_homework_77063_non_leader.html")
    detail = parse_assignment_detail(html, "77063")
    assert detail.id == "77063"
    assert detail.status == AssignmentStatus.NOT_SUBMITTED

    soup = BeautifulSoup(html, "html.parser")
    btn = _main_hw_button(soup)
    assert btn.get_text(" ", strip=True) == "交作業"
    assert "disabled" in btn.get("class", [])
    assert btn.get("href") == "####"

    hint = soup.select_one(".app-course_homework-show .fs-p.fs-hint.text-center")
    assert hint is not None
    assert "此作業為小組作業，只有組長能夠繳交" in hint.get_text(" ", strip=True)


def test_extra_expired_unsubmitted_homework_page():
    html = _load("course_homework_74049_expired.html")
    detail = parse_assignment_detail(html, "74049")
    assert detail.id == "74049"
    assert detail.status == AssignmentStatus.NOT_SUBMITTED
    assert detail.allow_late is False

    soup = BeautifulSoup(html, "html.parser")
    btn = _main_hw_button(soup)
    assert btn.get_text(" ", strip=True) == "交作業"
    assert "disabled" in btn.get("class", [])
    assert btn.get("href") == "####"

    hint = soup.select_one(".app-course_homework-show .fs-p.fs-hint.text-center")
    assert hint is not None
    assert "不允許遲交" in hint.get_text(" ", strip=True)
    assert "無法交作業" in hint.get_text(" ", strip=True)


# ---------------------------------------------------------------------------
# FR-007: 編輯作業表單（對照欄位保留與既有附件刪除控制項）
# ---------------------------------------------------------------------------


def test_fr007_edit_form_structure_and_attachment_delete_controls():
    edit_html = _load("homework_editReport_76598_edit.html")
    create_html = _load("homework_editReport_76640_create.html")
    edit_soup = BeautifulSoup(edit_html, "html.parser")
    create_soup = BeautifulSoup(create_html, "html.parser")

    form = edit_soup.find("form", id="media-edit-form")
    assert form is not None
    action = form.get("action", "")
    assert action.startswith("/homework/editReport/?id=1896773&homeworkId=76598")

    # Existing title & editable content / file controls
    title_input = form.find("input", {"name": "title", "type": "text"})
    assert title_input is not None
    assert title_input.get("value") == "使用者01_BA3 code 暫存區"
    assert form.find("textarea", {"name": "content"}) is not None
    assert form.find("input", {"name": "files[]", "type": "file"}) is not None
    assert form.find("input", {"name": "action", "type": "hidden"}) is not None
    assert form.find("input", {"name": "anticsrf", "type": "hidden"}) is not None

    # A1: same form fields & action buttons as first-time submit form
    create_form = create_soup.find("form", id="media-edit-form")
    assert create_form is not None
    edit_field_names = [el.get("name") for el in form.select("input[name], textarea[name]")]
    create_field_names = [
        el.get("name") for el in create_form.select("input[name], textarea[name]")
    ]
    assert edit_field_names == create_field_names

    edit_btns = _form_buttons(form)
    create_btns = _form_buttons(create_form)
    for label in ("繳交", "暫存", "取消", "上傳檔案"):
        assert label in edit_btns
        assert label in create_btns

    # Attachment container, AJAX attachItems fetchUrl, and per-item delete template
    assert edit_soup.find(id="media-edit-form_collapse_filelist") is not None
    m = re.search(r'\.uploadModal\(\s*JSON\.parse\("((?:\\.|[^"\\])*)"\)', edit_html)
    assert m is not None
    upload_cfg = json.loads(json.loads('"' + m.group(1) + '"'))
    assert upload_cfg["fetchUrl"].startswith(
        "/ajax/sys.pages.attach_get/attachItems/?pageId=report.1896773&fileSource=homework"
    )
    assert int(upload_cfg["maxFileSize"]) == 524288000
    assert "data-role='delete'" in edit_html
    assert "uploadModal.uploadModal('deleteItem'" in edit_html


# ---------------------------------------------------------------------------
# FR-008: 有效 UTF-8 HTML 且不含未去識別化敏感資訊
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", NEW_FIXTURES)
def test_fr008_valid_utf8_html_and_no_sensitive_data(name: str):
    path = FIXTURES_DIR / name
    assert path.is_file(), f"Missing fixture {name}"
    raw_bytes = path.read_bytes()
    text = raw_bytes.decode("utf-8")  # Strict UTF-8 check
    text_unescaped = text.replace(r"\/", "/")

    assert "<!DOCTYPE html>" in text
    soup = BeautifulSoup(text, "html.parser")
    assert soup.find("html") is not None
    assert soup.find("body") is not None

    # No real emails
    emails = re.findall(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", text)
    assert all(e == "redacted@example.com" for e in emails), f"Unredacted email in {name}: {emails}"

    # No real mobile numbers
    phones = re.findall(r"09\d{2}[-\s]?\d{3}[-\s]?\d{3}", text)
    assert all(p == "0900000000" for p in phones), f"Unredacted phone in {name}"

    # No real 9-digit student IDs
    sids = re.findall(r"(?<!\d)(?:10|11)\d{7}(?!\d)", text)
    assert all(s == "100000000" for s in sids), f"Unredacted student id in {name}"

    # All ajaxAuth / auth / anticsrf / tempPath / evercamTempPath / nonce values must be REDACTED
    for m in re.finditer(
        r"(ajaxAuth|anticsrf|tempPath|evercamTempPath)(?:=|%3D)([^&'\"\s<>\\]+)", text
    ):
        val = m.group(2).split("%26")[0]
        assert val == "REDACTED", f"Unredacted {m.group(1)} in {name}"
    for m in re.finditer(r"(?:[?&]|%3F|%26)auth(?:=|%3D)([^&'\"\s<>\\]+)", text):
        val = m.group(1).split("%26")[0]
        assert val == "REDACTED", f"Unredacted auth token in {name}"
    for inp in soup.find_all("input", {"name": "anticsrf"}):
        assert inp.get("value") == "REDACTED", f"Unredacted anticsrf input in {name}"
    for m in re.finditer(r"\bnonce=['\"]([^'\"]+)['\"]", text):
        assert m.group(1) == "REDACTED", f"Unredacted nonce in {name}"
    for m in re.finditer(r"fs\.jsNonce\s*=\s*['\"]([^'\"]+)['\"]", text):
        assert m.group(1) == "REDACTED", f"Unredacted fs.jsNonce in {name}"

    # userId / poster / ouid must be 0
    for m in re.finditer(r"\b(userId|poster|ouid)(?:=|%3D)(\d+)", text):
        assert m.group(2) == "0", f"Unredacted {m.group(1)} in {name}"

    # No session cookie values
    assert "PHPSESSID" not in text
    assert not re.search(r"document\.cookie\s*=\s*['\"][^'\"]+['\"]", text)

    # All /download/ and /sysdata/ hashes masked as 0000000000000000
    for m in re.finditer(r"/(?:download|sysdata)/[^'\"\s<>\\)]+", text_unescaped):
        p = m.group(0)
        if (
            "/sysdata/templates/default/site_rwd.css" in p
            or "/sysdata/attach/mgr.extImgGroup/courseDefault_m.jpg" in p
        ):
            continue
        assert "0000000000000000" in p, f"Unmasked download/sysdata hash in {name}: {p}"

    # No personal external domains
    for domain in ("docs.google.com", "github.com", "forms.gle"):
        assert domain not in text_unescaped, f"Unredacted external domain {domain} in {name}"


def test_fr008_graded_report_score_is_redacted():
    soup = _soup("homework_report_73959_submitted.html")
    audit = soup.select_one(".app-homework_report-report_audit")
    assert audit is not None
    text = audit.get_text(" ", strip=True)
    assert "分數 0 分" in text
    assert "批改者 使用者02" in text


# ---------------------------------------------------------------------------
# FR-009: README 清單與實測結論完整記錄
# ---------------------------------------------------------------------------


def test_fr009_readme_documents_all_new_fixtures_and_findings():
    readme = (FIXTURES_DIR / "README.md").read_text(encoding="utf-8")
    for name in NEW_FIXTURES:
        assert name in readme, f"README missing fixture {name}"
    for phrase in (
        "真實頁面另存去識別化",
        "A1 成立",
        "A3 成立",
        "確定要刪除嗎?",
        "無法送出，請填寫內容或上傳檔案",
        "524288000",
    ):
        assert phrase in readme, f"README missing documented finding {phrase!r}"
