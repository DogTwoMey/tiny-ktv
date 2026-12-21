import { useEffect, useState, type RefObject } from "react";
import {
  Alert, Button, Dialog, DialogContent, DialogTitle, IconButton, Stack, Tab, Tabs, TextField, Typography,
} from "@mui/material";
import { CloseRounded, QrCode2Rounded } from "@mui/icons-material";
import { api, del, post } from "../../api";
import type { PlaybackClock, StudioCapabilities } from "../../types";
import CastPanel from "./CastPanel";
import type { CastLibrary } from "./CastPicker";
import OutputControls from "./OutputControls";

interface PartySession {
  id: string;
  expires: number;
  url?: string;
  qr?: string;
}

function GuestInvites({ open }: { open: boolean }) {
  const [sessions, setSessions] = useState<PartySession[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    setBusy(true);
    setError("");
    api<PartySession[]>("/party/sessions", { signal: controller.signal })
      .then(list => {
        if (!controller.signal.aborted) {
          setSessions(current => list.map(item => current.find(session => session.id === item.id) ?? item));
        }
      })
      .catch(cause => { if (!controller.signal.aborted) setError(cause.message); })
      .finally(() => { if (!controller.signal.aborted) setBusy(false); });
    return () => controller.abort();
  }, [open]);

  const changeInvite = async (id?: string) => {
    setBusy(true);
    setError("");
    try {
      if (id) {
        await del(`/party/sessions/${id}`);
        setSessions(current => current.filter(item => item.id !== id));
      } else {
        const session = await post<PartySession>("/party/sessions");
        setSessions(current => [session, ...current]);
      }
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Stack spacing={2}>
      <Typography variant="body2" color="text.secondary">
        让朋友连上同一 Wi-Fi 后扫码点歌。你可以在待唱队列中接收或婉拒请求。
      </Typography>
      {error && <Alert severity="error" onClose={() => setError("")}>{error}</Alert>}
      <Button variant="contained" startIcon={<QrCode2Rounded />} sx={{ alignSelf: "flex-start" }}
        disabled={busy} onClick={() => void changeInvite()}>
        生成点歌二维码
      </Button>
      {sessions.map(session => (
        <Stack key={session.id} direction={{ xs: "column", sm: "row" }} sx={{ alignItems: "center", gap: 2 }}>
          {session.qr && (
            <img src={session.qr} alt="手机扫码点歌二维码" width={196} height={196}
              style={{ borderRadius: 12, background: "#fff", padding: 8 }} />
          )}
          <Stack spacing={1} sx={{ flex: 1, width: "100%", minWidth: 0 }}>
            {session.url && (
              <TextField size="small" fullWidth label="来宾点歌链接" value={session.url}
                onFocus={event => event.target.select()} slotProps={{ input: { readOnly: true } }} />
            )}
            <Typography variant="body2" color="text.secondary">
              {session.qr ? "有效至" : "已发出的邀请，有效至"} {new Date(session.expires * 1000).toLocaleString()}
            </Typography>
            <Button size="small" color="warning" sx={{ alignSelf: "flex-start" }}
              disabled={busy} onClick={() => void changeInvite(session.id)}>
              关闭此点歌二维码
            </Button>
          </Stack>
        </Stack>
      ))}
    </Stack>
  );
}

interface Props extends CastLibrary {
  open: boolean;
  clock: RefObject<PlaybackClock>;
  capabilities: StudioCapabilities;
  onClose: () => void;
}

export default function RoomConnections({ open, onClose, clock, capabilities, ...library }: Props) {
  const [tab, setTab] = useState<"cast" | "output" | "guest">("cast");
  return (
    <Dialog open={open} onClose={onClose} keepMounted fullWidth maxWidth="md" className="room-connections"
      aria-labelledby="room-connections-title">
      <DialogTitle sx={{ display: "flex", alignItems: "center", justifyContent: "space-between", pb: 0 }}>
        <span id="room-connections-title">设备与邀请</span>
        <IconButton aria-label="关闭设备与邀请" onClick={onClose}><CloseRounded /></IconButton>
      </DialogTitle>
      <Tabs value={tab} onChange={(_, value) => setTab(value)} variant="fullWidth" aria-label="设备与邀请">
        <Tab id="room-cast-tab" aria-controls="room-cast" value="cast" label="大屏投屏" />
        <Tab id="room-output-tab" aria-controls="room-output" value="output" label="第二屏 / OBS" />
        <Tab id="room-guest-tab" aria-controls="room-guest" value="guest" label="扫码点歌" />
      </Tabs>
      <DialogContent dividers>
        <div role="tabpanel" id="room-cast" aria-labelledby="room-cast-tab" hidden={tab !== "cast"}>
          <CastPanel {...library} enabled={capabilities.dlna} open={open && tab === "cast"} />
        </div>
        <div role="tabpanel" id="room-output" aria-labelledby="room-output-tab" hidden={tab !== "output"}>
          <OutputControls asset={library.asset} clock={clock} />
        </div>
        <div role="tabpanel" id="room-guest" aria-labelledby="room-guest-tab" hidden={tab !== "guest"}>
          {capabilities.lan === false ? (
            <Alert severity="info">
              扫码点歌需要局域网。请在主机启用局域网启动，连接 Wi-Fi 后重启服务。
            </Alert>
          ) : <GuestInvites open={open && tab === "guest"} />}
        </div>
      </DialogContent>
    </Dialog>
  );
}
