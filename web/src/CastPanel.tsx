import { useState } from "react";
import { Alert, Button, Chip, IconButton, MenuItem, Stack, TextField, Tooltip, Typography } from "@mui/material";
import { CastConnectedRounded, CastRounded, PlayArrowRounded, PauseRounded, StopRounded } from "@mui/icons-material";
import { api, post } from "./api";
import type { Asset, CastDevice } from "./types";

export default function CastPanel({ asset }: { asset?: Asset }) {
  const [devices, setDevices] = useState<CastDevice[]>([]);
  const [selected, setSelected] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      await fn();
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="panel cast-panel">
      <div className="section-heading">
        <div className="heading-icon">
          <CastConnectedRounded color="secondary" />
          <Typography variant="h6">连接大屏</Typography>
        </div>
        <Chip size="small" variant="outlined" label="DLNA" />
      </div>
      <Typography variant="body2" color="text.secondary">
        由运行 BiliKTV 的电脑搜索同一局域网中的 DLNA 设备，播放已导出的 MP4。
      </Typography>
      <Stack spacing={1.5} sx={{ mt: 2 }}>
        <details>
          <summary>KTV 扫码投屏连接指引</summary>
          <Typography component="div" variant="body2" color="text.secondary" sx={{ mt: 1 }}>
            <ol style={{ paddingLeft: 20, margin: 0 }}>
              <li>按包厢屏幕提示，在指定手机应用中扫码并完成连接。</li>
              <li>让运行 BiliKTV 的电脑也接入包厢允许的投屏网络，再搜索设备。</li>
              <li>核对设备名称与包厢后，选择设备并投屏成片。</li>
            </ol>
            <p style={{ marginBottom: 0 }}>
              包厢须开放标准 DLNA 接收。仅手机连上 Wi-Fi，无法让异地电脑发现设备。
              若包厢要求专用应用或投屏码，可下载成片后按该应用支持的方式投屏。
              扫码连接是否兼容本面板，需在具体门店验证。
            </p>
          </Typography>
        </details>
        <Button
          variant="outlined"
          disabled={busy}
          onClick={() =>
            void run(async () => {
              setDevices([]);
              setSelected("");
              const result = await api<{ devices: CastDevice[] }>(
                "/cast/devices",
              );
              setDevices(result.devices);
              setMessage(
                result.devices.length
                  ? `发现 ${result.devices.length} 台设备，请选择当前包厢或大屏。`
                  : "未发现 DLNA 设备。请确认电脑和接收端在同一投屏网络，接收端已开启 DLNA；访客网络隔离、防火墙或 VPN 也可能影响发现。",
              );
            })
          }
        >
          {busy ? "正在处理…" : "发现投屏设备"}
        </Button>
        {devices.length > 0 && (
          <TextField
            select
            size="small"
            label="接收设备"
            value={selected}
            helperText="请核对包厢或大屏名称后再投屏。"
            onChange={(event) => setSelected(event.target.value)}
          >
            {devices.map((device) => (
              <MenuItem key={device.id} value={device.id}>
                {device.name}{device.address ? ` · ${device.address}` : ""}
              </MenuItem>
            ))}
          </TextField>
        )}
        <Button
          variant="contained"
          startIcon={<CastRounded />}
          disabled={busy || !selected || !asset || asset.kind !== "video"}
          onClick={() =>
            void run(async () => {
              await post("/cast", { asset_id: asset!.id, device_id: selected });
              setMessage("播放请求已发送，可使用下方按钮遥控。");
            })
          }
        >
          {asset?.kind === "project" ? "导出成片后即可投屏" : "投屏当前歌曲"}
        </Button>
        {selected && (
          <Stack direction="row" spacing={2} sx={{ justifyContent: "center" }}>
            {[
              ["play", "播放", <PlayArrowRounded />],
              ["pause", "暂停", <PauseRounded />],
              ["stop", "停止", <StopRounded />],
            ].map(([action, label, icon]) => (
              <Tooltip title={String(label)} key={String(action)}>
                <span>
                  <IconButton
                    aria-label={`投屏${label}`}
                    disabled={busy}
                    onClick={() =>
                      void run(async () => {
                        await post("/cast/control", {
                          device_id: selected,
                          action,
                        });
                        setMessage(`已发送${label}指令`);
                      })
                    }
                  >
                    {icon}
                  </IconButton>
                </span>
              </Tooltip>
            ))}
          </Stack>
        )}
        {error && <Alert severity="error">{error}</Alert>}
        {message && <Alert severity="info">{message}</Alert>}
      </Stack>
    </section>
  );
}
