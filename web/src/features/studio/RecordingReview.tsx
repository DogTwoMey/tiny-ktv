import { useEffect, useRef, useState, type RefObject } from "react";
import { Alert, Button, Checkbox, FormControlLabel, MenuItem, Stack, TextField, Typography } from "@mui/material";
import { api, mediaUrl, post, readToken, uploadBinary } from "../../api";
import type { Asset, Job, PlaybackClock, Project } from "../../types";

interface Recording {
  id: string;
  audio_asset_id: string;
  duration: number;
  offset: number;
  source_changed: boolean;
  pitch?: {
    coverage: number;
    device: string;
    pitch_trace: { time: number; hz: number | null; reliable: boolean; periodicity: number }[];
  } | null;
}

export default function RecordingReview({
  asset,
  project,
  jobs,
  onJob,
  clock,
  onReplay,
  embedded = false,
}: {
  asset: Asset;
  project: Project;
  jobs: Job[];
  onJob: (job: Job) => void;
  clock: RefObject<PlaybackClock>;
  onReplay: (playing: boolean) => void;
  embedded?: boolean;
}) {
  const [records, setRecords] = useState<Recording[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [offset, setOffset] = useState("0");
  const [referenceOn, setReferenceOn] = useState(true);
  const [recordingOn, setRecordingOn] = useState(true);
  const [busy, setBusy] = useState(false);
  const [recording, setRecording] = useState(false);
  const [clip, setClip] = useState<Blob>();
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [trackedJobId, setTrackedJobId] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const reference = useRef<HTMLAudioElement>(null);
  const voice = useRef<HTMLAudioElement>(null);
  const recorder = useRef<MediaRecorder | null>(null);
  const microphone = useRef<MediaStream | null>(null);
  const alive = useRef(true);

  const activeJob = jobs.find(
    (j) =>
      j.source_asset_id === asset.id &&
      ["practice_recording", "practice_pitch"].includes(j.operation || "") &&
      ["queued", "running"].includes(j.status),
  );
  const latestJob = jobs.find(
    (j) =>
      j.source_asset_id === asset.id &&
      ["practice_recording", "practice_pitch"].includes(j.operation || "") &&
      j.status === "completed",
  );
  const selected = records.find((r) => r.id === selectedId);

  const load = async () => {
    try {
      const value = await api<Recording[]>(`/assets/${asset.id}/practice-recordings`);
      if (alive.current) {
        setRecords(value);
        setSelectedId((id) => (value.some((r) => r.id === id) ? id : value[0]?.id || ""));
      }
    } catch (cause) {
      if (alive.current) setError((cause as Error).message);
    }
  };

  useEffect(() => {
    alive.current = true;
    void load();
    return () => {
      alive.current = false;
      if (recorder.current && recorder.current.state !== "inactive") recorder.current.stop();
      microphone.current?.getTracks().forEach((track) => track.stop());
    };
  }, [asset.id]);

  useEffect(() => {
    if (activeJob && !trackedJobId) setTrackedJobId(activeJob.id);
  }, [activeJob?.id, trackedJobId]);

  useEffect(() => {
    if (!trackedJobId) return;
    const tracked = jobs.find((j) => j.id === trackedJobId);
    if (!tracked || ["queued", "running"].includes(tracked.status)) return;
    setTrackedJobId("");
    if (tracked.status === "completed") {
      void load();
      setMessage("练习录音已保存，可在上方选择回听与对比音高。");
    } else {
      setMessage("");
      setError(tracked.status === "cancelled" ? "录音保存已取消。" : tracked.error || "录音保存失败。");
    }
  }, [jobs, trackedJobId]);

  useEffect(() => {
    if (latestJob) void load();
  }, [latestJob?.id]);

  useEffect(() => {
    setOffset(String(selected?.offset ?? 0));
    reference.current?.pause();
    voice.current?.pause();
  }, [selected?.id, selected?.offset]);

  useEffect(() => {
    if (reference.current) reference.current.muted = !referenceOn;
    if (voice.current) voice.current.muted = !recordingOn;
  }, [referenceOn, recordingOn]);

  const run = async (action: () => Promise<unknown>) => {
    if (busy) return;
    setBusy(true);
    setError("");
    setMessage("");
    try {
      await action();
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      if (alive.current) setBusy(false);
    }
  };

  const upload = async (file: Blob, name: string) => {
    if (file.size > 256 * 1024 ** 2) throw new Error("练习录音最多 256 MiB。");
    const uploaded = await uploadBinary<{ id: string }>(file, name);
    const job = await post<Job>(`/assets/${asset.id}/practice-recordings`, {
      upload_id: uploaded.id,
      revision: project.revision,
      offset: Number(offset),
    });
    setTrackedJobId(job.id);
    onJob(job);
  };

  const startRecording = async () => {
    if (!window.isSecureContext || !navigator.mediaDevices || !window.MediaRecorder) {
      throw new Error("麦克风录音需要 localhost 或 HTTPS；手机可先录音再上传文件。");
    }
    if (clock.current.rate !== 1) {
      throw new Error("浏览器录音请先以原速练习；已有录音可以直接上传回听。");
    }
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    if (!alive.current) {
      stream.getTracks().forEach((track) => track.stop());
      return;
    }
    try {
      const mime = ["audio/webm;codecs=opus", "audio/mp4"].find((type) => MediaRecorder.isTypeSupported(type));
      const capture = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
      microphone.current = stream;
      recorder.current = capture;
      const chunks: Blob[] = [];
      capture.ondataavailable = (event) => {
        if (event.data.size) chunks.push(event.data);
      };
      capture.onstop = () => {
        stream.getTracks().forEach((track) => track.stop());
        if (alive.current) {
          setClip(new Blob(chunks, { type: capture.mimeType }));
          setRecording(false);
        }
      };
      capture.onerror = () => {
        stream.getTracks().forEach((track) => track.stop());
        if (alive.current) {
          setError("录音设备中断，请保留已录片段或重新录制。");
          setRecording(false);
        }
      };
      stream.getTracks().forEach((track) =>
        track.addEventListener("ended", () => {
          if (capture.state !== "inactive") capture.stop();
        }),
      );
      setOffset(String(clock.current.time));
      setClip(undefined);
      capture.start(1000);
      setRecording(true);
    } catch (cause) {
      stream.getTracks().forEach((track) => track.stop());
      throw cause;
    }
  };

  useEffect(() => {
    if (!recording) return;
    const started = Date.now();
    const timer = setInterval(() => {
      if (Date.now() - started >= 10 * 60 * 1000 || clock.current.rate !== 1) {
        if (recorder.current?.state === "recording") recorder.current.stop();
        setMessage(clock.current.rate !== 1 ? "练习速度已改变，已停止并保留本次录音。" : "已达到十分钟，录音片段已保留。");
      }
    }, 500);
    return () => clearInterval(timer);
  }, [recording]);

  const sync = async () => {
    if (!reference.current || !voice.current || !selected) return;
    const position = reference.current.currentTime - Number(offset);
    if (position < 0 || position >= selected.duration) {
      voice.current.pause();
      return;
    }
    if (Math.abs(voice.current.currentTime - position) > 0.12) voice.current.currentTime = position;
    voice.current.playbackRate = reference.current.playbackRate;
    if (reference.current.paused) {
      voice.current.pause();
    } else {
      try {
        await voice.current.play();
      } catch {
        reference.current.pause();
        setError("请再次点击回听，允许浏览器播放录音。");
      }
    }
  };

  const frames = selected?.pitch?.pitch_trace || [];
  const stride = Math.max(1, Math.ceil(frames.length / 500));

  return (
    <section className={embedded ? undefined : "panel"} style={embedded ? { marginTop: 12 } : { padding: 20, marginTop: 20 }}>
      {!embedded && <Typography variant="h6">录音回听与音高</Typography>}
      <Typography variant="body2" color="text.secondary" sx={{ mb: 1.5 }}>
        录制麦克风清唱或上传录音文件，对齐原曲位置后可双轨回听并对比音高曲线。
      </Typography>
      <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap", mb: 2 }}>
        <Button size="small" variant="outlined" disabled={busy || !!activeJob || recording} onClick={() => input.current?.click()}>
          上传录音
        </Button>
        <Button size="small" variant="contained" disabled={busy || !!activeJob || recording} onClick={() => void run(startRecording)}>
          开始麦克风录音
        </Button>
        {recording && (
          <Button
            size="small"
            color="warning"
            variant="outlined"
            onClick={() => {
              if (recorder.current?.state === "recording") recorder.current.stop();
            }}
          >
            停止录音
          </Button>
        )}
        {clip && (
          <Button
            size="small"
            variant="contained"
            color="secondary"
            disabled={busy || !!activeJob}
            onClick={() =>
              void run(async () => {
                await upload(clip, `practice.${clip.type.includes("mp4") ? "m4a" : "webm"}`);
                setClip(undefined);
              })
            }
          >
            保存本次录音
          </Button>
        )}
        <input
          ref={input}
          hidden
          type="file"
          accept="audio/*,.webm,.mp4"
          onChange={(event) => {
            const file = event.target.files?.[0];
            if (file) void run(() => upload(file, file.name));
            event.target.value = "";
          }}
        />
      </Stack>
      {recording && <Typography role="status">正在录音 · 停止后可保存片段</Typography>}
      {activeJob && <Typography role="status">{activeJob.stage}</Typography>}
      <TextField
        size="small"
        type="number"
        label="录音起点对应原曲秒数"
        value={offset}
        slotProps={{ htmlInput: { min: -10, max: project.duration, step: 0.01 } }}
        onChange={(e) => setOffset(e.target.value)}
        sx={{ mb: 2 }}
      />
      {!!records.length && (
        <Stack spacing={2}>
          <TextField select size="small" label="已保存的练习录音" value={selectedId} onChange={(e) => setSelectedId(e.target.value)}>
            {records.map((r, i) => (
              <MenuItem key={r.id} value={r.id}>
                录音 {i + 1} · {r.duration.toFixed(1)} 秒{r.source_changed ? " · 歌曲版本已变化" : ""}
              </MenuItem>
            ))}
          </TextField>
          <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap" }}>
            <Button
              disabled={busy || !selected || !Number.isFinite(Number(offset))}
              onClick={() =>
                void run(async () => {
                  await api(`/practice-recordings/${selected!.id}`, {
                    method: "PUT",
                    body: JSON.stringify({ offset: Number(offset) }),
                  });
                  await load();
                })
              }
            >
              保存对齐位置
            </Button>
            <Button
              disabled={busy || !!activeJob || !selected}
              onClick={() => void run(async () => onJob(await post<Job>(`/practice-recordings/${selected!.id}/pitch`)))}
            >
              分析本地音高
            </Button>
          </Stack>
          {selected?.source_changed && <Alert severity="warning">歌曲音源或工程版本已变化，请重新核对录音位置。</Alert>}
          <Stack direction="row">
            <FormControlLabel
              control={<Checkbox checked={referenceOn} onChange={(_, v) => setReferenceOn(v)} />}
              label="原曲"
            />
            <FormControlLabel
              control={<Checkbox checked={recordingOn} onChange={(_, v) => setRecordingOn(v)} />}
              label="录音"
            />
          </Stack>
          <audio
            ref={reference}
            controls
            preload="metadata"
            src={`/api/assets/${encodeURIComponent(asset.id)}/practice-reference/audio?${new URLSearchParams({
              token: readToken(),
              revision: project.revision || "",
            })}`}
            aria-label="原曲对齐回听"
            onTimeUpdate={() => void sync()}
            onSeeked={() => void sync()}
            onPlay={() => {
              onReplay(true);
              void sync();
            }}
            onPause={() => {
              voice.current?.pause();
              onReplay(false);
            }}
            onError={() => {
              onReplay(false);
              setError("原曲回听暂不可用，请重新载入歌曲并检查音源。");
            }}
          />
          {selected && (
            <audio
              key={selected.id}
              ref={voice}
              preload="metadata"
              src={mediaUrl(selected.audio_asset_id, true)}
              muted={!recordingOn}
            />
          )}
          {selected?.pitch && (
            <>
              <Typography>
                有效音高覆盖 {Math.round(selected.pitch.coverage * 100)}% · {selected.pitch.device.toUpperCase()} ·
                不确定帧以灰色表示
              </Typography>
              <svg
                viewBox="0 0 800 180"
                role="img"
                aria-label="独唱音高轨迹"
                style={{ width: "100%", background: "rgba(128,128,128,.08)" }}
              >
                {frames
                  .filter((_, i) => i % stride === 0)
                  .map((frame, i) => {
                    const midi = frame.hz ? 69 + 12 * Math.log2(frame.hz / 440) : 40;
                    return (
                      <circle
                        key={i}
                        cx={(frame.time / selected.duration) * 800}
                        cy={160 - Math.max(0, Math.min(120, (midi - 40) * 3))}
                        r={2}
                        fill={frame.reliable ? "#4e9c83" : "#888"}
                      >
                        <title>
                          {frame.time.toFixed(2)} 秒 · {frame.hz?.toFixed(1) || "未确定"} Hz · 周期性{" "}
                          {frame.periodicity.toFixed(2)}
                        </title>
                      </circle>
                    );
                  })}
              </svg>
              <Typography variant="caption">单音跟踪用于听审；合唱、气声与低可信片段需要人工判断。</Typography>
            </>
          )}
        </Stack>
      )}
      {message && (
        <Alert severity="info" sx={{ mt: 2 }}>
          {message}
        </Alert>
      )}
      {error && (
        <Alert severity="error" sx={{ mt: 2 }}>
          {error}
        </Alert>
      )}
    </section>
  );
}
