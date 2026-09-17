"""Desktop lyric review, ruby editing and reference-provider settings."""
import copy
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import wave
import webbrowser
from .subtitles import (load_project, save_project, validate, cue_text, notation, parse_notation,
                        annotate, preview, export_project)
from .lyrics_api import PROVIDERS, load_config, save_config, search_reference
from .runtime import Runner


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
        self.current = None
        self.loading = False
        self.title("字幕审核 · " + self.project["title"])
        self.geometry("1200x860")
        self.minsize(1050, 760)
        self.protocol("WM_DELETE_WINDOW", self.close)
        panel = ttk.Frame(self, padding=14)
        panel.pack(fill="both", expand=True)
        top = ttk.Frame(panel)
        top.pack(fill="x")
        for label, command in (("保存草稿", self.save), ("拆分当前行", self.split), ("添加行", self.add),
                               ("删除当前行", self.delete), ("审核后导出 MP4", self.export)):
            ttk.Button(top, text=label, command=command).pack(side="left", padx=(0, 6))
        self.status = tk.StringVar(value="修改文字、假名或时间会撤销该行审核；逐行确认后才能导出。")
        ttk.Label(panel, textvariable=self.status, wraplength=1100).pack(anchor="w", pady=8)
        self.tree = ttk.Treeview(panel, columns=("start", "end", "text", "review"), show="headings", height=8, selectmode="browse")
        for key, label, width in (("start", "起始秒", 80), ("end", "结束秒", 80), ("text", "歌词", 730), ("review", "审核", 80)):
            self.tree.heading(key, text=label)
            self.tree.column(key, width=width, stretch=key == "text")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self.selected)
        row = ttk.Frame(panel)
        row.pack(fill="x", pady=8)
        self.start, self.end, self.text = tk.StringVar(), tk.StringVar(), tk.StringVar()
        self.reviewed = tk.BooleanVar()
        for label, variable in (("起始秒", self.start), ("结束秒", self.end)):
            ttk.Label(row, text=label).pack(side="left")
            ttk.Entry(row, textvariable=variable, width=10).pack(side="left", padx=6)
        ttk.Checkbutton(row, text="已核对歌词、读音与时间", variable=self.reviewed).pack(side="left", padx=8)
        ttk.Button(row, text="试听当前行", command=self.listen).pack(side="left")
        ttk.Button(row, text="更新排版预览", command=self.show_preview).pack(side="left", padx=6)
        ttk.Label(panel, text="歌词 / 假名：使用 {漢字|かんじ} 标注词组读音；例如 {未来|あした} 可保留歌曲特有读法。").pack(anchor="w")
        ttk.Entry(panel, textvariable=self.text, font=("Yu Gothic", 13)).pack(fill="x", pady=5)
        self.preview_label = ttk.Label(panel)
        self.preview_label.pack(fill="x")
        for variable in (self.start, self.end, self.text):
            variable.trace_add("write", self.edited)
        reference = ttk.LabelFrame(panel, text="歌词母本 · 核对版本与来源后选取歌词，应用到当前字幕行", padding=8)
        reference.pack(fill="both", expand=True, pady=8)
        search = ttk.Frame(reference)
        search.pack(fill="x")
        existing = self.project.get("reference") or {}
        self.song = tk.StringVar(value=existing.get("song", self.project["title"]))
        self.artist = tk.StringVar(value=existing.get("artist", ""))
        for label, variable, width in (("歌名", self.song, 28), ("歌手", self.artist, 18)):
            ttk.Label(search, text=label).pack(side="left")
            ttk.Entry(search, textvariable=variable, width=width).pack(side="left", padx=5)
        for label, command in (("API 设置", lambda: ApiSettings(self)), ("联网检索", self.search),
                               ("导入 TXT", self.import_reference), ("采用选中文字", self.adopt)):
            ttk.Button(search, text=label, command=command).pack(side="left", padx=3)
        self.reference_text = tk.Text(reference, height=7, wrap="word", font=("Yu Gothic", 11), undo=True)
        self.reference_text.pack(fill="both", expand=True, pady=6)
        self.reference_text.insert("1.0", existing.get("text", ""))
        self.sources = tk.Listbox(reference, height=2)
        self.sources.pack(fill="x")
        self.sources.bind("<Double-1>", self.open_source)
        ttk.Button(reference, text="浏览器查看完整检索结果与来源", command=self.open_reference).pack(anchor="w")
        self.refresh_sources()
        self.refresh()

    def edited(self, *_):
        """Invalidate approval when editable subtitle content changes."""
        if not self.loading:
            self.reviewed.set(False)

    def commit(self):
        """Apply the current row only when the complete timeline stays valid."""
        if self.current is None:
            return
        cue = {"start": float(self.start.get()), "end": float(self.end.get()),
               "tokens": parse_notation(self.text.get()), "reviewed": self.reviewed.get()}
        candidate = copy.deepcopy(self.project)
        candidate["cues"][self.current] = cue
        validate(candidate)
        self.project = candidate
        self.tree.item(str(self.current), values=(cue["start"], cue["end"], cue_text(cue), "已审核" if cue["reviewed"] else "待审核"))

    def guard_commit(self):
        """Report invalid edits without discarding the user's current input."""
        try:
            self.commit()
            return True
        except (ValueError, RuntimeError) as error:
            self.status.set(str(error))
            return False

    def selected(self, _=None):
        """Preserve edits before changing the selected subtitle row."""
        selection = self.tree.selection()
        if not selection or self.loading:
            return
        index = int(selection[0])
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
        self.show_preview()

    def refresh(self, index=0):
        """Refresh rows after structural edits."""
        self.current = None
        self.tree.delete(*self.tree.get_children())
        for i, cue in enumerate(self.project["cues"]):
            self.tree.insert("", "end", iid=str(i), values=(cue["start"], cue["end"], cue_text(cue), "已审核" if cue.get("reviewed") else "待审核"))
        if self.project["cues"]:
            self.tree.selection_set(str(min(index, len(self.project["cues"]) - 1)))
        else:
            self.text.set("")

    def show_preview(self):
        """Display ruby positioning for the currently edited sentence."""
        if not self.guard_commit() or self.current is None:
            return
        try:
            from PIL import ImageTk
            self.image = ImageTk.PhotoImage(preview(self.project["cues"][self.current]).resize((960, 135)))
            self.preview_label.configure(image=self.image)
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
        second = copy.deepcopy(cue)
        second["start"] = cue["end"] = round((cue["start"] + cue["end"]) / 2, 3)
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
                cues.insert(index, {"start": start, "end": end, "tokens": [{"text": "新字幕", "ruby": ""}], "reviewed": False})
                self.refresh(index)
                return
        self.status.set("时间轴没有空余时间，请先缩短字幕或拆分当前行。")

    def delete(self):
        """Remove a selected lyric cue after preserving valid pending edits."""
        if self.current is not None and self.guard_commit():
            index = self.current
            del self.project["cues"][index]
            self.refresh(index)

    def save(self):
        """Save review progress and the editable lyric reference."""
        if not self.guard_commit():
            return False
        text = self.reference_text.get("1.0", "end-1c")
        if text and not self.project.get("reference"):
            self.project["reference"] = {"song": self.song.get(), "artist": self.artist.get(), "provider": "manual",
                                         "text": text, "sources": [], "reviewed": False}
        elif self.project.get("reference"):
            self.project["reference"]["text"] = text
        try:
            save_project(self.path, self.project)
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
        import winsound
        winsound.PlaySound(None, 0)
        cue = self.project["cues"][self.current]
        target = self.path.parent / ".preview.wav"
        try:
            with wave.open(str(self.path.parent / "review.wav"), "rb") as source:
                source.setpos(min(int(cue["start"] * source.getframerate()), source.getnframes()))
                frames = source.readframes(int((cue["end"] - cue["start"]) * source.getframerate()))
                with wave.open(str(target), "wb") as output:
                    output.setparams(source.getparams())
                    output.writeframes(frames)
            winsound.PlaySound(str(target), winsound.SND_FILENAME | winsound.SND_ASYNC)
        except (OSError, wave.Error, RuntimeError):
            self.status.set("试听失败，请检查工程中的 review.wav")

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
        self.project["reference"] = reference
        self.reference_text.delete("1.0", "end")
        self.reference_text.insert("1.0", reference["text"])
        self.refresh_sources()
        self.save()
        self.status.set("母本已载入，请核对版本和来源；选取一行歌词后点“采用选中文字”。")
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
        self.app.status.set("正在联网检索歌词母本…")
        self.app.background(lambda: search_reference(config, song, artist, runner.check), self.set_reference)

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

    def adopt(self):
        """Apply selected mother-text to one timed cue and regenerate editable ruby."""
        if self.current is None:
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
        import winsound
        winsound.PlaySound(None, 0)
        self.destroy()
