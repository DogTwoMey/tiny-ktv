import { useEffect, useRef, useState } from "react";
import {
  Alert,
  Button,
  Chip,
  CircularProgress,
  Collapse,
  MenuItem,
  Stack,
  TextField,
  Typography,
} from "@mui/material";
import {
  AutoAwesomeRounded,
  CheckCircleOutlineRounded,
  CloudUploadOutlined,
  LinkRounded,
  MusicNoteRounded,
  TuneRounded,
} from "@mui/icons-material";
import { post, uploadBinary } from "../../api";
import type { OperationRequest, Preflight } from "../../capabilities";
import { lrcLimit, normalizeLyricSongTitle, plainLyricsLimit } from "../../lyricSearch";
import { rememberLyricsSource } from "../../preferences";
import {
  LANGUAGE_OPTIONS,
  hasAvailableSource,
  type Job,
  type LanguageCode,
  type Resolved,
  type Settings,
  type StudioCapabilities,
} from "../../types";
import { creationDefaults, isCompleteSource, mergeCreationDefaults } from "./creation";

interface Props {
  settings: Settings;
  capabilities: StudioCapabilities;
  onJob: (job: Job) => void;
  preflight: Preflight;
  onOpenSettings: () => void;
}

export default function QuickCreateCard({
  settings,
  capabilities,
  onJob,
  preflight,
  onOpenSettings,
}: Props) {
  const [text, setText] = useState("");
  const [resolved, setResolved] = useState<Resolved>();
  const [page, setPage] = useState(1);
  const [upload, setUpload] = useState<{ id: string; title: string; audioOnly: boolean }>();
  const [options, setOptions] = useState(() => creationDefaults(settings, capabilities));
  const touched = useRef(new Set<keyof typeof options>());
  const [lyricsText, setLyricsText] = useState("");
  const isLrc = /\[\d+:\d/.test(lyricsText);
  const lyricsLimit = isLrc ? lrcLimit : plainLyricsLimit;
  const [lyricsSong, setLyricsSong] = useState("");
  const [lyricsArtist, setLyricsArtist] = useState("");
  const [advanced, setAdvanced] = useState(false);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const mediaInput = useRef<HTMLInputElement>(null);
  const lyricInput = useRef<HTMLInputElement>(null);
  const resolveSeq = useRef(0);

  const remoteReady = hasAvailableSource(capabilities);
  const providers = capabilities.sources ?? [];
  const availableProviders = providers.filter((item) => item.available);
  const sourceNames = availableProviders.map((item) => item.name).join("、");

  useEffect(() => {
    setOptions((prev) => mergeCreationDefaults(prev, creationDefaults(settings, capabilities), touched.current));
  }, [settings, capabilities.online_lyrics, capabilities.ai?.separation, capabilities.ai?.transcription, capabilities.ai?.vision]);

  const choose = <K extends keyof typeof options>(key: K, value: (typeof options)[K]) => {
    touched.current.add(key);
    setOptions((prev) => ({ ...prev, [key]: value }));
  };

  const chooseLyrics = (source: Settings["lyrics_source"]) => {
    rememberLyricsSource(source);
    choose("lyrics", source);
  };

  const choosePage = (media: Resolved, number: number) => {
    const part = media.pages.find((item) => item.page === number);
    setPage(number);
    setLyricsSong(part?.song || media.song || normalizeLyricSongTitle(media.title));
    setLyricsArtist(part?.artist ?? media.artist ?? "");
  };

  const resolveLink = async (input: string) => {
    const trimmed = input.trim();
    if (!trimmed || !remoteReady) return;
    const seq = ++resolveSeq.current;
    setBusy("resolve");
    setError("");
    try {
      const result = await post<Resolved>("/resolve", { text: trimmed });
      if (seq !== resolveSeq.current) return;
      setResolved(result);
      setUpload(undefined);
      choosePage(result, result.selected_page || result.pages[0]?.page || 1);
    } catch (cause) {
      if (seq === resolveSeq.current) setError((cause as Error).message);
    } finally {
      if (seq === resolveSeq.current) setBusy("");
    }
  };

  useEffect(() => {
    if (!isCompleteSource(text) || !remoteReady || resolved) return;
    const seq = resolveSeq.current;
    const timer = setTimeout(() => {
      if (seq === resolveSeq.current) void resolveLink(text);
    }, 400);
    return () => clearTimeout(timer);
  }, [text, remoteReady, resolved]);

  const handleUploadMedia = async (selected: File) => {
    resolveSeq.current++;
    if (selected.size > 8 * 1024 ** 3) {
      setError("单个音视频文件最大 8 GB，请选择更小的文件。");
      return;
    }
    setBusy("upload");
    setError("");
    try {
      const result = await uploadBinary<{ id: string; title: string; song?: string; artist?: string }>(selected, selected.name);
      setUpload({ ...result, audioOnly: /\.(wav|flac|mp3|m4a|ogg|opus|aac)$/i.test(selected.name) });
      setPage(1);
      setResolved(undefined);
      setText("");
      setLyricsSong(result.song || normalizeLyricSongTitle(result.title));
      setLyricsArtist(result.artist || "");
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy("");
    }
  };

  const handleCreate = async () => {
    if (!canSubmit) return;
    setBusy("create");
    setError("");
    try {
      const { mode, lyrics, language, model, singerMode } = options;
      const requirements: OperationRequest[] = [];
      if (mode !== "none" || lyrics === "transcribe") {
        requirements.push({
          id: "separate",
          model_id: singerMode === "off" || lyrics === "none" ? "vocal" : "gender",
        });
      }
      if (lyrics === "transcribe") {
        requirements.push({ id: "transcribe", model_id: model });
      } else if (canAutoAlign && touched.current.has("model")) {
        requirements.push({ id: "align", model_id: model });
      }
      if (singerMode === "voices" && canSplitSingers) {
        requirements.push({ id: "singers", model_id: "3dspeaker-timbre" });
      }
      if (!(await preflight(requirements, { label: "开始制作歌曲" }))) return;
      const job = await post<Job>("/jobs", {
        link: resolved?.link || "",
        page,
        mode,
        lyrics_source: lyrics,
        ...(lyrics === "import"
          ? { lyrics_text: lyricsText, lyrics_format: isLrc ? "lrc" : "txt" }
          : {}),
        ...(resolved ? { resolved_title: resolved.title.slice(0, 200) } : {}),
        ...(lyrics === "online" ? { lyrics_song: lyricsSong.trim(), lyrics_artist: lyricsArtist.trim() } : {}),
        language,
        model,
        singer_mode: singerMode,
        ...(upload ? { upload_id: upload.id } : {}),
      });
      onJob(job);
      touched.current.clear();
      setOptions(creationDefaults(settings, capabilities));
      setLyricsText("");
      setResolved(undefined);
      setUpload(undefined);
      setText("");
      setLyricsSong("");
      setLyricsArtist("");
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy("");
    }
  };

  const hasSource = Boolean(resolved || upload);
  const canSplitSingers = options.lyrics !== "none" && (options.mode !== "none" || options.lyrics === "transcribe");
  const canAutoAlign = capabilities.ai?.alignment !== false && (
    options.lyrics === "online" || options.lyrics === "video" ||
    (options.lyrics === "import" && options.mode !== "none" && !isLrc)
  );
  const ocrBlocked = upload?.audioOnly ? "当前素材是音频，请选择其他歌词来源。"
    : capabilities.ai?.vision === false ? "需要安装画面识别组件，请选择其他歌词来源。" : "";
  const canSubmit =
    !busy &&
    hasSource &&
    (options.lyrics !== "online" || (Boolean(lyricsSong.trim()) && lyricsSong.trim().length <= 200 && lyricsArtist.trim().length <= 100)) &&
    (options.lyrics !== "import" || (Boolean(lyricsText.trim()) && lyricsText.length <= lyricsLimit)) &&
    (options.lyrics !== "video" || !ocrBlocked);

  const providerHint = availableProviders.length === 1 ? availableProviders[0].placeholder : undefined;
  const linkPlaceholder = remoteReady
    ? providerHint || "粘贴在线视频链接或分享文案…"
    : "在线来源暂不可用，请上传本地音视频";

  const resolvedProviderName =
    resolved?.provider_name ||
    providers.find((item) => item.id === resolved?.provider)?.name ||
    resolved?.provider ||
    "在线视频";

  return (
    <section className="panel quick-create-card">
      <div className="section-heading">
        <div className="heading-icon">
          <span className="icon-tile">
            <AutoAwesomeRounded />
          </span>
          <div>
            <Typography variant="h6" component="h2">添加新歌曲</Typography>
            {!hasSource && (
              <Typography variant="body2" color="text.secondary">
                {remoteReady ? "上传本地音视频，或粘贴视频链接。" : "选择本地音频或视频文件，制作欢唱工程。"}
                {sourceNames && <span style={{ display: "inline-block" }}>在线来源：{sourceNames}</span>}
              </Typography>
            )}
          </div>
        </div>
      </div>

      <fieldset disabled={Boolean(busy) && busy !== "resolve"}>
        <div className="create-source-row" hidden={hasSource}>
          {(remoteReady || providers.length > 0) && (
            <div className="source-input">
              <LinkRounded />
              <TextField
                variant="standard"
                fullWidth
                placeholder={linkPlaceholder}
                value={text}
                disabled={!remoteReady || (Boolean(busy) && busy !== "resolve")}
                onChange={(event) => {
                  resolveSeq.current++;
                  if (busy === "resolve") setBusy("");
                  setError("");
                  setText(event.target.value);
                  setResolved(undefined);
                }}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && !event.nativeEvent.isComposing && !busy && !resolved && text.trim() && remoteReady) {
                    void resolveLink(text);
                  }
                }}
                slotProps={{
                  input: { disableUnderline: true },
                  htmlInput: { "aria-label": "在线视频链接" },
                }}
              />
              {text.trim() && remoteReady && !resolved && (
                <Button size="small" disabled={Boolean(busy)} onClick={() => void resolveLink(text)}>
                  {busy === "resolve" ? "识别中…" : "识别"}
                </Button>
              )}
            </div>
          )}

          <Button
            data-guide="add"
            variant={remoteReady ? "outlined" : "contained"}
            startIcon={<CloudUploadOutlined />}
            disabled={Boolean(busy)}
            onClick={() => mediaInput.current?.click()}
            sx={{ whiteSpace: "nowrap" }}
          >
            {busy === "upload" ? "上传中…" : "上传本地音视频"}
          </Button>
          <input
            ref={mediaInput}
            type="file"
            hidden
            accept=".mp4,.mkv,.mov,.webm,.avi,.flv,.m4v,.m4s,.wav,.flac,.mp3,.m4a,.ogg,.opus,.aac"
            onChange={(event) => {
              const selected = event.target.files?.[0];
              event.target.value = "";
              if (selected) void handleUploadMedia(selected);
            }}
          />
        </div>

        {!remoteReady && !hasSource && providers.map((provider) => (
          <Typography key={provider.id} variant="caption" color="text.secondary" component="p" sx={{ mt: 1 }}>
            {provider.unavailable_reason || `${provider.name} 当前不可用`}
          </Typography>
        ))}

        {!hasSource && (
          <Stack direction="row" spacing={1} sx={{ alignItems: "center", mt: 1.5, flexWrap: "wrap" }}>
            <Typography variant="caption" color="text.secondary">
              支持 MP4、MKV、WAV、FLAC、MP3 等，单个文件最大 8 GB。
            </Typography>
            <Button
              size="small"
              startIcon={<MusicNoteRounded />}
              disabled={Boolean(busy)}
              onClick={async () => {
                resolveSeq.current++;
                setBusy("example");
                setError("");
                try {
                  onJob(await post<Job>("/examples"));
                } catch (cause) {
                  setError((cause as Error).message);
                } finally {
                  setBusy("");
                }
              }}
            >
              {busy === "example" ? "正在生成…" : "一键生成 16 秒离线示例曲"}
            </Button>
          </Stack>
        )}

        {hasSource && (
          <div className="create-configure-area">
            <div className="resolved-source" data-guide="add">
              <span className="source-check">
                <CheckCircleOutlineRounded />
              </span>
              <div style={{ flex: 1, minWidth: 0 }}>
                <Typography variant="subtitle1" role="status" sx={{ overflowWrap: "anywhere" }}>
                  {upload?.title || resolved?.title}
                </Typography>
                <Typography variant="caption" color="text.secondary">
                  {upload ? "本地音视频已上传就绪" : `${resolvedProviderName} · 共 ${resolved?.pages.length || 1} 集`}
                </Typography>
              </div>
              {resolved && resolved.pages.length > 1 && (
                <TextField
                  select
                  size="small"
                  label="选择分集"
                  value={page}
                  onChange={(event) => choosePage(resolved, Number(event.target.value))}
                  sx={{ minWidth: 180 }}
                >
                  {resolved.pages.map((item) => (
                    <MenuItem key={item.page} value={item.page}>
                      第 {item.page} 集 · {item.part}
                    </MenuItem>
                  ))}
                </TextField>
              )}
              <Button
                size="small"
                color="inherit"
                onClick={() => {
                  setResolved(undefined);
                  setUpload(undefined);
                  setText("");
                  setError("");
                }}
              >
                重选素材
              </Button>
            </div>

            <div className="intent-grid">
              <div>
                <Typography variant="subtitle2" sx={{ mb: 1 }}>
                  1. 伴奏处理方式
                </Typography>
                <div className="choice-cards two-col">
                  <button
                    type="button"
                    className={`choice-card ${options.mode === "all" ? "active" : ""}`}
                    aria-pressed={options.mode === "all"}
                    onClick={() => choose("mode", "all")}
                  >
                    <strong>提取伴奏 + 人声分轨</strong>
                    <span>自动分离伴奏与人声，适合消原唱 K 歌与混音</span>
                  </button>
                  <button
                    type="button"
                    className={`choice-card ${options.mode === "none" ? "active" : ""}`}
                    aria-pressed={options.mode === "none"}
                    onClick={() => choose("mode", "none")}
                  >
                    <strong>保留原声</strong>
                    <span>适合自带伴奏的素材，选择 AI 听写时仍需分离人声</span>
                  </button>
                </div>
              </div>

              <div>
                <Typography variant="subtitle2" sx={{ mb: 1 }}>
                  2. 歌词准备方式
                </Typography>
                <div className="choice-cards five-col">
                  <button
                    type="button"
                    className={`choice-card ${options.lyrics === "transcribe" ? "active" : ""}`}
                    aria-pressed={options.lyrics === "transcribe"}
                    onClick={() => chooseLyrics("transcribe")}
                  >
                    <strong>AI 自动听写打轴</strong>
                    <span>本地 Whisper 自动识别歌词并生成逐字时间</span>
                  </button>
                  <button
                    type="button"
                    className={`choice-card ${options.lyrics === "import" ? "active" : ""}`}
                    aria-pressed={options.lyrics === "import"}
                    onClick={() => chooseLyrics("import")}
                  >
                    <strong>导入 LRC / TXT</strong>
                    <span>保留 LRC 时间轴，分轨时用已缓存模型对齐纯文本</span>
                  </button>
                  <button
                    type="button"
                    className={`choice-card ${options.lyrics === "online" ? "active" : ""}`}
                    aria-pressed={options.lyrics === "online"}
                    onClick={() => chooseLyrics("online")}
                  >
                    <strong>联网搜索歌词</strong>
                    <span>按歌名和歌手搜索，优先查询公开歌词库</span>
                  </button>
                  <button
                    type="button"
                    className={`choice-card ${options.lyrics === "video" ? "active" : ""}`}
                    aria-pressed={options.lyrics === "video"}
                    disabled={Boolean(ocrBlocked)}
                    onClick={() => chooseLyrics("video")}
                  >
                    <strong>
                      识别画面歌词
                      {ocrBlocked && <Chip size="small" label={upload?.audioOnly ? "需视频" : "需组件"} sx={{ ml: 0.5 }} />}
                    </strong>
                    <span>读取视频自带的歌词字幕（OCR），按显示时间打轴</span>
                  </button>
                  <button
                    type="button"
                    className={`choice-card ${options.lyrics === "none" ? "active" : ""}`}
                    aria-pressed={options.lyrics === "none"}
                    onClick={() => chooseLyrics("none")}
                  >
                    <strong>暂不加歌词</strong>
                    <span>原视频已有内嵌字幕且无需逐句编辑，或进工作台后再补</span>
                  </button>
                </div>
              </div>
            </div>

            {options.lyrics === "video" && ocrBlocked && <Alert severity="warning" sx={{ mt: 2 }}>{ocrBlocked}</Alert>}

            {options.lyrics === "import" && (
              <Stack spacing={1} sx={{ mt: 2 }}>
                <Stack direction="row" sx={{ justifyContent: "space-between", alignItems: "center", flexWrap: "wrap" }}>
                  <Typography variant="caption" color="text.secondary">
                    粘贴 LRC 或每行一句的纯文本歌词
                  </Typography>
                  <Button size="small" sx={{ whiteSpace: "nowrap", flexShrink: 0 }} onClick={() => lyricInput.current?.click()}>
                    从文件读取 (.lrc / .txt)
                  </Button>
                </Stack>
                <TextField
                  multiline
                  minRows={4}
                  maxRows={8}
                  placeholder="[00:12.50] 粘贴 LRC 或纯文本歌词…"
                  value={lyricsText}
                  onChange={(event) => setLyricsText(event.target.value)}
                  slotProps={{ htmlInput: { "aria-label": "歌词文本" } }}
                  error={lyricsText.length > lyricsLimit}
                  helperText={`${lyricsText.length} / ${lyricsLimit} 字${lyricsText.length > lyricsLimit ? "，请缩短后再制作" : ""}`}
                />
                <input
                  ref={lyricInput}
                  type="file"
                  hidden
                  accept=".txt,.lrc"
                  onChange={(event) => {
                    const selected = event.target.files?.[0];
                    event.target.value = "";
                    if (!selected) return;
                    if (selected.size > 128000) {
                      setError("歌词文件过大，请控制在 128 KB 以内");
                      return;
                    }
                    setBusy("lyrics");
                    setError("");
                    void selected.text()
                      .then(content => setLyricsText(content.replace(/^\uFEFF/, "")))
                      .catch(() => setError("无法读取歌词文件，请重新选择或粘贴歌词。"))
                      .finally(() => setBusy(""));
                  }}
                />
              </Stack>
            )}

            {options.lyrics === "online" && (
              <Stack spacing={1.5} sx={{ mt: 2 }}>
                <div className="option-grid">
                  <TextField
                    required
                    size="small"
                    label="搜索歌名"
                    value={lyricsSong}
                    onChange={event => setLyricsSong(event.target.value)}
                    error={!lyricsSong.trim() || lyricsSong.trim().length > 200}
                    helperText={!lyricsSong.trim() ? "请填写歌名" : lyricsSong.trim().length > 200 ? "歌名最多 200 字" : "请核对搜索歌名"}
                  />
                  <TextField
                    size="small"
                    label="原唱 / 歌手（可选）"
                    value={lyricsArtist}
                    onChange={event => setLyricsArtist(event.target.value)}
                    error={lyricsArtist.trim().length > 100}
                    helperText={lyricsArtist.trim().length > 100 ? "歌手名最多 100 字" : undefined}
                  />
                </div>
                {capabilities.online_lyrics === false && (
                  <Alert severity="info" action={
                    <Button color="inherit" size="small" onClick={onOpenSettings}>配置更多来源</Button>
                  }>
                    将搜索公开歌词库。若未找到歌词，可在工作台补充。
                  </Alert>
                )}
              </Stack>
            )}

            <Collapse in={advanced}>
              <div className="option-grid" style={{ marginTop: 16, paddingBottom: 6 }}>
                <TextField
                  select
                  size="small"
                  label="歌曲语言"
                  value={options.language}
                  onChange={(event) => choose("language", event.target.value as LanguageCode)}
                >
                  {LANGUAGE_OPTIONS.map(([code, label]) => (
                    <MenuItem key={code} value={code}>
                      {label}
                    </MenuItem>
                  ))}
                </TextField>
                {(options.lyrics === "transcribe" || canAutoAlign) && (
                  <TextField
                    select
                    size="small"
                    label={canAutoAlign ? "Whisper 模型" : "识别精度"}
                    helperText={canAutoAlign ? "启用 HyperSync 后优先用它为已有歌词打轴，Whisper 用于回退。" : undefined}
                    value={options.model}
                    onChange={(event) => choose("model", event.target.value as typeof options.model)}
                  >
                    <MenuItem value="turbo">Turbo · 速度与准确度均衡（推荐）</MenuItem>
                    <MenuItem value="small">Small · 速度快、显存占用低</MenuItem>
                    <MenuItem value="large-v3">Large v3 · 复杂咬字精度优先</MenuItem>
                  </TextField>
                )}
                <TextField
                  select
                  disabled={!canSplitSingers}
                  size="small"
                  label="男女对唱角色拆分"
                  value={options.singerMode}
                  onChange={(event) => choose("singerMode", event.target.value as typeof options.singerMode)}
                >
                  <MenuItem value="gender">自动区分男声 / 女声声部</MenuItem>
                  <MenuItem value="off">单人主唱（不拆分男女声）</MenuItem>
                  <MenuItem value="voices">按音色区分多名演唱者</MenuItem>
                </TextField>
              </div>
            </Collapse>

            <div className="composer-footer">
              <Button
                size="small"
                color="inherit"
                aria-expanded={advanced}
                startIcon={<TuneRounded />}
                onClick={() => setAdvanced((v) => !v)}
              >
                {advanced ? "收起语言与角色选项" : "语言与对唱选项"}
              </Button>
              <Button
                variant="contained"
                size="large"
                disabled={!canSubmit}
                startIcon={busy === "create" ? <CircularProgress size={18} color="inherit" /> : <AutoAwesomeRounded />}
                onClick={() => void handleCreate()}
              >
                开始制作工程
              </Button>
            </div>
          </div>
        )}

        {error && (
          <Alert severity="error" sx={{ mt: 2 }} onClose={() => setError("")}>
            {error}
          </Alert>
        )}
      </fieldset>
    </section>
  );
}
