import { useEffect, useMemo, useRef, useState } from "react";
import {
  Alert,
  Button,
  Checkbox,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  MenuItem,
  Stack,
  Tab,
  Tabs,
  TextField,
  Typography,
} from "@mui/material";
import { FileUploadOutlined, SearchRounded } from "@mui/icons-material";
import { api, post, put } from "../../api";
import type { Preflight } from "../../capabilities";
import {
  confirmCue, cueNeedsReview, cueText, isHarmonyCue, needsTimingReview, parseLrc, reflowCues, roleLabels, singerTimelineColor,
} from "../../lyrics";
import {
  candidateLyrics,
  lrcLimit,
  lyricCandidates,
  normalizeLyricSongTitle,
  plainLyricsLimit,
  wrapLyrics,
  type LyricSearchResult,
} from "../../lyricSearch";
import { restoreLyricsSource } from "../../preferences";
import type { Asset, Cue, Job, LyricReference, LyricStyle, Project, Settings, StudioCapabilities } from "../../types";
import { singleSingerProject } from "./timelineView";

interface Props {
  asset: Asset;
  project: Project;
  settings: Settings;
  capabilities: StudioCapabilities;
  selected: number;
  cue?: Cue;
  style: LyricStyle;
  activeJob?: Job;
  busy: string;
  error: string;
  importOpen: boolean;
  alignScope: AlignScope | null;
  singerDialogOpen: boolean;
  styleDialogOpen: boolean;
  reflowText: string | null;
  setBusy: (busy: string) => void;
  setError: (error: string) => void;
  setMessage: (message: string) => void;
  setImportOpen: (open: boolean) => void;
  setAlignScope: (scope: AlignScope | null) => void;
  setSingerDialogOpen: (open: boolean) => void;
  setStyleDialogOpen: (open: boolean) => void;
  setReflowText: (text: string | null) => void;
  persistEdits: () => Promise<Project>;
  commitProject: (next: Project, nextSelected?: number, recordUndo?: boolean) => void;
  onReplaceServerProject: (saved: Project, selected?: number) => void;
  onJob: (job: Job) => void;
  onOpenSettings: () => void;
  preflight: Preflight;
}

export type AlignScope = "all" | "uncertain" | "current" | "role" | "words";

export async function submitLyrics(
  { asset, project, selected, preflight, persistEdits, onReplaceServerProject, onJob, activeJob }: Pick<
    Props,
    "asset" | "project" | "selected" | "preflight" | "persistEdits" | "onReplaceServerProject" | "onJob" | "activeJob"
  >,
  { reference, scope, trusted }: { reference?: LyricReference; scope?: AlignScope; trusted: boolean },
) {
  if (activeJob) throw new Error("请等待当前任务完成后再操作。");
  const text = reference?.text.trim();
  if (reference && !text) throw new Error("请先填写歌词。");
  const lrc = text && /\[\d+:\d/.test(text) ? parseLrc(text, project.duration) : null;
  if (scope) {
    if (!(await preflight({ check: scope === "words" ? "align-words" : "align", target: asset.id }, {
      label: "AI 自动打轴", assetId: asset.id, revision: project.revision,
    }))) return;
  }
  const saved = await persistEdits();
  if (scope === "words") {
    const cue = saved.cues[selected];
    const target = project.cues[selected];
    if (!cue || !target || cue.start !== target.start || cue.end !== target.end || cueText(cue) !== cueText(target)) {
      throw new Error("所选歌词或起止时间已改变，请重新确认。");
    }
    let confirmed = saved;
    if (cueNeedsReview(cue) || cue.alignment?.uncertain) {
      confirmed = await put<Project>(`/assets/${asset.id}/edits`, {
        revision: saved.revision,
        cues: saved.cues.map((c, i) => i === selected ? confirmCue(c) : c),
      });
      onReplaceServerProject(confirmed, selected);
    }
    onJob(await post<Job>(`/assets/${asset.id}/align`, {
      indices: [selected], words_only: true, revision: confirmed.revision,
    }));
    return;
  }
  let current = saved;
  if (reference && text) {
    current = await post<Project>(`/assets/${asset.id}/lyrics`, {
      text, reference, trust_master: trusted, revision: saved.revision, format: lrc ? "lrc" : "txt",
    });
    onReplaceServerProject(current);
  }
  if (!scope) return;
  const options =
    scope === "current"
      ? { indices: [selected] }
      : scope === "role"
        ? { role: current.cues[selected]?.role || "lead" }
        : scope === "uncertain"
          ? { indices: current.cues.flatMap((item, i) => needsTimingReview(item) ? [i] : []) }
          : {};
  if ("indices" in options && !options.indices?.length) throw new Error("所选范围内没有需要重新打轴的歌词。");
  onJob(await post<Job>(`/assets/${asset.id}/align`, { ...options, trust_master: trusted, revision: current.revision }));
}

export default function LyricsDialogs(props: Props) {
  const {
    asset,
    project,
    settings,
    capabilities,
    selected,
    cue,
    style,
    activeJob,
    busy,
    error,
    importOpen,
    alignScope,
    singerDialogOpen,
    styleDialogOpen,
    reflowText,
    setBusy,
    setError,
    setMessage,
    setImportOpen,
    setAlignScope,
    setSingerDialogOpen,
    setStyleDialogOpen,
    setReflowText,
    persistEdits,
    commitProject,
    onJob,
    onOpenSettings,
    preflight,
  } = props;
  const [importTab, setImportTab] = useState<"paste" | "online" | "video">(() => {
    const source = restoreLyricsSource(settings.lyrics_source);
    if (project.lyrics_search || source === "online") return "online";
    return source === "video" && capabilities.ai?.vision !== false ? "video" : "paste";
  });
  const [lineLimit, setLineLimit] = useState(14);
  const [songQuery, setSongQuery] = useState(() => project.reference?.song || project.song || normalizeLyricSongTitle(asset.title));
  const [artistQuery, setArtistQuery] = useState(() => project.reference?.artist || project.artist || asset.artist || "");
  const [versionQuery, setVersionQuery] = useState("");
  const [chosenCandidate, setChosenCandidate] = useState<number | null>(null);
  const [searchResult, setSearchResult] = useState<{ query: string; result: LyricSearchResult }>();
  const [drafts, setDrafts] = useState<Record<string, { text: string; reviewed: boolean }>>({});
  const query = { song: songQuery.trim(), artist: artistQuery.trim(), version: versionQuery.trim(), duration: project.duration };
  const result = searchResult?.query === JSON.stringify(query) ? searchResult.result : undefined;
  const candidates = useMemo(() => result ? lyricCandidates(result) : [], [result]);
  const candidate = importTab === "online" && chosenCandidate !== null ? candidates[chosenCandidate] : undefined;
  const originalText = useMemo(() => candidate ? candidateLyrics(candidate, project.duration) : "", [candidate, project.duration]);
  const draftKey = candidate ? JSON.stringify([candidate.song, candidate.artist, candidate.version, originalText]) : importTab;
  const importText = drafts[draftKey]?.text ?? originalText;
  const trustMaster = drafts[draftKey]?.reviewed ?? false;
  const setDraft = (text: string, reviewed = false) => {
    setDrafts((prev) => ({ ...prev, [draftKey]: { text, reviewed } }));
    setError("");
  };
  const hasEditor = importTab === "paste" || Boolean(candidate);
  const isLrc = /\[\d+:\d/.test(importText);
  const importLimit = isLrc ? lrcLimit : plainLyricsLimit;
  const canImport = hasEditor && Boolean(importText.trim()) && importText.length <= importLimit && !busy && !activeJob;
  const canAlign = capabilities.ai?.alignment !== false;
  const replacing = project.cues.length > 0;
  const wordsOnly = alignScope === "words";
  const [alignTrusted, setAlignTrusted] = useState(project.reference?.reviewed === true);
  const uncertainCount = useMemo(() => project.cues.filter(needsTimingReview).length, [project.cues]);

  useEffect(() => {
    setAlignTrusted(project.reference?.reviewed === true);
  }, [project.reference?.text, project.reference?.reviewed]);

  const [singerMode, setSingerMode] = useState<Settings["singer_mode"] | "references">("gender");
  useEffect(() => {
    if (singerDialogOpen) setSingerMode(project.singer_mode ?? settings.singer_mode);
  }, [singerDialogOpen, project.singer_mode, settings.singer_mode]);
  const [fonts, setFonts] = useState<string[]>([]);
  const lyricFileRef = useRef<HTMLInputElement>(null);
  const searchRef = useRef<AbortController | null>(null);
  useEffect(() => () => searchRef.current?.abort(), []);

  const closeImport = () => {
    if (busy && busy !== "search") return;
    searchRef.current?.abort();
    searchRef.current = null;
    setBusy("");
    setError("");
    setImportOpen(false);
  };
  const hasTimedCues = useMemo(
    () => project.cues.some((c) => !isHarmonyCue(c) && !c.alignment?.estimated && c.end > c.start),
    [project.cues],
  );

  useEffect(() => {
    if (!styleDialogOpen || fonts.length > 0) return;
    void api<{ families: string[] }>("/fonts")
      .then((res) => setFonts(res.families))
      .catch(() => setFonts([]));
  }, [styleDialogOpen, fonts.length]);

  const reflowPreview = useMemo(() => {
    if (reflowText === null) return null;
    try {
      return { value: reflowCues(project, reflowText), error: "" };
    } catch (cause) {
      return { value: null, error: (cause as Error).message };
    }
  }, [project, reflowText]);

  const handleSearchOnline = async () => {
    if (busy || !query.song) return;
    const controller = new AbortController();
    searchRef.current = controller;
    setBusy("search");
    setError("");
    setChosenCandidate(null);
    setSearchResult(undefined);
    try {
      const response = await api<LyricSearchResult>("/lyrics/search", {
        method: "POST", body: JSON.stringify(query), signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      setSearchResult({ query: JSON.stringify(query), result: response });
      setChosenCandidate(lyricCandidates(response).length === 1 ? 0 : null);
    } catch (cause) {
      if (controller.signal.aborted) return;
      const reason = (cause as Error).message;
      setError(capabilities.online_lyrics === false && /api-token/i.test(reason)
        ? "公开歌词库未找到完整歌词。可调整歌名、歌手或版本，或配置更多来源。"
        : reason);
    } finally {
      if (searchRef.current === controller) {
        searchRef.current = null;
        setBusy("");
      }
    }
  };

  const handleApplyImportedLyrics = async (autoAlign: boolean) => {
    if (!canImport) return;
    const reference: LyricReference = {
      ...(candidate && {
        song: candidate.song, artist: candidate.artist, version: candidate.version,
        ...(candidate.synced_lrc === importText && { timing: "synced_lrc" as const }),
        retrieved_text: candidate.text, provider: result?.provider || "search", retrieved_at: result?.retrieved_at || "",
      }),
      text: importText.trim(),
      status: "lyrics_found",
      sources: candidate?.sources || [],
      reviewed: trustMaster,
    };
    let imported = false;
    setBusy(autoAlign ? "import-align" : "import");
    setError("");
    try {
      await submitLyrics({
        ...props,
        onReplaceServerProject: (saved) => {
          props.onReplaceServerProject(saved);
          imported = true;
          setAlignTrusted(saved.reference?.reviewed === true);
          if (!autoAlign) {
            setMessage(isLrc
              ? `已保留 LRC 时间，导入 ${saved.cues.length} 句歌词。可播放试听并校对。`
              : `已导入 ${saved.cues.length} 句歌词。${canAlign ? "可选择「AI 自动打轴」或「按键打轴」。" : "可使用「按键打轴」。"}`);
          }
        },
      }, { reference, trusted: trustMaster, scope: autoAlign ? "all" : undefined });
      if (imported) setImportOpen(false);
    } catch (cause) {
      if (imported) {
        setImportOpen(false);
        setAlignScope("all");
        setError(`歌词已保存。请查看任务状态，若打轴未启动可在此重试。${(cause as Error).message}`);
      } else {
        setError((cause as Error).message);
      }
    } finally {
      setBusy("");
    }
  };

  const handleRecognizeVideoLyrics = async () => {
    setBusy("video-lyrics");
    setError("");
    try {
      await persistEdits();
      onJob(await post<Job>(`/assets/${asset.id}/video-lyrics`));
      setImportOpen(false);
      setMessage("已开始识别画面歌词，完成后会自动替换当前歌词。");
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy("");
    }
  };

  const handleRunAlign = async () => {
    if (busy || activeJob || !alignScope) return;
    setBusy("align");
    setError("");
    try {
      await submitLyrics({ ...props, onJob: (job) => {
        onJob(job);
        setAlignScope(null);
      } }, { scope: alignScope, trusted: alignTrusted });
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy("");
    }
  };

  return (
    <>
      <Dialog open={importOpen} onClose={closeImport} maxWidth="md" fullWidth>
        <DialogTitle>导入歌词</DialogTitle>
        <DialogContent>
          <Tabs
            value={importTab}
            aria-label="歌词来源"
            onChange={(_, value) => { setImportTab(value); setError(""); }}
            variant="scrollable"
            sx={{ mb: 2 }}
          >
            <Tab value="paste" label="粘贴或上传" disabled={Boolean(busy)} />
            <Tab value="online" label="在线搜词" disabled={Boolean(busy)} />
            <Tab value="video" label="识别画面" disabled={Boolean(busy)} />
          </Tabs>
          <Stack spacing={2}>
            {importTab === "video" && (
              <>
                <Typography variant="body2" color="text.secondary">
                  适用于画面带歌词的 MV 或翻唱视频。本地识别字幕，按出现时间生成歌词；已缓存对齐模型时还会与音轨逐字对齐。
                </Typography>
                {capabilities.ai?.vision === false ? (
                  <Alert severity="warning">主机缺少画面文字识别组件（rapidocr）。可先粘贴歌词或在线搜词。</Alert>
                ) : replacing && (
                  <Alert severity="warning">识别成功后会替换全部 {project.cues.length} 句歌词及时间轴。</Alert>
                )}
              </>
            )}
            {importTab === "online" && (
              <>
                {capabilities.online_lyrics === false && (
                  <Alert
                    severity="info"
                    action={<Button color="inherit" size="small" disabled={Boolean(busy)} onClick={onOpenSettings}
                      sx={{ whiteSpace: "nowrap" }}>配置更多来源</Button>}
                  >
                    可直接搜索公开歌词库。要使用联网模型，请在「账号与搜词」中配置。
                  </Alert>
                )}
                {project.lyrics_search?.message && !searchResult && !busy && !error && (
                  <Alert severity="info">{project.lyrics_search.message}</Alert>
                )}
                <Stack
                  component="form"
                  onSubmit={(e) => { e.preventDefault(); void handleSearchOnline(); }}
                  direction={{ xs: "column", sm: "row" }}
                  spacing={1}
                >
                  <TextField
                    size="small"
                    label="歌名"
                    disabled={Boolean(busy)}
                    value={songQuery}
                    onChange={(e) => setSongQuery(e.target.value)}
                    slotProps={{ htmlInput: { maxLength: 200 } }}
                    fullWidth
                  />
                  <TextField
                    size="small"
                    label="歌手（可选）"
                    disabled={Boolean(busy)}
                    value={artistQuery}
                    onChange={(e) => setArtistQuery(e.target.value)}
                    slotProps={{ htmlInput: { maxLength: 100 } }}
                    fullWidth
                  />
                  <TextField
                    size="small"
                    label="版本（如 Live）"
                    disabled={Boolean(busy)}
                    value={versionQuery}
                    onChange={(e) => setVersionQuery(e.target.value)}
                    slotProps={{ htmlInput: { maxLength: 120 } }}
                    fullWidth
                  />
                  <Button
                    type="submit"
                    variant={result ? "outlined" : "contained"}
                    startIcon={busy === "search" ? <CircularProgress size={16} color="inherit" /> : <SearchRounded />}
                    disabled={Boolean(busy) || !query.song}
                    sx={{ whiteSpace: "nowrap", px: 3 }}
                  >
                    {busy === "search" ? "搜索中…" : "搜索"}
                  </Button>
                </Stack>
                {result && !candidates.length && (
                  <Alert severity="info">未找到完整歌词。可调整歌名、歌手或版本，也可粘贴歌词。</Alert>
                )}
                {candidates.length > 1 && (
                  <TextField
                    select
                    size="small"
                    label={`选择歌词版本（共 ${candidates.length} 版）`}
                    value={chosenCandidate ?? ""}
                    disabled={Boolean(busy)}
                    onChange={(e) => setChosenCandidate(Number(e.target.value))}
                  >
                    {candidates.map((cand, idx) => (
                      <MenuItem key={idx} value={idx}>
                        <div style={{ minWidth: 0 }}>
                          <Typography variant="subtitle2" noWrap>
                            {idx + 1}. {cand.song || query.song} {cand.artist && `· ${cand.artist}`} {cand.version && `（${cand.version}）`}
                          </Typography>
                          <Typography variant="body2" color="text.secondary" noWrap>
                            {cand.duration && <>{Math.round(cand.duration)} 秒 · </>}
                            {cand.synced_lrc && cand.duration && Math.abs(cand.duration - project.duration) <= 2 &&
                              (/<\d+:\d/.test(cand.synced_lrc) ? "带词时间 · " : "带行时间 · ")}
                            {cand.text.split(/\r?\n/).slice(0, 2).join(" / ")}
                          </Typography>
                        </div>
                      </MenuItem>
                    ))}
                  </TextField>
                )}
                {candidate && (
                  <div className="lyric-candidate">
                    {candidates.length === 1 && (
                      <Typography variant="subtitle2">
                        {candidate.song || query.song} {candidate.artist && `· ${candidate.artist}`} {candidate.version && `（${candidate.version}）`}
                      </Typography>
                    )}
                    {candidate.sources.slice(0, 3).map((src, sIdx) => (
                      <Typography key={sIdx} variant="caption" component="a" href={src.url}
                        target="_blank" rel="noreferrer" sx={{ overflowWrap: "anywhere" }}>
                        来源：{src.title || src.url}
                      </Typography>
                    ))}
                  </div>
                )}
              </>
            )}
            {importTab === "paste" && (
              <Stack direction="row" sx={{ justifyContent: "space-between", alignItems: "center", flexWrap: "wrap" }}>
                <Typography variant="body2" color="text.secondary">
                  每行一句，或粘贴带 [00:12.34] 时间标签的 LRC。
                </Typography>
                <Button size="small" disabled={Boolean(busy)} startIcon={<FileUploadOutlined />} onClick={() => lyricFileRef.current?.click()}>
                  读取 LRC / TXT 文件
                </Button>
                <input
                  ref={lyricFileRef}
                  hidden
                  type="file"
                  accept=".txt,.lrc,text/plain"
                  onChange={async (e) => {
                    const f = e.target.files?.[0];
                    e.target.value = "";
                    if (!f) return;
                    if (f.size > 128000) {
                      setError("歌词文件请控制在 128 KB 以内");
                      return;
                    }
                    setBusy("file");
                    try {
                      const text = (await f.text()).replace(/^\uFEFF/, "");
                      if (!text.trim()) throw new Error("文件中没有歌词，请重新选择。");
                      setDraft(text);
                    } catch (cause) {
                      setError((cause as Error).message);
                    } finally {
                      setBusy("");
                    }
                  }}
                />
              </Stack>
            )}
            {hasEditor && (
              <>
                <TextField
                  multiline
                  minRows={6}
                  maxRows={12}
                  label={candidate ? "预览与校对" : "歌词文本"}
                  placeholder="粘贴歌词或 LRC…"
                  value={importText}
                  error={importText.length > importLimit}
                  helperText={importText.length > importLimit ? "歌词最多 " + importLimit + " 字" : undefined}
                  disabled={Boolean(busy)}
                  onChange={(e) => setDraft(e.target.value)}
                />
                {!isLrc && importText.trim() && (
                  <Stack direction="row" sx={{ alignItems: "center", gap: 1.5, flexWrap: "wrap" }}>
                    <TextField
                      size="small"
                      type="number"
                      label="每句字数上限"
                      value={lineLimit}
                      disabled={Boolean(busy)}
                      sx={{ width: 130 }}
                      slotProps={{ htmlInput: { min: 6, max: 80 } }}
                      onChange={(e) => setLineLimit(Number(e.target.value))}
                    />
                    <Button
                      size="small"
                      variant="outlined"
                      disabled={Boolean(busy)}
                      onClick={() => {
                        try {
                          setDraft(wrapLyrics(importText, lineLimit));
                        } catch (cause) {
                          setError((cause as Error).message);
                        }
                      }}
                    >
                      长句自动折行
                    </Button>
                    <FormControlLabel
                      control={<Checkbox disabled={Boolean(busy)} checked={trustMaster}
                        onChange={(_, checked) => setDraft(importText, checked)} />}
                      label="已核对文字和演唱顺序"
                    />
                  </Stack>
                )}
              </>
            )}
          </Stack>
        </DialogContent>

        <Stack spacing={1} sx={{ px: 3 }}>
          {error && <Alert severity="error" onClose={() => setError("")}>{error}</Alert>}
          {activeJob && <Alert severity="info">当前任务完成后即可导入歌词。</Alert>}
          {hasEditor && importText.trim() && (
            <Typography role="status" variant="body2" color={replacing ? "warning.main" : "text.secondary"}>
              {chosenCandidate !== null && candidate && candidates.length > 1 && `已选第 ${chosenCandidate + 1} 版。 `}
              {replacing && `将替换当前全部 ${project.cues.length} 句歌词。 `}
              {isLrc ? "保留 LRC 时间，导入后可试听校对。"
                : canAlign ? "自动打轴会按演唱音频重新生成全曲时间。"
                  : "主机缺少自动打轴组件，导入后可按键打轴。"}
            </Typography>
          )}
        </Stack>
        <DialogActions disableSpacing sx={{ flexWrap: "wrap", gap: 1 }}>
          <Button disabled={Boolean(busy) && busy !== "search"} onClick={closeImport}>
            {busy === "search" ? "取消搜索" : "取消"}
          </Button>
          {importTab === "video" ? (
            <Button
              variant="contained"
              disabled={Boolean(busy) || Boolean(activeJob) || capabilities.ai?.vision === false}
              startIcon={busy === "video-lyrics" ? <CircularProgress size={16} color="inherit" /> : undefined}
              onClick={() => void handleRecognizeVideoLyrics()}
            >
              开始识别画面歌词
            </Button>
          ) : hasEditor && (
            <>
              <Button
                variant={isLrc || !canAlign ? "contained" : "outlined"}
                disabled={!canImport}
                startIcon={busy === "import" ? <CircularProgress size={16} color="inherit" /> : undefined}
                onClick={() => void handleApplyImportedLyrics(false)}
              >
                {isLrc ? "按 LRC 时间导入" : replacing ? "仅替换歌词" : "仅导入歌词"}
              </Button>
              {!isLrc && canAlign && (
                <Button
                  variant="contained"
                  disabled={!canImport}
                  startIcon={busy === "import-align" ? <CircularProgress size={16} color="inherit" /> : undefined}
                  onClick={() => void handleApplyImportedLyrics(true)}
                >
                  {replacing ? "替换并自动打轴" : "导入并自动打轴"}
                </Button>
              )}
            </>
          )}
        </DialogActions>
      </Dialog>

      {/* AI Forced Alignment */}
      <Dialog open={Boolean(alignScope)} onClose={() => !busy && setAlignScope(null)} maxWidth="xs" fullWidth>
        <DialogTitle>AI 自动打轴</DialogTitle>
        <DialogContent>
          {error && (
            <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError("")}>
              {error}
            </Alert>
          )}
          <Stack spacing={2} sx={{ pt: 1 }}>
            {wordsOnly && cue ? (
              <Alert severity={cue.words?.length ? "warning" : "info"} sx={{ overflowWrap: "anywhere" }}>
                第 {selected + 1} 句：{cueText(cue)}<br />
                固定 {cue.start.toFixed(3)}–{cue.end.toFixed(3)} 秒，只为本句生成逐字时间。
                {cue.words?.length ? "成功后将替换本句已有的逐字时间和色块。" : ""}
              </Alert>
            ) : (
              <Typography variant="body2" color="text.secondary">
                先按演唱音频对齐，再根据前后句的位置补打仍需核对的歌词。
              </Typography>
            )}
            {!canAlign && <Alert severity="warning">主机缺少自动打轴组件，可使用「按键打轴」。</Alert>}
            <TextField
              select
              size="small"
              disabled={Boolean(busy)}
              label="打轴范围"
              value={alignScope ?? "all"}
              onChange={(e) => setAlignScope(e.target.value as typeof alignScope)}
            >
              <MenuItem value="all">全曲（{project.cues.length} 句）</MenuItem>
              <MenuItem value="uncertain" disabled={!uncertainCount}>仅时间轴待核对（{uncertainCount} 句）</MenuItem>
              <MenuItem value="current" disabled={!cue}>第 {selected + 1} 句 · 重新对齐整句</MenuItem>
              <MenuItem value="words" disabled={!cue}>第 {selected + 1} 句 · 固定起止，逐字打点</MenuItem>
              <MenuItem value="role" disabled={!cue}>仅当前角色（{roleLabels[cue?.role || "lead"]}）</MenuItem>
            </TextField>
            {!wordsOnly && (
              <FormControlLabel
                control={<Checkbox disabled={Boolean(busy)} checked={alignTrusted} onChange={(_, v) => setAlignTrusted(v)} />}
                label="已核对文字和演唱顺序"
              />
            )}
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button disabled={Boolean(busy)} onClick={() => setAlignScope(null)}>
            取消
          </Button>
          <Button variant="contained"
            disabled={Boolean(busy || activeJob) || !canAlign || !project.cues.length ||
              (alignScope === "uncertain" && !uncertainCount) || (!cue && (wordsOnly || alignScope === "role" || alignScope === "current"))}
            onClick={() => void handleRunAlign()}>
            {busy === "align" ? "正在准备…" : wordsOnly ? "确认并逐字打点" : "开始打轴"}
          </Button>
        </DialogActions>
      </Dialog>

      {/* Singer Roles & Colors */}
      <Dialog open={singerDialogOpen} onClose={() => !busy && setSingerDialogOpen(false)} maxWidth="sm" fullWidth>
        <DialogTitle>演唱角色管理</DialogTitle>
        <DialogContent>
          {error && (
            <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError("")}>
              {error}
            </Alert>
          )}
          <Stack spacing={2.5} sx={{ pt: 1 }}>
            {singerMode !== "off" && !hasTimedCues && (
              <Alert
                severity="warning"
                action={
                  <Button
                    color="inherit"
                    size="small"
                    sx={{ whiteSpace: "nowrap" }}
                    onClick={() => {
                      setSingerDialogOpen(false);
                      if (project.cues.length === 0) setImportOpen(true);
                      else setAlignScope("all");
                    }}
                  >
                    {project.cues.length === 0 ? "去导入歌词" : "去自动打轴"}
                  </Button>
                }
              >
                {project.cues.length === 0
                  ? "当前工程尚无歌词，请先导入歌词并对齐时间轴后再识别演唱角色。"
                  : "当前歌词尚未对齐时间轴（仍为预估时间），需先完成打轴后才能按每句演唱区间识别角色。"}
              </Alert>
            )}
            <div>
              <Stack direction={{ xs: "column", sm: "row" }} spacing={1.5}>
                <TextField
                  select
                  size="small"
                  label="演唱方式"
                  helperText={singerMode === "voices" ? "自动区分独唱和合唱，保留已标注的角色。若多人共用一轨，可为每人标一句独唱，再标一句合唱后重试。" : undefined}
                  value={singerMode}
                  onChange={(e) => setSingerMode(e.target.value as typeof singerMode)}
                  fullWidth
                >
                  <MenuItem value="off">单人演唱（不区分男女声）</MenuItem>
                  <MenuItem value="gender">区分男声 / 女声 / 合唱</MenuItem>
                  <MenuItem value="voices">按音色区分多名演唱者（3D-Speaker）</MenuItem>
                  <MenuItem value="references">多参考声纹库匹配（3D-Speaker）</MenuItem>
                </TextField>
                <Button
                  variant="contained"
                  disabled={(singerMode !== "off" && !hasTimedCues) || Boolean(busy) || Boolean(activeJob)}
                  sx={{ whiteSpace: "nowrap" }}
                  onClick={async () => {
                    setBusy("singers");
                    setError("");
                    try {
                      if (singerMode === "off") {
                        commitProject(singleSingerProject(project));
                        setSingerDialogOpen(false);
                        setMessage("已切换为单人演唱，可用 Ctrl+Z 撤销。");
                        return;
                      }
                      if (
                        !(await preflight({ check: singerMode, target: asset.id }, {
                          label: singerMode === "gender" ? "识别男女声角色" : "区分多名演唱者音色",
                          assetId: asset.id,
                          revision: project.revision,
                        }))
                      ) {
                        return;
                      }
                      await persistEdits();
                      onJob(await post<Job>(`/assets/${asset.id}/singers`, { mode: singerMode }));
                      setSingerDialogOpen(false);
                    } catch (c) {
                      setError((c as Error).message);
                    } finally {
                      setBusy("");
                    }
                  }}
                >
                  {singerMode === "off" ? "应用" : "开始识别"}
                </Button>
              </Stack>
              {singerMode === "off" && (
                <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
                  全曲统一为主唱，清除男女声、合唱标记及角色混音。保留和声、歌词、时间轴和原始分轨。可撤销。
                </Typography>
              )}
            </div>

            {Object.keys(project.singers || {}).length > 0 && (
              <div>
                <Typography variant="subtitle2" sx={{ mb: 1 }}>
                  自定义歌手名称与字幕代表色
                </Typography>
                <Stack spacing={1}>
                  {Object.entries(project.singers || {}).map(([id, singer]) => (
                    <Stack key={id} direction="row" spacing={1.5} sx={{ alignItems: "center" }}>
                      <TextField
                        size="small"
                        label={id}
                        value={singer.display_name}
                        fullWidth
                        onChange={(e) =>
                          commitProject({
                            ...project,
                            singers: { ...project.singers, [id]: { ...singer, display_name: e.target.value } },
                          })
                        }
                      />
                      <TextField
                        size="small"
                        type="color"
                        label="颜色"
                        value={
                          singer.color ||
                          singerTimelineColor(
                            {
                              start: 0,
                              end: 1,
                              tokens: [],
                              reviewed: false,
                              role: id.startsWith("male") ? "male" : "female",
                              singer_id: id,
                            },
                            project,
                          )
                        }
                        sx={{ width: 90 }}
                        onChange={(e) =>
                          commitProject({
                            ...project,
                            singers: { ...project.singers, [id]: { ...singer, color: e.target.value } },
                          })
                        }
                      />
                    </Stack>
                  ))}
                </Stack>
              </div>
            )}
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setSingerDialogOpen(false)}>完成</Button>
        </DialogActions>
      </Dialog>

      {/* Subtitle Appearance */}
      <Dialog open={styleDialogOpen} onClose={() => setStyleDialogOpen(false)} maxWidth="sm" fullWidth>
        <DialogTitle>字幕外观样式</DialogTitle>
        <DialogContent>
          {error && (
            <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError("")}>
              {error}
            </Alert>
          )}
          <Stack spacing={2.5} sx={{ pt: 1 }}>
            <div className="option-grid">
              <TextField
                select
                size="small"
                label="高亮跟唱方式"
                value={style.mode}
                onChange={(e) =>
                  commitProject({ ...project, subtitle_style: { ...style, mode: e.target.value as typeof style.mode } })
                }
              >
                <MenuItem value="karaoke">逐字扫色卡拉 OK</MenuItem>
                <MenuItem value="sweep">整句匀速扫色</MenuItem>
                <MenuItem value="static">整句静态高亮</MenuItem>
              </TextField>

              <TextField
                select
                size="small"
                label="画面排版"
                value={style.layout || "ktv"}
                onChange={(e) =>
                  commitProject({
                    ...project,
                    subtitle_style: { ...style, layout: e.target.value as "center" | "ktv" },
                  })
                }
              >
                <MenuItem value="ktv">传统 KTV 上下双行交替</MenuItem>
                <MenuItem value="center">底部居中字幕</MenuItem>
              </TextField>

              <TextField
                size="small"
                type="number"
                label="字号大小"
                value={style.font_size}
                slotProps={{ htmlInput: { min: 24, max: 80 } }}
                onChange={(e) =>
                  commitProject({ ...project, subtitle_style: { ...style, font_size: Number(e.target.value) } })
                }
              />

              <TextField
                size="small"
                type="color"
                label="主唱扫字颜色"
                value={style.color}
                onChange={(e) => commitProject({ ...project, subtitle_style: { ...style, color: e.target.value } })}
              />

              <TextField
                select
                size="small"
                label="字幕字体"
                value={style.font_family || ""}
                slotProps={{ select: { displayEmpty: true }, inputLabel: { shrink: true } }}
                onChange={(e) =>
                  commitProject({ ...project, subtitle_style: { ...style, font_family: e.target.value } })
                }
              >
                <MenuItem value="">按语言自动匹配最佳字体</MenuItem>
                {fonts.map((f) => (
                  <MenuItem key={f} value={f}>
                    {f}
                  </MenuItem>
                ))}
              </TextField>
            </div>

            <Stack direction="row" sx={{ flexWrap: "wrap" }}>
              <FormControlLabel
                control={
                  <Checkbox
                    checked={style.next_line}
                    onChange={(_, checked) =>
                      commitProject({ ...project, subtitle_style: { ...style, next_line: checked } })
                    }
                  />
                }
                label="提前预告下一句歌词"
              />
              <FormControlLabel
                control={
                  <Checkbox
                    checked={style.countdown ?? true}
                    onChange={(_, checked) =>
                      commitProject({ ...project, subtitle_style: { ...style, countdown: checked } })
                    }
                  />
                }
                label="开唱前和长间奏后的三点提示"
              />
              <FormControlLabel
                control={
                  <Checkbox
                    checked={Boolean(style.show_chords)}
                    disabled={!project.harmony}
                    onChange={(_, checked) =>
                      commitProject({ ...project, subtitle_style: { ...style, show_chords: checked } })
                    }
                  />
                }
                label={project.harmony ? "在歌词上方显示和弦标记" : "显示和弦（需先在「和弦谱面」分析和弦）"}
              />
            </Stack>
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setStyleDialogOpen(false)}>完成</Button>
        </DialogActions>
      </Dialog>

      {/* Reflow Line Lengths */}
      <Dialog open={reflowText !== null} onClose={() => setReflowText(null)} maxWidth="md" fullWidth>
        <DialogTitle>重新调整句子长短</DialogTitle>
        <DialogContent>
          {error && (
            <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError("")}>
              {error}
            </Alert>
          )}
          <Stack spacing={2} sx={{ pt: 1 }}>
            <Typography variant="body2" color="text.secondary">
              可增删换行调整每屏歌词长度，自动保留已有的逐字时间轴、角色与注音（已标注读音的词块以 `&#123;词|读音&#125;` 形式完整保留）。
            </Typography>
            <TextField
              multiline
              minRows={6}
              maxRows={12}
              value={reflowText || ""}
              onChange={(e) => setReflowText(e.target.value)}
            />
            <Stack direction="row" spacing={1.5} sx={{ alignItems: "center" }}>
              <TextField
                size="small"
                type="number"
                label="每句字数上限"
                value={lineLimit}
                sx={{ width: 130 }}
                slotProps={{ htmlInput: { min: 6, max: 60 } }}
                onChange={(e) => setLineLimit(Number(e.target.value))}
              />
              <Button
                variant="outlined"
                size="small"
                onClick={() => {
                  try {
                    setReflowText(wrapLyrics(reflowText || "", lineLimit));
                  } catch (c) {
                    setError((c as Error).message);
                  }
                }}
              >
                一键均匀折行
              </Button>
              <Typography variant="caption" color="text.secondary">
                {project.cues.length} 句 → {reflowPreview?.value?.cues.length ?? "—"} 句
              </Typography>
            </Stack>
            {reflowPreview?.error && <Alert severity="error">{reflowPreview.error}</Alert>}
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setReflowText(null)}>取消</Button>
          <Button
            variant="contained"
            disabled={!reflowPreview?.value}
            onClick={() => {
              if (!reflowPreview?.value) return;
              commitProject(reflowPreview.value, 0);
              setReflowText(null);
            }}
          >
            应用新分句
          </Button>
        </DialogActions>
      </Dialog>
    </>
  );
}
