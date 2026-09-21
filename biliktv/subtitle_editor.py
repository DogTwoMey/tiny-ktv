"""Desktop lyric review, ruby editing and reference-provider settings."""
import copy
import uuid
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog
import webbrowser
from .subtitles import (load_project, save_project, validate, cue_text, notation, parse_notation,
                        annotate, preview_scene, export_project, font_path,
                        subtitle_style, shift_cues, cue_warning, export_text, invalidate_word_timing)
from .subtitle_timeline import Timeline
from .lyric_sources import moegirl_reference
from .lyrics_api import PROVIDERS, load_config, save_config, search_reference
from .runtime import Runner
from .alignment import align_project, reference_project


class ApiSettings(tk.Toplevel):
    """Edit per-provider credentials without placing plaintext keys in project files."""
    def __init__(self, parent):
        super().__init__(parent)
        self.title("歌词检索 API 设置")
        self.geometry("760x470")
        try:
            self.config_data = load_config()
        except RuntimeError as error:
            messagebox.showerror("API 设置", str(error), parent=self)
            self.destroy()
            return
        panel = ttk.Frame(self, padding=18)
        panel.pack(fill="both", expand=True)
        ttk.Label(panel, text="检索服务（OpenAI 使用 API key，ChatGPT 订阅不包含 API 额度）").pack(anchor="w")
        self.provider = tk.StringVar(value=self.config_data["provider"])
        ttk.Combobox(panel, values=list(PROVIDERS), textvariable=self.provider, state="readonly").pack(anchor="w", pady=6)
        ttk.Label(panel, text="DeepSeek 搭配的联网搜索服务（需另外配置该服务的 key）").pack(anchor="w")
        self.search_provider = tk.StringVar(value=self.config_data["search_provider"])
        ttk.Combobox(panel, values=["Qwen", "OpenAI", "Gemini"], textvariable=self.search_provider, state="readonly").pack(anchor="w", pady=6)
        notebook = ttk.Notebook(panel)
        notebook.pack(fill="both", expand=True, pady=8)
        self.fields = {}
        for provider in PROVIDERS:
            tab = ttk.Frame(notebook, padding=12)
            notebook.add(tab, text=provider)
            self.fields[provider] = {}
            for row, (field, label) in enumerate((("api-token", "API key / api-token"), ("model", "模型名称"), ("endpoint", "API 地址"))):
                ttk.Label(tab, text=label).grid(row=row, column=0, sticky="w", pady=6)
                value = tk.StringVar(value=self.config_data["providers"][provider][field])
                self.fields[provider][field] = value
                ttk.Entry(tab, textvariable=value, show="*" if field == "api-token" else "", width=66).grid(row=row, column=1, sticky="ew", padx=8)
            tab.columnconfigure(1, weight=1)
        ttk.Label(panel, text="密钥按当前 Windows 账户加密保存；仅向你配置的 API 地址发送请求。\n检索会发送歌名和歌手，可能产生 API 费用；DeepSeek 整理时也会接收检索正文。", wraplength=700).pack(anchor="w")
        ttk.Button(panel, text="保存设置", command=self.save).pack(anchor="e", pady=8)

    def save(self):
        """Persist all edited provider settings together."""
        self.config_data.update(provider=self.provider.get(), search_provider=self.search_provider.get())
        self.config_data["providers"] = {p: {k: v.get().strip() for k, v in fields.items()} for p, fields in self.fields.items()}
        try:
            save_config(self.config_data)
            self.destroy()
        except (OSError, RuntimeError) as error:
            messagebox.showerror("API 设置", str(error), parent=self)


class SubtitleEditor(tk.Toplevel):
    """Review sentence timing, ruby groups and sourced lyric references before export."""
    def __init__(self, app, path):
        super().__init__(app)
        self.app, self.path = app, Path(path)
        self.project = load_project(path)
        self.saved_project = copy.deepcopy(self.project)
        self.draft_path = self.path.with_suffix(".autosave.json")
        if self.draft_path.exists() and self.draft_path.stat().st_mtime > self.path.stat().st_mtime:
            try:
                draft = load_project(self.draft_path)
                if draft != self.project and messagebox.askyesno("恢复字幕草稿", "发现较新的自动草稿，是否恢复？", parent=self):
                    self.project = draft
            except (ValueError, OSError):
                pass
        self.undo_stack, self.redo_stack = [], []
        self.autosave_timer = None
        from PIL import ImageFont
        self.lyric_font = ImageFont.truetype(str(font_path(self.project["language"])), 16).getname()[0]
        self.current = None
        self.loading = False
        self.aligning = False
        self.frozen_controls = []
        self.playing_row = None
        self.follow_playback = tk.BooleanVar(value=True)
        self.title("字幕工作台 · " + self.project["title"])
        self.geometry("1280x920")
        self.minsize(1050, 760)
        self.protocol("WM_DELETE_WINDOW", self.close)
        panel = ttk.Frame(self, padding=14)
        panel.pack(fill="both", expand=True)
        top = ttk.Frame(panel)
        top.pack(fill="x")
        for label, command in (("保存 Ctrl+S", self.save), ("撤销", self.undo), ("重做", self.redo),
                               ("下一条待审", self.next_pending), ("通过并下一条", self.approve_next),
                               ("导出 MP4", self.export), ("导出字幕文件", self.export_subtitles)):
            ttk.Button(top, text=label, command=command).pack(side="left", padx=(0, 6))
        self.status = tk.StringVar(value="修改文字、假名或时间会撤销该行审核；逐行确认后才能导出。")
        feedback = ttk.Frame(panel)
        feedback.pack(fill="x", pady=8)
        self.search_cancel = ttk.Button(feedback, text="取消任务", command=self.app.cancel, state="disabled")
        self.search_cancel.pack(side="right", padx=6)
        self.search_progress = ttk.Progressbar(feedback, mode="indeterminate", length=110)
        self.search_progress.pack(side="right", padx=6)
        ttk.Label(feedback, textvariable=self.status, wraplength=830).pack(side="left")
        self.progress = tk.StringVar()
        ttk.Label(panel, textvariable=self.progress).pack(anchor="w", pady=(0, 5))
        self.notebook = ttk.Notebook(panel)
        self.notebook.pack(fill="both", expand=True)
        editing, reference_tab, display_tab = (ttk.Frame(self.notebook, padding=6) for _ in range(3))
        self.notebook.add(editing, text="校时与审核")
        self.notebook.add(reference_tab, text="歌词母本")
        self.notebook.add(display_tab, text="画面样式")
        self.notebook.bind("<<NotebookTabChanged>>", self.tab_changed)
        panel = editing
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(2, weight=1, minsize=60)
        self.timeline = Timeline(panel, self.path.parent / "review.wav", lambda: self.project,
                                 self.mark_time, self.playback_preview, self.status.set)
        self.timeline.grid(row=0, column=0, sticky="ew")
        controls = self.timeline.play_button.master
        ttk.Checkbutton(controls, text="跟随播放行", variable=self.follow_playback).pack(side="left", padx=5)
        self.align_button = ttk.Button(controls, text="模型重新对齐", command=self.realign)
        self.align_button.pack(side="left", padx=4)
        ttk.Button(controls, text="听一遍打点", command=self.one_play).pack(side="left", padx=4)
        operations = ttk.Frame(panel)
        operations.grid(row=1, column=0, sticky="ew", pady=3)
        for label, command in (("拆分当前行", self.split), ("合并所选行", self.merge), ("添加行", self.add),
                               ("删除当前行", self.delete), ("全选", self.select_all), ("批量审核通过", self.approve_selected),
                               ("提前 0.1 秒", lambda: self.shift(-.1)), ("延后 0.1 秒", lambda: self.shift(.1))):
            ttk.Button(operations, text=label, command=command).pack(side="left", padx=2)
        table = ttk.Frame(panel)
        table.grid(row=2, column=0, sticky="nsew")
        self.tree = ttk.Treeview(table, columns=("start", "end", "text", "review", "warning"), show="headings", height=6, selectmode="extended")
        style = f"Lyrics{id(self)}.Treeview"
        ttk.Style(self).configure(style, font=(self.lyric_font, 11), rowheight=28)
        self.tree.configure(style=style)
        for key, label, width in (("start", "起始秒", 75), ("end", "结束秒", 75), ("text", "歌词", 610), ("review", "审核", 75), ("warning", "校对提示", 105)):
            self.tree.heading(key, text=label)
            self.tree.column(key, width=width, stretch=key == "text")
        scrollbar = ttk.Scrollbar(table, command=self.tree.yview)
        scrollbar.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.tag_configure("approved", foreground="#277356")
        self.tree.tag_configure("warning", foreground="#9b5d11")
        self.tree.tag_configure("playing", background="#d6eefa")
        self.tree.bind("<<TreeviewSelect>>", self.selected)
        self.tree.bind("<Control-a>", self.select_all)
        row = ttk.Frame(panel)
        row.grid(row=3, column=0, sticky="ew", pady=8)
        self.start, self.end, self.text = tk.StringVar(), tk.StringVar(), tk.StringVar()
        self.reviewed = tk.BooleanVar()
        for label, variable in (("起始秒", self.start), ("结束秒", self.end)):
            ttk.Label(row, text=label).pack(side="left")
            ttk.Entry(row, textvariable=variable, width=10).pack(side="left", padx=6)
        ttk.Checkbutton(row, text="已核对歌词、读音与时间", variable=self.reviewed).pack(side="left", padx=8)
        ttk.Button(row, text="试听当前行", command=self.listen).pack(side="left")
        ttk.Button(row, text="更新排版预览", command=self.show_preview).pack(side="left", padx=6)
        ttk.Button(row, text="选中行起点", command=lambda: self.mark_time("start", self.timeline.playhead())).pack(side="left", padx=3)
        ttk.Button(row, text="选中行终点", command=lambda: self.mark_time("end", self.timeline.playhead())).pack(side="left", padx=3)
        ttk.Label(panel, text="歌词 / 假名：使用 {漢字|かんじ} 标注词组读音；例如 {未来|あした} 可保留歌曲特有读法。").grid(row=4, column=0, sticky="w")
        self.lyric_entry = ttk.Entry(panel, textvariable=self.text, font=(self.lyric_font, 13))
        self.lyric_entry.grid(row=5, column=0, sticky="ew", pady=5)
        self.preview_label = ttk.Label(panel)
        self.preview_label.grid(row=6, column=0, sticky="ew")
        ttk.Label(panel, text="Ctrl+空格 播放/暂停 · Ctrl+[ / ] 起止打点 · Ctrl+Enter 通过并下一条 · 拖动波形黄色边界校时",
                  foreground="#536477").grid(row=7, column=0, sticky="w", pady=4)
        display_tab.columnconfigure(0, weight=1)
        display_tab.rowconfigure(1, weight=1)
        style_controls = ttk.Frame(display_tab)
        style_controls.grid(row=0, column=0, sticky="ew")
        self.build_style_controls(style_controls)
        self.frame_label = ttk.Label(display_tab)
        self.frame_label.grid(row=1, column=0, sticky="nsew", pady=8)
        self.frame_label.bind("<Configure>", lambda _: self.playback_preview(self.timeline.position))
        ttk.Label(display_tab, text="16:9 字幕位置预览；背景为示意色。切回校时页定位，或用 Ctrl+空格播放查看动态效果。",
                  foreground="#536477").grid(row=2, column=0, sticky="w")
        for variable in (self.start, self.end, self.text):
            variable.trace_add("write", self.edited)
        reference = ttk.LabelFrame(reference_tab, text="歌词母本 · 核对版本后整首替换，或选中文字替换当前行", padding=8)
        reference.pack(fill="both", expand=True, pady=8)
        search = ttk.Frame(reference)
        search.pack(fill="x")
        existing = self.project.get("reference") or {}
        self.song = tk.StringVar(value=existing.get("song", self.project["title"]))
        self.artist = tk.StringVar(value=existing.get("artist", ""))
        self.reference_actions = []
        for label, variable, width in (("歌名", self.song, 28), ("歌手", self.artist, 18)):
            ttk.Label(search, text=label).pack(side="left")
            ttk.Entry(search, textvariable=variable, width=width).pack(side="left", padx=5)
        for label, command in (("API 设置", lambda: ApiSettings(self)), ("联网检索", self.search),
                               ("导入 TXT", self.import_reference), ("采用选中文字", self.adopt)):
            button = ttk.Button(search, text=label, command=command)
            button.pack(side="left", padx=3)
            self.reference_actions.append(button)
        actions = ttk.Frame(reference)
        actions.pack(fill="x", pady=(5, 0))
        for label, command in (("从萌娘百科链接导入歌词", self.import_url), ("确认版本并对齐导入", self.adopt_all),
                               ("按母本听一遍打点", lambda: self.one_play(use_reference=True))):
            button = ttk.Button(actions, text=label, command=command)
            button.pack(side="left", padx=(0, 6))
            self.reference_actions.append(button)
        self.reference_text = tk.Text(reference, height=7, wrap="word", font=(self.lyric_font, 11), undo=True)
        self.reference_text.pack(fill="both", expand=True, pady=6)
        self.reference_text.insert("1.0", existing.get("text", ""))
        self.sources = tk.Listbox(reference, height=2)
        self.sources.pack(fill="x")
        self.sources.bind("<Double-1>", self.open_source)
        ttk.Button(reference, text="浏览器查看完整检索结果与来源", command=self.open_reference).pack(anchor="w")
        self.refresh_sources()
        from .kana_review import KanaReview
        self.kana_tab = ttk.Frame(self.notebook)
        self.notebook.add(self.kana_tab, text="假名校对")
        self.kana_review = KanaReview(self, self.kana_tab)
        self.refresh()
        for shortcut, action in (("<Control-s>", self.save), ("<Control-z>", self.undo),
                                 ("<Control-Shift-Z>", self.redo), ("<Control-space>", self.timeline.toggle),
                                 ("<Control-Return>", self.approve_next),
                                 ("<Control-bracketleft>", lambda: self.mark_time("start", self.timeline.playhead())),
                                 ("<Control-bracketright>", lambda: self.mark_time("end", self.timeline.playhead()))):
            self.bind(shortcut, lambda event, action=action: (action(), "break")[1])
        self.autosave_timer = self.after(15000, self.autosave)

    # region Timing and display
    def tab_changed(self, _=None):
        """Refresh acoustic evidence after edits elsewhere in the workbench."""
        if not hasattr(self, "kana_review") or self.app.busy:
            return
        if self.notebook.select() == str(self.kana_tab) and self.guard_commit():
            self.kana_review.refresh()
        self.playback_preview(self.timeline.position)

    def build_style_controls(self, panel):
        """Expose persisted KTV presets without changing timing approvals."""
        style = subtitle_style(self.project)
        row = ttk.Frame(panel)
        row.pack(fill="x", pady=4)
        self.effect = tk.StringVar(value="匀速扫色" if style["mode"] == "sweep" else "整句")
        self.font_size = tk.IntVar(value=style["font_size"])
        self.bottom = tk.IntVar(value=style["bottom"])
        self.highlight = tk.StringVar(value=style["color"])
        self.next_line = tk.BooleanVar(value=style["next_line"])
        self.countdown = tk.BooleanVar(value=style["countdown"])
        ttk.Label(row, text="KTV 样式").pack(side="left")
        ttk.Combobox(row, textvariable=self.effect, values=("整句", "匀速扫色"), state="readonly", width=10).pack(side="left", padx=4)
        for label, variable, low, high in (("字号", self.font_size, 24, 80), ("底距", self.bottom, 60, 240)):
            ttk.Label(row, text=label).pack(side="left")
            ttk.Spinbox(row, textvariable=variable, from_=low, to=high, width=5).pack(side="left", padx=4)
        ttk.Combobox(row, textvariable=self.highlight, values=("#FFD54F", "#59D9FF", "#FF8CB9"), width=9, state="readonly").pack(side="left", padx=4)
        ttk.Checkbutton(row, text="下一句", variable=self.next_line).pack(side="left")
        ttk.Checkbutton(row, text="起唱倒计时", variable=self.countdown).pack(side="left")
        ttk.Button(row, text="应用样式", command=self.apply_style).pack(side="left", padx=4)
        ttk.Label(panel, text="匀速扫色按句内时间推进；灰色提示行显示下一句。字号和底距以 1280×720 排版基准计。",
                  foreground="#536477").pack(anchor="w")

    def apply_style(self):
        try:
            candidate = copy.deepcopy(self.project)
            candidate["subtitle_style"] = {**candidate.get("subtitle_style", {}), "mode": "sweep" if self.effect.get() == "匀速扫色" else "static",
                "font_size": self.font_size.get(), "bottom": self.bottom.get(), "color": self.highlight.get(),
                "next_line": self.next_line.get(), "countdown": self.countdown.get()}
            validate(candidate)
            self.checkpoint()
            self.project = candidate
            self.show_preview()
        except (ValueError, tk.TclError) as error:
            self.status.set(str(error))

    def playback_preview(self, seconds):
        """Preview the actual playhead without committing in-progress text edits."""
        from PIL import ImageTk
        if hasattr(self, "tree"):
            index = next((i for i, cue in enumerate(self.project["cues"]) if cue["start"] <= seconds < cue["end"]), None)
            if index != self.playing_row:
                if self.playing_row is not None and self.tree.exists(str(self.playing_row)):
                    self.tree.item(str(self.playing_row), tags=tuple(t for t in self.tree.item(str(self.playing_row), "tags") if t != "playing"))
                self.playing_row = index
                if index is not None and self.tree.exists(str(index)):
                    self.tree.item(str(index), tags=(*self.tree.item(str(index), "tags"), "playing"))
                    if self.timeline.playing and self.follow_playback.get():
                        self.tree.see(str(index))
        try:
            if self.notebook.index(self.notebook.select()) == 2:
                width = max(16, min(960, self.frame_label.winfo_width() - 4, (self.frame_label.winfo_height() - 4) * 16 // 9))
                self.frame_image = ImageTk.PhotoImage(preview_scene(self.project, seconds, full_frame=True).resize((width, width * 9 // 16)))
                self.frame_label.configure(image=self.frame_image, text="")
            else:
                self.image = ImageTk.PhotoImage(preview_scene(self.project, seconds).resize((800, 150)))
                self.preview_label.configure(image=self.image, text="")
        except (ValueError, RuntimeError) as error:
            self.status.set(str(error))
            for label in (self.preview_label, self.frame_label):
                label.configure(image="", text=f"当前字幕无法预览：{error}\n可在歌词母本中分行后整首替换，或拆分当前行。")

    def mark_time(self, boundary, value):
        """Apply a native-clock mark to the focused list selection only."""
        if not self.tree.selection():
            self.status.set("请先在列表中选择要打点的歌词行。")
            return
        self.selected(seek=False)
        if self.current is None or not self.guard_commit():
            return
        candidate = copy.deepcopy(self.project)
        candidate["cues"][self.current][boundary] = round(value, 3)
        invalidate_word_timing(candidate["cues"][self.current], self.project["cues"][self.current])
        candidate["cues"][self.current]["reviewed"] = False
        try:
            validate(candidate)
            self.checkpoint()
            self.project = candidate
            candidate["cues"][self.current].pop("alignment", None)
            self.refresh(self.current, seek=False)
        except ValueError as error:
            self.status.set(str(error))

    def shift(self, seconds):
        if not self.guard_commit():
            return
        indices = [int(i) for i in self.tree.selection()]
        if not indices:
            return
        try:
            candidate = shift_cues(self.project, indices, seconds)
            self.checkpoint()
            self.project = candidate
            self.refresh(indices[0])
            self.tree.selection_set(tuple(str(i) for i in indices))
        except ValueError as error:
            self.status.set(str(error))

    def merge(self):
        if not self.guard_commit():
            return
        indices = sorted(int(i) for i in self.tree.selection())
        if len(indices) < 2 or indices != list(range(indices[0], indices[-1] + 1)):
            self.status.set("请选择至少两行连续字幕再合并。")
            return
        candidate = copy.deepcopy(self.project)
        cues = candidate["cues"]
        merged = {"start": cues[indices[0]]["start"], "end": cues[indices[-1]]["end"],
                  "tokens": [], "reviewed": False}
        for i in indices:
            if merged["tokens"]:
                merged["tokens"].append({"text": " ", "ruby": ""})
            merged["tokens"].extend(cues[i]["tokens"])
        cues[indices[0]:indices[-1] + 1] = [merged]
        try:
            validate(candidate)
            self.checkpoint()
            self.project = candidate
            self.refresh(indices[0])
        except ValueError as error:
            self.status.set(str(error))
    # endregion

    # region Recovery and review
    def checkpoint(self):
        """Keep bounded, in-memory undo states before a project mutation."""
        if not self.undo_stack or self.undo_stack[-1] != self.project:
            self.undo_stack.append(copy.deepcopy(self.project))
            self.undo_stack = self.undo_stack[-50:]
        self.redo_stack.clear()

    def restore_history(self, source, destination):
        if not source:
            self.status.set("没有可恢复的操作。")
            return
        self.timeline.stop()
        destination.append(copy.deepcopy(self.project))
        self.project = source.pop()
        self.reference_text.delete("1.0", "end")
        self.reference_text.insert("1.0", (self.project.get("reference") or {}).get("text", ""))
        style = subtitle_style(self.project)
        self.effect.set("匀速扫色" if style["mode"] == "sweep" else "整句")
        for name, variable in (("font_size", self.font_size), ("bottom", self.bottom), ("color", self.highlight),
                               ("next_line", self.next_line), ("countdown", self.countdown)):
            variable.set(style[name])
        self.refresh_sources()
        self.refresh()

    def undo(self):
        if not self.guard_commit():
            self.refresh(self.current or 0)
            self.status.set("已恢复当前行上一次有效内容。")
            return
        self.restore_history(self.undo_stack, self.redo_stack)

    def redo(self):
        if self.guard_commit():
            self.restore_history(self.redo_stack, self.undo_stack)

    def sync_reference(self):
        """Capture edited mother-text without erasing its original retrieval."""
        text = self.reference_text.get("1.0", "end-1c")
        current = self.project.get("reference")
        if text and not current:
            self.checkpoint()
            self.project["reference"] = {"song": self.song.get(), "artist": self.artist.get(), "provider": "manual",
                                         "text": text, "sources": [], "reviewed": False}
        elif current and current["text"] != text:
            self.checkpoint()
            current.update(text=text, reviewed=False)

    def autosave(self):
        """Store recoverable valid edits separately from the explicit project save."""
        try:
            if not self.app.busy and self.guard_commit():
                self.sync_reference()
                if self.project != self.saved_project:
                    save_project(self.draft_path, self.project)
                else:
                    self.draft_path.unlink(missing_ok=True)
        except (OSError, ValueError) as error:
            self.status.set(f"自动草稿保存失败：{error}")
        self.autosave_timer = self.after(15000, self.autosave)

    def update_progress(self):
        cues = self.project["cues"]
        approved = sum(c.get("reviewed", False) for c in cues)
        self.progress.set(f"已审核 {approved} / {len(cues)} 行 · 待审核 {len(cues)-approved} 行 · 可读性提示 {sum(bool(cue_warning(c)) for c in cues)} 行")
        for i, cue in enumerate(cues):
            if self.tree.exists(str(i)):
                self.tree.set(str(i), "warning", cue_warning(cue))
                self.tree.item(str(i), tags=("approved" if cue.get("reviewed") else "warning" if cue_warning(cue) else "",
                                             "playing" if i == self.playing_row else ""))
        self.timeline.current = self.current
        self.timeline.draw()

    def next_pending(self):
        if not self.guard_commit():
            return
        cues = self.project["cues"]
        start = self.current + 1 if self.current is not None else 0
        for index in list(range(start, len(cues))) + list(range(start)):
            if not cues[index].get("reviewed"):
                self.tree.selection_set(str(index))
                self.tree.focus(str(index))
                self.tree.see(str(index))
                return
        self.status.set("全部字幕已审核，可以导出。")

    def approve_next(self):
        if self.current is not None and self.guard_commit():
            self.checkpoint()
            self.reviewed.set(True)
            self.commit()
            self.next_pending()

    def export_subtitles(self):
        if not self.save():
            return
        try:
            validate(self.project, reviewed=True)
            path = filedialog.asksaveasfilename(parent=self, defaultextension=".ass",
                filetypes=[("ASS 排版与扫色", "*.ass"), ("SRT 文本字幕", "*.srt"), ("LRC 歌词时间", "*.lrc")])
            if path:
                export_text(self.project, path)
                self.status.set(f"字幕文件已导出：{path}")
        except (ValueError, OSError) as error:
            self.status.set(str(error))
    # endregion

    def edited(self, *_):
        """Invalidate approval when editable subtitle content changes."""
        if not self.loading:
            self.reviewed.set(False)

    def select_all(self, _=None):
        """Select all subtitle rows for a batch review action."""
        self.tree.selection_set(self.tree.get_children())
        return "break"

    def approve_selected(self):
        """Approve the selected rows after validating and confirming the batch."""
        if not self.guard_commit():
            return
        selected = self.tree.selection()
        if not selected:
            self.status.set("请先选择字幕行；支持 Ctrl / Shift 多选或点击“全选”。")
            return
        if not messagebox.askyesno("批量审核", f"确认已核对所选 {len(selected)} 行的歌词、注音和时间？\n通过后仍可修改；修改会撤销对应行的审核。", parent=self):
            return
        self.checkpoint()
        for item in selected:
            cue = self.project["cues"][int(item)]
            cue["reviewed"] = True
            self.tree.set(item, "review", "已审核")
        if self.current is not None and str(self.current) in selected:
            self.reviewed.set(True)
        if self.save():
            self.status.set(f"已审核并保存 {len(selected)} 行；修改后需重新审核对应行。")

    def commit(self):
        """Apply the current row only when the complete timeline stays valid."""
        if self.current is None:
            return
        original = self.project["cues"][self.current]
        tokens = original["tokens"] if self.text.get() == notation(original["tokens"]) else parse_notation(self.text.get())
        cue = {**original, "start": float(self.start.get()), "end": float(self.end.get()),
               "tokens": copy.deepcopy(tokens), "reviewed": self.reviewed.get()}
        invalidate_word_timing(cue, original)
        candidate = copy.deepcopy(self.project)
        candidate["cues"][self.current] = cue
        validate(candidate)
        if candidate != self.project:
            self.checkpoint()
            self.project = candidate
        self.tree.item(str(self.current), values=(cue["start"], cue["end"], cue_text(cue), "已审核" if cue["reviewed"] else "待审核"))
        self.update_progress()

    def guard_commit(self):
        """Report invalid edits without discarding the user's current input."""
        if self.aligning:
            self.status.set("正在处理音频；可取消任务后继续编辑。")
            return False
        try:
            self.commit()
            return True
        except (ValueError, RuntimeError) as error:
            self.status.set(str(error))
            return False

    def selected(self, _=None, *, seek=True):
        """Preserve edits before changing the selected subtitle row."""
        selection = self.tree.selection()
        if not selection or self.loading or self.aligning:
            return
        focus = self.tree.focus()
        index = int(focus if focus in selection else selection[0])
        if index == self.current:
            return
        if not self.guard_commit():
            if self.current is not None:
                self.tree.selection_set(str(self.current))
            return
        self.current = index
        cue = self.project["cues"][index]
        self.loading = True
        self.start.set(str(cue["start"]))
        self.end.set(str(cue["end"]))
        self.text.set(notation(cue["tokens"]))
        self.reviewed.set(cue.get("reviewed", False))
        self.loading = False
        self.timeline.current = index
        if seek and not self.timeline.playing:
            self.timeline.seek(cue["start"])
        if self.timeline.playing:
            self.playback_preview(self.timeline.playhead())
        elif seek:
            self.show_preview()

    def refresh(self, index=0, *, seek=True):
        """Refresh rows after structural edits."""
        self.current = None
        self.playing_row = None
        self.tree.delete(*self.tree.get_children())
        for i, cue in enumerate(self.project["cues"]):
            self.tree.insert("", "end", iid=str(i), values=(cue["start"], cue["end"], cue_text(cue), "已审核" if cue.get("reviewed") else "待审核"))
        if self.project["cues"]:
            key = str(min(index, len(self.project["cues"]) - 1))
            self.tree.selection_set(key)
            self.tree.focus(key)
            self.tree.see(key)
            if not seek:
                self.selected(seek=False)
        else:
            self.text.set("")
            self.playback_preview(self.timeline.position)
        self.update_progress()
        if hasattr(self, "kana_review"):
            self.kana_review.refresh()

    def show_preview(self):
        """Display ruby positioning for the currently edited sentence."""
        if not self.guard_commit() or self.current is None:
            return
        try:
            seconds = self.timeline.position
            cue = self.project["cues"][self.current]
            if not cue["start"] <= seconds < cue["end"]:
                seconds = cue["start"]
            self.playback_preview(seconds)
        except (ValueError, RuntimeError) as error:
            self.status.set(str(error))

    def split(self):
        """Split the selected interval so the user can shorten long lyric lines."""
        if not self.guard_commit() or self.current is None:
            return
        index = self.current
        cue = self.project["cues"][index]
        if cue["end"] - cue["start"] < 0.02:
            self.status.set("当前字幕时间过短，无法继续拆分。")
            return
        raw = self.text.get()
        caret = self.lyric_entry.index(tk.INSERT)
        if not 0 < caret < len(raw):
            caret = len(raw) // 2
        try:
            first_tokens, second_tokens = parse_notation(raw[:caret]), parse_notation(raw[caret:])
            if not first_tokens or not second_tokens:
                raise ValueError("请将光标放在要拆分的两段歌词之间")
        except ValueError:
            self.status.set("请将歌词输入光标放在词组之间；不能拆开一组假名标记。")
            return
        self.checkpoint()
        second = copy.deepcopy(cue)
        position = self.timeline.position
        if not cue["start"] + .01 < position < cue["end"] - .01:
            position = cue["start"] + (cue["end"] - cue["start"]) * caret / len(raw)
        position = max(cue["start"] + .01, min(cue["end"] - .01, position))
        second["start"] = cue["end"] = round(position, 3)
        cue["tokens"], second["tokens"] = first_tokens, second_tokens
        invalidate_word_timing(cue)
        invalidate_word_timing(second)
        cue["reviewed"] = second["reviewed"] = False
        self.project["cues"].insert(index + 1, second)
        self.refresh(index)

    def add(self):
        """Insert a subtitle into an available gap near the selected row."""
        if not self.guard_commit():
            return
        cues = self.project["cues"]
        indices = list(range(len(cues) + 1))
        if self.current is not None:
            indices.sort(key=lambda index: abs(index - self.current))
        for index in indices:
            start = cues[index - 1]["end"] if index else 0
            end = min(start + 3, cues[index]["start"] if index < len(cues) else self.project["duration"])
            if end > start:
                self.checkpoint()
                cues.insert(index, {"start": start, "end": end, "tokens": [{"text": "新字幕", "ruby": ""}], "reviewed": False})
                self.refresh(index)
                return
        self.status.set("时间轴没有空余时间，请先缩短字幕或拆分当前行。")

    def delete(self):
        """Remove a selected lyric cue after preserving valid pending edits."""
        if self.current is not None and self.guard_commit():
            index = self.current
            self.checkpoint()
            del self.project["cues"][index]
            self.refresh(index)

    def save(self):
        """Save review progress and the editable lyric reference."""
        if not self.guard_commit():
            return False
        self.sync_reference()
        try:
            save_project(self.path, self.project)
            self.saved_project = copy.deepcopy(self.project)
            self.draft_path.unlink(missing_ok=True)
            self.status.set(f"已保存：{self.path}")
            return True
        except (OSError, ValueError) as error:
            self.status.set(str(error))
            return False

    def export(self):
        """Run reviewed subtitle export through the application's cancelable worker."""
        if self.app.busy or not self.save():
            return
        try:
            validate(self.project, reviewed=True)
        except ValueError as error:
            self.status.set(str(error))
            return
        self.app.runner = Runner()
        runner = self.app.runner
        self.app.status.set("正在烧录已审核字幕，视频保持分辨率并重新编码…")
        self.app.background(lambda: export_project(self.path, runner), lambda path: self.app.status.set(f"字幕视频已完成：{path}"))

    def listen(self):
        """Audition the selected original-vocal interval using Windows audio playback."""
        if not self.guard_commit() or self.current is None:
            return
        cue = self.project["cues"][self.current]
        self.timeline.stop()
        self.timeline.seek(cue["start"])
        self.timeline.toggle(end=cue["end"])

    def refresh_sources(self):
        """Show source titles and URLs for manual verification."""
        self.sources.delete(0, "end")
        for source in (self.project.get("reference") or {}).get("sources", []):
            self.sources.insert("end", f"{source['title']} — {source['url']}")

    def open_reference(self):
        """Display citations and provider search suggestions together in the browser."""
        from .lyrics_api import reference_html
        if self.save() and self.project.get("reference"):
            path = self.path.parent / "reference.html"
            path.write_text(reference_html(self.project["reference"]), encoding="utf-8")
            webbrowser.open(path.resolve().as_uri())

    def open_source(self, _=None):
        """Open the user-selected citation in the browser."""
        from urllib.parse import urlsplit
        selected = self.sources.curselection()
        if selected:
            url = self.project["reference"]["sources"][selected[0]]["url"]
            if urlsplit(url).scheme in ("https", "http"):
                webbrowser.open(url)

    def set_reference(self, reference):
        """Install a reference candidate while keeping the subtitle timeline intact."""
        if not self.winfo_exists():
            return
        self.checkpoint()
        self.project["reference"] = reference
        self.reference_text.delete("1.0", "end")
        self.reference_text.insert("1.0", reference["text"])
        self.refresh_sources()
        self.save()
        status = reference.get("status", "lyrics_found")
        self.status.set({"lyrics_found": "歌词候选已载入；核对版本后可整首替换，也可选中文字替换当前行。",
                         "page_found": "已找到歌曲页面，但未取得歌词；可从页面链接或 TXT 导入。",
                         "not_found": "本次检索未取得歌词。可输入准确歌名，或从页面链接、TXT 导入。",
                         "unverified": "已显示检索回复；尚未确认取得歌词，请核对来源后通过 TXT 导入。"}.get(status, "请核对检索结果。"))
        if reference.get("grounding", {}).get("searchEntryPoint"):
            self.open_reference()

    def search(self):
        """Search with explicitly configured credentials and song metadata only."""
        if self.app.busy:
            return
        try:
            config = load_config()
        except RuntimeError as error:
            self.status.set(str(error))
            return
        song, artist = self.song.get(), self.artist.get()
        self.app.runner = Runner()
        runner = self.app.runner
        self.status.set("正在联网检索歌词母本…")
        self.app.background(lambda: search_reference(config, song, artist, runner.check), self.set_reference, owner=self)

    def set_search_busy(self, busy):
        """Keep task progress local and freeze draft mutations during inference."""
        if busy and self.aligning:
            pending = list(self.winfo_children())
            while pending:
                widget = pending.pop()
                pending.extend(widget.winfo_children())
                if isinstance(widget, ttk.Widget) and not isinstance(widget, (ttk.Frame, ttk.LabelFrame, ttk.Label, ttk.Notebook)) and widget is not self.search_cancel:
                    self.frozen_controls.append((widget, widget.state()))
                    widget.state(["disabled"])
            self.reference_text.configure(state="disabled")
        elif not busy:
            self.aligning = False
            for widget, state in self.frozen_controls:
                widget.state(["!disabled", *state])
            self.frozen_controls.clear()
            self.reference_text.configure(state="normal")
            if self.current is None:
                self.selected()
        for button in self.reference_actions:
            button.configure(state="disabled" if busy else "normal")
        self.search_cancel.configure(state="normal" if busy else "disabled")
        if busy:
            self.search_progress.start(12)
        else:
            self.search_progress.stop()

    def import_reference(self):
        """Load a user-supplied lyric text as a manually sourced reference."""
        path = filedialog.askopenfilename(parent=self, filetypes=[("歌词文本", "*.txt")])
        if path:
            try:
                if Path(path).stat().st_size > 1_000_000:
                    raise ValueError("歌词文本过大")
                self.set_reference({"song": self.song.get(), "artist": self.artist.get(), "provider": "manual",
                    "text": Path(path).read_text(encoding="utf-8-sig"), "sources": [], "reviewed": False})
            except (OSError, ValueError) as error:
                self.status.set(str(error))

    def import_url(self):
        """Import the lyrics section from a user-specified public wiki page."""
        if self.app.busy:
            return
        url = simpledialog.askstring("歌词来源", "萌娘百科词条 HTTPS 地址：", parent=self)
        if not url:
            return
        song, artist = self.song.get().strip(), self.artist.get().strip()
        self.app.runner = Runner()
        runner = self.app.runner
        self.status.set("正在读取歌词来源页面…")
        self.app.background(lambda: moegirl_reference(song, artist, url.strip(), runner.check), self.set_reference, owner=self)

    def adopt_all(self):
        """Confirm the reference version before audio-based whole-song alignment."""
        if self.app.busy or not self.guard_commit():
            return
        try:
            candidate = self.reference_candidate()
            if not messagebox.askyesno("对齐并导入歌词",
                f"确认母本是当前歌曲的正确演唱版本，且正文只包含歌词？\n\n"
                f"将按母本换行生成 {len(candidate['cues'])} 句，并使用本地模型对齐原声。\n"
                "完成后保存备份和待审核字幕，请试听核对时间及注音。", parent=self):
                return
            self.start_alignment(candidate, "reference")
        except (ValueError, OSError, RuntimeError) as error:
            self.status.set(str(error))

    def reference_candidate(self):
        """Capture verified mother-text while preserving its sources."""
        text = self.reference_text.get("1.0", "end-1c").strip()
        candidate = reference_project(self.project, text)
        if not candidate.get("reference"):
            candidate["reference"] = {"song": self.song.get(), "artist": self.artist.get(), "provider": "manual", "sources": []}
        candidate["reference"].update(text=text, reviewed=True, status="lyrics_found")
        return candidate

    def realign(self):
        """Retain existing text and ruby while rebuilding timestamps from vocals."""
        if not self.app.busy and self.guard_commit():
            self.start_alignment(copy.deepcopy(self.project), "alignment")

    def check_kana(self):
        """Add local acoustic reading evidence while preserving existing ruby."""
        from .kana_check import check_project
        if self.app.busy or not self.guard_commit():
            return
        if self.project["language"] != "ja" or not self.project["cues"]:
            self.status.set("请先载入已分句、已对轴的日语字幕。")
            return
        self.timeline.stop()
        self.aligning = True
        candidate = copy.deepcopy(self.project)
        self.app.runner = Runner()
        runner, folder = self.app.runner, self.path.parent
        self.status.set("正在准备本地音频假名校对…")
        def completed(result):
            try:
                self.apply_timing(result, "kana-check")
                self.kana_review.refresh()
                self.notebook.select(self.kana_tab)
                self.status.set("假名校对结果已保存，请逐句查看差异并试听；已有读音保留，可在此页修正。")
            except (ValueError, OSError, RuntimeError):
                self.status.set("假名校对结果保存失败，请检查工程目录权限和磁盘空间后重试。")
        self.app.background(lambda: check_project(candidate, folder, runner, lambda text: self.app.events.put(("status", text))),
                            completed, owner=self)

    def start_alignment(self, candidate, reason):
        """Run cancellable local inference without sharing the editable draft."""
        self.timeline.stop()
        self.aligning = True
        self.app.runner = Runner()
        runner, folder = self.app.runner, self.path.parent
        self.status.set("正在准备本地音频对齐…")
        def completed(result):
            try:
                self.apply_timing(result, reason)
            except (ValueError, OSError, RuntimeError):
                self.status.set("对齐结果保存失败，请检查工程目录权限和磁盘空间后重试。")
        self.app.background(lambda: align_project(candidate, folder, runner, lambda text: self.app.events.put(("status", text))),
                            completed, owner=self)

    def apply_timing(self, candidate, reason="timing"):
        """Atomically save a complete timing pass and retain a recoverable backup."""
        if not self.winfo_exists():
            return
        backup = self.path.with_name(f"{self.path.stem}.before-{reason}-{uuid.uuid4().hex[:8]}.json")
        save_project(backup, self.project)
        save_project(self.path, candidate)
        self.checkpoint()
        self.project = candidate
        self.saved_project = copy.deepcopy(candidate)
        self.draft_path.unlink(missing_ok=True)
        self.refresh()
        self.notebook.select(0)
        uncertain = sum(bool((cue.get("alignment") or {}).get("uncertain")) for cue in candidate["cues"])
        estimated = sum(bool((cue.get("alignment") or {}).get("estimated")) for cue in candidate["cues"])
        timing = f"其中 {estimated} 句未能定位，已暂排时间，请听一遍打点。" if estimated else "请试听审核。"
        self.status.set(f"已导入并保存 {len(candidate['cues'])} 句；对齐待核 {uncertain} 句。{timing}备份：{backup.name}")

    def one_play(self, use_reference=False):
        """Record a listening pass using current lines or a confirmed mother-text."""
        if self.app.busy or not self.guard_commit():
            return
        from .one_play import OnePlay
        try:
            candidate = self.reference_candidate() if use_reference else copy.deepcopy(self.project)
            if not candidate["cues"]:
                raise ValueError("请先导入歌词或生成字幕")
            if use_reference and not messagebox.askyesno("母本打点", "确认母本版本与原声相同，按当前换行逐句听歌打点？", parent=self):
                return
            OnePlay(self, candidate, self.apply_timing)
        except (ValueError, RuntimeError) as error:
            self.status.set(str(error))

    def adopt(self):
        """Apply selected mother-text to one timed cue and regenerate editable ruby."""
        if self.current is None:
            return
        if (self.project.get("reference") or {}).get("status", "lyrics_found") != "lyrics_found":
            self.status.set("当前检索结果尚未取得可用歌词，请从页面链接或 TXT 导入后再采用。")
            return
        try:
            text = self.reference_text.get("sel.first", "sel.last").strip()
            if not text or "\n" in text:
                raise ValueError("请仅选择与当前字幕时间对应的一行歌词")
            self.text.set(notation(annotate(text, self.project["language"])))
            self.show_preview()
        except tk.TclError:
            self.status.set("请先在母本中选取当前行的歌词")
        except ValueError as error:
            self.status.set(str(error))

    def close(self):
        """Offer to save pending review work before closing."""
        decision = messagebox.askyesnocancel("关闭字幕编辑器", "保存当前字幕审核进度？", parent=self)
        if decision is None or decision and not self.save():
            return
        if decision is False:
            self.draft_path.unlink(missing_ok=True)
        self.destroy()

    def destroy(self):
        if self.app.task_owner is self:
            self.app.cancel()
        if self.autosave_timer:
            self.after_cancel(self.autosave_timer)
            self.autosave_timer = None
        if hasattr(self, "timeline"):
            self.timeline.stop()
            if self.timeline.audio:
                self.timeline.audio.close()
        super().destroy()
