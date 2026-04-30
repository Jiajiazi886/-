import os
import threading
import ctypes
import traceback
from datetime import datetime
from dataclasses import dataclass
from ctypes import wintypes
from difflib import SequenceMatcher
from pathlib import Path
from typing import Dict, List, Optional, Tuple

os.environ.setdefault("DISABLE_MODEL_SOURCE_CHECK", "True")

import numpy as np
import tkinter as tk
from built_in_data import BUILT_IN_DIALOG_DATA
from PIL import Image, ImageGrab, ImageTk
from paddleocr import PaddleOCR
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText

LOG_PATH = Path(__file__).resolve().parent / "log.txt"


@dataclass
class DialogRecord:
    gift: str
    phrase: str
    phrase_norm: str


def normalize_text(text: str) -> str:
    keep = []
    for ch in text.strip().lower():
        if ch.isalnum() or ("\u4e00" <= ch <= "\u9fff"):
            keep.append(ch)
    return "".join(keep)


class DialogMatcher:
    def __init__(self, data: Dict[str, List[Dict[str, str]]]) -> None:
        self.roles: List[str] = []
        self.records_by_role: Dict[str, List[DialogRecord]] = {}
        self.load_from_data(data)

    def load_from_data(self, data: Dict[str, List[Dict[str, str]]]) -> None:
        self.roles = list(data.keys())
        self.records_by_role.clear()
        for role, items in data.items():
            role_records: List[DialogRecord] = []
            for item in items:
                gift = str(item.get("gift", "")).strip()
                phrase = str(item.get("phrase", "")).strip()
                phrase_norm = normalize_text(phrase)
                if gift and phrase_norm:
                    role_records.append(DialogRecord(gift, phrase, phrase_norm))
            self.records_by_role[role] = role_records

    def _score_text(self, source_norm: str, target_norm: str) -> float:
        if not source_norm or not target_norm:
            return 0.0
        base = SequenceMatcher(None, source_norm, target_norm).ratio()
        short = min(len(source_norm), len(target_norm))
        contain_bonus = 0.0
        if short >= 4 and (source_norm in target_norm or target_norm in source_norm):
            contain_bonus = 0.16
        return min(1.0, base + contain_bonus)

    def match(self, role: str, ocr_text: str, top_n: int = 5) -> List[Tuple[str, float, str]]:
        records = self.records_by_role.get(role, [])
        if not records:
            return []

        lines = [line.strip() for line in ocr_text.splitlines() if line.strip()]
        candidates = [self.normalize(ocr_text)]
        candidates.extend(self.normalize(line) for line in lines)
        candidates = [c for c in candidates if c]
        if not candidates:
            return []

        ranked_rows: List[Tuple[str, float, str]] = []
        for rec in records:
            best_score = 0.0
            for cand in candidates:
                score = self._score_text(rec.phrase_norm, cand)
                if score > best_score:
                    best_score = score
            if best_score <= 0:
                continue
            ranked_rows.append((rec.gift, best_score, rec.phrase))

        ranked_rows.sort(key=lambda x: x[1], reverse=True)
        return ranked_rows[:top_n]

    @staticmethod
    def normalize(text: str) -> str:
        return normalize_text(text)


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class Win32WindowHelper:
    user32 = ctypes.windll.user32

    @classmethod
    def get_foreground_window(cls) -> Optional[int]:
        hwnd = cls.user32.GetForegroundWindow()
        return int(hwnd) if hwnd else None

    @classmethod
    def is_window(cls, hwnd: int) -> bool:
        return bool(cls.user32.IsWindow(wintypes.HWND(hwnd)))

    @classmethod
    def get_window_rect(cls, hwnd: int) -> Optional[Tuple[int, int, int, int]]:
        rect = RECT()
        ok = cls.user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect))
        if not ok:
            return None
        return (rect.left, rect.top, rect.right, rect.bottom)

    @classmethod
    def get_window_title(cls, hwnd: int) -> str:
        length = cls.user32.GetWindowTextLengthW(wintypes.HWND(hwnd))
        if length <= 0:
            return ""
        buffer = ctypes.create_unicode_buffer(length + 1)
        cls.user32.GetWindowTextW(wintypes.HWND(hwnd), buffer, length + 1)
        return buffer.value


class RegionSelector:
    def __init__(self, parent: tk.Tk, image: Image.Image, origin_x: int, origin_y: int):
        self.parent = parent
        self.image = image
        self.origin_x = origin_x
        self.origin_y = origin_y
        self.top: Optional[tk.Toplevel] = None
        self.canvas: Optional[tk.Canvas] = None
        self.photo: Optional[ImageTk.PhotoImage] = None
        self.start_x = 0
        self.start_y = 0
        self.rect_id: Optional[int] = None
        self.selected_bbox_abs: Optional[Tuple[int, int, int, int]] = None

    def select_bbox(self) -> Optional[Tuple[int, int, int, int]]:
        width, height = self.image.size

        self.top = tk.Toplevel(self.parent)
        self.top.overrideredirect(True)
        self.top.attributes("-topmost", True)
        self.top.geometry(f"{width}x{height}+{self.origin_x}+{self.origin_y}")

        self.canvas = tk.Canvas(self.top, cursor="cross", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.photo = ImageTk.PhotoImage(self.image)
        self.canvas.create_image(0, 0, image=self.photo, anchor="nw")

        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.top.bind("<Escape>", self._on_cancel)

        self.parent.wait_window(self.top)

        if not self.selected_bbox_abs:
            return None
        x1, y1, x2, y2 = self.selected_bbox_abs
        if x2 - x1 < 8 or y2 - y1 < 8:
            return None
        return self.selected_bbox_abs

    def _on_press(self, event: tk.Event) -> None:
        self.start_x, self.start_y = event.x, event.y
        if self.canvas is None:
            return
        if self.rect_id is not None:
            self.canvas.delete(self.rect_id)
        self.rect_id = self.canvas.create_rectangle(
            self.start_x,
            self.start_y,
            self.start_x,
            self.start_y,
            outline="#00FF88",
            width=2,
        )

    def _on_drag(self, event: tk.Event) -> None:
        if self.canvas is None or self.rect_id is None:
            return
        self.canvas.coords(self.rect_id, self.start_x, self.start_y, event.x, event.y)

    def _on_release(self, event: tk.Event) -> None:
        x1, y1 = self.start_x, self.start_y
        x2, y2 = event.x, event.y
        left = min(x1, x2)
        top = min(y1, y2)
        right = max(x1, x2)
        bottom = max(y1, y2)
        self.selected_bbox_abs = (
            self.origin_x + left,
            self.origin_y + top,
            self.origin_x + right,
            self.origin_y + bottom,
        )
        if self.top is not None:
            self.top.destroy()

    def _on_cancel(self, _event: tk.Event) -> None:
        self.selected_bbox_abs = None
        if self.top is not None:
            self.top.destroy()


class App(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("爆枪突击好感度助手（离线OCR）")
        self.geometry("980x700")
        self.minsize(900, 620)

        self.matcher = DialogMatcher(BUILT_IN_DIALOG_DATA)
        self.role_var = tk.StringVar(value=self.matcher.roles[0] if self.matcher.roles else "")
        self.status_var = tk.StringVar(value="准备就绪（内置数据）")
        self.bound_window_var = tk.StringVar(value="未绑定窗口")
        self.region_var = tk.StringVar(value="未设置固定识别区域")

        self.ocr: Optional[PaddleOCR] = None
        self.ocr_lock = threading.Lock()
        self.working = False
        self.bind_waiting = False
        self.auto_running = False
        self.auto_job: Optional[str] = None
        self.bound_hwnd: Optional[int] = None
        self.bound_region_rel: Optional[Tuple[int, int, int, int]] = None

        self._build_ui()

    def write_log(self, title: str, detail: str) -> None:
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        content = (
            f"[{timestamp}] {title}\n"
            f"{detail}\n"
            "----------------------------------------\n"
        )
        try:
            with LOG_PATH.open("a", encoding="utf-8") as fp:
                fp.write(content)
        except Exception:
            # Avoid recursive logging failures crashing the UI.
            pass

    def _build_ui(self) -> None:
        top_frame = ttk.Frame(self, padding=10)
        top_frame.pack(fill="x")

        role_frame = ttk.LabelFrame(top_frame, text="角色选择（单选）", padding=8)
        role_frame.pack(fill="x")

        for idx, role in enumerate(self.matcher.roles):
            rb = ttk.Radiobutton(role_frame, text=role, value=role, variable=self.role_var)
            rb.grid(row=0, column=idx, padx=10, pady=2, sticky="w")

        action_frame = ttk.Frame(top_frame)
        action_frame.pack(fill="x", pady=(10, 0))

        self.btn_bind_window = ttk.Button(action_frame, text="绑定窗口（3秒）", command=self.start_bind_window)
        self.btn_bind_window.pack(side="left")
        self.btn_set_region = ttk.Button(action_frame, text="设置固定区域", command=self.set_fixed_region)
        self.btn_set_region.pack(side="left", padx=8)
        self.btn_capture = ttk.Button(action_frame, text="识别固定区域（启动自动）", command=self.start_capture)
        self.btn_capture.pack(side="left")
        self.btn_pause = ttk.Button(action_frame, text="暂停", command=self.pause_auto_recognition)
        self.btn_pause.pack(side="left", padx=8)
        ttk.Label(action_frame, textvariable=self.status_var).pack(side="left", padx=8)

        info_frame = ttk.Frame(top_frame)
        info_frame.pack(fill="x", pady=(8, 0))
        ttk.Label(info_frame, textvariable=self.bound_window_var, foreground="#666").pack(anchor="w")
        ttk.Label(info_frame, textvariable=self.region_var, foreground="#666").pack(anchor="w")

        split = ttk.Panedwindow(self, orient="vertical")
        split.pack(fill="both", expand=True, padx=10, pady=10)

        ocr_box = ttk.LabelFrame(split, text="OCR识别文本", padding=8)
        result_box = ttk.LabelFrame(split, text="匹配结果（按分数排序）", padding=8)
        split.add(ocr_box, weight=1)
        split.add(result_box, weight=1)

        self.ocr_text = ScrolledText(ocr_box, height=12, font=("Microsoft YaHei UI", 10))
        self.ocr_text.pack(fill="both", expand=True)

        self.result_tree = ttk.Treeview(
            result_box,
            columns=("gift", "score", "hint"),
            show="headings",
            height=10,
        )
        self.result_tree.heading("gift", text="推荐礼物")
        self.result_tree.heading("score", text="匹配分数")
        self.result_tree.heading("hint", text="命中B列语句")
        self.result_tree.column("gift", width=210, anchor="w")
        self.result_tree.column("score", width=90, anchor="center")
        self.result_tree.column("hint", width=620, anchor="w")
        self.result_tree.pack(fill="both", expand=True)

        tip = "提示：先绑定窗口，再设置固定区域；后续每次点击“识别固定区域”即可。"
        ttk.Label(self, text=tip, foreground="#666").pack(fill="x", padx=10, pady=(0, 8))

    def start_bind_window(self) -> None:
        if self.bind_waiting:
            return
        self.bind_waiting = True
        self.status_var.set("请在3秒内切到目标窗口...")
        self.after(3000, self.complete_bind_window)

    def complete_bind_window(self) -> None:
        self.bind_waiting = False
        hwnd = Win32WindowHelper.get_foreground_window()
        if hwnd is None:
            self.status_var.set("绑定失败：未获取到前台窗口")
            return

        if hwnd == self.winfo_id():
            self.status_var.set("绑定失败：当前仍是本工具窗口")
            messagebox.showwarning("提示", "请点击绑定后，切换到游戏窗口再等待3秒。")
            return

        if not Win32WindowHelper.is_window(hwnd):
            self.status_var.set("绑定失败：句柄无效")
            return

        title = Win32WindowHelper.get_window_title(hwnd) or "无标题窗口"
        rect = Win32WindowHelper.get_window_rect(hwnd)
        if rect is None:
            self.status_var.set("绑定失败：无法读取窗口区域")
            return

        self.bound_hwnd = hwnd
        self.bound_region_rel = None
        self.bound_window_var.set(f"已绑定窗口：{title}  hwnd={hwnd}")
        self.region_var.set("未设置固定识别区域")
        self.status_var.set("窗口绑定成功，请设置固定区域")

    def set_fixed_region(self) -> None:
        if self.bound_hwnd is None:
            messagebox.showwarning("提示", "请先绑定窗口。")
            return
        if not Win32WindowHelper.is_window(self.bound_hwnd):
            self.status_var.set("窗口已失效，请重新绑定")
            self.bound_hwnd = None
            self.bound_region_rel = None
            return

        rect = Win32WindowHelper.get_window_rect(self.bound_hwnd)
        if rect is None:
            messagebox.showerror("错误", "无法获取绑定窗口区域。")
            return
        left, top, right, bottom = rect
        if right <= left or bottom <= top:
            messagebox.showerror("错误", "窗口区域无效。")
            return

        try:
            img = ImageGrab.grab(bbox=(left, top, right, bottom)).convert("RGB")
            abs_bbox = RegionSelector(self, img, left, top).select_bbox()
        except Exception as exc:  # noqa: BLE001
            self.write_log("设置固定区域异常", traceback.format_exc())
            self.status_var.set(f"设置区域失败：{exc}（已写入log.txt）")
            return
        if abs_bbox is None:
            self.status_var.set("已取消区域设置")
            return

        x1, y1, x2, y2 = abs_bbox
        self.bound_region_rel = (x1 - left, y1 - top, x2 - left, y2 - top)
        rel = self.bound_region_rel
        self.region_var.set(f"固定区域：x={rel[0]} y={rel[1]} w={rel[2]-rel[0]} h={rel[3]-rel[1]}")
        self.status_var.set("固定区域设置成功")

    def start_capture(self) -> None:
        self.auto_running = True
        if self.auto_job is not None:
            self.after_cancel(self.auto_job)
            self.auto_job = None
        self.status_var.set("自动识别已启动（每秒一次）")
        self._run_auto_capture_once()

    def pause_auto_recognition(self) -> None:
        self.auto_running = False
        if self.auto_job is not None:
            self.after_cancel(self.auto_job)
            self.auto_job = None
        self.status_var.set("自动识别已暂停")

    def _schedule_next_auto_capture(self) -> None:
        if not self.auto_running:
            self.auto_job = None
            return
        self.auto_job = self.after(1000, self._run_auto_capture_once)

    def _run_auto_capture_once(self) -> None:
        try:
            if not self.auto_running:
                self.auto_job = None
                return
            if self.working:
                self._schedule_next_auto_capture()
                return
            role = self.role_var.get().strip()
            if not role:
                self.auto_running = False
                self.auto_job = None
                messagebox.showwarning("提示", "请先选择角色。")
                self.status_var.set("自动识别停止：未选择角色")
                return

            if self.bound_hwnd is None or not Win32WindowHelper.is_window(self.bound_hwnd):
                self.auto_running = False
                self.auto_job = None
                messagebox.showwarning("提示", "请先绑定有效窗口。")
                self.status_var.set("自动识别停止：未绑定有效窗口")
                return
            if self.bound_region_rel is None:
                self.auto_running = False
                self.auto_job = None
                messagebox.showwarning("提示", "请先设置固定识别区域。")
                self.status_var.set("自动识别停止：未设置固定区域")
                return

            rect = Win32WindowHelper.get_window_rect(self.bound_hwnd)
            if rect is None:
                self.auto_running = False
                self.auto_job = None
                self.status_var.set("识别失败：无法获取窗口区域")
                return
            win_l, win_t, win_r, win_b = rect
            rx1, ry1, rx2, ry2 = self.bound_region_rel
            x1 = max(win_l + rx1, win_l)
            y1 = max(win_t + ry1, win_t)
            x2 = min(win_l + rx2, win_r)
            y2 = min(win_t + ry2, win_b)
            if x2 - x1 < 8 or y2 - y1 < 8:
                self.auto_running = False
                self.auto_job = None
                self.status_var.set("识别失败：固定区域越界，请重新设置")
                return

            image = ImageGrab.grab(bbox=(x1, y1, x2, y2)).convert("RGB")
            self.working = True
            self.btn_bind_window.state(["disabled"])
            self.btn_set_region.state(["disabled"])
            self.btn_capture.state(["disabled"])
            self.btn_pause.state(["disabled"])
            self.status_var.set("OCR识别中（自动）...")

            worker = threading.Thread(
                target=self._ocr_and_match_worker,
                args=(role, image),
                daemon=True,
            )
            worker.start()
        except Exception as exc:  # noqa: BLE001
            self.auto_running = False
            self.auto_job = None
            self.write_log("自动识别流程异常", traceback.format_exc())
            self.status_var.set(f"自动识别异常：{exc}（已写入log.txt）")

    def _get_ocr_engine(self) -> PaddleOCR:
        with self.ocr_lock:
            if self.ocr is None:
                self.ocr = PaddleOCR(lang="ch", use_angle_cls=True, show_log=False)
            return self.ocr

    def _ocr_and_match_worker(self, role: str, image: Image.Image) -> None:
        error = None
        text = ""
        results: List[Tuple[str, float, str]] = []
        try:
            ocr_engine = self._get_ocr_engine()
            ocr_result = ocr_engine.ocr(np.array(image), cls=True)

            lines: List[str] = []
            for block in ocr_result:
                for item in block:
                    if len(item) >= 2 and isinstance(item[1], (list, tuple)) and item[1]:
                        line_text = str(item[1][0]).strip()
                        if line_text:
                            lines.append(line_text)

            text = "\n".join(lines)
            results = self.matcher.match(role, text)
        except Exception as exc:  # noqa: BLE001
            error = traceback.format_exc()

        self.after(0, self._finish_worker, error, text, results)

    def _finish_worker(
        self,
        error: Optional[str],
        text: str,
        results: List[Tuple[str, float, str]],
    ) -> None:
        self.working = False
        self.btn_bind_window.state(["!disabled"])
        self.btn_set_region.state(["!disabled"])
        self.btn_capture.state(["!disabled"])
        self.btn_pause.state(["!disabled"])

        if error:
            self.write_log("OCR识别异常", error)
            self.status_var.set("识别失败（已写入log.txt，自动继续）")
            self._schedule_next_auto_capture()
            return

        self.ocr_text.delete("1.0", "end")
        self.ocr_text.insert("1.0", text if text else "（未识别到有效文本）")

        for item_id in self.result_tree.get_children():
            self.result_tree.delete(item_id)

        if not text:
            self.status_var.set("未识别到文字（自动继续）")
            self._schedule_next_auto_capture()
            return

        if not results:
            self.status_var.set("已识别但无匹配（自动继续）")
            self._schedule_next_auto_capture()
            return

        for gift, score, hint in results:
            self.result_tree.insert("", "end", values=(gift, f"{score:.2f}", hint))
        self.status_var.set("识别与匹配完成（自动继续）")
        self._schedule_next_auto_capture()


def main() -> None:
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
