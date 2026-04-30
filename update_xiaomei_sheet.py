import re
from pathlib import Path

import openpyxl


BASE_DIR = Path(r"d:\cc\cc\bqyx")
XLSX_PATH = BASE_DIR / "4个队友好感度送礼.xlsx"
TXT_PATH = BASE_DIR / "小美好感度对话整理.txt"
SHEET_NAME = "小美"


def parse_xiaomei_dialogs(text: str):
    start_tag = '<father cn="物品">'
    end_tag = "</father>"
    start = text.find(start_tag)
    if start < 0:
        raise ValueError("未找到 <father cn=\"物品\"> 区块")

    end = text.find(end_tag, start)
    if end < 0:
        raise ValueError("未找到 物品区块结束标签 </father>")

    block = text[start:end]
    pattern = re.compile(r'<talk things="([^"]+)" type="([^"]+)">(.*?)</talk>')
    rows = []
    for things, talk_type, sentence in pattern.findall(block):
        rows.append(
            {
                "things": things.strip().replace(",", "/"),
                "type": talk_type.strip(),
                "talk": sentence.strip(),
            }
        )
    return rows


def write_sheet(rows):
    wb = openpyxl.load_workbook(XLSX_PATH)
    if SHEET_NAME not in wb.sheetnames:
        ws = wb.create_sheet(SHEET_NAME)
    else:
        ws = wb[SHEET_NAME]

    if ws.max_row > 0:
        ws.delete_rows(1, ws.max_row)

    ws.cell(row=1, column=1, value="小美好感度赠礼一览")
    ws.cell(row=2, column=1, value="需要的物品")
    ws.cell(row=2, column=2, value="有效对话内容")
    ws.cell(row=2, column=17, value="备注")

    current_things = None
    row_idx = 3
    for item in rows:
        things = item["things"]
        talk = item["talk"]
        talk_type = item["type"]

        if things != current_things:
            ws.cell(row=row_idx, column=1, value=things)
            current_things = things
        ws.cell(row=row_idx, column=2, value=talk)
        ws.cell(row=row_idx, column=17, value=talk_type)
        row_idx += 1

    wb.save(XLSX_PATH)


def main():
    text = TXT_PATH.read_text(encoding="utf-8")
    rows = parse_xiaomei_dialogs(text)
    if not rows:
        raise ValueError("未解析到任何小美物品对话")
    write_sheet(rows)
    print(f"已写入 {len(rows)} 条记录到 {XLSX_PATH.name} 的 {SHEET_NAME} sheet。")


if __name__ == "__main__":
    main()
