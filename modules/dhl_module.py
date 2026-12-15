import re
import time
import random
from datetime import datetime
import math
from pathlib import Path
from urllib.parse import quote

from playwright.sync_api import sync_playwright
from modules.status_rules import matches_exact_status


CUSTOM_DELIVERED_STATUSES = ()


def normalize_tracking_number(value):
    """运单号归一化（本模块自包含，两个应用通用）：去空白（含全角）与 .0。"""
    if value is None:
        return ""
    if isinstance(value, float) and math.isnan(value):
        return ""
    text = str(value).strip()
    if text.endswith(".0"):
        text = text[:-2]
    text = text.replace(" ", "")
    text = text.replace("\u3000", "")
    return text

PDF_DIR = r"C:\Users\pengj8\OneDrive - kochind.com\Desktop\jiangpeng\test"
INPUT_FILE = r"C:\Users\pengj8\OneDrive - kochind.com\Desktop\jiangpeng\dhl_list.xlsx"
OUTPUT_FILE = r"C:\Users\pengj8\OneDrive - kochind.com\Desktop\jiangpeng\dhl_tracking_result.xlsx"
TRACKING_COL = "tracking_number"

BASE_URL = "https://www.dhl.com/hk-en/home/tracking.html?tracking-id={tracking_number}&submit=1&inputsource=marketingstage"

MONTH_MAP = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
}

# DHL 常见主状态。注意：Delivered 必须严格等于 Delivered 才算送达。
# 例如：Shipment is out with courier for delivery / Out for Delivery / Delivery
# 都不算 Delivered。
DHL_STATUS_EXACT_LIST = [
    "Delivered",
    "Shipment is out with courier for delivery",
    "Out for Delivery",
    "In Transit",
    "Shipment picked up",
    "Processed",
    "Departed Facility",
    "Arrived at Facility",
    "On Hold",
    "Exception",
    "Returned",
    "Clearance Event",
    "Shipment is on hold",
]


def normalize_status_text(text):
    """
    标准化状态文本，用于严格比较。
    只压缩空格和去掉首尾标点，不做 delivered / delivery 之类的模糊判断。
    """
    if not text:
        return ""
    text = str(text).replace("\xa0", " ")
    text = re.sub(r"\s+", " ", text).strip()
    text = text.strip(" .:：-—|\t\r\n")
    return text


def is_dhl_strict_delivered(status):
    """
    严格送达判断：只有状态文本严格等于 Delivered 才返回 True。
    不允许：
    - Out for Delivery
    - Shipment is out with courier for delivery
    - Delivery
    - delivered to service point 等扩展文本
    """
    return matches_exact_status(
        status,
        default_statuses=("Delivered",),
        custom_statuses=CUSTOM_DELIVERED_STATUSES,
    )


def close_cookie_popup(page):
    """
    关闭 DHL cookie 弹窗。
    """
    button_texts = [
        "Accept All",
        "Accept all",
        "Accept",
        "I Accept",
        "Agree",
        "Allow all",
        "Allow All",
        "Got it",
        "USE NECESSARY COOKIES ONLY",
    ]
    for btn_text in button_texts:
        try:
            btn = page.get_by_text(btn_text, exact=False).first
            if btn.is_visible(timeout=1500):
                btn.click(timeout=2000)
                time.sleep(1)
                return True
        except Exception:
            pass
    return False


def remove_overlays(page):
    """
    删除或隐藏可能遮挡 PDF 的弹窗、浮层。
    不绕过 DHL 的认证，只处理普通弹窗和 cookie 浮层。
    """
    try:
        page.keyboard.press("Escape")
        time.sleep(0.3)
        page.keyboard.press("Escape")
        time.sleep(0.3)
    except Exception:
        pass

    close_selectors = [
        "button[aria-label='Close']",
        "button[aria-label*='close']",
        "button[title='Close']",
        "button[title*='close']",
        "button:has-text('×')",
        "button:has-text('X')",
        "button:has-text('Close')",
    ]
    for selector in close_selectors:
        try:
            locators = page.locator(selector)
            count = locators.count()
            for i in range(count):
                item = locators.nth(i)
                try:
                    if item.is_visible(timeout=500):
                        item.click(timeout=1000)
                        time.sleep(0.5)
                except Exception:
                    pass
        except Exception:
            pass

    try:
        page.evaluate(
            """
            (() => {
                const keywords = [
                    'cookie',
                    'cookies',
                    'privacy',
                    'consent',
                    'chat',
                    'feedback'
                ];
                const elements = Array.from(document.querySelectorAll('body *'));
                for (const el of elements) {
                    const text = (el.innerText || '').toLowerCase();
                    const style = window.getComputedStyle(el);
                    const rect = el.getBoundingClientRect();
                    const isOverlay =
                        style.position === 'fixed' ||
                        style.position === 'absolute' ||
                        style.position === 'sticky';
                    const hasKeyword = keywords.some(k => text.includes(k));
                    if (
                        isOverlay &&
                        hasKeyword &&
                        rect.width > 200 &&
                        rect.height > 80 &&
                        el !== document.body &&
                        el !== document.documentElement
                    ) {
                        el.style.display = 'none';
                        el.style.visibility = 'hidden';
                        el.style.opacity = '0';
                        el.style.pointerEvents = 'none';
                    }
                }
            })();
            """
        )
    except Exception:
        pass


def extract_status_from_dom(page):
    """
    优先从页面主标题/醒目区域提取 DHL 主状态。
    这样可以避免 body 全文里出现 Delivered 这个词时被误判。
    """
    try:
        candidates = page.evaluate(
            """
            () => {
                const selectors = [
                    'h1', 'h2', 'h3', '[data-testid*="status" i]',
                    '[class*="status" i]', '[class*="headline" i]',
                    '[class*="summary" i] h1', '[class*="summary" i] h2'
                ];
                const seen = new Set();
                const result = [];
                for (const element of document.querySelectorAll(selectors.join(','))) {
                    if (seen.has(element)) continue;
                    seen.add(element);
                    const style = getComputedStyle(element);
                    const rect = element.getBoundingClientRect();
                    if (style.display === 'none' || style.visibility === 'hidden' ||
                        rect.width < 10 || rect.height < 8) continue;
                    const history = element.closest(
                        '[class*="timeline" i], [class*="history" i], '
                        + '[data-testid*="timeline" i], [data-testid*="history" i]'
                    );
                    if (history) continue;
                    let score = 0;
                    const tag = element.tagName.toLowerCase();
                    if (tag === 'h1') score += 60;
                    else if (tag === 'h2') score += 45;
                    else if (tag === 'h3') score += 30;
                    const marker = `${element.className || ''} ${element.getAttribute('data-testid') || ''}`;
                    if (/status/i.test(marker)) score += 70;
                    if (/headline|summary/i.test(marker)) score += 25;
                    if (rect.top >= 0 && rect.top < innerHeight * 1.5) score += 20;
                    result.push({text: element.innerText || '', score, top: rect.top});
                }
                return result.sort((a, b) => b.score - a.score || a.top - b.top).slice(0, 40);
            }
            """
        )
    except Exception:
        return ""

    accepted = tuple(DHL_STATUS_EXACT_LIST) + tuple(CUSTOM_DELIVERED_STATUSES)
    for candidate in candidates or []:
        text = normalize_status_text(
            candidate.get("text", "") if isinstance(candidate, dict) else candidate
        )
        for status in accepted:
            if text.casefold() == normalize_status_text(status).casefold():
                return normalize_status_text(status)

    # DHL uses dynamic current-state sentences such as
    # "Shipment has departed from a DHL facility AMSTERDAM ...". The current
    # status element also carries an appended ", Tracking Code: ..." label.
    # Accept that visible, high-ranked card text while still rejecting body,
    # footer and timeline text.
    ignored = {
        "track", "track & trace", "tracking results", "shipment details",
        "shipment timeline", "event log", "piece ids",
    }
    for candidate in candidates or []:
        raw = candidate.get("text", "") if isinstance(candidate, dict) else candidate
        score = candidate.get("score", 0) if isinstance(candidate, dict) else 0
        text = normalize_status_text(str(raw).splitlines()[0] if raw else "")
        text = normalize_status_text(
            re.split(r",\s*Tracking Code\s*:", text, maxsplit=1, flags=re.I)[0]
        )
        if (
            score >= 70
            and text.casefold() not in ignored
            and 3 <= len(text) <= 240
            and not text.casefold().startswith(("tracking code", "last update"))
        ):
            return text
    return ""


def extract_status_from_text(page_text):
    """
    从 body 文本中提取 DHL 主状态。
    核心原则：Delivered 必须严格作为独立主状态出现，不能因为出现 delivery/delivered 字样就算送达。
    """
    if not page_text:
        return "Unknown"

    lines = []
    for line in str(page_text).splitlines():
        line = normalize_status_text(line)
        if line:
            lines.append(line)

    # 整页正文只用于诊断非送达状态。历史时间线中的独立 Delivered
    # 不能证明当前已送达；送达只能由当前状态 DOM 区域确认。
    for line in lines:
        line_cf = line.casefold()
        for status in DHL_STATUS_EXACT_LIST:
            if is_dhl_strict_delivered(status):
                continue
            if line_cf == status.casefold():
                return status

    # 3) 兼容主状态可能与其它文字在同一行的情况。
    #    只允许匹配完整状态短语，不允许把 delivery 当成 delivered。
    #    关键：Delivered 绝不走全文模糊匹配——页面任何角落出现
    #    "Delivered" 独立词（历史事件、提示文案等）都不能算送达，
    #    只能由上面的逐行严格匹配（step 1）判定。
    #    非 Delivered 状态按「首次出现位置最靠前」取（DHL 页面时间线
    #    最新事件在最上方；例如 8124802604 的 Clearance Event 在页首，
    #    而 Shipment picked up 在旧事件里，不能按清单顺序误取旧状态）。
    text = re.sub(r"\s+", " ", str(page_text))
    best_status = ""
    best_pos = None
    for status in DHL_STATUS_EXACT_LIST:
        if is_dhl_strict_delivered(status):
            continue
        match = re.search(re.escape(status), text, re.IGNORECASE)
        if match and (best_pos is None or match.start() < best_pos):
            best_status = status
            best_pos = match.start()
    if best_status:
        return best_status

    return "Unknown"


def extract_status(page, page_text):
    """
    DHL 状态提取总入口。
    先看 DOM 主标题，再看页面文本。
    当前状态 DOM 是送达判断的唯一来源；全文只诊断非送达状态。
    """
    status = extract_status_from_dom(page)
    if status:
        return status
    return extract_status_from_text(page_text)


def extract_last_update_date(page_text):
    """
    从 DHL 页面提取 Last Update 日期。
    例如：
    Last Update: Monday, 3 August 2026 at 9:21 am (UTC +07:00)
    返回：
    raw_date = 3 August 2026
    formatted_date = 2026/8/3
    """
    if not page_text:
        return "", ""

    text = re.sub(r"\s+", " ", str(page_text))
    patterns = [
        r"Last Update\s*[:：]?\s*[A-Za-z]+,\s*(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})",
        r"Last updated\s*[:：]?\s*[A-Za-z]+,\s*(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})",
        r"[A-Za-z]+,\s*(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})\s+at\s+\d{1,2}:\d{2}",
    ]

    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            day = int(match.group(1))
            month_name = match.group(2)
            year = int(match.group(3))
            month_num = MONTH_MAP.get(month_name.lower())
            if not month_num:
                continue
            raw_date = f"{day} {month_name} {year}"
            formatted_date = f"{year}/{month_num}/{day}"
            return raw_date, formatted_date

    return "", ""


def click_shipment_timeline(page):
    """
    点击 DHL 的 Shipment Timeline 标签。
    """
    selectors = [
        "button:has-text('Shipment Timeline')",
        "a:has-text('Shipment Timeline')",
        "div:has-text('Shipment Timeline')",
        "span:has-text('Shipment Timeline')",
        "text=Shipment Timeline",
    ]
    for selector in selectors:
        try:
            locators = page.locator(selector)
            count = locators.count()
            for i in range(count):
                item = locators.nth(i)
                try:
                    if item.is_visible(timeout=1000):
                        item.scroll_into_view_if_needed(timeout=2000)
                        time.sleep(0.5)
                        try:
                            item.click(timeout=3000)
                        except Exception:
                            item.click(timeout=3000, force=True)
                        time.sleep(2)
                        return True
                except Exception:
                    pass
        except Exception:
            pass

    try:
        clicked = page.evaluate(
            """
            (() => {
                const elements = Array.from(
                    document.querySelectorAll('button, a, div, span')
                );
                for (const el of elements) {
                    const text = (el.innerText || '').trim();
                    if (text.includes('Shipment Timeline')) {
                        el.scrollIntoView({
                            behavior: 'auto',
                            block: 'center'
                        });
                        el.click();
                        return true;
                    }
                }
                return false;
            })();
            """
        )
        if clicked:
            time.sleep(2)
            return True
    except Exception:
        pass

    return False


def save_dhl_pdf(page, tracking_number):
    """
    保存 DHL 当前页面为 PDF（文件名=运单号）。

    playwright 的 page.pdf() 只在 headless 模式可用；本程序用可视浏览器，
    因此改用 CDP Page.printToPDF（headed 模式同样支持）。
    """
    import base64
    try:
        remove_overlays(page)
        time.sleep(1)

        try:
            page.evaluate("window.scrollTo(0, 0)")
            time.sleep(0.5)
        except Exception:
            pass

        pdf_file = Path(PDF_DIR) / f"{tracking_number}.pdf"
        try:
            cdp = page.context.new_cdp_session(page)
            data = cdp.send("Page.printToPDF", {
                "format": "A4",
                "printBackground": True,
                "marginTop": 0.39,
                "marginBottom": 0.39,
                "marginLeft": 0.39,
                "marginRight": 0.39,
            })
            pdf_file.write_bytes(base64.b64decode(data["data"]))
            return str(pdf_file)
        except Exception as e1:
            # 兜底：退回 playwright 原生 pdf（headless 时可用）
            print(f"CDP PDF 失败，尝试原生 pdf: {e1}")
            try:
                page.pdf(
                    path=str(pdf_file),
                    format="A4",
                    print_background=True,
                    margin={
                        "top": "10mm", "right": "10mm",
                        "bottom": "10mm", "left": "10mm",
                    },
                )
                return str(pdf_file)
            except Exception as e2:
                print(f"PDF保存失败: {tracking_number}")
                print(str(e2))
                return ""
    except Exception as e:
        print(f"PDF保存失败: {tracking_number}")
        print(str(e))
        return ""


def dgf_delivery_time(text):
    """Read the shipment's local time without converting to the PC timezone."""
    flat = " ".join(text.split())
    for label in (r"Delivery Date\s*/\s*Time", r"Last Update"):
        match = re.search(
            label + r"\s*:?\s*(?:[A-Za-z]+,\s*)?"
            r"(?:([A-Za-z]+) (\d{1,2}),?|(\d{1,2}) ([A-Za-z]+)) (\d{4})"
            r" (?:at )?(\d{1,2}):(\d{2})\s*(AM|PM)?(?:\s*\(UTC\s*([+-]\d{2}:\d{2})\))?",
            flat, re.I)
        if not match:
            continue
        month, day, alt_day, alt_month, year, hour, minute, period, offset = match.groups()
        hour = int(hour)
        if period:
            if not 1 <= hour <= 12:
                continue
            hour = hour % 12 + (12 if period.upper() == "PM" else 0)
        try:
            stamp = datetime(int(year), MONTH_MAP[(month or alt_month).lower()],
                             int(day or alt_day), hour, int(minute))
        except (KeyError, ValueError):
            continue
        zone = f" (UTC {offset})" if offset else ""
        return f"{stamp.year}/{stamp.month}/{stamp.day} {stamp:%H:%M}{zone}"
    return ""


def read_dgf_summary(text, number):
    # Scope the status to the matching shipment, above the event history.
    cards = re.split(r"Tracking Code\s*:\s*", text, flags=re.I)
    for card in cards[1:]:
        header = re.split(r"This shipment is handled by\s*:", card, maxsplit=1, flags=re.I)
        if len(header) != 2:
            continue
        code = re.sub(r"\bPrint\b", "", header[0], flags=re.I)
        if "".join(code.split()).casefold() != number.casefold():
            continue
        if not re.match(r"\s*DHL\s+Global\s+Forwarding\b", header[1], re.I):
            continue
        summary = re.split(r"\b(?:Origin|Shipment Details|Shipment Timeline|Event Log)\b",
                           header[1], maxsplit=1, flags=re.I)[0]
        updated = re.search(r"Last Update\s*:", summary, re.I)
        if not updated:
            return "Unknown", ""
        before = summary[:updated.start()]
        lines = [" ".join(line.split()) for line in before.splitlines() if line.strip()]
        status = lines[-1] if lines else "Unknown"
        return status, dgf_delivery_time(card)
    return "Unknown", ""


def query_dgf_one(page, tracking_number, save_pdf=True):
    return query_dhl_one(page, tracking_number, save_pdf, forwarding=True)



def query_dhl_one(page, tracking_number, save_pdf=True, *, forwarding=False):
    result = {
        "tracking_number": tracking_number,
        "status": "",
        "is_delivered": "",
        "delivery_date_raw": "",
        "delivery_date": "",
        "shipment_timeline_clicked": "",
        "pdf_file": "",
        "query_url": "",
        "error": "",
        "arrival_time": "",
    }

    if not tracking_number:
        result["error"] = "Empty tracking number"
        return result

    url = BASE_URL.format(tracking_number=quote(tracking_number))
    result["query_url"] = url

    try:
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        try:
            page.wait_for_load_state("networkidle", timeout=12000)
        except Exception:
            pass

        time.sleep(3)
        close_cookie_popup(page)
        remove_overlays(page)
        time.sleep(2)

        page_text = page.locator("body").inner_text(timeout=10000)

        blocked_words = [
            "captcha",
            "verify you are human",
            "security check",
            "access denied",
            "you have been blocked",
        ]
        if any(word in page_text.lower() for word in blocked_words):
            result["status"] = "Blocked"
            result["is_delivered"] = "No"
            result["error"] = "DHL blocked or captcha"
            print(f"{tracking_number} -> Blocked or captcha")
            return result

        if forwarding:
            status, stamp = read_dgf_summary(page_text, tracking_number)
            delivered = matches_exact_status(status, default_statuses=("Shipment Delivered", "Delivered"),
                                             custom_statuses=CUSTOM_DELIVERED_STATUSES)
            result.update(status=status, is_delivered="Yes" if delivered else "No",
                          shipment_timeline_clicked="No")
            if delivered:
                result.update(arrival_time=stamp, dgf_delivery_time=stamp, delivery_date=stamp)
                if not stamp:
                    result["flag"] = "未识别送达时间，请人工复核"
                if save_pdf:
                    result["pdf_file"] = save_dhl_pdf(page, tracking_number)
                    if not result["pdf_file"]:
                        result["error"] = "当前页 PDF 保存失败，请人工复核"
            return result

        status = extract_status(page, page_text)
        result["status"] = status

        strict_delivered = is_dhl_strict_delivered(status)
        result["is_delivered"] = "Yes" if strict_delivered else "No"

        # 重点：只有严格 Delivered 才提取送达日期、点击 timeline、保存 PDF。
        # 例如截图中的 Shipment is out with courier for delivery 不会下载 PDF，不会写送达日期。
        if strict_delivered:
            raw_date, formatted_date = extract_last_update_date(page_text)
            result["delivery_date_raw"] = raw_date
            result["delivery_date"] = formatted_date
            result["arrival_time"] = formatted_date
            timeline_clicked = click_shipment_timeline(page)
            result["shipment_timeline_clicked"] = "Yes" if timeline_clicked else "No"
            time.sleep(2)

            # 勾选"只查送达不保存PDF"时跳过 PDF 保存
            if save_pdf:
                pdf_file = save_dhl_pdf(page, tracking_number)
                result["pdf_file"] = pdf_file
            else:
                result["pdf_file"] = "(skipped)"
        else:
            result["delivery_date_raw"] = ""
            result["delivery_date"] = ""
            result["shipment_timeline_clicked"] = "No"
            result["pdf_file"] = ""

        print(
            f"{tracking_number} -> "
            f"status={status}, "
            f"strict_delivered={result['is_delivered']}, "
            f"date={result['delivery_date']}, "
            f"pdf={result['pdf_file']}"
        )
        return result

    except Exception as e:
        result["status"] = "Error"
        result["is_delivered"] = "No"
        result["error"] = str(e)
        print(f"{tracking_number} -> ERROR: {e}")
        return result


def warm_up_dhl(page):
    """
    预热 DHL 页面，先处理 cookie。
    """
    try:
        page.goto(
            "https://www.dhl.com/hk-en/home.html",
            wait_until="domcontentloaded",
            timeout=30000,
        )
        try:
            page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:
            pass
        time.sleep(3)
        close_cookie_popup(page)
        remove_overlays(page)
    except Exception as e:
        print(f"DHL预热失败，继续执行: {e}")


def main():
    input_path = Path(INPUT_FILE)
    Path(PDF_DIR).mkdir(parents=True, exist_ok=True)

    if not input_path.exists():
        raise FileNotFoundError(f"找不到文件: {INPUT_FILE}")

    from openpyxl import Workbook, load_workbook
    input_book = load_workbook(INPUT_FILE, read_only=True, data_only=True)
    input_sheet = input_book.active
    source_rows = list(input_sheet.iter_rows(values_only=True))
    input_book.close()
    if not source_rows:
        raise ValueError("Excel 为空")
    headers = list(source_rows[0])
    if TRACKING_COL not in headers:
        raise ValueError(f"Excel中找不到列: {TRACKING_COL}")
    tracking_index = headers.index(TRACKING_COL)
    data_rows = source_rows[1:]
    tracking_numbers = [
        normalize_tracking_number(row[tracking_index] if len(row) > tracking_index else None)
        for row in data_rows
    ]
    results = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        context = browser.new_context(
            locale="en-US",
            viewport={
                "width": 1366,
                "height": 900,
            },
        )
        page = context.new_page()

        warm_up_dhl(page)

        total = len(tracking_numbers)
        for idx, tracking_number in enumerate(tracking_numbers, start=1):
            print(f"[{idx}/{total}] {tracking_number}")
            result = query_dhl_one(page, tracking_number)
            results.append(result)
            time.sleep(random.uniform(1.5, 3))

        browser.close()

    result_columns = list(results[0]) if results else []
    output_book = Workbook()
    output_sheet = output_book.active
    output_sheet.append(tuple(headers) + ("_tracking_number_clean",) + tuple(result_columns))
    for source_row, tracking_number, result in zip(data_rows, tracking_numbers, results):
        output_sheet.append(
            tuple(source_row)
            + (tracking_number,)
            + tuple(result.get(column, "") for column in result_columns)
        )
    output_book.save(OUTPUT_FILE)

    print()
    print("=" * 60)
    print("完成")
    print(OUTPUT_FILE)
    print("=" * 60)


if __name__ == "__main__":
    main()
