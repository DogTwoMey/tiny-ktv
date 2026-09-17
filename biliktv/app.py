import os
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from pathlib import Path
from .links import parse_share, resolve_short_link
from .pipeline import MODES, PITCH_MIN, PITCH_MAX, make_ktv
from .runtime import ROOT, DEFAULT_OUTPUT, Bridge, Runner, Cancelled


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("BiliKTV · 本地 KTV 视频制作")
        self.geometry("900x780")
        self.minsize(850, 750)
        self.bridge = Bridge()
        self.events = queue.Queue()
        self.runner = None
        self.busy = False
        self.task_owner = None
        self.link = None
        self.pages = []
        self.login_window = None
        self.login_epoch = 0
        self.worker = None
        self.subtitle_editor = None
        self.operation_cancelled = threading.Event()
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("TLabel", font=("Microsoft YaHei UI", 10))
        style.configure("TButton", font=("Microsoft YaHei UI", 10), padding=7)
        style.configure("Title.TLabel", font=("Microsoft YaHei UI", 23, "bold"))
        panel = ttk.Frame(self, padding=24)
        panel.pack(fill="both", expand=True)
        ttk.Label(panel, text="把喜欢的视频，变成你的 KTV", style="Title.TLabel").pack(anchor="w")
        ttk.Label(panel, text="GPU 优先人声分离 · 原画视频导出 · 本地加密保存登录态").pack(anchor="w", pady=(6, 18))
        account = ttk.Frame(panel)
        account.pack(fill="x")
        self.account = tk.StringVar(value="未登录 · 可先解析公开视频")
        ttk.Label(account, textvariable=self.account).pack(side="left")
        self.login_button = ttk.Button(account, text="扫码登录", command=self.login)
        self.login_button.pack(side="right")
        self.logout_button = ttk.Button(account, text="退出登录", command=self.logout)
        self.logout_button.pack(side="right", padx=8)
        ttk.Label(panel, text="粘贴哔哩哔哩链接、分享信息或 BV 号").pack(anchor="w", pady=(16, 6))
        self.share = tk.Text(panel, height=3, font=("Microsoft YaHei UI", 11), wrap="word", undo=False)
        self.share.pack(fill="x")
        row = ttk.Frame(panel)
        row.pack(fill="x", pady=10)
        self.parse_button = ttk.Button(row, text="解析视频", command=self.resolve)
        self.parse_button.pack(side="left")
        self.page = ttk.Combobox(row, state="readonly", width=62)
        self.page.pack(side="left", fill="x", expand=True, padx=(12, 0))
        options = ttk.LabelFrame(panel, text="音轨处理", padding=14)
        options.pack(fill="x", pady=8)
        self.mode = tk.StringVar(value="all")
        for i, (key, label) in enumerate(MODES.items()):
            ttk.Radiobutton(options, text=label, variable=self.mode, value=key).grid(row=i//2, column=i%2, sticky="w", padx=(0, 24), pady=5)
        ttk.Label(options, text="升降调（每 key = 1 半音）").grid(row=2, column=0, sticky="w", pady=(12, 0))
        self.key = ttk.Combobox(options, state="readonly", values=[f"{n:+d}" for n in range(PITCH_MIN, PITCH_MAX + 1)], width=8)
        self.key.set("+0")
        self.key.grid(row=2, column=1, sticky="w", pady=(12, 0))
        ttk.Label(panel, text="男女声分离为实验性：合唱、假声和音色相近时可能串音。保留原视频已有的歌词画面。",
                  wraplength=780).pack(anchor="w", pady=8)
        subtitles = ttk.Frame(panel)
        subtitles.pack(fill="x", pady=6)
        self.auto_subtitles = tk.BooleanVar(value=False)
        ttk.Checkbutton(subtitles, text="自动生成字幕（先审核）", variable=self.auto_subtitles).pack(side="left")
        self.subtitle_language = ttk.Combobox(subtitles, state="readonly", values=["自动", "日语", "中文", "英语"], width=6)
        self.subtitle_language.set("自动")
        self.subtitle_language.pack(side="left", padx=4)
        self.subtitle_model = ttk.Combobox(subtitles, state="readonly", values=["turbo", "large-v3", "small"], width=10)
        self.subtitle_model.set("turbo")
        self.subtitle_model.pack(side="left", padx=4)
        self.editor_button = ttk.Button(subtitles, text="打开字幕工程", command=self.open_subtitles)
        self.editor_button.pack(side="left", padx=4)
        ttk.Button(subtitles, text="歌词 API 设置", command=self.api_settings).pack(side="left")
        dest = ttk.Frame(panel)
        dest.pack(fill="x", pady=8)
        self.output = tk.StringVar(value=str(DEFAULT_OUTPUT))
        ttk.Label(dest, text="输出到 ").pack(side="left")
        ttk.Entry(dest, textvariable=self.output).pack(side="left", fill="x", expand=True)
        ttk.Button(dest, text="选择目录", command=self.choose_output).pack(side="right", padx=(8, 0))
        controls = ttk.Frame(panel)
        controls.pack(fill="x", pady=10)
        self.start_button = ttk.Button(controls, text="制作 KTV 视频", command=self.start)
        self.start_button.pack(side="left")
        self.local_button = ttk.Button(controls, text="处理本地视频", command=self.local)
        self.local_button.pack(side="left", padx=10)
        self.cancel_button = ttk.Button(controls, text="取消任务", command=self.cancel, state="disabled")
        self.cancel_button.pack(side="left")
        ttk.Button(controls, text="打开输出目录", command=self.open_output).pack(side="right")
        self.progress = ttk.Progressbar(panel, mode="indeterminate")
        self.progress.pack(fill="x")
        self.status = tk.StringVar(value="就绪。高清画质以视频源和账号权限为准；不会放大低清视频。")
        ttk.Label(panel, textvariable=self.status, wraplength=780).pack(anchor="w", pady=10)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.after(100, self.drain)
        if os.environ.get("BILIKTV_OFFLINE_TEST") != "1":
            self.after(150, self.restore_session)

    def restore_session(self):
        # Validate the saved cookie without exposing it to the desktop process.
        def restored(result):
            self.account.set("已登录 · 已恢复本地登录态" if result["authenticated"] else "未登录 · 可扫码保存登录态")
        self.background(lambda: self.bridge.call("session"), restored)

    def choose_output(self):
        path = filedialog.askdirectory()
        if path:
            self.output.set(path)

    def open_output(self):
        path = Path(self.output.get()).resolve()
        path.mkdir(parents=True, exist_ok=True)
        os.startfile(path)

    def set_busy(self, busy):
        self.busy = busy
        for widget in (self.start_button, self.local_button, self.parse_button, self.login_button, self.logout_button, self.editor_button):
            widget.configure(state="disabled" if busy else "normal")
        self.cancel_button.configure(state="normal" if busy and self.task_owner is None else "disabled")
        if self.task_owner is not None:
            if self.task_owner.winfo_exists():
                self.task_owner.set_search_busy(busy)
        elif busy:
            self.progress.start(12)
        else:
            self.progress.stop()

    def task_status(self, text):
        """Route task feedback to the window that initiated it."""
        if self.task_owner is None:
            self.status.set(text)
        elif self.task_owner.winfo_exists():
            self.task_owner.status.set(text)

    def background(self, action, success, *, owner=None):
        if self.busy:
            return
        self.task_owner = owner
        self.set_busy(True)
        self.operation_cancelled = threading.Event()
        cancelled = self.operation_cancelled
        def work():
            try:
                result = action()
                if not cancelled.is_set():
                    self.events.put(("success", (success, result)))
                else:
                    self.events.put(("status", "任务已取消"))
            except (Exception, Cancelled) as error:
                # Only our controlled error classes have safe human messages.
                text = str(error) if type(error) in (ValueError, RuntimeError, Cancelled, FileExistsError) else "操作失败，请检查网络、文件权限和运行环境。"
                self.events.put(("error", "任务已取消" if cancelled.is_set() else text))
            finally:
                self.events.put(("idle", None))
        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def drain(self):
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "status": self.task_status(payload)
                elif kind == "success": payload[0](payload[1])
                elif kind == "error": self.task_status(payload)
                elif kind == "idle":
                    self.set_busy(False)
                    self.task_owner = None
        except queue.Empty:
            pass
        self.after(100, self.drain)

    def resolve(self):
        text = self.share.get("1.0", "end")
        def work():
            link = parse_share(text, resolve_short_link)
            if self.operation_cancelled.is_set():
                raise Cancelled("任务已取消")
            return link, self.bridge.call("resolve", id=link.id)
        def ready(value):
            link, info = value
            self.link = link
            self.pages = info["pages"]
            self.page.configure(values=[f"P{p['page']} · {p['title']}" for p in self.pages])
            index = next((i for i, p in enumerate(self.pages) if p["page"] == link.page), None)
            if index is None:
                self.link = None
                self.status.set("链接指定的分 P 不存在")
                return
            self.page.current(index)
            self.resolved_text = text
            self.status.set(info["title"])
        self.status.set("正在解析…")
        self.background(work, ready)

    def login(self):
        self.login_epoch += 1
        epoch = self.login_epoch
        def show(result):
            import qrcode
            from PIL import ImageTk
            if self.login_window:
                self.login_window.destroy()
            self.login_window = tk.Toplevel(self)
            self.login_window.title("使用哔哩哔哩手机 App 扫码")
            self.qr_image = ImageTk.PhotoImage(qrcode.make(result["qr"]).resize((280, 280)))
            ttk.Label(self.login_window, image=self.qr_image).pack(padx=20, pady=20)
            ttk.Label(self.login_window, text="请在手机上确认登录。下次启动将自动恢复登录态。").pack(padx=16, pady=(0, 20))
            self.login_window.protocol("WM_DELETE_WINDOW", self.close_qr)
            self.after(2000, lambda: self.poll_login(epoch))
        self.background(lambda: self.bridge.call("login"), show)

    def close_qr(self):
        self.login_epoch += 1
        if self.login_window:
            self.login_window.destroy()
            self.login_window = None
        self.qr_image = None

    def poll_login(self, epoch):
        if epoch != self.login_epoch or not self.login_window:
            return
        if self.busy:
            self.after(2000, lambda: self.poll_login(epoch))
            return
        def polled(result):
            if epoch != self.login_epoch: return
            if result["authenticated"]:
                self.account.set("已登录 · 登录态已在本地加密保存")
                self.close_qr()
                self.status.set("登录成功，可以制作视频。")
            elif result["code"] == 86038:
                self.close_qr()
                self.status.set("二维码已过期，请重新扫码。")
            elif result["code"] == 0:
                self.close_qr()
                self.status.set("登录验证失败，请重试。")
            else:
                self.after(2000, lambda: self.poll_login(epoch))
        self.background(lambda: self.bridge.call("poll"), polled)

    def logout(self):
        self.close_qr()
        def done(_):
            self.account.set("未登录 · 登录态已清除")
        self.background(lambda: self.bridge.call("logout"), done)

    def start(self, local_video=None):
        if not local_video and (not self.link or self.share.get("1.0", "end") != self.resolved_text):
            self.status.set("请先解析当前分享内容。")
            return
        if not self.output.get().strip():
            self.status.set("请选择输出目录。")
            return
        self.runner = Runner()
        runner = self.runner
        mode, key, dest = self.mode.get(), int(self.key.get()), self.output.get()
        page = self.pages[self.page.current()]["page"] if not local_video else 1
        from .subtitles import LANGUAGES
        options = {"model": self.subtitle_model.get(), "language": LANGUAGES[self.subtitle_language.get()]} if self.auto_subtitles.get() else None
        def work():
            return make_ktv(self.bridge, self.link, page, mode, key, dest,
                lambda text: self.events.put(("status", text)), runner, local_video, options)
        def done(path):
            if options:
                self.open_subtitles(path)
            else:
                self.status.set(f"已完成：{path}")
        self.background(work, done)

    def api_settings(self):
        """Open encrypted lyric provider configuration."""
        from .subtitle_editor import ApiSettings
        ApiSettings(self)

    def open_subtitles(self, path=None):
        """Open a saved subtitle project for review and repeated exports."""
        from .subtitle_editor import SubtitleEditor
        path = path or filedialog.askopenfilename(filetypes=[("字幕工程", "*.json")])
        if path:
            try:
                if self.subtitle_editor and self.subtitle_editor.winfo_exists():
                    self.subtitle_editor.close()
                    if self.subtitle_editor.winfo_exists():
                        return
                self.subtitle_editor = SubtitleEditor(self, path)
                self.status.set(f"字幕工程：{path}")
            except (ValueError, OSError) as error:
                self.status.set(str(error))

    def local(self):
        path = filedialog.askopenfilename(filetypes=[("视频文件", "*.mp4 *.mkv *.mov *.flv *.webm"), ("所有文件", "*.*")])
        if path:
            self.start(path)

    def cancel(self):
        self.operation_cancelled.set()
        if self.runner:
            self.runner.cancelled.set()
        if self.task_owner is not None:
            self.task_status("正在取消歌词检索…")
            return
        self.close_qr()
        self.bridge.close()
        self.account.set("任务已取消 · 下次请求将复用保存的登录态")
        self.status.set("正在停止并清理临时文件…")

    def close(self):
        if self.subtitle_editor and self.subtitle_editor.winfo_exists():
            self.subtitle_editor.close()
            if self.subtitle_editor.winfo_exists():
                return
        self.cancel()
        if self.worker and self.worker.is_alive():
            self.status.set("正在清理任务，即将关闭…")
            self.after(150, self.close)
            return
        self.destroy()


def main():
    App().mainloop()


if __name__ == "__main__":
    main()
