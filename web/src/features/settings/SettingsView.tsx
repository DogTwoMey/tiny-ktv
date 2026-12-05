import { useEffect, useState } from "react";
import {
  Alert,
  Button,
  Chip,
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
import { api, del, post, put } from "../../api";
import DiagnosticsPanel from "../../DiagnosticsPanel";
import { searchProviders, selectSearchProvider } from "../../lyricSearch";
import RuntimePanel from "../../RuntimePanel";
import StoragePanel from "../../StoragePanel";
import type { LanguageCode, Settings as Preferences } from "../../types";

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

const LANGUAGES: [LanguageCode, string][] = [
  ["auto", "自动识别"],
  ["zh", "中文"],
  ["ja", "日语"],
  ["en", "英语"],
  ["ko", "韩语"],
  ["fr", "法语"],
  ["es", "西班牙语"],
  ["de", "德语"],
  ["ru", "俄语"],
  ["it", "意大利语"],
  ["pt", "葡萄牙语"],
  ["th", "泰语"],
];

export default function SettingsView({
  settings,
  onSave,
}: {
  settings: Preferences;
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
  const [account, setAccount] = useState<{ authenticated: boolean; name?: string }>({ authenticated: false });
  const [qr, setQr] = useState<{ id: string; image: string }>();
  const [qrMessage, setQrMessage] = useState("使用哔哩哔哩手机客户端扫码登录");
  const [lyrics, setLyrics] = useState<LyricsConfig>();
  const [network, setNetwork] = useState<{ lan: boolean; public_url: string | null; connect_url?: string }>();
  const [showConnection, setShowConnection] = useState(false);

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
    api<typeof account>("/account")
      .then(setAccount)
      .catch((c) => setError((c as Error).message));
    api<LyricsConfig>("/lyrics/config")
      .then(setLyrics)
      .catch((c) => setError((c as Error).message));
    api<NonNullable<typeof network>>("/network")
      .then(setNetwork)
      .catch(() => {});
  }, []);

  useEffect(() => {
    if (!qr) return;
    let active = true;
    const timer = window.setInterval(async () => {
      try {
        const result = await api<{ authenticated: boolean; code: number }>(`/account/qr/${qr.id}`);
        if (!active) return;
        if (result.authenticated) {
          setAccount({ authenticated: true });
          setQr(undefined);
          setMessage("哔哩哔哩账号已登录，现可下载大会员或高画质视频流。");
        } else if (result.code === 86038) {
          setQr(undefined);
          setQrMessage("二维码已过期，请重新生成");
        } else if (result.code === 86090) {
          setQrMessage("扫码成功，请在手机上点击确认登录");
        }
      } catch (cause) {
        if (active) setError((cause as Error).message);
      }
    }, 2500);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [qr]);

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
            管理本地 AI 推理模型、B 站与搜词凭证、默认偏好以及磁盘清理。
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
        <Tab value="accounts" icon={<VpnKeyOutlined fontSize="small" />} iconPosition="start" label="账号与在线搜词" />
        <Tab value="preferences" icon={<TuneRounded fontSize="small" />} iconPosition="start" label="默认创作与画面" />
        <Tab value="system" icon={<StorageRounded fontSize="small" />} iconPosition="start" label="存储、网络与诊断" />
      </Tabs>

      {tab === "models" && <RuntimePanel preferredModel={draft.model} />}

      {tab === "accounts" && (
        <Stack spacing={3}>
          <section className="panel settings-panel">
            <div className="section-heading">
              <div>
                <Typography variant="h6">哔哩哔哩账号登录</Typography>
                <Typography variant="body2" color="text.secondary">
                  登录后可获取更高清晰度的视频源（如 1080P60 / 4K）。登录凭证仅保存在本机。
                </Typography>
              </div>
              <Chip
                size="small"
                color={account.authenticated ? "success" : "default"}
                label={account.authenticated ? "已登录" : "未登录（使用游客清晰度）"}
              />
            </div>

            {account.authenticated ? (
              <Button
                variant="outlined"
                disabled={Boolean(busy) || stopped}
                onClick={() =>
                  void run("logout", async () => {
                    await del("/account");
                    setAccount({ authenticated: false });
                    setMessage("已退出哔哩哔哩账号");
                  })
                }
              >
                退出登录
              </Button>
            ) : qr ? (
              <div className="login-qr">
                <img src={qr.image} alt="哔哩哔哩登录二维码" />
                <Typography variant="body2">{qrMessage}</Typography>
                <Button size="small" onClick={() => setQr(undefined)}>
                  取消扫码
                </Button>
              </div>
            ) : (
              <Button
                startIcon={<LoginRounded />}
                variant="contained"
                disabled={Boolean(busy) || stopped}
                onClick={() =>
                  void run("qr", async () => {
                    setQr(await post("/account/qr"));
                    setQrMessage("请打开哔哩哔哩手机 App 扫码登录");
                  })
                }
              >
                生成登录二维码
              </Button>
            )}
          </section>

          {lyrics && (
            <section className="panel settings-panel">
              <div className="section-heading">
                <div>
                  <Typography variant="h6">联网搜索歌词 API（可选）</Typography>
                  <Typography variant="body2" color="text.secondary">
                    本地 AI 自动听写无需任何密钥；若希望联网检索原版歌词文本，可在此填写大模型 API 密钥。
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
                <MenuItem value="none">暂不添加歌词</MenuItem>
              </TextField>
              <TextField
                select
                size="small"
                label="默认歌曲语言"
                value={draft.language}
                onChange={(e) => update("language", e.target.value as LanguageCode)}
              >
                {LANGUAGES.map(([code, label]) => (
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
                <MenuItem value="voices">多人音色聚类（实验）</MenuItem>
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
                <Alert severity="warning">此链接包含完整管理权限，请仅发给自己的设备；朋友点歌请使用欢唱房的「手机扫码点歌台」。</Alert>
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

          <StoragePanel />
          <DiagnosticsPanel />

          <section className="panel settings-panel">
            <Typography variant="h6">关闭后台服务</Typography>
            <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
              安全停止本机正在运行的 BiliKTV 服务进程。下次双击启动脚本即可恢复。
            </Typography>
            <Button
              variant="outlined"
              color="error"
              startIcon={<PowerSettingsNewRounded />}
              disabled={Boolean(busy) || stopped}
              onClick={() => setShutdownOpen(true)}
            >
              {stopped ? "服务已停止" : "停止 BiliKTV 服务"}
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
                setMessage("BiliKTV 本地服务已停止。");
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
