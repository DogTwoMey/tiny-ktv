import { useEffect, useState } from "react";
import { Alert, Button, Chip, Stack, Typography } from "@mui/material";
import { api } from "./api";

interface Capabilities {
  models: { id: string; label: string; installed: boolean; bytes: number; expected_bytes: number | null }[];
  model_bytes: number;
  dependencies: Record<string, boolean>;
}

export default function RuntimePanel() {
  const [data, setData] = useState<Capabilities>();
  const [error, setError] = useState("");
  const load = async () => {
    try { setData(await api<Capabilities>("/capabilities")); setError(""); }
    catch (cause) { setError((cause as Error).message); }
  };
  useEffect(() => { void load(); }, []);
  const size = (bytes: number) => bytes >= 1024 ** 3 ? `${(bytes / 1024 ** 3).toFixed(2)} GiB` : `${(bytes / 1024 ** 2).toFixed(1)} MiB`;
  return <section className="panel settings-panel full-width">
    <div className="section-heading"><div><Typography variant="h6">本地模型与安装体积</Typography><Typography variant="body2" color="text.secondary">模型按用途下载，音视频在处理主机运行。</Typography></div><Button onClick={() => void load()}>刷新状态</Button></div>
    {data && <>
      <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap", mb: 2 }}><Chip label={`已缓存模型 ${size(data.model_bytes)}`} variant="outlined" /><Chip label={Object.values(data.dependencies).every(Boolean) ? "AI 依赖已安装" : "核心媒体环境"} variant="outlined" /><Chip label="CUDA 可用时优先 GPU" variant="outlined" /></Stack>
      <div className="model-list">{data.models.map((model) => <div className="model-row" key={model.id}><Typography variant="body2">{model.label}</Typography><Typography variant="body2" color="text.secondary">{model.expected_bytes ? size(model.expected_bytes) : "按所选版本"}</Typography><Chip size="small" label={model.installed ? "已缓存" : "首次使用下载"} color={model.installed ? "secondary" : "default"} variant="outlined" /></div>)}</div>
      <Typography variant="body2" color="text.secondary" sx={{ mt: 2 }}>核心安装可用于本地音视频、手动歌词、混音与导出。需要自动分离、识别或对齐时，在源码运行包中执行 install-ai；已有完整环境可直接使用。Small 适合优先控制模型体积，增强分离增加推理时间。推理错误会报告，实际设备记录在工程中。</Typography>
    </>}
    {error && <Alert severity="warning">{error}</Alert>}
  </section>;
}
