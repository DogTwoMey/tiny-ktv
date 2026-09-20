import { useEffect, useRef, useState } from "react";
import {
  Alert,
  Button,
  Checkbox,
  Chip,
  CircularProgress,
  Collapse,
  FormControlLabel,
  IconButton,
  MenuItem,
  Stack,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import {
  AddRounded,
  ArrowBackRounded,
  AutoFixHighRounded,
  CheckRounded,
  DeleteOutlineRounded,
  DownloadRounded,
  FileUploadOutlined,
  RefreshRounded,
  SaveOutlined,
  SearchRounded,
  TuneRounded,
  UndoRounded,
  RedoRounded,
} from "@mui/icons-material";
import { api, downloadSubtitles, post } from "./api";
import {
  activeCue,
  cueText,
  editCue,
  formatTime,
  notation,
  parseLrc,
} from "./lyrics";
import type { Asset, Cue, Job, Project, Settings } from "./types";
import Player from "./Player";
import { referenceLyrics, type LyricSearchResult } from "./lyricSearch";

interface Props {
  asset: Asset;
  settings: Settings;
  onBack: () => void;
  onDirty: (dirty: boolean) => void;
  onJob: (job: Job) => void;
}

export default function Editor({
  asset,
  settings,
  onBack,
  onDirty,
  onJob,
}: Props) {
  const [project, setProject] = useState<Project | null>(null);
  const [dirty, setDirty] = useState(false);
  const [selected, setSelected] = useState(0);
  const [draft, setDraft] = useState({ text: "", start: 0, end: 0 });
  const [time, setTime] = useState(0);
  const [seek, setSeek] = useState<{ time: number; key: number }>();
  const [busy, setBusy] = useState("");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [importOpen, setImportOpen] = useState(false);
  const [styleOpen, setStyleOpen] = useState(false);
  const [importText, setImportText] = useState("");
  const [song, setSong] = useState(asset.title);
  const [artist, setArtist] = useState("");
  const [downloadFormat, setDownloadFormat] = useState<"srt" | "lrc" | "ass">(
    "ass",
  );
  const [sources, setSources] = useState<{ title: string; url: string }[]>([]);
  const file = useRef<HTMLInputElement>(null);
  const undoStack = useRef<Project[]>([]);
  const redoStack = useRef<Project[]>([]);
  const cue = project?.cues[selected];
  const pending =
    !!cue &&
    (draft.text !== notation(cue) ||
      draft.start !== cue.start ||
      draft.end !== cue.end);

  useEffect(() => {
    onDirty(dirty || pending);
  }, [dirty, pending, onDirty]);
  useEffect(() => {
    const handler = (event: BeforeUnloadEvent) => {
      if (dirty || pending) event.preventDefault();
    };
    window.addEventListener("beforeunload", handler);
    return () => window.removeEventListener("beforeunload", handler);
  }, [dirty, pending]);

  const pick = (value: Project, index: number) => {
    const next = value.cues[index];
    setSelected(index);
    setDraft(
      next
        ? { text: notation(next), start: next.start, end: next.end }
        : { text: "", start: 0, end: 0 },
    );
  };
  const load = async () => {
    if (
      (dirty || pending) &&
      !window.confirm("重新加载会放弃当前未保存的修改，继续吗？")
    )
      return;
    setBusy("load");
    setError("");
    try {
      const value = await api<Project>(`/assets/${asset.id}/project`);
      setProject(value);
      undoStack.current = [];
      redoStack.current = [];
      setDirty(false);
      pick(value, 0);
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy("");
    }
  };
  useEffect(() => {
    void load();
  }, [asset.id]);

  const change = (value: Project) => {
    if (project) undoStack.current = [...undoStack.current.slice(-49), project];
    redoStack.current = [];
    setProject(value);
    setDirty(true);
    setMessage("");
  };
  const restore = (redo = false) => {
    if (!project) return;
    if (pending) {
      pick(project, selected);
      return;
    }
    const source = redo ? redoStack : undoStack;
    const target = redo ? undoStack : redoStack;
    const previous = source.current.pop();
    if (!previous) return;
    target.current.push(project);
    const value = { ...previous, revision: project.revision };
    setProject(value);
    setDirty(true);
    pick(value, Math.max(0, Math.min(selected, value.cues.length - 1)));
  };
  const applied = (): Project => {
    if (!project) throw new Error("工程尚未加载。");
    if (!cue || !pending) return project;
    const previous = project.cues[selected - 1]?.end ?? 0;
    const next = project.cues[selected + 1]?.start ?? project.duration;
    if (
      !Number.isFinite(draft.start) ||
      !Number.isFinite(draft.end) ||
      draft.start < previous ||
      draft.end > next ||
      draft.start >= draft.end
    )
      throw new Error("歌词时间需要位于相邻行之间，结束时间必须晚于开始时间。");
    const cues = [...project.cues];
    cues[selected] = editCue(cue, draft.text, draft.start, draft.end);
    return { ...project, cues };
  };
  const apply = () => {
    try {
      const value = applied();
      change(value);
      pick(value, selected);
      setError("");
    } catch (cause) {
      setError((cause as Error).message);
    }
  };
  const select = (index: number) => {
    try {
      const value = applied();
      if (pending) change(value);
      pick(value, index);
      setSeek({ time: value.cues[index].start, key: Date.now() });
      setError("");
    } catch (cause) {
      setError((cause as Error).message);
    }
  };
  const save = async (): Promise<Project> => {
    const value = applied();
    const saved = await api<Project>(`/assets/${asset.id}/project`, {
      method: "PUT",
      body: JSON.stringify(value),
    });
    setProject(saved);
    setDirty(false);
    pick(saved, Math.min(selected, Math.max(0, saved.cues.length - 1)));
    setMessage("歌词工程已保存");
    return saved;
  };
  const action = async (name: string, fn: () => Promise<unknown>) => {
    setBusy(name);
    setError("");
    try {
      await fn();
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy("");
    }
  };
  const importLyrics = () =>
    action("import", async () => {
      if (!project) return;
      if (!importText.trim()) throw new Error("请先粘贴或打开歌词。");
      if (
        project.cues.length &&
        !window.confirm("导入将替换当前歌词，并重新标记为待审核，继续吗？")
      )
        return;
      if (/\[\d+:\d/.test(importText)) {
        const value = {
          ...project,
          cues: parseLrc(importText, project.duration),
        };
        change(value);
        pick(value, 0);
        setMessage("LRC 已导入，请检查时间后保存。");
      } else {
        await save();
        const value = await post<Project>(`/assets/${asset.id}/lyrics`, {
          text: importText,
        });
        setProject(value);
        setDirty(false);
        pick(value, 0);
        setMessage("歌词已导入。可运行音频对齐，再逐行审核。");
      }
      setImportOpen(false);
    });

  if (!project)
    return (
      <Stack spacing={3}>
        <Button
          onClick={onBack}
          startIcon={<ArrowBackRounded />}
          sx={{ alignSelf: "flex-start" }}
        >
          返回资源库
        </Button>
        {error ? (
          <Alert
            severity="error"
            action={<Button onClick={() => void load()}>重试</Button>}
          >
            {error}
          </Alert>
        ) : (
          <div className="loading">
            <CircularProgress />
            <Typography>正在打开歌词工作台…</Typography>
          </div>
        )}
      </Stack>
    );
  const reviewed = project.cues.filter((item) => item.reviewed).length;
  const timed = project.cues.filter((item) => item.words?.length).length;
  const current = activeCue(project.cues, time - settings.lyric_offset);
  const style = project.subtitle_style || {
    mode: "karaoke" as const,
    font_size: settings.lyric_font_size,
    color: settings.lyric_color,
    bottom: 110,
    next_line: settings.show_next_line,
    countdown: true,
  };

  return (
    <section className="editor page-enter">
      <div className="section-heading">
        <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
          <IconButton aria-label="返回资源库" onClick={onBack}>
            <ArrowBackRounded />
          </IconButton>
          <div>
            <Typography variant="h5">{asset.title}</Typography>
            <Typography variant="body2" color="text.secondary">
              歌词工作台 · {reviewed}/{project.cues.length} 行已审核 · {timed}{" "}
              行带逐字时间
            </Typography>
          </div>
        </Stack>
        <Stack direction="row" spacing={1}>
          <Button
            startIcon={<RefreshRounded />}
            onClick={() => void load()}
            disabled={!!busy}
          >
            重新加载
          </Button>
          <Button
            variant="outlined"
            startIcon={<SaveOutlined />}
            disabled={!!busy || (!dirty && !pending)}
            onClick={() => void action("save", save)}
          >
            保存{dirty || pending ? "修改" : ""}
          </Button>
          <Tooltip title="撤销">
            <span>
              <IconButton
                aria-label="撤销歌词修改"
                disabled={!!busy || (!pending && !undoStack.current.length)}
                onClick={() => restore()}
              >
                <UndoRounded />
              </IconButton>
            </span>
          </Tooltip>
          <Tooltip title="重做">
            <span>
              <IconButton
                aria-label="重做歌词修改"
                disabled={!!busy || pending || !redoStack.current.length}
                onClick={() => restore(true)}
              >
                <RedoRounded />
              </IconButton>
            </span>
          </Tooltip>
          <Button
            variant="contained"
            startIcon={<DownloadRounded />}
            disabled={
              !!busy ||
              !project.cues.length ||
              reviewed !== project.cues.length ||
              pending
            }
            onClick={() =>
              void action("export", async () => {
                await save();
                onJob(await post<Job>(`/assets/${asset.id}/export`));
                setMessage("导出已加入任务。完成后可在资源库播放或投屏。");
              })
            }
          >
            导出成片
          </Button>
        </Stack>
      </div>
      {error && (
        <Alert severity="error" onClose={() => setError("")}>
          {error}
        </Alert>
      )}
      {message && (
        <Alert severity="success" onClose={() => setMessage("")}>
          {message}
        </Alert>
      )}
      <fieldset className="editor-grid" disabled={!!busy}>
        <div className="editor-preview">
          <Player
            asset={asset}
            project={project}
            settings={settings}
            seek={seek}
            onTime={setTime}
            compact
          />
          <div className="panel editor-tools">
            <Stack direction="row" sx={{ flexWrap: "wrap", gap: 1 }}>
              <Button
                startIcon={<FileUploadOutlined />}
                onClick={() => setImportOpen(!importOpen)}
              >
                导入 / 查找歌词
              </Button>
              <Button
                startIcon={<AutoFixHighRounded />}
                disabled={!!busy || !project.cues.length}
                onClick={() =>
                  void action("align", async () => {
                    await save();
                    onJob(await post<Job>(`/assets/${asset.id}/align`));
                    setMessage(
                      "音频对齐已加入任务，完成后点击“重新加载”查看。",
                    );
                  })
                }
              >
                音频对齐
              </Button>
              <Button
                startIcon={<TuneRounded />}
                onClick={() => setStyleOpen(!styleOpen)}
              >
                画面样式
              </Button>
              <TextField
                select
                size="small"
                label="字幕格式"
                value={downloadFormat}
                onChange={(event) =>
                  setDownloadFormat(event.target.value as typeof downloadFormat)
                }
                sx={{ minWidth: 90 }}
              >
                <MenuItem value="ass">ASS</MenuItem>
                <MenuItem value="srt">SRT</MenuItem>
                <MenuItem value="lrc">LRC</MenuItem>
              </TextField>
              <Button
                startIcon={<DownloadRounded />}
                disabled={
                  !!busy ||
                  !project.cues.length ||
                  reviewed !== project.cues.length ||
                  pending
                }
                onClick={() =>
                  void action("subtitle", async () => {
                    await save();
                    await downloadSubtitles(asset.id, downloadFormat);
                  })
                }
              >
                下载字幕
              </Button>
            </Stack>
            <Collapse in={styleOpen}>
              <div className="option-grid" style={{ marginTop: 20 }}>
                <TextField
                  select
                  size="small"
                  label="歌词高亮"
                  value={style.mode}
                  onChange={(event) =>
                    change({
                      ...project,
                      subtitle_style: {
                        ...style,
                        mode: event.target.value as typeof style.mode,
                      },
                    })
                  }
                >
                  <MenuItem value="karaoke">逐字跟唱（需时间戳）</MenuItem>
                  <MenuItem value="static">整行显示</MenuItem>
                  <MenuItem value="sweep">整行匀速扫色</MenuItem>
                </TextField>
                <TextField
                  size="small"
                  type="number"
                  label="字号"
                  value={style.font_size}
                  slotProps={{ htmlInput: { min: 24, max: 80 } }}
                  onChange={(event) =>
                    change({
                      ...project,
                      subtitle_style: {
                        ...style,
                        font_size: Number(event.target.value),
                      },
                    })
                  }
                />
                <TextField
                  size="small"
                  type="color"
                  label="高亮颜色"
                  value={style.color}
                  onChange={(event) =>
                    change({
                      ...project,
                      subtitle_style: { ...style, color: event.target.value },
                    })
                  }
                />
                <FormControlLabel
                  control={
                    <Checkbox
                      checked={style.next_line}
                      onChange={(_, checked) =>
                        change({
                          ...project,
                          subtitle_style: { ...style, next_line: checked },
                        })
                      }
                    />
                  }
                  label="显示下一行"
                />
              </div>
            </Collapse>
            <Collapse in={importOpen}>
              <Stack spacing={2} sx={{ mt: 2 }}>
                <Stack direction="row" sx={{ gap: 1 }}>
                  <TextField
                    size="small"
                    label="歌名"
                    value={song}
                    onChange={(event) => setSong(event.target.value)}
                    fullWidth
                  />
                  <TextField
                    size="small"
                    label="歌手（可选）"
                    value={artist}
                    onChange={(event) => setArtist(event.target.value)}
                    fullWidth
                  />
                  <Button
                    aria-label="搜索歌词"
                    disabled={!!busy || !song.trim()}
                    onClick={() =>
                      void action("search", async () => {
                        const result = await post<LyricSearchResult>(
                          "/lyrics/search",
                          { song, artist },
                        );
                        setImportText(referenceLyrics(result));
                        setSources(result.sources || []);
                        if (result.status !== "lyrics_found")
                          setMessage("尚未找到可用歌词，可手动粘贴母本。");
                      })
                    }
                  >
                    <SearchRounded />
                  </Button>
                </Stack>
                <TextField
                  multiline
                  minRows={5}
                  maxRows={12}
                  label="歌词母本 / LRC"
                  value={importText}
                  onChange={(event) => setImportText(event.target.value)}
                  placeholder="每行一句歌词，或粘贴带时间标签的 LRC"
                />
                {sources.map(
                  (source, i) =>
                    /^https?:\/\//.test(source.url) && (
                      <a
                        key={i}
                        href={source.url}
                        target="_blank"
                        rel="noreferrer"
                      >
                        {source.title}
                      </a>
                    ),
                )}
                <Typography variant="caption" color="text.secondary">
                  纯文本导入后运行音频对齐。LRC
                  保留行时间；逐字高亮仅使用实际对齐结果。
                </Typography>
                <Stack direction="row" sx={{ gap: 1 }}>
                  <Button
                    variant="outlined"
                    onClick={() => file.current?.click()}
                  >
                    打开 TXT / LRC
                  </Button>
                  <Button
                    variant="contained"
                    disabled={!!busy || !importText.trim()}
                    onClick={() => void importLyrics()}
                  >
                    应用歌词
                  </Button>
                </Stack>
                <input
                  ref={file}
                  hidden
                  type="file"
                  accept=".txt,.lrc,text/plain"
                  onChange={async (event) => {
                    const value = event.target.files?.[0];
                    if (value) {
                      if (value.size > 100000)
                        setError("歌词文件最多 100 KB。");
                      else setImportText(await value.text());
                    }
                    event.target.value = "";
                  }}
                />
              </Stack>
            </Collapse>
          </div>
          {cue && (
            <div className="panel cue-editor">
              <div className="section-heading">
                <Typography variant="subtitle1">
                  编辑第 {selected + 1} 行
                </Typography>
                <Chip
                  size="small"
                  variant="outlined"
                  color={cue.words?.length ? "secondary" : "default"}
                  label={
                    cue.words?.length
                      ? `${cue.words.length} 个对齐片段`
                      : "行级时间"
                  }
                />
              </div>
              <TextField
                fullWidth
                label="歌词 · 支持 {漢字|かんじ} 注音"
                value={draft.text}
                onChange={(event) =>
                  setDraft({ ...draft, text: event.target.value })
                }
              />
              <div className="option-grid" style={{ marginTop: 16 }}>
                <TextField
                  type="number"
                  size="small"
                  label="开始（秒）"
                  value={draft.start}
                  slotProps={{ htmlInput: { min: 0, step: 0.01 } }}
                  onChange={(event) =>
                    setDraft({ ...draft, start: Number(event.target.value) })
                  }
                />
                <TextField
                  type="number"
                  size="small"
                  label="结束（秒）"
                  value={draft.end}
                  slotProps={{ htmlInput: { min: 0, step: 0.01 } }}
                  onChange={(event) =>
                    setDraft({ ...draft, end: Number(event.target.value) })
                  }
                />
              </div>
              <Stack
                direction="row"
                spacing={1}
                sx={{ justifyContent: "space-between", mt: 1.5 }}
              >
                <Button
                  size="small"
                  onClick={() =>
                    setDraft({ ...draft, start: Math.round(time * 100) / 100 })
                  }
                >
                  开始 = 当前播放位置
                </Button>
                <Button
                  variant="contained"
                  size="small"
                  disabled={!pending}
                  onClick={apply}
                >
                  应用修改
                </Button>
              </Stack>
            </div>
          )}
        </div>
        <div className="panel lyrics-panel">
          <div className="section-heading">
            <Typography variant="subtitle1">歌词时间轴</Typography>
            <Tooltip title="在当前播放位置添加一行">
              <IconButton
                aria-label="添加歌词行"
                onClick={() => {
                  try {
                    const value = applied();
                    const start = Math.round(time * 100) / 100;
                    if (
                      value.cues.some(
                        (item) => item.start <= start && start < item.end,
                      )
                    )
                      throw new Error(
                        "当前位置已有歌词，请移动到空白时间段再添加。",
                      );
                    const next = value.cues.find((item) => item.start > start);
                    const end = Math.min(
                      next?.start ?? value.duration,
                      start + 3,
                    );
                    if (end <= start) throw new Error("视频末尾无法添加歌词。");
                    const added: Cue = {
                      start,
                      end,
                      tokens: [{ text: "新歌词", ruby: "" }],
                      reviewed: false,
                    };
                    const cues = [...value.cues, added].sort(
                      (a, b) => a.start - b.start,
                    );
                    const updated = { ...value, cues };
                    change(updated);
                    pick(updated, cues.indexOf(added));
                  } catch (cause) {
                    setError((cause as Error).message);
                  }
                }}
              >
                <AddRounded />
              </IconButton>
            </Tooltip>
          </div>
          {!project.cues.length && (
            <div className="empty-state small">
              <Typography variant="h6">把歌词带进来</Typography>
              <Typography color="text.secondary">
                导入歌词母本，或从当前播放位置添加第一行。
              </Typography>
              <Button onClick={() => setImportOpen(true)}>导入歌词</Button>
            </div>
          )}
          <div className="cue-list">
            {project.cues.map((item, index) => (
              <div
                key={index}
                className={`cue-row ${index === selected ? "selected" : ""} ${index === current ? "current" : ""}`}
              >
                <Checkbox
                  checked={item.reviewed}
                  size="small"
                  slotProps={{
                    input: { "aria-label": `第 ${index + 1} 行已审核` },
                  }}
                  onChange={(_, checked) => {
                    if (pending) {
                      setError("请先应用当前行的修改，再标记审核。");
                      return;
                    }
                    const cues = [...project.cues];
                    cues[index] = { ...item, reviewed: checked };
                    change({ ...project, cues });
                  }}
                />
                <button className="cue-content" onClick={() => select(index)}>
                  <span className="cue-time">
                    {String(index + 1).padStart(2, "0")} ·{" "}
                    {formatTime(item.start)} — {formatTime(item.end)}
                  </span>
                  <span>{cueText(item)}</span>
                  {item.words?.length ? (
                    <span className="cue-word-mark">逐字时间已就绪</span>
                  ) : null}
                </button>
                <IconButton
                  size="small"
                  aria-label={`删除第 ${index + 1} 行`}
                  onClick={() => {
                    if (pending) {
                      setError("请先应用当前修改。");
                      return;
                    }
                    const value = {
                      ...project,
                      cues: project.cues.filter((_, i) => i !== index),
                    };
                    change(value);
                    pick(
                      value,
                      Math.max(0, Math.min(selected, value.cues.length - 1)),
                    );
                  }}
                >
                  <DeleteOutlineRounded fontSize="small" />
                </IconButton>
              </div>
            ))}
          </div>
          <div className="review-footer">
            <CheckRounded fontSize="small" />
            <Typography variant="caption">
              逐行检查歌词、注音和时间后勾选，全部审核后即可导出。
            </Typography>
          </div>
        </div>
      </fieldset>
    </section>
  );
}
