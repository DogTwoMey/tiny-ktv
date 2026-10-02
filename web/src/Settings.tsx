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
  TextField,
  Typography,
} from "@mui/material";
import {
  CheckRounded,
  ContentCopyRounded,
  LoginRounded,
  PowerSettingsNewRounded,
  SaveOutlined,
} from "@mui/icons-material";
import { api, post } from "./api";
import { searchProviders, selectSearchProvider } from "./lyricSearch";
import DiagnosticsPanel from "./DiagnosticsPanel";
import StoragePanel from "./StoragePanel";
import type { Settings as Preferences } from "./types";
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

export default function Settings({
  settings,
  onSave,
}: {
  settings: Preferences;
  onSave: (settings: Preferences) => void;
}) {
  const [draft, setDraft] = useState<Preferences>({ ...settings, default_mode: settings.default_mode === "none" ? "none" : "all" });
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [shutdownOpen, setShutdownOpen] = useState(false);
  const [stopped, setStopped] = useState(false);
  const [account, setAccount] = useState<{
    authenticated: boolean;
    name?: string;
  }>({ authenticated: false });
  const [qr, setQr] = useState<{ id: string; image: string }>();
  const [qrMessage, setQrMessage] = useState("使用哔哩哔哩客户端扫码登录");
  const [lyrics, setLyrics] = useState<LyricsConfig>();
  const [network, setNetwork] = useState<{
    lan: boolean;
    public_url: string | null;
    connect_url?: string;
  }>();
  const [showConnection, setShowConnection] = useState(false);
  const update = (key: keyof Preferences, value: unknown) =>
    setDraft({ ...draft, [key]: value });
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
      .catch((cause) => setError(cause.message));
    api<LyricsConfig>("/lyrics/config")
      .then(setLyrics)
      .catch((cause) => setError(cause.message));
    api<NonNullable<typeof network>>("/network")
      .then(setNetwork)
      .catch(() => {});
  }, []);
  useEffect(() => {
    if (!qr) return;
    let active = true;
    const timer = window.setInterval(async () => {
      try {
        const result = await api<{ authenticated: boolean; code: number }>(
          `/account/qr/${qr.id}`,
        );
        if (!active) return;
        if (result.authenticated) {
          setAccount({ authenticated: true });
          setQr(undefined);
          setMessage("哔哩哔哩已登录");
        } else if (result.code === 86038) {
          setQr(undefined);
          setQrMessage("二维码已过期，请重新生成");
        } else if (result.code === 86090)
          setQrMessage("扫码成功，请在手机上确认");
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
    if (lyrics)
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
          <Typography variant="h4">按照你的习惯</Typography>
          <Typography color="text.secondary">
            设置会保存在工作室主机，下一次创作从这里开始。
          </Typography>
        </div>
        <Button
          startIcon={<SaveOutlined />}
          variant="contained"
          disabled={!!busy || stopped}
          onClick={() =>
            void run("settings", async () => {
              const saved = await api<Preferences>("/settings", {
                method: "PUT",
                body: JSON.stringify(draft),
              });
              setDraft(saved);
              onSave(saved);
              setMessage("偏好设置已保存");
            })
          }
        >
          保存偏好
        </Button>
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
      <fieldset className="settings-grid" disabled={!!busy || stopped}>
        <DiagnosticsPanel />
        <StoragePanel />
        <RuntimePanel preferredModel={draft.model} />
        <section className="panel settings-panel">
          <Typography variant="h6">创作默认值</Typography>
          <Typography variant="body2" color="text.secondary">
            创建时使用这里的音轨准备方式，工程内可继续混音和分离。
          </Typography>
          <div className="option-grid">
            <TextField
              select
              label="音轨准备"
              value={draft.default_mode}
              onChange={(event) => update("default_mode", event.target.value)}
            >
              <MenuItem value="all">自动准备伴奏与人声</MenuItem>
              <MenuItem value="none">仅保留原声 · 无本地分离</MenuItem>
            </TextField>
            <TextField
              type="number"
              label="默认升降调（半音）"
              value={draft.default_key}
              slotProps={{ htmlInput: { min: -12, max: 12 } }}
              onChange={(event) =>
                update("default_key", Number(event.target.value))
              }
            />
            <TextField
              select
              label="歌词收集方式"
              value={draft.lyrics_source}
              onChange={(event) => update("lyrics_source", event.target.value)}
            >
              <MenuItem value="online">在线搜索歌词</MenuItem>
              <MenuItem value="transcribe">本地识别并对齐</MenuItem>
              <MenuItem value="import">自行导入歌词</MenuItem>
              <MenuItem value="none">暂不添加歌词</MenuItem>
            </TextField>
            <TextField
              select
              label="歌词语言"
              value={draft.language}
              onChange={(event) => update("language", event.target.value)}
            >
              {[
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
              ].map(([value, label]) => (
                <MenuItem key={value} value={value}>
                  {label}
                </MenuItem>
              ))}
            </TextField>
            <TextField
              select
              label="本地识别模型"
              value={draft.model}
              onChange={(event) => update("model", event.target.value)}
            >
              <MenuItem value="turbo">Turbo · 均衡</MenuItem>
              <MenuItem value="small">Small · 轻量</MenuItem>
              <MenuItem value="large-v3">Large v3 · 精度优先</MenuItem>
            </TextField>
            <TextField select label="演唱者识别" value={draft.singer_mode}
              helperText="本地识别后自动区分男女声；同类多人区分为实验功能。"
              onChange={(event) => update("singer_mode", event.target.value)}>
              <MenuItem value="gender">自动区分男声 / 女声</MenuItem>
              <MenuItem value="voices">区分同类多名演唱者 · 实验</MenuItem>
              <MenuItem value="off">暂不识别</MenuItem>
            </TextField>
          </div>
        </section>
        <section className="panel settings-panel">
          <Typography variant="h6">欢唱与画面</Typography>
          <Typography variant="body2" color="text.secondary">
            预览偏移仅作用于本机播放；导出以工程时间轴为准。
          </Typography>
          <div className="option-grid">
            <TextField
              select
              label="界面主题"
              value={draft.theme}
              onChange={(event) => update("theme", event.target.value)}
            >
              <MenuItem value="dark">暗黑</MenuItem>
              <MenuItem value="light">明亮</MenuItem>
              <MenuItem value="system">跟随系统</MenuItem>
            </TextField>
            <TextField
              type="number"
              label="默认歌词字号"
              value={draft.lyric_font_size}
              slotProps={{ htmlInput: { min: 24, max: 80 } }}
              onChange={(event) =>
                update("lyric_font_size", Number(event.target.value))
              }
            />
            <TextField
              type="color"
              label="歌词高亮颜色"
              value={draft.lyric_color}
              onChange={(event) => update("lyric_color", event.target.value)}
            />
            <TextField
              type="number"
              label="歌词延迟（秒）"
              value={draft.lyric_offset}
              slotProps={{ htmlInput: { min: -10, max: 10, step: 0.05 } }}
              onChange={(event) =>
                update("lyric_offset", Number(event.target.value))
              }
            />
          </div>
          <FormControlLabel
            control={
              <Switch
                checked={draft.show_next_line}
                onChange={(_, checked) => update("show_next_line", checked)}
              />
            }
            label="预告下一行歌词"
          />
          <FormControlLabel
            control={
              <Switch
                checked={draft.auto_play_next}
                onChange={(_, checked) => update("auto_play_next", checked)}
              />
            }
            label="自动播放队列中的下一首"
          />
        </section>
        <section className="panel settings-panel">
          <div className="section-heading">
            <Typography variant="h6">哔哩哔哩账户</Typography>
            <Chip
              size="small"
              color={account.authenticated ? "secondary" : "default"}
              label={account.authenticated ? "已登录" : "未登录"}
            />
          </div>
          <Typography variant="body2" color="text.secondary">
            登录后使用账户可访问的视频清晰度。登录信息保存在工作室主机。
          </Typography>
          {account.authenticated ? (
            <Button
              sx={{ mt: 2 }}
              disabled={!!busy}
              onClick={() =>
                void run("logout", async () => {
                  await api("/account", { method: "DELETE" });
                  setAccount({ authenticated: false });
                })
              }
            >
              退出登录
            </Button>
          ) : (
            <Stack spacing={2} sx={{ mt: 2 }}>
              {qr ? (
                <div className="login-qr">
                  <img src={qr.image} alt="哔哩哔哩登录二维码" />
                  <Typography variant="body2">{qrMessage}</Typography>
                  <Button onClick={() => setQr(undefined)}>关闭二维码</Button>
                </div>
              ) : (
                <>
                  <Typography variant="caption" color="text.secondary">
                    {qrMessage}
                  </Typography>
                  <Button
                    startIcon={<LoginRounded />}
                    variant="outlined"
                    disabled={!!busy}
                    onClick={() =>
                      void run("qr", async () => {
                        setQr(await post("/account/qr"));
                        setQrMessage("使用哔哩哔哩客户端扫码登录");
                      })
                    }
                  >
                    扫码登录
                  </Button>
                </>
              )}
            </Stack>
          )}
        </section>
        <section className="panel settings-panel">
          <Typography variant="h6">手机与平板</Typography>
          <Typography variant="body2" color="text.secondary">
            在同一网络中打开工作室，继续创作、点歌和遥控投屏。
          </Typography>
          {network?.lan && network.connect_url ? (
            <Stack spacing={2} sx={{ mt: 2 }}>
              <Alert severity="info">
                连接链接包含访问凭证，只分享给自己的设备。
              </Alert>
              <Button onClick={() => setShowConnection(!showConnection)}>
                {showConnection ? "隐藏连接链接" : "显示连接链接"}
              </Button>
              {showConnection && (
                <TextField
                  size="small"
                  label="本次设备连接链接"
                  value={network.connect_url}
                  slotProps={{ input: { readOnly: true } }}
                />
              )}
              <Button
                startIcon={<ContentCopyRounded />}
                onClick={() =>
                  void run("copy", async () => {
                    if (!navigator.clipboard) {
                      setShowConnection(true);
                      setMessage("请复制上方连接链接。");
                      return;
                    }
                    await navigator.clipboard.writeText(
                      network.connect_url || "",
                    );
                    setMessage("连接链接已复制");
                  })
                }
              >
                复制连接链接
              </Button>
            </Stack>
          ) : (
            <Alert severity="info" sx={{ mt: 2 }}>
              当前工作室仅供本机访问。使用局域网启动方式后，此处会显示设备连接链接。
            </Alert>
          )}
          <Typography
            variant="caption"
            color="text.secondary"
            sx={{ display: "block", mt: 2 }}
          >
            移动端通过浏览器连接主机完成生成。安装到主屏幕需要浏览器支持及安全连接。
          </Typography>
        </section>
        {lyrics && (
          <section className="panel settings-panel full-width">
            <div className="section-heading">
              <div>
                <Typography variant="h6">在线歌词服务</Typography>
                <Typography variant="body2" color="text.secondary">
                  用于搜索歌词母本；本地识别无需填写。
                </Typography>
              </div>
              <Chip
                size="small"
                icon={
                  selectedProvider.configured ? <CheckRounded /> : undefined
                }
                label={selectedProvider.configured ? "已配置凭证" : "待配置"}
              />
            </div>
            <div className="option-grid">
              <TextField
                select
                label="服务商"
                value={lyrics.provider}
                onChange={(event) =>
                  setLyrics({
                    ...lyrics,
                    provider: event.target.value,
                    search_provider: selectSearchProvider(
                      event.target.value,
                      lyrics.search_provider,
                    ),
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
                label="模型"
                value={selectedProvider.model || ""}
                onChange={(event) => providerField("model", event.target.value)}
              />
              <TextField
                label="API 地址"
                value={selectedProvider.endpoint || ""}
                onChange={(event) =>
                  providerField("endpoint", event.target.value)
                }
              />
              <TextField
                type="password"
                autoComplete="new-password"
                label="API 密钥（留空保留）"
                value={selectedProvider["api-token"] || ""}
                onChange={(event) =>
                  providerField("api-token", event.target.value)
                }
              />
            </div>
            {lyrics.provider === "DeepSeek" && (
              <TextField
                select
                label="DeepSeek 搜索搭档"
                value={selectSearchProvider("DeepSeek", lyrics.search_provider)}
                onChange={(event) =>
                  setLyrics({ ...lyrics, search_provider: event.target.value })
                }
                helperText="DeepSeek 整理检索结果；请同时配置所选搜索服务的模型与密钥。"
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
              variant="outlined"
              disabled={!!busy}
              onClick={() =>
                void run("lyrics", async () => {
                  const saved = await api<LyricsConfig>("/lyrics/config", {
                    method: "PUT",
                    body: JSON.stringify({
                      ...lyrics,
                      search_provider: selectSearchProvider(
                        lyrics.provider,
                        lyrics.search_provider,
                      ),
                    }),
                  });
                  setLyrics(saved);
                  setMessage("歌词服务配置已保存");
                })
              }
            >
              保存歌词服务
            </Button>
          </section>
        )}
        <section className="panel settings-panel full-width">
          <Typography variant="h6">工作室服务</Typography>
          <Typography variant="body2" color="text.secondary">
            停止处理主机上的工作室服务。再次打开启动器即可重新连接。
          </Typography>
          <Button
            variant="outlined"
            color="error"
            startIcon={<PowerSettingsNewRounded />}
            disabled={!!busy || stopped}
            sx={{ mt: 2 }}
            onClick={() => {
              setError("");
              setShutdownOpen(true);
            }}
          >
            {stopped ? "工作室已停止" : "停止工作室"}
          </Button>
        </section>
      </fieldset>
      <Dialog
        open={shutdownOpen}
        onClose={() => !busy && setShutdownOpen(false)}
        fullWidth
        maxWidth="xs"
      >
        <DialogTitle>停止工作室？</DialogTitle>
        <DialogContent>
          <Typography variant="body2">
            正在处理和排队的任务将被取消，所有浏览器和手机将断开连接。未保存的更改会丢失，已保存的资源和偏好会保留。
          </Typography>
          {error && (
            <Alert severity="error" sx={{ mt: 2 }}>
              {error}
            </Alert>
          )}
        </DialogContent>
        <DialogActions>
          <Button disabled={!!busy} onClick={() => setShutdownOpen(false)}>
            继续使用
          </Button>
          <Button
            color="error"
            variant="contained"
            disabled={!!busy}
            onClick={() =>
              void run("shutdown", async () => {
                await post("/shutdown");
                setStopped(true);
                setShutdownOpen(false);
                setQr(undefined);
                setMessage(
                  "工作室已停止。需要继续使用时，请重新打开主机上的启动器。",
                );
              })
            }
          >
            {busy === "shutdown" ? "正在停止…" : "确认停止"}
          </Button>
        </DialogActions>
      </Dialog>
    </div>
  );
}
