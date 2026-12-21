import { useEffect, useRef, useState } from "react";
import {
  Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, IconButton, MenuItem,
  Stack, TextField, Tooltip, Typography,
} from "@mui/material";
import {
  CastConnectedRounded,
  PauseRounded,
  PlayArrowRounded,
  QrCodeScannerRounded,
  StopRounded,
} from "@mui/icons-material";
import { api, ApiError, del, post, put } from "../../api";
import type { CastDevice } from "../../types";
import CastPicker, { type CastLibrary } from "./CastPicker";

type CastState = {
  CurrentTransportState?: string;
  asset_id?: string;
  media_requested: boolean;
  media_http_status?: number;
};

type ScreenTrust = { device_id: string; address: string };

type CastNotice = { severity: "info" | "warning" | "success"; text: string };

export function castVideo(device: CastDevice, assetId: string) {
  return post("/cast", { device_id: device.id, asset_id: assetId });
}

export function watchCast(deviceId: string, update: (notice: CastNotice) => void) {
  const controller = new AbortController();
  let failures = 0;
  let waitingSince: number | undefined;
  let timer: ReturnType<typeof setTimeout>;

  const check = async () => {
    let delay = 10_000;
    try {
      const state = await api<CastState>("/cast/control", {
        method: "POST",
        body: JSON.stringify({ device_id: deviceId, action: "state" }),
        signal: AbortSignal.any([controller.signal, AbortSignal.timeout(8000)]),
      });
      if (controller.signal.aborted) return;
      failures = 0;
      const transport = state.CurrentTransportState?.trim().toUpperCase();
      if (!state.asset_id) {
        waitingSince = undefined;
        update({ severity: "info", text: "大屏已连接 · 本机暂无投屏记录。" });
      } else if (transport === "PAUSED_PLAYBACK") {
        waitingSince = undefined;
        update({ severity: "info", text: "接收端报告暂停，当前画面以大屏为准。" });
      } else if (transport === "STOPPED" || transport === "NO_MEDIA_PRESENT") {
        waitingSince = undefined;
        update({ severity: "info", text: "接收端已停止。" });
      } else if (state.media_requested) {
        waitingSince = undefined;
        update({ severity: "success", text: "大屏已读取本机最近发送的成片，播放情况以现场为准。" });
      } else if (state.media_http_status) {
        update({ severity: "warning", text: `本次成片读取失败（HTTP ${state.media_http_status}）。` });
      } else {
        waitingSince ??= Date.now();
        if (Date.now() - waitingSince < 15_000) {
          delay = 2500;
          update({ severity: "info", text: "正在等待大屏读取本次成片…" });
        } else {
          update({ severity: "warning", text: "大屏尚未读取本次成片，请核对接收设备和回连网络。" });
        }
      }
    } catch (cause) {
      if (controller.signal.aborted) return;
      if (cause instanceof ApiError && (cause.status === 401 || cause.status === 403 ||
          /Renderer is unavailable|Renderer rejected|unauthorized/i.test(cause.message))) {
        update({ severity: "warning", text: "设备不可用或授权失效，已暂停自动维护。请重新选择设备或扫码连接。" });
        return;
      }
      if (++failures >= 3) {
        update({ severity: "warning", text: "连续 3 次未收到响应。请检查网络，点击「检查投屏状态」恢复自动维护。" });
        return;
      }
      delay = 3000;
      update({ severity: "warning", text: "大屏暂未响应，3 秒后自动重试…" });
    }
    timer = setTimeout(check, delay);
  };

  timer = setTimeout(check, 0);
  return () => {
    clearTimeout(timer);
    controller.abort();
  };
}

export default function CastPanel({ enabled = true, ...props }: CastLibrary & { enabled?: boolean }) {
  const [devices, setDevices] = useState<CastDevice[]>([]);
  const [selected, setSelected] = useState("");
  const [trusted, setTrusted] = useState<ScreenTrust | null>(null);
  const candidate = devices.find((item) => item.id === selected);
  const receiver = enabled && trusted && candidate?.id === trusted.device_id && candidate.address === trusted.address ? candidate : undefined;
  const [busy, setBusy] = useState("");
  const [link, setLink] = useState("");
  const [room, setRoom] = useState<{ name: string; address: string }>();
  const imageInput = useRef<HTMLInputElement>(null);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  const [pending, setPending] = useState<{ device: CastDevice; assetId: string; title: string }>();
  const [notice, setNotice] = useState<CastNotice>();
  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    if (props.open === false) {
      setPending(undefined);
      return;
    }
    if (!enabled) return;
    const controller = new AbortController();
    api<ScreenTrust | null>("/cast/trust", { signal: controller.signal })
      .then((value) => { if (!controller.signal.aborted) setTrusted(value); })
      .catch(() => {});
    return () => controller.abort();
  }, [enabled, props.open]);

  useEffect(() => {
    setNotice(undefined);
    if (receiver && !busy) return watchCast(receiver.id, setNotice);
  }, [receiver, busy, refresh]);

  const run = async (label: string, fn: () => Promise<unknown>) => {
    setBusy(label);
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

  const problem = error && <Alert severity="error">{error}</Alert>;
  return (
    <section>
      {enabled ? (
        <details className="cast-pairing" open={!receiver}>
          <summary>
            {receiver ? `${receiver.name} · ${receiver.address} · 管理设备` : "连接大屏"}
          </summary>
          <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
            主机连接包厢 Wi-Fi 后，上传大屏投屏码或粘贴链接。普通 DLNA 设备可直接搜索。
          </Typography>
          <div className="cast-devices">
            <details>
              <summary>包厢二维码连接指引</summary>
              <Typography component="div" variant="body2" color="text.secondary" sx={{ mt: 1 }}>
                <ol style={{ paddingLeft: 20, margin: 0 }}>
                  <li>将运行 tiny-ktv 的主机接入包厢 Wi-Fi，并以局域网模式启动。</li>
                  <li>在包厢屏幕选择“大屏投屏”，上传当前二维码的截图或照片，也可粘贴扫码链接。</li>
                  <li>连接包厢后核对大屏 IP，点击“信任此大屏”再投屏。</li>
                </ol>
                <p style={{ marginBottom: 0 }}>
                  支持纯 K / 海豚星空二维码认证。手机浏览器可从相册选择图片，认证和视频发送由 tiny-ktv 主机完成。
                  断开连接后，请使用包厢新显示的二维码重新连接。普通 DLNA 大屏可直接搜索设备。
                </p>
              </Typography>
            </details>
            <Button
              variant="outlined"
              startIcon={<QrCodeScannerRounded />}
              disabled={!!busy}
              onClick={() => imageInput.current?.click()}
            >
              {busy === "正在识别…" ? busy : "上传二维码图片"}
            </Button>
            <input
              ref={imageInput}
              type="file"
              accept="image/png,image/jpeg,image/webp,.png,.jpg,.jpeg,.webp"
              aria-label="选择包厢二维码图片"
              hidden
              disabled={!!busy}
              onChange={(event) => {
                const file = event.target.files?.[0];
                event.target.value = "";
                if (!file) return;
                void run("正在识别…", async () => {
                  setRoom(undefined);
                  setLink("");
                  if (file.size > 10 * 1024 * 1024) throw new Error("二维码图片最多 10 MB");
                  const result = await api<{ text: string; name: string; address: string }>("/cast/qr", {
                    method: "POST",
                    headers: { "Content-Type": "application/octet-stream" },
                    body: file,
                  });
                  setLink(result.text);
                  setRoom({ name: result.name, address: result.address });
                  setMessage("二维码已识别，请核对包厢后连接。");
                });
              }}
            />
            <TextField
              label="二维码链接"
              placeholder="粘贴纯 K / 海豚星空投屏链接"
              size="small"
              multiline
              maxRows={3}
              value={link}
              disabled={!!busy}
              helperText="支持 PNG、JPEG、WebP 图片（最多 10 MB），或直接粘贴扫码链接。"
              slotProps={{ htmlInput: { maxLength: 4096, autoCapitalize: "none", autoCorrect: "off", spellCheck: false } }}
              onChange={(event) => {
                setLink(event.target.value);
                setRoom(undefined);
              }}
            />
            {room && (
              <Alert severity="info">
                识别到 {room.name} · {room.address}
              </Alert>
            )}
            <Button
              variant="contained"
              disabled={!!busy || !link.trim()}
              onClick={() =>
                void run("正在连接…", async () => {
                  const device = await post<CastDevice>("/cast/connect", { text: link });
                  setDevices((current) => [...current.filter((entry) => entry.id !== device.id), device]);
                  setSelected(device.id);
                  setLink("");
                  setRoom(undefined);
                  setMessage(`已连接 ${device.name}，请核对大屏 IP。`);
                })
              }
            >
              {busy === "正在连接…" ? busy : "连接包厢"}
            </Button>
            <Button
              variant="outlined"
              disabled={!!busy}
              onClick={() =>
                void run("正在发现…", async () => {
                  const result = await api<{ devices: CastDevice[] }>("/cast/devices");
                  setDevices(result.devices);
                  setSelected("");
                  setMessage(
                    result.devices.length
                      ? `发现 ${result.devices.length} 台设备，请选择当前包厢或大屏。`
                      : "未发现 DLNA 设备。包厢扫码投屏请先上传二维码并连接；普通大屏请确认主机和接收端在同一投屏网络，且已开启 DLNA。网络隔离、防火墙或 VPN 也可能影响发现。",
                  );
                })
              }
            >
              {busy === "正在发现…" ? busy : "发现投屏设备"}
            </Button>
            {devices.length > 0 && (
              <TextField
                select
                size="small"
                label="接收设备"
                value={selected}
                disabled={!!busy}
                helperText="信任并选中后每 10 秒检查状态，收起面板后继续。"
                onChange={(event) => {
                  setSelected(event.target.value);
                  setMessage("");
                  setError("");
                }}
              >
                <MenuItem value="">取消选择并停止维护</MenuItem>
                {devices.map((device) => (
                  <MenuItem key={device.id} value={device.id}>
                    {device.name}
                    {device.address ? ` · ${device.address}` : ""}
                  </MenuItem>
                ))}
              </TextField>
            )}
            <Alert severity={receiver ? "success" : "info"}>
              {trusted ? `当前可信大屏 IP：${trusted.address}` : "尚未信任大屏。请扫码连接或发现设备后核对 IP。"}
              {trusted && candidate && !receiver && " 切换后，旧大屏的取流链接将失效。"}
            </Alert>
            {candidate?.address && !receiver && (
              <Button
                variant="contained"
                disabled={!!busy}
                onClick={() => void run("正在确认…", async () => {
                  setTrusted(await put<ScreenTrust>("/cast/trust", { device_id: candidate.id, address: candidate.address }));
                })}
              >
                {trusted ? "切换可信大屏" : "信任此大屏"} · {candidate.address}
              </Button>
            )}
            {trusted && (
              <Button
                disabled={!!busy}
                onClick={() => void run("正在取消信任…", async () => {
                  await del("/cast/trust");
                  setTrusted(null);
                })}
              >
                取消信任
              </Button>
            )}
          </div>
        </details>
      ) : (
        <Alert severity="info">大屏投屏需要可供大屏访问的局域网地址。请在主机启用局域网启动后重启服务。</Alert>
      )}
      <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
        大屏独立播放所选成片。如需跟随本机切歌，请使用「第二屏 / OBS」。
      </Typography>
      <Dialog open={!!pending && props.open !== false} onClose={() => setPending(undefined)} maxWidth="xs" fullWidth>
        <DialogTitle>确认投屏</DialogTitle>
        <DialogContent>
          <Stack spacing={1} sx={{ overflowWrap: "anywhere" }}>
            <Typography variant="body2" color="text.secondary">
              {pending?.device.name} · {pending?.device.address}
            </Typography>
            <Typography variant="subtitle1">{pending?.title}</Typography>
            <Typography variant="body2">确认后立即在大屏播放所选成片，替换当前内容。</Typography>
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button autoFocus onClick={() => setPending(undefined)}>取消</Button>
          <Button variant="contained" startIcon={<CastConnectedRounded />}
            disabled={!!busy || !pending || pending.device !== receiver}
            onClick={() => {
              if (!pending || busy || pending.device !== receiver) return;
              setPending(undefined);
              void run("正在投屏…", () => castVideo(pending.device, pending.assetId));
            }}>
            立即投屏
          </Button>
        </DialogActions>
      </Dialog>
      <Stack spacing={1.5} sx={{ mt: 1 }}>
        {receiver && (
          <Stack direction="row" sx={{ alignItems: "center", flexWrap: "wrap", gap: 1 }}>
            {[
              ["play", "播放", <PlayArrowRounded />],
              ["pause", "暂停", <PauseRounded />],
              ["stop", "停止", <StopRounded />],
            ].map(([action, label, icon]) => (
              <Tooltip title={String(label)} key={String(action)}>
                <span>
                  <IconButton
                    aria-label={`投屏${label}`}
                    disabled={!!busy}
                    onClick={() =>
                      void run("正在遥控…", async () => {
                        await post("/cast/control", { device_id: selected, action, manual_stop: action === "stop" });
                        setMessage(`已发送${label}指令`);
                      })
                    }
                  >
                    {icon}
                  </IconButton>
                </span>
              </Tooltip>
            ))}
            <Button
              size="small"
              disabled={!!busy}
              onClick={() => {
                setError("");
                setMessage("");
                setRefresh((value) => value + 1);
              }}
            >
              检查投屏状态
            </Button>
          </Stack>
        )}
        {busy === "正在投屏…" && <Alert severity="info">正在发送所选成片…</Alert>}
        {problem}
        {message && <Alert severity="info">{message}</Alert>}
        {!error && !busy && notice && <Alert severity={notice.severity}>{notice.text}</Alert>}
      </Stack>
      <CastPicker
        key={props.asset?.id}
        {...props}
        busy={!!busy}
        connected={!!receiver}
        onCast={(assetId, title) => receiver && setPending({ device: receiver, assetId, title })}
      />
    </section>
  );
}
