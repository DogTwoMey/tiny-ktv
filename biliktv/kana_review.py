"""Acoustic kana evidence and explicit human correction inside the workbench."""
import copy
from difflib import SequenceMatcher
import tkinter as tk
from tkinter import ttk

from .kana_check import check_status, cue_signature, expected_reading, normalize_kana


class KanaReview(ttk.Frame):
    """Compare each line, audition it and edit the selected token's reading."""
    def __init__(self, editor, parent):
        super().__init__(parent, padding=8)
        self.editor = editor
        self.index = None
        self.pack(fill="both", expand=True)
        actions = ttk.Frame(self)
        actions.pack(fill="x")
        for title, command in (("本地音频假名校对", editor.check_kana), ("刷新列表", self.refresh),
                               ("下一处待核", self.next_pending), ("试听本句", self.listen),
                               ("已试听确认读音", self.confirm)):
            ttk.Button(actions, text=title, command=command).pack(side="left", padx=3)
        ttk.Label(self, text="试验功能：先完成对轴，再逐句识别原声。歌声可能漏音或误识别，结果仅供试听校对参考。",
                  wraplength=950).pack(anchor="w", pady=8)
        table = ttk.Frame(self)
        table.pack(fill="both", expand=True)
        self.rows = ttk.Treeview(table, columns=("line", "text", "status"), show="headings", height=8, selectmode="browse")
        for key, title, width in (("line", "句", 50), ("text", "歌词", 600), ("status", "读音检查", 180)):
            self.rows.heading(key, text=title)
            self.rows.column(key, width=width, stretch=key == "text")
        scroll = ttk.Scrollbar(table, command=self.rows.yview)
        self.rows.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.rows.pack(fill="both", expand=True)
        self.rows.bind("<<TreeviewSelect>>", self.select)
        self.rows.tag_configure("pending", foreground="#9b5d11")
        self.expected = tk.StringVar()
        ttk.Label(self, textvariable=self.expected, wraplength=950).pack(anchor="w", pady=5)
        ttk.Label(self, text="音频识别（红色为差异）：可选取一段假名填入下方选中的词组。").pack(anchor="w")
        self.heard = tk.Text(self, height=3, wrap="word", font=(editor.lyric_font, 13), exportselection=False)
        self.heard.pack(fill="x", pady=5)
        self.heard.tag_configure("difference", foreground="#ae2525", background="#ffe8e8")
        row = ttk.Frame(self)
        row.pack(fill="x", pady=5)
        self.token = ttk.Combobox(row, state="readonly", width=30)
        self.token.pack(side="left")
        self.token.bind("<<ComboboxSelected>>", self.select_token)
        self.reading = tk.StringVar()
        ttk.Entry(row, textvariable=self.reading, width=26).pack(side="left", padx=6)
        ttk.Button(row, text="填入选中假名", command=self.adopt).pack(side="left", padx=3)
        ttk.Button(row, text="保存此词读音", command=self.apply).pack(side="left", padx=3)
        self.refresh()

    def refresh(self):
        """Reload statuses, including evidence invalidated by text or timing edits."""
        from .subtitles import cue_text
        self.rows.delete(*self.rows.get_children())
        for i, cue in enumerate(self.editor.project["cues"]):
            status = check_status(cue)
            self.rows.insert("", "end", iid=str(i), values=(i + 1, cue_text(cue), status),
                             tags=() if status == "读音已听审" else ("pending",))
        if self.editor.project["cues"]:
            index = min(self.index or 0, len(self.editor.project["cues"]) - 1)
            self.rows.selection_set(str(index))
            self.rows.see(str(index))
            self.select()
        else:
            self.index = None
            self.expected.set("")
            self.heard.configure(state="normal")
            self.heard.delete("1.0", "end")
            self.heard.configure(state="disabled")
            self.token.set("")
            self.token.configure(values=[])
            self.reading.set("")

    def select(self, _=None):
        """Display the selected line's saved and acoustically recognized readings."""
        if not self.rows.selection():
            return
        self.index = int(self.rows.selection()[0])
        cue = self.editor.project["cues"][self.index]
        report = cue.get("kana_check") or {}
        self.expected.set("现有读音：" + expected_reading(cue) + "\n状态：" + check_status(cue))
        heard = report.get("heard", "")
        self.heard.configure(state="normal")
        self.heard.delete("1.0", "end")
        self.heard.insert("1.0", heard)
        for kind, _, _, first, last in SequenceMatcher(None, normalize_kana(expected_reading(cue)), heard, autojunk=False).get_opcodes():
            if kind != "equal":
                self.heard.tag_add("difference", f"1.0+{first}c", f"1.0+{last}c")
        self.heard.configure(state="disabled")
        self.token.configure(values=[t["text"] for t in cue["tokens"]])
        if cue["tokens"]:
            self.token.current(0)
            self.select_token()

    def select_token(self, _=None):
        """Load the explicit reading of the chosen lyric group."""
        if self.index is not None and self.token.current() >= 0:
            self.reading.set(self.editor.project["cues"][self.index]["tokens"][self.token.current()].get("ruby", ""))

    def adopt(self):
        """Copy the user's selected acoustic kana into the editable reading field."""
        try:
            self.reading.set(self.heard.get("sel.first", "sel.last"))
        except tk.TclError:
            self.editor.status.set("请先在音频识别结果中选取这个词的假名。")

    def apply(self):
        """Save an explicit reading correction with undo support and pending review."""
        from .subtitles import validate
        if self.index is None or self.token.current() < 0 or not self.editor.guard_commit():
            return
        candidate = copy.deepcopy(self.editor.project)
        cue = candidate["cues"][self.index]
        cue["tokens"][self.token.current()]["ruby"] = self.reading.get().strip()
        cue["reviewed"] = False
        try:
            validate(candidate)
        except ValueError as error:
            self.editor.status.set(str(error))
            return
        self.editor.checkpoint()
        self.editor.project = candidate
        self.editor.refresh(self.index)
        if self.editor.save():
            self.editor.status.set("已保存词组读音；请试听确认后标记读音听审。")
        self.refresh()

    def confirm(self):
        """Record human reading review without implicitly approving lyric timing."""
        if self.index is None or not self.editor.guard_commit():
            return
        cue = self.editor.project["cues"][self.index]
        report = cue.get("kana_check")
        if not report:
            self.editor.status.set("请先运行音频假名校对。")
            return
        self.editor.checkpoint()
        cue["kana_check"] = {**report, "confirmed_signature": cue_signature(cue)}
        self.editor.save()
        self.refresh()

    def listen(self):
        """Play the selected line's original audio interval."""
        if self.index is not None and self.editor.guard_commit():
            cue = self.editor.project["cues"][self.index]
            self.editor.timeline.stop()
            self.editor.timeline.seek(cue["start"])
            self.editor.timeline.toggle(end=cue["end"])

    def next_pending(self):
        """Navigate through lines still requiring human reading review."""
        cues = self.editor.project["cues"]
        start = (self.index or 0) + 1
        for i in list(range(start, len(cues))) + list(range(start)):
            if i < len(cues) and check_status(cues[i]) != "读音已听审":
                self.rows.selection_set(str(i))
                self.rows.see(str(i))
                self.select()
                return
        self.editor.status.set("全部读音已听审；请继续核对歌词与时间。" if cues else "请先载入日语字幕。")
