import { useEffect, useState } from "react";
import {
  Alert,
  Button,
  Checkbox,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  MenuItem,
  Stack,
  Switch,
  Tab,
  Tabs,
  TextField,
  Typography,
} from "@mui/material";
import {
  CheckRounded,
  ContentCopyRounded,
  LoginRounded,
  MemoryRounded,
  PowerSettingsNewRounded,
  SaveOutlined,
  StorageRounded,
  TuneRounded,
  VpnKeyOutlined,
} from "@mui/icons-material";
import { api, del, post, put, saveBlob } from "../../api";
import { searchProviders, selectSearchProvider } from "../../lyricSearch";
import {
  LANGUAGE_OPTIONS,
  type LanguageCode,
  type Settings as Preferences,
  type SourceProviderInfo,
  type StudioCapabilities,
} from "../../types";
import RuntimePanel from "./RuntimePanel";

interface ProviderConfig {
  model?: string;
  endpoint?: string;
  "api-token"?: string;
  configured?: boolean;
  clear_token?: boolean;
}

interface LyricsConfig {
  provider: string;
  search_provider: string;
  providers: Record<string, ProviderConfig>;
}

interface ProviderAccountState {
  available?: boolean;
  authenticated: boolean;
  name?: string;
  reason?: string;
}

interface StorageSnapshot {
  directories: Record<string, string>;
  bytes: Record<string, number>;
  unreadable: Record<string, number>;
  free_bytes: number;
  busy: boolean;
  cleanup_revision: string;
  candidates: { path: string; bytes: number }[];
  recoveries: { id: string; created_at: number; status: string }[];
}

// #region Maintenance Sub-sections
function StorageSection() {
  const [snapshot, setSnapshot] = useState<StorageSnapshot>();
  const [selected, setSelected] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const run = async (action?: () => Promise<unknown>) => {
    setBusy(true);
    setError("");
    try {
      if (action) await action();
      setSnapshot(await api<StorageSnapshot>("/maintenance/storage"));
      setSelected([]);
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="panel settings-panel">
      <Typography variant="h6">数据位置与可恢复清理</Typography>
      <Typography variant="body2" color="text.secondary" sx={{ my: 1 }}>
        先查看容量与未引用文件。清理会移动到恢复目录；完整歌曲备份可在制作工作台的「导出与成片」页打包工程 ZIP。
      </Typography>
      <Button
        variant="outlined"
        size="small"
        startIcon={busy ? <CircularProgress size={15} /> : undefined}
        disabled={busy}
        onClick={() => void run()}
      >
        {busy ? "正在扫描存储目录…" : "查看容量与清理预览"}
      </Button>
      {snapshot && (
        <>
          <Typography sx={{ mt: 2 }}>数据盘剩余 {(snapshot.free_bytes / 1024 ** 3).toFixed(1)} GiB</Typography>
          <Typography variant="caption" color="text.secondary">
            目录占用为扫描估算，符号链接与 Windows 重解析点不纳入统计。
          </Typography>
          <dl>
            {Object.entries(snapshot.directories).map(([name, path]) => (
              <div key={name}>
                <dt>
                  {name} · {(snapshot.bytes[name] / 1024 ** 2).toFixed(1)} MiB
                  {snapshot.unreadable[name] > 0 ? ` · ${snapshot.unreadable[name]} 项未能读取` : ""}
                </dt>
                <dd style={{ overflowWrap: "anywhere" }}>{path}</dd>
              </div>
            ))}
          </dl>
          {snapshot.busy ? (
            <Alert severity="info">有运行中的任务，清理暂不可用。</Alert>
          ) : (
            <Stack>
              {snapshot.candidates.map((file) => (
                <FormControlLabel
                  key={file.path}
                  sx={{ overflowWrap: "anywhere" }}
                  label={`${file.path} · ${(file.bytes / 1024 ** 2).toFixed(1)} MiB`}
                  control={
                    <Checkbox
                      checked={selected.includes(file.path)}
                      disabled={busy}
                      onChange={(_, checked) =>
                        setSelected((s) => (checked ? [...s, file.path] : s.filter((p) => p !== file.path)))
                      }
                    />
                  }
                />
              ))}
              <Button
                disabled={busy || !selected.length}
                onClick={() =>
                  void run(() => post("/maintenance/cleanup", { revision: snapshot.cleanup_revision, paths: selected }))
                }
              >
                将所选文件移入恢复目录
              </Button>
            </Stack>
          )}
          {snapshot.recoveries.map((item) => (
            <Stack key={item.id} direction="row" sx={{ alignItems: "center", flexWrap: "wrap", gap: 1 }}>
              <Typography>{new Date(item.created_at * 1000).toLocaleString()} · 可恢复清理</Typography>
              <Button disabled={busy} onClick={() => void run(() => post(`/maintenance/restore/${item.id}`))}>
                恢复文件
              </Button>
            </Stack>
          ))}
        </>
      )}
      {error && <Alert severity="error" sx={{ mt: 1 }}>{error}</Alert>}
    </section>
  );
}

function DiagnosticsSection() {
  const [report, setReport] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  return (
    <section className="panel settings-panel">
      <Typography variant="h6">运行诊断</Typography>
      <Typography variant="body2" color="text.secondary" sx={{ my: 1 }}>
        预览版本、能力、媒体下载源状态、任务错误类别与输出会话数量，可下载后自行分享。
      </Typography>
      <Stack direction="row" spacing={1}>
        <Button
          variant="outlined"
          size="small"
          disabled={busy}
          onClick={async () => {
            setBusy(true);
            setError("");
            try {
              setReport(JSON.stringify(await api("/diagnostics"), null, 2));
            } catch (cause) {
              setError((cause as Error).message);
            } finally {
              setBusy(false);
            }
          }}
        >
          生成诊断预览
        </Button>
        {report && (
          <Button
            size="small"
            onClick={() => saveBlob(new Blob([report], { type: "application/json" }), "tiny-ktv-diagnostics.json")}
          >
            下载诊断
          </Button>
        )}
      </Stack>
      {report && <pre style={{ overflowX: "auto", maxHeight: 320, marginTop: 12 }}>{report}</pre>}
      {error && <Alert severity="error" sx={{ mt: 1 }}>{error}</Alert>}
    </section>
  );
}
// #endregion

// #region Provider Auth Card
function ProviderAuthSection({
  provider,
  stopped,
  onError,
  onMessage,
}: {
  provider: SourceProviderInfo;
  stopped: boolean;
  onError: (msg: string) => void;
  onMessage: (msg: string) => void;
}) {
  const [account, setAccount] = useState<ProviderAccountState>({ authenticated: false });
  const [qr, setQr] = useState<{ id: string; image: string }>();
  const [qrMessage, setQrMessage] = useState(provider.auth?.qr_prompt || "请使用手机客户端扫码登录");
  const [busy, setBusy] = useState(false);

  const basePath = `/providers/${encodeURIComponent(provider.id)}/account`;

  useEffect(() => {
    if (!provider.available) return;
    api<ProviderAccountState>(basePath)
      .then(setAccount)
      .catch(() => setAccount({ available: false, authenticated: false }));
  }, [basePath, provider.available]);

  useEffect(() => {
    if (!qr || !provider.available) return;
    let active = true;
    const timer = window.setInterval(async () => {
      try {
        const result = await api<{ authenticated: boolean; status?: string }>(`${basePath}/qr/${qr.id}`);
        if (!active) return;
        if (result.authenticated || result.status === "authenticated") {
          setAccount({ available: true, authenticated: true });
          setQr(undefined);
          onMessage(`${provider.name} 账号已登录。`);
        } else if (result.status === "expired") {
          setQr(undefined);
          setQrMessage("二维码已过期，请重新生成");
        } else if (result.status === "scanned") {
          setQrMessage("扫码成功，请在手机上确认登录");
        }
      } catch (cause) {
        if (active) onError((cause as Error).message);
      }
    }, 2500);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [qr, basePath, provider.available, provider.name, onError, onMessage]);

  return (
    <section className="panel settings-panel">
      <div className="section-heading">
        <div>
          <Typography variant="h6">{provider.auth?.title || `${provider.name} 账号登录`}</Typography>
          <Typography variant="body2" color="text.secondary">
            {provider.auth?.description || "登录凭证仅加密保存在本机系统凭据库中。"}
          </Typography>
        </div>
        <Chip
          size="small"
          color={!provider.available ? "warning" : account.authenticated ? "success" : "default"}
          label={
            !provider.available
              ? "组件未启用"
              : account.authenticated
                ? "已登录"
                : "未登录（使用游客权限）"
          }
        />
      </div>

      {!provider.available ? (
        <Alert severity="info">
          {provider.unavailable_reason || `${provider.name} 当前不可用`}。本地音视频上传、AI 分离打轴、工作台与欢唱房不受影响。
        </Alert>
      ) : account.authenticated ? (
        <Button
          variant="outlined"
          disabled={busy || stopped}
          onClick={async () => {
            setBusy(true);
            try {
              await del(basePath);
              setAccount({ available: true, authenticated: false });
              onMessage(`已退出 ${provider.name} 账号`);
            } catch (cause) {
              onError((cause as Error).message);
            } finally {
              setBusy(false);
            }
          }}
        >
          退出登录
        </Button>
      ) : qr ? (
        <div className="login-qr">
          <img src={qr.image} alt={`${provider.name} 登录二维码`} />
          <Typography variant="body2">{qrMessage}</Typography>
          <Button size="small" onClick={() => setQr(undefined)}>
            取消扫码
          </Button>
        </div>
      ) : (
        <Button
          startIcon={<LoginRounded />}
          variant="contained"
          disabled={busy || stopped}
          onClick={async () => {
            setBusy(true);
            try {
              setQr(await post(`${basePath}/qr`));
              setQrMessage(provider.auth?.qr_prompt || "请使用手机客户端扫码登录");
            } catch (cause) {
              onError((cause as Error).message);
            } finally {
              setBusy(false);
            }
          }}
        >
          生成登录二维码
        </Button>
      )}
    </section>
  );
}
// #endregion

// #region Main Settings View
export default function SettingsView({
  settings,
  capabilities,
  onSave,
}: {
  settings: Preferences;
  capabilities?: StudioCapabilities;
  onSave: (settings: Preferences) => void;
}) {
  const [tab, setTab] = useState<"models" | "accounts" | "preferences" | "system">("models");
  const [draft, setDraft] = useState<Preferences>({
    ...settings,
    default_mode: settings.default_mode === "none" ? "none" : "all",
  });
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [shutdownOpen, setShutdownOpen] = useState(false);
  const [stopped, setStopped] = useState(false);
  const [lyrics, setLyrics] = useState<LyricsConfig>();
  const [network, setNetwork] = useState<{ lan: boolean; public_url: string | null; connect_url?: string }>();
  const [showConnection, setShowConnection] = useState(false);

  const authProviders = (capabilities?.sources || []).filter((item) => item.auth?.kind === "qr");

  const update = <K extends keyof Preferences>(key: K, value: Preferences[K]) =>
    setDraft((prev) => ({ ...prev, [key]: value }));

  const run = async (name: string, fn: () => Promise<unknown>) => {
    setBusy(name);
    setError("");
    setMessage("");
    try {
      await fn();
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy("");
    }
  };

  useEffect(() => {
    api<LyricsConfig>("/lyrics/config")
      .then(setLyrics)
      .catch((c) => setError((c as Error).message));
    api<NonNullable<typeof network>>("/network")
      .then(setNetwork)
      .catch(() => {});
  }, []);

  const selectedProvider = lyrics?.providers[lyrics.provider] || {};
  const providerField = (key: keyof ProviderConfig, value: string) => {
    if (!lyrics) return;
    setLyrics({
      ...lyrics,
      providers: {
        ...lyrics.providers,
        [lyrics.provider]: { ...selectedProvider, [key]: value },
      },
    });
  };

  return (
    <div className="settings-page page-enter">
      <div className="section-heading">
        <div>
          <Typography variant="h4">系统设置与模型中心</Typography>
          <Typography color="text.secondary">
            管理本地 AI 推理模型、媒体下载源与搜词凭据、默认偏好以及磁盘清理。
          </Typography>
        </div>
      </div>

      {error && (
        <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError("")}>
          {error}
        </Alert>
      )}
      {message && (
        <Alert severity="success" sx={{ mb: 2 }} onClose={() => setMessage("")}>
          {message}
        </Alert>
      )}

      <Tabs
        value={tab}
        onChange={(_, next) => setTab(next)}
        variant="scrollable"
        scrollButtons="auto"
        sx={{ mb: 3, borderBottom: 1, borderColor: "divider" }}
      >
        <Tab value="models" icon={<MemoryRounded fontSize="small" />} iconPosition="start" label="本地 AI 模型" />
        <Tab value="accounts" icon={<VpnKeyOutlined fontSize="small" />} iconPosition="start" label="下载源与在线搜词" />
        <Tab value="preferences" icon={<TuneRounded fontSize="small" />} iconPosition="start" label="默认创作与画面" />
        <Tab value="system" icon={<StorageRounded fontSize="small" />} iconPosition="start" label="存储、网络与诊断" />
      </Tabs>

      {tab === "models" && <RuntimePanel preferredModel={draft.model} />}

      {tab === "accounts" && (
        <Stack spacing={3}>
          {authProviders.map((provider) => (
            <ProviderAuthSection
              key={provider.id}
              provider={provider}
              stopped={stopped}
              onError={(msg) => {
                setMessage("");
                setError(msg);
              }}
              onMessage={(msg) => {
                setError("");
                setMessage(msg);
              }}
            />
          ))}

          {lyrics && (
            <section className="panel settings-panel">
              <div className="section-heading">
                <div>
                  <Typography variant="h6">联网搜索歌词 API（可选）</Typography>
                  <Typography variant="body2" color="text.secondary">
                    本地 AI 自动听写及公开词库（萌娘百科 / LRCLIB）无需任何密钥；如需大模型联网检索歌词，可在此配置 API Key。
                  </Typography>
                </div>
                <Chip
                  size="small"
                  icon={selectedProvider.configured ? <CheckRounded /> : undefined}
                  color={selectedProvider.configured ? "success" : "default"}
                  label={selectedProvider.configured ? "已配置密钥" : "未配置"}
                />
              </div>

              <div className="option-grid">
                <TextField
                  select
                  size="small"
                  label="服务提供商"
                  value={lyrics.provider}
                  onChange={(event) =>
                    setLyrics({
                      ...lyrics,
                      provider: event.target.value,
                      search_provider: selectSearchProvider(event.target.value, lyrics.search_provider),
                    })
                  }
                >
                  {Object.keys(lyrics.providers).map((name) => (
                    <MenuItem key={name} value={name}>
                      {name}
                    </MenuItem>
                  ))}
                </TextField>
                <TextField
                  size="small"
                  label="模型名称"
                  value={selectedProvider.model || ""}
                  onChange={(event) => providerField("model", event.target.value)}
                />
                <TextField
                  size="small"
                  label="API Endpoint"
                  value={selectedProvider.endpoint || ""}
                  onChange={(event) => providerField("endpoint", event.target.value)}
                />
                <TextField
                  size="small"
                  type="password"
                  autoComplete="new-password"
                  label={selectedProvider.configured ? "API Key（留空保持不变）" : "填写 API Key"}
                  value={selectedProvider["api-token"] || ""}
                  onChange={(event) => providerField("api-token", event.target.value)}
                />
              </div>

              {lyrics.provider === "DeepSeek" && (
                <TextField
                  select
                  size="small"
                  label="DeepSeek 联网检索搭档"
                  value={selectSearchProvider("DeepSeek", lyrics.search_provider)}
                  onChange={(event) => setLyrics({ ...lyrics, search_provider: event.target.value })}
                  helperText="DeepSeek 负责规整歌词格式，需配合具备联网搜索能力的服务商使用"
                  sx={{ mt: 2, minWidth: 240 }}
                >
                  {searchProviders.map((name) => (
                    <MenuItem key={name} value={name}>
                      {name}
                    </MenuItem>
                  ))}
                </TextField>
              )}

              <Button
                sx={{ mt: 2 }}
                variant="contained"
                disabled={Boolean(busy) || stopped}
                onClick={() =>
                  void run("lyrics", async () => {
                    const saved = await put<LyricsConfig>("/lyrics/config", {
                      ...lyrics,
                      search_provider: selectSearchProvider(lyrics.provider, lyrics.search_provider),
                    });
                    setLyrics(saved);
                    setMessage("在线搜词服务配置已保存");
                  })
                }
              >
                保存搜词配置
              </Button>
            </section>
          )}
        </Stack>
      )}

      {tab === "preferences" && (
        <Stack spacing={3}>
          <section className="panel settings-panel">
            <Typography variant="h6">新建歌曲默认方式</Typography>
            <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
              添加新歌时默认勾选的方案，每次创建时仍可单独调整。
            </Typography>
            <div className="option-grid">
              <TextField
                select
                size="small"
                label="默认伴奏处理"
                value={draft.default_mode}
                onChange={(e) => update("default_mode", e.target.value as Preferences["default_mode"])}
              >
                <MenuItem value="all">自动分离伴奏与人声</MenuItem>
                <MenuItem value="none">仅保留原声（秒速导入）</MenuItem>
              </TextField>
              <TextField
                select
                size="small"
                label="默认歌词方式"
                value={draft.lyrics_source}
                onChange={(e) => update("lyrics_source", e.target.value as Preferences["lyrics_source"])}
              >
                <MenuItem value="transcribe">AI 本地自动听写打轴（推荐）</MenuItem>
                <MenuItem value="import">手动粘贴 LRC / TXT</MenuItem>
                <MenuItem value="online">联网搜索歌词（需配 API）</MenuItem>
                <MenuItem value="video">识别视频画面内嵌歌词</MenuItem>
                <MenuItem value="none">暂不添加歌词</MenuItem>
              </TextField>
              <TextField
                select
                size="small"
                label="默认歌曲语言"
                value={draft.language}
                onChange={(e) => update("language", e.target.value as LanguageCode)}
              >
                {LANGUAGE_OPTIONS.map(([code, label]) => (
                  <MenuItem key={code} value={code}>
                    {label}
                  </MenuItem>
                ))}
              </TextField>
              <TextField
                select
                size="small"
                label="默认识别模型"
                value={draft.model}
                onChange={(e) => update("model", e.target.value as Preferences["model"])}
              >
                <MenuItem value="turbo">Whisper Turbo · 均衡</MenuItem>
                <MenuItem value="small">Whisper Small · 轻量快速</MenuItem>
                <MenuItem value="large-v3">Whisper Large v3 · 高精度</MenuItem>
              </TextField>
              <TextField
                select
                size="small"
                label="默认对唱拆分"
                value={draft.singer_mode}
                onChange={(e) => update("singer_mode", e.target.value as Preferences["singer_mode"])}
              >
                <MenuItem value="gender">自动区分男声 / 女声</MenuItem>
                <MenuItem value="off">单人主唱（不拆分）</MenuItem>
                <MenuItem value="voices">区分同性别多名演唱者</MenuItem>
              </TextField>
            </div>
          </section>

          <section className="panel settings-panel">
            <Typography variant="h6">界面外观与欢唱播放</Typography>
            <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
              调整主题配色、默认字幕大小以及欢唱房自动切歌行为。
            </Typography>
            <div className="option-grid">
              <TextField
                select
                size="small"
                label="色彩主题"
                value={draft.theme}
                onChange={(e) => {
                  const nextTheme = e.target.value as Preferences["theme"];
                  update("theme", nextTheme);
                  void put<Preferences>("/settings", { ...draft, theme: nextTheme })
                    .then((saved) => {
                      setDraft(saved);
                      onSave(saved);
                      setMessage("主题已实时切换并保存");
                    })
                    .catch((c) => setError((c as Error).message));
                }}
              >
                <MenuItem value="light">明亮浅色</MenuItem>
                <MenuItem value="dark">柔和深色</MenuItem>
                <MenuItem value="system">跟随操作系统</MenuItem>
              </TextField>
              <TextField
                size="small"
                type="number"
                label="默认字幕字号"
                value={draft.lyric_font_size}
                slotProps={{ htmlInput: { min: 24, max: 80 } }}
                onChange={(e) => update("lyric_font_size", Number(e.target.value))}
              />
              <TextField
                size="small"
                type="color"
                label="默认高亮颜色"
                value={draft.lyric_color}
                onChange={(e) => update("lyric_color", e.target.value)}
              />
              <TextField
                size="small"
                type="number"
                label="本机音响歌词延迟补偿（秒）"
                value={draft.lyric_offset}
                slotProps={{ htmlInput: { min: -10, max: 10, step: 0.05 } }}
                onChange={(e) => update("lyric_offset", Number(e.target.value))}
              />
            </div>

            <Stack direction="row" sx={{ mt: 2, flexWrap: "wrap", gap: 2 }}>
              <FormControlLabel
                control={
                  <Switch
                    checked={draft.show_next_line}
                    onChange={(_, checked) => update("show_next_line", checked)}
                  />
                }
                label="提前预告下一行歌词"
              />
              <FormControlLabel
                control={
                  <Switch
                    checked={draft.auto_play_next}
                    onChange={(_, checked) => update("auto_play_next", checked)}
                  />
                }
                label="欢唱房唱完自动播放下一首"
              />
            </Stack>

            <Button
              sx={{ mt: 2.5 }}
              variant="contained"
              startIcon={<SaveOutlined />}
              disabled={Boolean(busy) || stopped}
              onClick={() =>
                void run("settings", async () => {
                  const saved = await put<Preferences>("/settings", draft);
                  setDraft(saved);
                  onSave(saved);
                  setMessage("默认偏好已保存");
                })
              }
            >
              保存偏好设置
            </Button>
          </section>
        </Stack>
      )}

      {tab === "system" && (
        <Stack spacing={3}>
          <section className="panel settings-panel">
            <Typography variant="h6">局域网多设备管理链接</Typography>
            <Typography variant="body2" color="text.secondary">
              如果希望用自己的平板或手机打开完整工作室界面（而不仅是来宾点歌台），可使用下方带令牌的连接地址。
            </Typography>
            {network?.lan && network.connect_url ? (
              <Stack spacing={1.5} sx={{ mt: 2 }}>
                <Alert severity="warning">
                  此链接包含完整管理权限，请仅发给自己的设备；朋友点歌请使用欢唱房的「手机扫码点歌台」。
                </Alert>
                <Stack direction="row" spacing={1}>
                  <Button variant="outlined" size="small" onClick={() => setShowConnection((v) => !v)}>
                    {showConnection ? "隐藏管理链接" : "显示管理链接"}
                  </Button>
                  <Button
                    variant="outlined"
                    size="small"
                    startIcon={<ContentCopyRounded />}
                    onClick={() =>
                      void run("copy", async () => {
                        if (!navigator.clipboard) {
                          setShowConnection(true);
                          return;
                        }
                        await navigator.clipboard.writeText(network.connect_url || "");
                        setMessage("局域网管理链接已复制");
                      })
                    }
                  >
                    复制链接
                  </Button>
                </Stack>
                {showConnection && (
                  <TextField
                    size="small"
                    fullWidth
                    value={network.connect_url}
                    slotProps={{ input: { readOnly: true } }}
                  />
                )}
              </Stack>
            ) : (
              <Alert severity="info" sx={{ mt: 2 }}>
                当前为本机单机模式（127.0.0.1）。使用 <code>start.cmd --lan</code> 启动后，会自动检测本机局域网 IP 并在此生成多设备连接地址。
              </Alert>
            )}
          </section>

          <StorageSection />
          <DiagnosticsSection />

          <section className="panel settings-panel">
            <Typography variant="h6">关闭后台服务</Typography>
            <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
              安全停止本机正在运行的 tiny-ktv 服务进程。下次双击启动脚本即可恢复。
            </Typography>
            <Button
              variant="outlined"
              color="error"
              startIcon={<PowerSettingsNewRounded />}
              disabled={Boolean(busy) || stopped}
              onClick={() => setShutdownOpen(true)}
            >
              {stopped ? "服务已停止" : "停止 tiny-ktv 服务"}
            </Button>
          </section>
        </Stack>
      )}

      <Dialog open={shutdownOpen} onClose={() => !busy && setShutdownOpen(false)} maxWidth="xs" fullWidth>
        <DialogTitle>确认停止本地服务？</DialogTitle>
        <DialogContent>
          <Typography variant="body2" color="text.secondary">
            正在运行的后台任务将被安全终止，所有已保存的曲库、分轨与歌词均会完整保留。
          </Typography>
        </DialogContent>
        <DialogActions>
          <Button disabled={Boolean(busy)} onClick={() => setShutdownOpen(false)}>
            取消
          </Button>
          <Button
            color="error"
            variant="contained"
            disabled={Boolean(busy)}
            onClick={() =>
              void run("shutdown", async () => {
                await post("/shutdown");
                setStopped(true);
                setShutdownOpen(false);
                setMessage("tiny-ktv 本地服务已停止。");
              })
            }
          >
            确认停止
          </Button>
        </DialogActions>
      </Dialog>
    </div>
  );
}
// #endregion
