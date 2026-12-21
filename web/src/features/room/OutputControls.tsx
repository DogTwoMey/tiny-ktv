import { useEffect, useRef, useState, type RefObject } from "react";
import { Alert, Button, Stack, TextField, Typography } from "@mui/material";
import { api, post } from "../../api";
import type { Asset, PlaybackClock } from "../../types";

interface Ticket {
  ticket: string;
  url: string;
  expires: number;
  overlay: boolean;
}

export default function OutputControls({ asset, clock }: { asset?: Asset; clock: RefObject<PlaybackClock> }) {
  const [tickets, setTickets] = useState<Ticket[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const assetId = useRef(asset?.id);
  const liveTickets = useRef<Ticket[]>([]);
  liveTickets.current = tickets;
  if (asset) assetId.current = asset.id;

  useEffect(() => {
    const revoke = () => {
      for (const ticket of liveTickets.current) {
        void api(`/output/${ticket.ticket}`, { method: "DELETE", keepalive: true }).catch(() => {});
      }
      liveTickets.current = [];
    };
    window.addEventListener("pagehide", revoke);
    return () => {
      window.removeEventListener("pagehide", revoke);
      revoke();
    };
  }, []);

  useEffect(() => {
    if (!tickets.length) return;
    let active = true;
    let inFlight = false;
    const send = async () => {
      if (inFlight) return;
      inFlight = true;
      try {
        await Promise.all(
          tickets.map((ticket) =>
            api(`/output/${ticket.ticket}`, {
              method: "PUT",
              body: JSON.stringify({ ...clock.current, ...(assetId.current ? { asset_id: assetId.current } : {}) }),
            }),
          ),
        );
        if (active) setError("");
      } catch (cause) {
        if (active) setError((cause as Error).message);
      } finally {
        inFlight = false;
      }
    };
    void send();
    const timer = setInterval(send, 1000);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [tickets, clock, asset?.id]);

  const create = async (overlay: boolean) => {
    if (!asset) return;
    const popup = overlay ? null : window.open("about:blank", "_blank");
    if (popup) popup.opener = null;
    setBusy(true);
    setError("");
    try {
      const ticket = await post<Omit<Ticket, "overlay">>("/output", { asset_id: asset.id, ...clock.current, overlay });
      setTickets((current) => [...current, { ...ticket, overlay }]);
      if (popup) popup.location.replace(ticket.url);
    } catch (cause) {
      popup?.close();
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section>
      <Typography variant="body2" color="text.secondary" sx={{ my: 1 }}>
        {asset ? "舞台窗口会跟随本机的歌曲、进度和歌词。" : "开始演唱后即可创建输出。"}
        OBS 透明歌词源建议设置为 1920 × 1080。
      </Typography>
      <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap", mb: 1 }}>
        <Button disabled={!asset || busy || tickets.some((item) => !item.overlay)} onClick={() => void create(false)}>
          打开第二屏
        </Button>
        <Button disabled={!asset || busy || tickets.some((item) => item.overlay)} onClick={() => void create(true)}>
          创建 OBS 透明歌词源
        </Button>
      </Stack>
      {tickets.map((ticket) => (
        <Stack key={ticket.ticket} spacing={1} sx={{ my: 2 }}>
          <TextField
            size="small"
            label={ticket.overlay ? "OBS 透明歌词地址" : "舞台显示地址"}
            value={ticket.url}
            slotProps={{ input: { readOnly: true } }}
          />
          <Stack direction="row" sx={{ flexWrap: "wrap", gap: 1 }}>
            <Button component="a" href={ticket.url} target="_blank" rel="noreferrer">
              打开画面
            </Button>
            <Button
              onClick={async () => {
                try {
                  await navigator.clipboard.writeText(ticket.url);
                } catch {
                  setError("复制不可用，请选中上方地址手动复制。");
                }
              }}
            >
              复制地址
            </Button>
            <Button
              color="warning"
              onClick={async () => {
                try {
                  await api(`/output/${ticket.ticket}`, { method: "DELETE" });
                  setTickets((current) => current.filter((item) => item.ticket !== ticket.ticket));
                } catch (cause) {
                  setError((cause as Error).message);
                }
              }}
            >
              停止输出
            </Button>
          </Stack>
        </Stack>
      ))}
      {tickets.length > 0 && (
        <Typography variant="caption" color="text.secondary">
          链接仅授予当前舞台的读取权限，有效期内可跟随切歌；关闭工作室页面会停止输出。现场扬声器建议只保留一个音源。
        </Typography>
      )}
      {error && <Alert severity="warning">{error}</Alert>}
    </section>
  );
}
