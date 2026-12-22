import { useEffect, useState } from "react";
import {
  Alert,
  Autocomplete,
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
import { needsSearchPartner } from "../../lyricSearch";
import {
  LANGUAGE_OPTIONS,
  type LanguageCode,
  type Settings as Preferences,
  type SourceProviderInfo,
  type StudioCapabilities,
} from "../../types";
import { rememberLyricsSource } from "../../preferences";
import type { EditActions } from "../../workspace";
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
  presets: Record<string, { models: string[]; endpoint: string; protocol: string }>;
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
        先查看容量与未引用文件。清理会移动到恢复目录；完整歌曲备份可在歌曲工作台选择「导出 → 完整工程备份」打包 ZIP。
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

function UpdateSection({ version, stopped }: { version: string; stopped: boolean }) {
  const [result, setResult] = useState<{ latest: string; newer: boolean; release_url: string; installer_url: string | null }>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const check = async () => {
    setBusy(true);
    setError("");
    setResult(undefined);
    try {
      setResult(await post<NonNullable<typeof result>>("/maintenance/check-update"));
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="panel settings-panel">
      <Typography variant="h6">工作室更新</Typography>
      <Typography variant="body2" color="text.secondary" sx={{ my: 1 }}>
        当前版本 v{version} · 点击检查时从 GitHub 获取最新正式版。
      </Typography>
      <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap" }}>
        <Button size="small" variant="outlined" disabled={busy || stopped} onClick={() => void check()}>
          {busy ? "正在检查…" : "检查更新"}
        </Button>
        {result?.installer_url && (
          <Button size="small" variant="contained" href={result.installer_url} target="_blank" rel="noopener noreferrer">
            下载 v{result.latest} 安装包
          </Button>
        )}
        {result && (
          <Button size="small" href={result.release_url} target="_blank" rel="noopener noreferrer">查看更新说明</Button>
        )}
      </Stack>
      {error && <Alert severity="warning" sx={{ mt: 1 }}>{error}</Alert>}
      {result && (
        <Alert role="status" severity={result.newer ? "info" : "success"} sx={{ mt: 1 }}>
          {result.installer_url
            ? "等任务完成后，点击下方「停止 tiny-ktv 服务」。核对发布页的校验和后，打开安装包升级。"
            : result.newer
              ? `发现 v${result.latest}，暂未找到对应的 Windows 安装包。请查看更新说明。`
              : "当前没有更新的正式版。"}
        </Alert>
      )}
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

export function LyricsSettingsDialog({ onClose, onSaved }: { onClose: () => void; onSaved: () => void }) {
  const [lyrics, setLyrics] = useState<LyricsConfig>();
  const [edits, setEdits] = useState<Record<string, ProviderConfig>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    api<LyricsConfig>("/lyrics/config?include_presets=true").then(setLyrics).catch((cause) => setError((cause as Error).message));
  }, []);

  const providers = { ...lyrics?.providers, ...edits };
  const selectedProvider = lyrics ? providers[lyrics.provider] : {};
  const preset = lyrics?.presets[lyrics.provider];
  const needsPartner = lyrics?.provider === "DeepSeek" && needsSearchPartner(selectedProvider.model, selectedProvider.endpoint);
  const invalidSearch = needsPartner && lyrics.search_provider === "DeepSeek";
  const updateProvider = (patch: ProviderConfig) => {
    if (!lyrics) return;
    setEdits({ ...edits, [lyrics.provider]: { ...selectedProvider, ...patch } });
  };

  const removals = Object.keys(edits).filter(name => edits[name].clear_token);
  const save = async () => {
    if (!lyrics || busy) return;
    setBusy(true);
    setError("");
    try {
      await put("/lyrics/config", {
        provider: lyrics.provider,
        search_provider: lyrics.search_provider,
        providers: edits,
      });
      onSaved();
    } catch (cause) {
      setError((cause as Error).message);
      setBusy(false);
    }
  };

  return (
    <Dialog open onClose={() => !busy && onClose()} fullWidth maxWidth="sm">
      <DialogTitle>配置联网搜词</DialogTitle>
      <DialogContent dividers>
        {error && <Alert severity="error">{error}</Alert>}
        {!lyrics && !error && <CircularProgress size={22} />}
        {lyrics && preset && (
          <fieldset disabled={busy} className="settings-panel" style={{ padding: 0, minWidth: 0 }}>
            <Typography variant="body2" color="text.secondary">
              先查公开词库，未找到时再使用所选服务。切换服务可分别管理配置。
            </Typography>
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
                    search_provider: event.target.value,
                  })
                }
              >
                {Object.keys(providers).map((name) => (
                  <MenuItem key={name} value={name}>
                    {name}{providers[name]?.clear_token ? " · 待移除" : providers[name]?.configured ? " · 已配置" : ""}
                  </MenuItem>
                ))}
              </TextField>
              <Autocomplete
                key={lyrics.provider}
                freeSolo
                openOnFocus
                selectOnFocus
                forcePopupIcon
                openText="展开推荐模型"
                closeText="收起推荐模型"
                clearText="清空模型"
                size="small"
                disabled={busy}
                options={preset.models}
                filterOptions={(models) => models}
                value={selectedProvider.model || null}
                inputValue={selectedProvider.model || ""}
                onInputChange={(_, model) => updateProvider({ model })}
                renderInput={(params) => <TextField {...params} label="模型名称" helperText="选择推荐模型，或直接输入自定义模型 ID" />}
              />
              <TextField
                size="small"
                sx={{ gridColumn: "1 / -1" }}
                label="服务地址（HTTPS）"
                helperText={preset.protocol + "。更换主机后需重新填写密钥。"}
                value={selectedProvider.endpoint || ""}
                onChange={(event) => updateProvider({ endpoint: event.target.value })}
              />
              <TextField
                size="small"
                type="password"
                autoComplete="new-password"
                label={selectedProvider.configured ? "新密钥（留空保留原值）" : "API Key"}
                disabled={!!selectedProvider.clear_token || busy}
                value={selectedProvider["api-token"] || ""}
                onChange={(event) => updateProvider({ "api-token": event.target.value })}
              />
              <Button
                disabled={busy || (selectedProvider.model === preset.models[0] && selectedProvider.endpoint === preset.endpoint)}
                onClick={() => updateProvider({
                  model: preset.models[0],
                  endpoint: preset.endpoint,
                  "api-token": selectedProvider.endpoint === preset.endpoint ? selectedProvider["api-token"] : "",
                })}
              >
                恢复推荐模型和地址
              </Button>
            </div>

            {selectedProvider.configured && (
              <FormControlLabel
                control={<Checkbox
                  checked={!!selectedProvider.clear_token}
                  disabled={busy || !!selectedProvider["api-token"]}
                  onChange={(_, checked) => updateProvider({ clear_token: checked })}
                />}
                label={`保存时移除 ${lyrics.provider} 的已存密钥`}
              />
            )}

            {lyrics.provider === "DeepSeek" && (
              <TextField
                select
                size="small"
                label="联网检索服务"
                value={lyrics.search_provider}
                error={invalidSearch}
                onChange={(event) => setLyrics({ ...lyrics, search_provider: event.target.value })}
                helperText={needsPartner ? "V4 Pro 直接联网请使用 Responses 地址，或选择其他检索服务。" : "选择其他服务时，由 DeepSeek 整理歌词，两个服务都需要密钥。"}
                fullWidth
                sx={{ mt: 2 }}
              >
                {Object.keys(providers).map((name) => (
                  <MenuItem key={name} value={name} disabled={needsPartner && name === "DeepSeek"}>
                    {name === "DeepSeek" ? "DeepSeek · 直接联网" : name}{providers[name]?.clear_token ? " · 待移除" : providers[name]?.configured ? " · 已配置" : ""}
                  </MenuItem>
                ))}
              </TextField>
            )}
            {removals.length > 0 && <Alert severity="warning" sx={{ mt: 2 }}>将移除 {removals.join("、")} 的密钥，重新使用时需再次填写。</Alert>}
          </fieldset>
        )}
      </DialogContent>
      <DialogActions>
        <Button disabled={busy} onClick={onClose}>取消</Button>
        <Button variant="contained" color={removals.length ? "error" : "primary"} disabled={!lyrics || busy || invalidSearch || !selectedProvider.model?.trim() || !selectedProvider.endpoint?.trim()} onClick={save}>
          {busy ? "正在保存…" : removals.length ? "保存并移除密钥" : "保存搜词配置"}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

// #region Main Settings View
export default function SettingsView({
  settings,
  capabilities,
  onSave,
  onOpenLyrics,
  onDirty,
  onActions,
}: {
  settings: Preferences;
  onOpenLyrics: () => void;
  onDirty: (dirty: boolean) => void;
  onActions: (actions: EditActions) => void;
  capabilities?: StudioCapabilities;
  onSave: (settings: Preferences) => void;
}) {
  const [tab, setTab] = useState<"models" | "accounts" | "preferences" | "system">("preferences");
  const [changes, setChanges] = useState<Partial<Preferences>>({});
  const draft = { ...settings, ...changes };
  const dirty = (Object.keys(changes) as (keyof Preferences)[]).some(key => changes[key] !== settings[key]);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [shutdownOpen, setShutdownOpen] = useState(false);
  const [stopped, setStopped] = useState(false);
  const [network, setNetwork] = useState<{
    lan: boolean;
    lan_on_start: boolean;
    local: boolean;
    windows_version?: string | null;
    public_url: string | null;
    connect_url?: string;
  }>();
  const [showConnection, setShowConnection] = useState(false);

  const authProviders = (capabilities?.sources || []).filter((item) => item.auth?.kind === "qr");

  const update = <K extends keyof Preferences>(key: K, value: Preferences[K]) => {
    setChanges((prev) => ({ ...prev, [key]: value }));
    setMessage("");
  };

  const savePreferences = async () => {
    if (busy || stopped) throw new Error("当前无法保存，请稍后重试。");
    const saved = await put<Preferences>("/settings", draft);
    if (saved.lyrics_source !== settings.lyrics_source) rememberLyricsSource(saved.lyrics_source);
    setChanges({});
    onSave(saved);
    setMessage("偏好设置已保存");
  };

  useEffect(() => {
    onDirty(dirty);
    onActions({ save: savePreferences, discard: () => setChanges({}), isSaving: () => busy === "settings" });
  });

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
    if (tab !== "system") return;
    api<NonNullable<typeof network>>("/network")
      .then(setNetwork)
      .catch((cause) => setError((cause as Error).message));
    return () => setShowConnection(false);
  }, [tab]);

  return (
    <div className="settings-page page-enter">
      <div className="section-heading">
        <div>
          <Typography variant="h4">设置</Typography>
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
        aria-label="设置分类"
        className="settings-tabs"
        onChange={(_, next) => setTab(next)}
        variant="scrollable"
        scrollButtons="auto"
        sx={{ mb: 3, borderBottom: 1, borderColor: "divider" }}
      >
        <Tab value="preferences" icon={<TuneRounded fontSize="small" />} iconPosition="start" label={dirty ? "使用偏好 *" : "使用偏好"} aria-label={dirty ? "使用偏好，未保存" : "使用偏好"} />
        <Tab value="accounts" icon={<VpnKeyOutlined fontSize="small" />} iconPosition="start" label="账号与搜词" />
        <Tab value="models" icon={<MemoryRounded fontSize="small" />} iconPosition="start" label="本地模型" />
        <Tab value="system" icon={<StorageRounded fontSize="small" />} iconPosition="start" label="网络与维护" />
      </Tabs>

      {tab === "models" && <RuntimePanel preferredModel={draft.model} />}

      {tab === "accounts" && (
        <Stack spacing={3}>
          <section className="panel settings-panel">
            <div className="section-heading">
              <Typography variant="h6">联网搜词</Typography>
              <Chip size="small" color={capabilities?.online_lyrics ? "success" : "default"}
                label={capabilities?.online_lyrics ? "公开词库 + 模型检索" : "公开词库"} />
            </div>
            <Typography variant="body2" color="text.secondary">
              萌娘百科和 LRCLIB 可直接搜索。添加模型服务后，公开词库未命中时会继续检索。
            </Typography>
            <Button variant="outlined" disabled={stopped} onClick={onOpenLyrics} sx={{ mt: 2 }}>管理搜词服务</Button>
          </section>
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

        </Stack>
      )}

      {tab === "preferences" && (
        <fieldset disabled={busy === "settings" || stopped}>
          <Stack spacing={2}>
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
                  onChange={(e) => update("theme", e.target.value as Preferences["theme"])}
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
            </section>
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
                  value={draft.default_mode === "none" ? "none" : "all"}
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
                  <MenuItem value="online">联网搜词（优先公开词库）</MenuItem>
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

            <Stack direction="row" className={dirty ? "preferences-actions" : undefined} sx={{ gap: 1, alignItems: "center", justifyContent: "end" }}>
              <Button disabled={!!busy || !dirty || stopped} onClick={() => { setChanges({}); setError(""); }}>
                撤销更改
              </Button>
              <Button variant="contained" startIcon={<SaveOutlined />} disabled={!!busy || !dirty || stopped}
                onClick={() => void run("settings", savePreferences)}>
                {busy === "settings" ? "正在保存…" : "保存偏好"}
              </Button>
            </Stack>
          </Stack>
        </fieldset>
      )}

      {tab === "system" && (
        <Stack spacing={3}>
          <section className="panel settings-panel">
            <Typography variant="h6">局域网多设备管理链接</Typography>
            <Typography variant="body2" color="text.secondary">
              如果希望用自己的平板或手机打开完整工作室界面（而不仅是来宾点歌台），可使用下方带令牌的连接地址。
            </Typography>
            {network?.local && (
              <FormControlLabel
                label="双击启动时启用局域网（自动选择本机 IP）"
                control={<Switch
                  checked={network.lan_on_start}
                  disabled={!!busy}
                  onChange={(_, enabled) => void run("startup", async () => {
                    const saved = await put<{ lan_on_start: boolean }>("/network/startup", enabled);
                    setNetwork({ ...network, ...saved });
                    setMessage("启动模式已保存，下次启动生效。");
                  })}
                />}
              />
            )}
            {!network ? <Typography sx={{ mt: 2 }}>{error ? "暂时无法读取网络状态" : "读取网络状态…"}</Typography> : network.lan && network.connect_url ? (
              <Stack spacing={1.5} sx={{ mt: 2 }}>
                <Alert severity="warning">
                  此链接包含完整管理权限，请仅发给自己的设备；朋友点歌请使用欢唱房的「设备与邀请 → 扫码点歌」。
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
                当前为单机模式。请在本机启用局域网启动，连接 Wi-Fi 后重启服务。
              </Alert>
            )}
          </section>

          <StorageSection />
          <DiagnosticsSection />
          {network?.local && network.windows_version && <UpdateSection version={network.windows_version} stopped={stopped} />}

          <section className="panel settings-panel">
            <Typography variant="h6">关闭后台服务</Typography>
            <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
              安全停止本机正在运行的 tiny-ktv 服务进程。下次打开工作室即可恢复。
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
