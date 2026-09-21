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
  activeCues,
  cueText,
  editCue,
  formatTime,
  notation,
  parseLrc,
  roleColors,
  replaceCue,
  roleLabels,
  rolesConflict,
  shiftCues,
  timingWarning,
} from "./lyrics";
import type { Asset, Cue, Job, LyricRole, Project, Settings, Word } from "./types";
import Player from "./Player";
import { lyricCandidates, referenceLyrics, type LyricCandidate, type LyricSearchResult } from "./lyricSearch";
import "./lyrics.css";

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
  const [draft, setDraft] = useState<{ text: string; start: number; end: number; role: LyricRole; words?: Word[] }>({ text: "", start: 0, end: 0, role: "lead" });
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
  const [version, setVersion] = useState("");
  const [candidates, setCandidates] = useState<LyricCandidate[]>([]);
  const [chosenCandidate, setChosenCandidate] = useState<number | null>(null);
  const [searchResult, setSearchResult] = useState<LyricSearchResult | null>(null);
  const [alignScope, setAlignScope] = useState("all");
  const [downloadFormat, setDownloadFormat] = useState<"srt" | "lrc" | "ass">(
    "ass",
  );
  const [sources, setSources] = useState<{ title: string; url: string }[]>([]);
  const [fonts, setFonts] = useState<string[]>([]);
  const [filter, setFilter] = useState("all");
  const [offset, setOffset] = useState(0.1);
  const [shiftScope, setShiftScope] = useState("selected");
  const file = useRef<HTMLInputElement>(null);
  const undoStack = useRef<Project[]>([]);
  const redoStack = useRef<Project[]>([]);
  const cue = project?.cues[selected];
  const pending =
    !!cue &&
    (draft.text !== notation(cue) ||
      draft.start !== cue.start ||
      draft.end !== cue.end || draft.role !== (cue.role || "lead") || JSON.stringify(draft.words) !== JSON.stringify(cue.words));

  useEffect(() => {
    void api<{ families: string[] }>("/fonts").then(result => setFonts(result.families)).catch(() => setFonts([]));
  }, []);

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
        ? { text: notation(next), start: next.start, end: next.end, role: next.role || "lead", words: next.words?.map(word => ({ ...word })) }
        : { text: "", start: 0, end: 0, role: "lead" },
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
  const applied = (): { value: Project; index: number } => {
    if (!project) throw new Error("工程尚未加载。");
    if (!cue || !pending) return { value: project, index: selected };
    const cues = [...project.cues];
    cues[selected] = { ...editCue(cue, draft.text, draft.start, draft.end), role: draft.role };
    if (JSON.stringify(draft.words) !== JSON.stringify(cue.words)) {
      if (draft.words?.length) {
        cues[selected].words = draft.words.map(word => ({ ...word }));
        cues[selected].word_timing_source = "manual";
      } else {
        delete cues[selected].words;
        delete cues[selected].word_timing_source;
      }
      delete cues[selected].alignment;
    }
    return replaceCue(project, selected, cues[selected]);
  };
  const apply = () => {
    try {
      const { value, index } = applied();
      change(value);
      pick(value, index);
      setError("");
    } catch (cause) {
      setError((cause as Error).message);
    }
  };
  const shift = () => {
    try {
      const { value, index } = applied();
      const indices = value.cues.map((_, i) => i).filter(i => shiftScope === "all" || (shiftScope === "after" ? i >= index : i === index));
      const moved = shiftCues(value, indices, offset);
      change(moved);
      const original = value.cues[index];
      const movedIndex = original ? moved.cues.findIndex(item => item.start === Math.round((original.start + offset) * 1000) / 1000 && item.role === original.role && cueText(item) === cueText(original)) : 0;
      pick(moved, Math.max(0, movedIndex));
      setError("");
    } catch (cause) { setError((cause as Error).message); }
  };
  const select = (index: number) => {
    try {
      const target = project?.cues[index];
      if (!target) return;
      const { value, index: appliedIndex } = applied();
      const nextIndex = target === cue ? appliedIndex : value.cues.indexOf(target);
      if (nextIndex < 0) return;
      if (pending) change(value);
      pick(value, nextIndex);
      setSeek({ time: value.cues[nextIndex].start, key: Date.now() });
      setError("");
    } catch (cause) {
      setError((cause as Error).message);
    }
  };
  const save = async (): Promise<{ value: Project; index: number }> => {
    const { value, index } = applied();
    const saved = await api<Project>(`/assets/${asset.id}/project`, {
      method: "PUT",
      body: JSON.stringify(value),
    });
    setProject(saved);
    setDirty(false);
    pick(saved, Math.min(index, Math.max(0, saved.cues.length - 1)));
    setMessage("歌词工程已保存");
    return { value: saved, index };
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
      const candidate = chosenCandidate === null ? null : candidates[chosenCandidate];
      const provenance = candidate || (searchResult?.status === "lyrics_found" && !candidates.length ? searchResult : null);
      const reference = provenance ? { ...provenance, retrieved_text: provenance.text, provider: searchResult?.provider || "search", retrieved_at: searchResult?.retrieved_at || "", text: importText, reviewed: false } : { text: importText, sources: [], status: "lyrics_found", reviewed: false };
      if (
        project.cues.length &&
        !window.confirm("导入将替换当前歌词，并重新标记为待审核，继续吗？")
      )
        return;
      if (/\[\d+:\d/.test(importText)) {
        const value = {
          ...project,
          cues: parseLrc(importText, project.duration),
          reference,
        };
        change(value);
        pick(value, 0);
        setMessage("LRC 已导入，请检查时间后保存。");
      } else {
        await save();
        const value = await post<Project>(`/assets/${asset.id}/lyrics`, {
          text: importText,
          reference,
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
  const current = activeCues(project.cues, time - settings.lyric_offset);
  const style = project.subtitle_style || {
    mode: "karaoke" as const,
    font_size: settings.lyric_font_size,
    color: settings.lyric_color,
    bottom: 110,
    next_line: settings.show_next_line,
    countdown: true,
    font_family: "",
  };

  return (
    <section className="editor page-enter" onKeyDown={event => {
      if (busy) return;
      if (event.altKey && (event.key === "ArrowDown" || event.key === "ArrowUp")) {
        event.preventDefault();
        const index = Math.max(0, Math.min(project.cues.length - 1, selected + (event.key === "ArrowDown" ? 1 : -1)));
        if (project.cues[index]) select(index);
      }
      if (event.ctrlKey && event.key === "Enter") {
        event.preventDefault();
        try {
          const { value, index } = applied();
          if (!value.cues[index]) return;
          const updated = { ...value, cues: value.cues.map((item, i) => i === index ? { ...item, reviewed: true } : item) };
          change(updated);
          pick(updated, Math.min(index + 1, updated.cues.length - 1));
          setError("");
        } catch (cause) { setError((cause as Error).message); }
      }
    }}>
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
                    const { value: saved, index } = await save();
                    const options = alignScope === "current" ? { indices: [index] } : alignScope === "role" ? { role: saved.cues[index]?.role || "lead" } : alignScope === "uncertain" ? { indices: saved.cues.flatMap((item, i) => ["时间待打点", "对齐待试听"].includes(timingWarning(item)) ? [i] : []) } : {};
                    if ("indices" in options && !options.indices?.length) throw new Error("当前范围没有待对齐歌词。");
                    onJob(await post<Job>(`/assets/${asset.id}/align`, options));
                    setMessage(
                      "音频对齐已加入任务，完成后点击“重新加载”查看。",
                    );
                  })
                }
              >
                音频对齐
              </Button>
              <TextField select size="small" label="对齐范围" value={alignScope} onChange={event => setAlignScope(event.target.value)} sx={{ minWidth: 135 }}>
                <MenuItem value="all">全曲按角色</MenuItem><MenuItem value="current">当前行附近</MenuItem><MenuItem value="role">当前角色全部</MenuItem><MenuItem value="uncertain">待打点 / 待试听</MenuItem>
              </TextField>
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
                <TextField select size="small" label="歌词字体" value={style.font_family || ""} onChange={event => change({ ...project, subtitle_style: { ...style, font_family: event.target.value } })} helperText="系统字体用于本机预览与导出，字体按需读取">
                  <MenuItem value="">按语言自动选择</MenuItem>
                  {style.font_family && !fonts.includes(style.font_family) && <MenuItem value={style.font_family}>{style.font_family}（需安装）</MenuItem>}
                  {fonts.map(family => <MenuItem key={family} value={family}>{family}</MenuItem>)}
                </TextField>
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
                          { song, artist, version },
                        );
                        const editions = lyricCandidates(result);
                        setSearchResult(result);
                        setCandidates(editions);
                        setChosenCandidate(null);
                        setImportText(editions.length ? "" : referenceLyrics(result));
                        setSources(result.sources || []);
                        if (editions.length) setMessage(`找到 ${editions.length} 个歌词候选，请核对歌手、版本和来源后选择。`);
                        else if (result.status === "lyrics_found") setMessage("服务返回了单份歌词，请核对下方来源与演唱版本后应用。");
                        else if (result.sources?.length) setMessage("已找到检索来源，但尚未形成可确认的歌词候选；请打开来源核对后手动粘贴。");
                        else setMessage("尚未找到可用歌词，请补充歌手或演唱版本，也可手动粘贴母本。");
                      })
                    }
                  >
                    <SearchRounded />
                  </Button>
                </Stack>
                <TextField size="small" label="演唱版本（可选）" value={version} onChange={event => setVersion(event.target.value)} placeholder="如 Live 2024、TV size、录音室版、翻唱歌手" />
                {candidates.map((candidate, index) => <div className="lyric-candidate" key={index}>
                  <Button variant={chosenCandidate === index ? "contained" : "outlined"} onClick={() => { setChosenCandidate(index); setImportText(candidate.text); setSources(candidate.sources); }}>
                    {chosenCandidate === index ? "已选择 · " : "选择 · "}{candidate.song}{candidate.artist ? ` · ${candidate.artist}` : " · 歌手待核"}{candidate.version ? ` · ${candidate.version}` : " · 版本待核"}
                  </Button>
                  <Typography variant="caption" component="p" color={Object.values(candidate.matches || {}).includes("different") ? "warning.main" : "text.secondary"}>
                    {Object.values(candidate.matches || {}).includes("different") ? "候选元数据与搜索条件存在差异，请先核对来源。" : "来源与演唱版本仍需试听核验。"}
                  </Typography>
                  <Typography variant="body2" sx={{ whiteSpace: "pre-line" }}>{candidate.text.split("\n").slice(0, 3).join("\n")}</Typography>
                  {candidate.sources.map((source, i) => /^https?:\/\//.test(source.url) && <a key={i} href={source.url} target="_blank" rel="noreferrer">{source.title}</a>)}
                </div>)}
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
                  保留行时间；逐词高亮使用对齐或手工校准的时间。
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
                      else { setImportText(await value.text()); setChosenCandidate(null); setSources([]); setSearchResult(null); }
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
                      ? `${cue.words.length} 个${cue.word_timing_source === "manual" ? "手工" : "对齐"}片段`
                      : "行级时间"
                  }
                />
              </div>
              <TextField
                fullWidth
                label="歌词与注音"
                helperText="任意语言可写 {文字|读音}，如 {你好|nǐ hǎo}、{世界|せかい}。Ctrl+Enter 审核并下一行；Alt+↑/↓ 切行。"
                value={draft.text}
                onChange={(event) =>
                  setDraft({ ...draft, text: event.target.value })
                }
              />
              <div className="option-grid" style={{ marginTop: 16 }}>
                <TextField select size="small" label="演唱角色" value={draft.role} onChange={event => setDraft({ ...draft, role: event.target.value as LyricRole })}>
                  {Object.entries(roleLabels).map(([role, label]) => <MenuItem key={role} value={role}>{label}</MenuItem>)}
                </TextField>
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
                <Button size="small" onClick={() => setDraft({ ...draft, end: Math.round(time * 100) / 100 })}>结束 = 当前播放位置</Button>
                <Button
                  variant="contained"
                  size="small"
                  disabled={!pending}
                  onClick={apply}
                >
                  应用修改
                </Button>
              </Stack>
              <details style={{ marginTop: 16 }}>
                <summary>逐词时间修正（{draft.words?.length || 0} 段）</summary>
                <Typography variant="caption" color="text.secondary">可修正对齐片段的文字和起止时间；各段文字拼接须与本行一致，时间不得重叠。</Typography>
                <div className="lyric-word-editor">
                  {(draft.words || []).map((word, index) => ["text", "start", "end"].map(field => <TextField key={`${index}-${field}`} size="small" label={`${index + 1} ${field === "text" ? "文字" : field === "start" ? "开始" : "结束"}`} type={field === "text" ? "text" : "number"} value={word[field as keyof Word]} slotProps={{ htmlInput: { step: .01 } }} onChange={event => setDraft({ ...draft, words: draft.words?.map((item, i) => i === index ? { ...item, [field]: field === "text" ? event.target.value : Number(event.target.value) } : item) })} />))}
                </div>
                <Button size="small" onClick={() => setDraft({ ...draft, words: [...(draft.words || []), { text: "", start: draft.words?.at(-1)?.end ?? draft.start, end: draft.end }] })}>添加时间片段</Button>
                <Button size="small" disabled={!draft.words?.length} onClick={() => setDraft({ ...draft, words: draft.words?.slice(0, -1) })}>移除末段</Button>
                <Button size="small" disabled={!draft.words?.length} onClick={() => setDraft({ ...draft, words: undefined })}>清除逐词时间</Button>
              </details>
            </div>
          )}
        </div>
        <div className="panel lyrics-panel">
          <Stack spacing={1} sx={{ mb: 2 }}>
            <TextField select size="small" label="显示歌词" value={filter} onChange={event => setFilter(event.target.value)}>
              <MenuItem value="all">全部角色</MenuItem><MenuItem value="unreviewed">待审核</MenuItem><MenuItem value="uncertain">对齐待试听 / 待打点</MenuItem>
              {Object.entries(roleLabels).map(([role, label]) => <MenuItem key={role} value={role}>{label}</MenuItem>)}
            </TextField>
            <Stack direction="row" spacing={1}>
              <TextField select size="small" label="平移范围" value={shiftScope} onChange={event => setShiftScope(event.target.value)} sx={{ minWidth: 95 }}><MenuItem value="selected">当前行</MenuItem><MenuItem value="after">当前及以后</MenuItem><MenuItem value="all">全曲</MenuItem></TextField>
              <TextField size="small" type="number" label="偏移秒数" value={offset} slotProps={{ htmlInput: { step: .1 } }} onChange={event => setOffset(Number(event.target.value))} />
              <Button onClick={shift}>平移</Button>
            </Stack>
            <Typography variant="caption">正数延后，负数提前；保留逐词间隔。播放器校准偏移仅影响试听。</Typography>
          </Stack>
          <div className="lyric-timeline" aria-label="歌词角色时间总览">
            {project.cues.map((item, index) => <button key={index} aria-label={`第 ${index + 1} 行 ${roleLabels[item.role || "lead"]} ${cueText(item)}`} aria-pressed={index === selected} title={`${roleLabels[item.role || "lead"]} ${item.start.toFixed(2)}—${item.end.toFixed(2)} ${cueText(item)}`} onClick={() => select(index)} style={{ left: `${item.start / project.duration * 100}%`, width: `${(item.end - item.start) / project.duration * 100}%`, top: item.role === "male" ? 4 : item.role === "female" ? 35 : 66, background: roleColors[item.role || "lead"] || "#b8ccd4" }}>{cueText(item)}</button>)}
            <div className="lyric-timeline-cursor" style={{ left: `${time / project.duration * 100}%` }} />
          </div>
          <div className="section-heading">
            <Typography variant="subtitle1">歌词时间轴</Typography>
            <Tooltip title="在当前播放位置添加一行">
              <IconButton
                aria-label="添加歌词行"
                onClick={() => {
                  try {
                    const { value } = applied();
                    const start = Math.round(time * 100) / 100;
                    if (
                      value.cues.some(
                        (item) => rolesConflict(draft.role, item.role) && item.start <= start && start < item.end,
                      )
                    )
                      throw new Error(
                        "当前位置已有歌词，请移动到空白时间段再添加。",
                      );
                    const next = value.cues.find((item) => rolesConflict(draft.role, item.role) && item.start > start);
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
                      role: draft.role,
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
            {project.cues.map((item, index) => (filter === "all" || (filter === "unreviewed" ? !item.reviewed : filter === "uncertain" ? ["时间待打点", "对齐待试听"].includes(timingWarning(item)) : (item.role || "lead") === filter)) && (
              <div
                key={index}
                className={`cue-row ${index === selected ? "selected" : ""} ${current.includes(item) ? "current" : ""}`}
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
                  <span>{item.role && item.role !== "lead" ? `${roleLabels[item.role]} · ` : ""}{cueText(item)}</span>
                  {timingWarning(item) && <span className="cue-word-mark">{timingWarning(item)}</span>}
                  {item.words?.length ? (
                    <span className="cue-word-mark">{item.word_timing_source === "manual" ? "手工逐词时间" : "逐字时间已就绪"}</span>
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
