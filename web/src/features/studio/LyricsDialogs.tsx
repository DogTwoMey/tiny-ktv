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
import { api, post } from "../../api";
import type { OperationRequest, Preflight } from "../../capabilities";
import { isHarmonyCue, parseLrc, reflowCues, roleLabels, singerTimelineColor, timingWarning } from "../../lyrics";
import {
  lyricCandidates,
  normalizeLyricSongTitle,
  referenceLyrics,
  wrapLyrics,
  type LyricCandidate,
  type LyricSearchResult,
} from "../../lyricSearch";
import type { Asset, Cue, Job, LyricStyle, Project, Settings, StudioCapabilities } from "../../types";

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
  alignDialogOpen: boolean;
  singerDialogOpen: boolean;
  styleDialogOpen: boolean;
  reflowText: string | null;
  isDirty: () => boolean;
  setBusy: (busy: string) => void;
  setError: (error: string) => void;
  setMessage: (message: string) => void;
  setImportOpen: (open: boolean) => void;
  setAlignDialogOpen: (open: boolean) => void;
  setSingerDialogOpen: (open: boolean) => void;
  setStyleDialogOpen: (open: boolean) => void;
  setReflowText: (text: string | null) => void;
  persistEdits: () => Promise<Project>;
  commitProject: (next: Project, nextSelected?: number, recordUndo?: boolean) => void;
  onReplaceServerProject: (saved: Project) => void;
  onJob: (job: Job) => void;
  onOpenSettings: () => void;
  preflight: Preflight;
}

export default function LyricsDialogs({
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
  alignDialogOpen,
  singerDialogOpen,
  styleDialogOpen,
  reflowText,
  isDirty,
  setBusy,
  setError,
  setMessage,
  setImportOpen,
  setAlignDialogOpen,
  setSingerDialogOpen,
  setStyleDialogOpen,
  setReflowText,
  persistEdits,
  commitProject,
  onReplaceServerProject,
  onJob,
  onOpenSettings,
  preflight,
}: Props) {
  const [importTab, setImportTab] = useState<"paste" | "online" | "video">(project.lyrics_search ? "online" : "paste");
  const [importText, setImportText] = useState("");
  const [lineLimit, setLineLimit] = useState(14);
  const [trustMaster, setTrustMaster] = useState(false);
  const [songQuery, setSongQuery] = useState(() => project.reference?.song || normalizeLyricSongTitle(asset.title));
  const [artistQuery, setArtistQuery] = useState(() => project.reference?.artist || "");
  const [versionQuery, setVersionQuery] = useState("");
  const [candidates, setCandidates] = useState<LyricCandidate[]>([]);
  const [chosenCandidate, setChosenCandidate] = useState<number | null>(null);
  const [searchResult, setSearchResult] = useState<LyricSearchResult | null>(null);

  const [alignScope, setAlignScope] = useState<"all" | "uncertain" | "current" | "role">("all");
  const [alignTrusted, setAlignTrusted] = useState(project.reference?.reviewed === true);

  const [singerMode, setSingerMode] = useState<"gender" | "voices" | "references">(
    settings.singer_mode === "voices" ? "voices" : "gender",
  );
  const [fonts, setFonts] = useState<string[]>([]);
  const lyricFileRef = useRef<HTMLInputElement>(null);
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

  const handleSearchOnline = async (qSong = songQuery, qArtist = artistQuery, qVer = versionQuery) => {
    setBusy("search");
    setError("");
    try {
      const result = await post<LyricSearchResult>("/lyrics/search", {
        song: qSong,
        artist: qArtist,
        version: qVer,
      });
      const editions = lyricCandidates(result);
      const fallbackText = referenceLyrics(result);
      const fallbackList: LyricCandidate[] =
        !editions.length && fallbackText
          ? [
              {
                song: result.song || qSong,
                artist: result.artist || qArtist,
                version: qVer || "检索结果",
                text: fallbackText,
                status: "lyrics_found",
                sources: result.sources || [],
              },
            ]
          : editions;
      setSearchResult(result);
      setCandidates(fallbackList);
      setChosenCandidate(fallbackList.length === 1 ? 0 : null);
      if (fallbackList.length === 1) {
        setImportText(fallbackList[0].text);
      }
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy("");
    }
  };

  const handleApplyImportedLyrics = async () => {
    if (!importText.trim()) return;
    setBusy("import");
    setError("");
    try {
      const candidate = chosenCandidate === null ? null : candidates[chosenCandidate];
      const reference = candidate
        ? {
            ...candidate,
            retrieved_text: candidate.text,
            provider: searchResult?.provider || "search",
            retrieved_at: searchResult?.retrieved_at || "",
            text: importText,
            reviewed: trustMaster,
          }
        : { text: importText, sources: [], status: "lyrics_found", reviewed: trustMaster };

      if (/\[\d+:\d/.test(importText)) {
        const next: Project = {
          ...project,
          cues: parseLrc(importText, project.duration).map((c) => ({ ...c, reviewed: trustMaster })),
          reference,
          lyrics_search: undefined,
        };
        commitProject(next, 0);
        setImportOpen(false);
        setMessage("LRC 时间轴歌词已导入并自动保存。");
      } else {
        if (isDirty()) await persistEdits();
        const saved = await post<Project>(`/assets/${asset.id}/lyrics`, {
          text: importText,
          reference,
          trust_master: trustMaster,
        });
        onReplaceServerProject(saved);
        setImportOpen(false);
        setMessage("纯文本歌词已导入！你可以点击「AI 自动打轴」对齐时间，或使用「听歌按键打轴」手动打点。");
      }
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy("");
    }
  };

  const handleRecognizeVideoLyrics = async () => {
    setBusy("video-lyrics");
    setError("");
    try {
      if (isDirty()) await persistEdits();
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
    setBusy("align");
    setError("");
    try {
      const model =
        typeof project.transcription_model === "string"
          ? project.transcription_model
          : project.generator?.model || settings.model || "turbo";
      if (
        !(await preflight([{ id: "align", model_id: model }], {
          label: "AI 歌词音频对齐",
          assetId: asset.id,
          revision: project.revision,
        }))
      ) {
        return;
      }
      const saved = await persistEdits();
      const options =
        alignScope === "current"
          ? { indices: [selected] }
          : alignScope === "role"
            ? { role: saved.cues[selected]?.role || "lead" }
            : alignScope === "uncertain"
              ? {
                  indices: saved.cues.flatMap((item, i) =>
                    ["时间待打点", "对齐待试听", "逐字待校"].includes(timingWarning(item)) ? [i] : [],
                  ),
                }
              : {};
      if ("indices" in options && !options.indices?.length) {
        throw new Error("所选范围内没有需要重新对齐的歌词行");
      }
      const job = await post<Job>(`/assets/${asset.id}/align`, { ...options, trust_master: alignTrusted });
      onJob(job);
      setAlignDialogOpen(false);
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy("");
    }
  };

  return (
    <>
      {/* Import / Online Lyrics Search */}
      <Dialog open={importOpen} onClose={() => !busy && setImportOpen(false)} maxWidth="md" fullWidth>
        <DialogTitle>导入或在线搜索歌词</DialogTitle>
        <DialogContent>
          {error && (
            <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError("")}>
              {error}
            </Alert>
          )}
          <Tabs value={importTab} onChange={(_, v) => setImportTab(v)} sx={{ mb: 2 }}>
            <Tab value="paste" label="粘贴 LRC / 纯文本文件" />
            <Tab value="online" label="联网检索原版歌词" />
            <Tab value="video" label="识别视频画面歌词" />
          </Tabs>

          {importTab === "video" ? (
            <Stack spacing={2}>
              <Typography variant="body2" color="text.secondary">
                适用于视频本身带有歌词字幕的 MV / 翻唱。本地 OCR 会逐帧读取画面文字，自动忽略水印、标题和翻译行，
                按字幕在画面上出现的时间生成歌词行；已缓存对齐模型时还会自动与音轨逐字对齐。
              </Typography>
              {capabilities.ai?.vision === false ? (
                <Alert severity="warning">当前安装缺少画面文字识别组件（rapidocr），请在工作室主机安装完整 AI 环境。</Alert>
              ) : (
                project.cues.length > 0 && (
                  <Alert severity="info">识别成功后会替换当前工程的全部歌词行。</Alert>
                )
              )}
            </Stack>
          ) : importTab === "online" ? (
            <Stack spacing={2}>
              {capabilities.online_lyrics === false ? (
                <Alert
                  severity="warning"
                  action={
                    <Button
                      color="inherit"
                      size="small"
                      onClick={() => {
                        setImportOpen(false);
                        onOpenSettings();
                      }}
                    >
                      去设置配置 API
                    </Button>
                  }
                >
                  尚未配置在线歌词检索服务的 API Key。你可以直接切到「粘贴 LRC / 纯文本文件」手动粘贴，或前往设置配置。
                </Alert>
              ) : (
                <>
                  <Stack direction={{ xs: "column", sm: "row" }} spacing={1}>
                    <TextField
                      size="small"
                      label="歌曲名称"
                      value={songQuery}
                      onChange={(e) => setSongQuery(e.target.value)}
                      fullWidth
                    />
                    <TextField
                      size="small"
                      label="歌手 / 原唱（可选）"
                      value={artistQuery}
                      onChange={(e) => setArtistQuery(e.target.value)}
                      fullWidth
                    />
                    <TextField
                      size="small"
                      label="版本说明（如 TV size）"
                      value={versionQuery}
                      onChange={(e) => setVersionQuery(e.target.value)}
                      fullWidth
                    />
                    <Button
                      variant="contained"
                      startIcon={busy === "search" ? <CircularProgress size={16} color="inherit" /> : <SearchRounded />}
                      disabled={Boolean(busy) || !songQuery.trim()}
                      onClick={() => void handleSearchOnline()}
                      sx={{ whiteSpace: "nowrap" }}
                    >
                      搜索
                    </Button>
                  </Stack>

                  {candidates.map((cand, idx) => (
                    <div className="lyric-candidate" key={idx}>
                      <Stack
                        direction="row"
                        sx={{ justifyContent: "space-between", alignItems: "center", gap: 1, flexWrap: "wrap" }}
                      >
                        <div>
                          <Typography variant="subtitle2">
                            {cand.song} {cand.artist ? `· ${cand.artist}` : ""} {cand.version ? `(${cand.version})` : ""}
                          </Typography>
                          {cand.sources?.length > 0 && (
                            <Stack direction="row" spacing={1} sx={{ flexWrap: "wrap", mt: 0.25 }}>
                              {cand.sources.slice(0, 3).map((src, sIdx) => (
                                <Typography
                                  key={sIdx}
                                  variant="caption"
                                  component="a"
                                  href={src.url}
                                  target="_blank"
                                  rel="noreferrer"
                                >
                                  来源：{src.title || src.url}
                                </Typography>
                              ))}
                            </Stack>
                          )}
                        </div>
                        <Stack direction="row" spacing={1}>
                          <Button
                            size="small"
                            variant="outlined"
                            onClick={() => {
                              setChosenCandidate(idx);
                              setImportText(cand.text);
                              setImportTab("paste");
                            }}
                          >
                            填入编辑框微调
                          </Button>
                          <Button
                            size="small"
                            variant={chosenCandidate === idx ? "contained" : "outlined"}
                            onClick={() => {
                              setChosenCandidate(idx);
                              setImportText(cand.text);
                            }}
                          >
                            {chosenCandidate === idx ? "已选中此版本" : "选中此版本"}
                          </Button>
                        </Stack>
                      </Stack>
                      <Typography
                        variant="body2"
                        color="text.secondary"
                        sx={{ whiteSpace: "pre-line", mt: 1, maxHeight: 160, overflowY: "auto", pr: 1 }}
                      >
                        {cand.text}
                      </Typography>
                    </div>
                  ))}
                  {searchResult && searchResult.status !== "lyrics_found" && (
                    <Alert severity="info">未检索到可直接使用的完整歌词，请调整歌名或直接粘贴歌词文本。</Alert>
                  )}
                </>
              )}
            </Stack>
          ) : (
            <Stack spacing={2}>
              <Stack direction="row" sx={{ justifyContent: "space-between", alignItems: "center", flexWrap: "wrap" }}>
                <Typography variant="body2" color="text.secondary">
                  支持带 `[00:12.34]` 时间标签的 LRC，或每行一句的纯文本歌词。
                </Typography>
                <Button size="small" startIcon={<FileUploadOutlined />} onClick={() => lyricFileRef.current?.click()}>
                  从本地读取 .lrc / .txt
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
                    setImportText((await f.text()).replace(/^\uFEFF/, ""));
                  }}
                />
              </Stack>

              <TextField
                multiline
                minRows={7}
                maxRows={14}
                placeholder="在此粘贴歌词文本或 LRC…"
                value={importText}
                onChange={(e) => setImportText(e.target.value)}
              />

              {!importText.includes("[0") && importText.trim() && (
                <Stack direction="row" spacing={1.5} sx={{ alignItems: "center", flexWrap: "wrap" }}>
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
                    size="small"
                    variant="outlined"
                    onClick={() => {
                      try {
                        setImportText(wrapLyrics(importText, lineLimit));
                      } catch (c) {
                        setError((c as Error).message);
                      }
                    }}
                  >
                    长句自动折行
                  </Button>
                  <FormControlLabel
                    control={<Checkbox checked={trustMaster} onChange={(_, v) => setTrustMaster(v)} />}
                    label="歌词文字已核对无误（全部标记为已校对）"
                  />
                </Stack>
              )}
            </Stack>
          )}
        </DialogContent>
        <DialogActions>
          <Button disabled={Boolean(busy)} onClick={() => setImportOpen(false)}>
            取消
          </Button>
          {importTab === "video" ? (
            <Button
              variant="contained"
              disabled={Boolean(busy) || capabilities.ai?.vision === false}
              startIcon={busy === "video-lyrics" ? <CircularProgress size={16} color="inherit" /> : undefined}
              onClick={() => void handleRecognizeVideoLyrics()}
            >
              开始识别画面歌词
            </Button>
          ) : (
            <Button
              variant="contained"
              disabled={Boolean(busy) || !importText.trim()}
              onClick={() => void handleApplyImportedLyrics()}
            >
              {project.cues.length > 0 ? "替换当前工程歌词" : "导入到工程"}
            </Button>
          )}
        </DialogActions>
      </Dialog>

      {/* AI Forced Alignment */}
      <Dialog open={alignDialogOpen} onClose={() => !busy && setAlignDialogOpen(false)} maxWidth="xs" fullWidth>
        <DialogTitle>AI 自动歌词打轴</DialogTitle>
        <DialogContent>
          {error && (
            <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError("")}>
              {error}
            </Alert>
          )}
          <Stack spacing={2} sx={{ pt: 1 }}>
            <Typography variant="body2" color="text.secondary">
              使用本地语音模型将文字与演唱音频逐词对齐，自动生成卡拉 OK 扫字时间。
            </Typography>
            <TextField
              select
              size="small"
              label="对齐范围"
              value={alignScope}
              onChange={(e) => setAlignScope(e.target.value as typeof alignScope)}
            >
              <MenuItem value="all">全曲所有歌词</MenuItem>
              <MenuItem value="uncertain">仅未打点或低置信度的句子</MenuItem>
              <MenuItem value="current">仅当前选中的第 {selected + 1} 句</MenuItem>
              <MenuItem value="role">仅当前角色（{roleLabels[cue?.role || "lead"]}）</MenuItem>
            </TextField>
            <FormControlLabel
              control={<Checkbox checked={alignTrusted} onChange={(_, v) => setAlignTrusted(v)} />}
              label="歌词无错漏字（使用宽松匹配窗口）"
            />
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button disabled={Boolean(busy)} onClick={() => setAlignDialogOpen(false)}>
            取消
          </Button>
          <Button variant="contained" disabled={Boolean(busy)} onClick={() => void handleRunAlign()}>
            开始对齐
          </Button>
        </DialogActions>
      </Dialog>

      {/* Singer Roles & Colors */}
      <Dialog open={singerDialogOpen} onClose={() => !busy && setSingerDialogOpen(false)} maxWidth="sm" fullWidth>
        <DialogTitle>男女声与合唱角色管理</DialogTitle>
        <DialogContent>
          {error && (
            <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError("")}>
              {error}
            </Alert>
          )}
          <Stack spacing={2.5} sx={{ pt: 1 }}>
            {!hasTimedCues && (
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
                      else setAlignDialogOpen(true);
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
              <Typography variant="subtitle2" sx={{ mb: 1 }}>
                AI 自动识别每句演唱角色
              </Typography>
              <Stack direction={{ xs: "column", sm: "row" }} spacing={1.5}>
                <TextField
                  select
                  size="small"
                  label="识别方式"
                  value={singerMode}
                  onChange={(e) => setSingerMode(e.target.value as typeof singerMode)}
                  fullWidth
                >
                  <MenuItem value="gender">区分男声 / 女声 / 合唱</MenuItem>
                  <MenuItem value="voices">区分同性别多名演唱者（推荐 · 3D-Speaker）</MenuItem>
                  <MenuItem value="references">多参考声纹库匹配（3D-Speaker）</MenuItem>
                </TextField>
                <Button
                  variant="contained"
                  disabled={!hasTimedCues || Boolean(busy) || Boolean(activeJob)}
                  sx={{ whiteSpace: "nowrap" }}
                  onClick={async () => {
                    setBusy("singers");
                    setError("");
                    try {
                      const reqs: OperationRequest[] = [];
                      if (singerMode !== "references" && (!project.stems?.male || !project.stems?.female)) {
                        reqs.push({ id: "separate", model_id: "gender" });
                      }
                      if (singerMode === "voices" || singerMode === "references") {
                        reqs.push({ id: "singers", model_id: "3dspeaker-timbre" });
                      }
                      if (
                        reqs.length > 0 &&
                        !(await preflight(reqs, {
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
                  开始识别
                </Button>
              </Stack>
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
