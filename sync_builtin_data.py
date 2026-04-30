from pathlib import Path
import pprint

import openpyxl


BASE_DIR = Path(__file__).resolve().parent
XLSX_PATH = BASE_DIR / "4个队友好感度送礼.xlsx"
OUTPUT_PATH = BASE_DIR / "built_in_data.py"

HEADER_VALUES = {
    "需要的物品",
    "有效对话语句",
    "有效对话内容",
}


def clean_cell(value) -> str:
    if value is None:
        return ""
    return str(value).strip()


def build_data_from_excel(xlsx_path: Path):
    wb = openpyxl.load_workbook(str(xlsx_path), data_only=True, read_only=True)
    result = {}
    for role in wb.sheetnames:
        ws = wb[role]
        role_rows = []
        current_gift = ""
        for row in ws.iter_rows(min_row=1, max_row=ws.max_row, values_only=True):
            gift_text = clean_cell(row[0] if len(row) > 0 else None)
            phrase_text = clean_cell(row[1] if len(row) > 1 else None)

            if gift_text and gift_text not in HEADER_VALUES:
                gift_text = gift_text.replace(" ", "").replace("\u3000", "")
                current_gift = gift_text

            if not current_gift or not phrase_text or phrase_text in HEADER_VALUES:
                continue

            role_rows.append({"gift": current_gift, "phrase": phrase_text})

        result[role] = role_rows
    return result


def write_builtin_data(data, output_path: Path) -> None:
    content = (
        "# Auto-generated from 4个队友好感度送礼.xlsx\n"
        "# Do not edit manually.\n\n"
        f"BUILT_IN_DIALOG_DATA = {pprint.pformat(data, width=120, sort_dicts=False)}\n"
    )
    output_path.write_text(content, encoding="utf-8")


def main() -> None:
    data = build_data_from_excel(XLSX_PATH)
    write_builtin_data(data, OUTPUT_PATH)
    print(f"done: roles={len(data)}, output={OUTPUT_PATH}")


if __name__ == "__main__":
    main()
