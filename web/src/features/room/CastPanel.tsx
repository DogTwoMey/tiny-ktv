import { useRef, useState } from "react";
import { Alert, Button, Chip, IconButton, MenuItem, Stack, TextField, Tooltip, Typography } from "@mui/material";
import {
  CastConnectedRounded,
  CastRounded,
  PauseRounded,
  PlayArrowRounded,
  QrCodeScannerRounded,
  StopRounded,
} from "@mui/icons-material";
import { api, post } from "../../api";
import type { Asset, CastDevice } from "../../types";

export default function CastPanel({ asset, assets = [] }: { asset?: Asset; assets?: Asset[] }) {
  const [choice, setChoice] = useState<{ sourceId?: string; videoId: string }>();
  const videos = (asset?.kind === "video" && !assets.some((item) => item.id === asset.id) ? [...assets, asset] : assets)
    .filter((item) => item.kind === "video" && !item.readiness?.includes("媒体不可用"))
    .sort((a, b) => b.created_at - a.created_at);
  const preferred =
    videos.find((item) => item.id === asset?.id) ||
    (asset?.kind === "project" ? videos.find((item) => item.source_asset_id === asset.id) : undefined);
  const video =
    videos.find((item) => item.id === (choice?.sourceId === asset?.id ? choice?.videoId : undefined)) || preferred;
  const [devices, setDevices] = useState<CastDevice[]>([]);
  const [selected, setSelected] = useState("");
  const [busy, setBusy] = useState("");
  const [link, setLink] = useState("");
  const [room, setRoom] = useState<{ name: string; address: string }>();
  const imageInput = useRef<HTMLInputElement>(null);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  const checkPlayback = async () => {
    setMessage("");
    const state = await post<{ media_requested: boolean; media_http_status?: number; asset_id?: string }>(
      "/cast/control",
      { device_id: selected, action: "state" },
    );
    if (state.media_requested) {
      setMessage("大屏已开始读取视频，请确认画面和声音。可使用下方按钮遥控。");
    } else if (!state.asset_id) {
      setError("尚未发送成片，请选择 MP4 后投屏。");
    } else {
      setError(
        state.media_http_status
          ? `大屏读取视频失败（HTTP ${state.media_http_status}），请重新投屏。`
          : "大屏尚未读取视频。请检查主机入站防火墙和包厢网络是否允许大屏回连，再重新投屏。",
      );
    }
  };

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
        将运行 tiny-ktv 的笔记本接入包厢 Wi-Fi，通过包厢二维码连接，播放已导出的 MP4。
      </Typography>
      <Stack spacing={1.5} sx={{ mt: 2 }}>
        <details>
          <summary>包厢二维码连接指引</summary>
          <Typography component="div" variant="body2" color="text.secondary" sx={{ mt: 1 }}>
            <ol style={{ paddingLeft: 20, margin: 0 }}>
              <li>将运行 tiny-ktv 的主机接入包厢 Wi-Fi，并以局域网模式启动。</li>
              <li>在包厢屏幕选择“大屏投屏”，上传当前二维码的截图或照片，也可粘贴扫码链接。</li>
              <li>核对包厢信息，点击“连接包厢”，再投屏已导出的成片。</li>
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
              setMessage(`已连接 ${device.name}，可投屏已导出的成片。`);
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
              setDevices([]);
              setSelected("");
              const result = await api<{ devices: CastDevice[] }>("/cast/devices");
              setDevices(result.devices);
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
            helperText="请核对包厢或大屏名称后再投屏。"
            onChange={(event) => setSelected(event.target.value)}
          >
            {devices.map((device) => (
              <MenuItem key={device.id} value={device.id}>
                {device.name}
                {device.address ? ` · ${device.address}` : ""}
              </MenuItem>
            ))}
          </TextField>
        )}
        <TextField
          select
          size="small"
          label="投屏成片"
          value={video?.id || ""}
          disabled={!!busy || !videos.length}
          slotProps={{ select: { native: true }, htmlInput: { name: "cast_video" } }}
          helperText={
            videos.length ? "默认选中当前歌曲关联的最新 MP4，也可选择其他成片。" : "暂无可用 MP4，请先导出或导入成片。"
          }
          onChange={(event) => setChoice({ sourceId: asset?.id, videoId: event.target.value })}
        >
          <option value="" disabled>
            请选择 MP4 成片
          </option>
          {videos.map((item) => (
            <option key={item.id} value={item.id}>
              {item.title} · {new Date(item.created_at * 1000).toLocaleString("zh-CN")}
            </option>
          ))}
        </TextField>
        <Button
          variant="contained"
          startIcon={<CastRounded />}
          disabled={!!busy || !selected || !video}
          onClick={() =>
            void run("正在投屏…", async () => {
              await post("/cast", { asset_id: video!.id, device_id: selected });
              setMessage("播放指令已发送，正在等待大屏读取视频…");
              await new Promise((resolve) => setTimeout(resolve, 3000));
              await checkPlayback();
            })
          }
        >
          投屏所选成片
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
                    disabled={!!busy}
                    onClick={() =>
                      void run("正在遥控…", async () => {
                        await post("/cast/control", { device_id: selected, action });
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
        {selected && (
          <Button variant="outlined" disabled={!!busy} onClick={() => void run("正在检查…", checkPlayback)}>
            检查投屏状态
          </Button>
        )}
        {error && <Alert severity="error">{error}</Alert>}
        {message && <Alert severity="info">{message}</Alert>}
      </Stack>
    </section>
  );
}
