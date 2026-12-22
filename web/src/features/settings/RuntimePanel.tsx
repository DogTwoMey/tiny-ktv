import { useEffect, useState } from "react";
import { Alert, Button, Chip, LinearProgress, Stack, Typography } from "@mui/material";
import { CheckCircleOutlineRounded, CloudDownloadOutlined, PauseCircleOutlineRounded } from "@mui/icons-material";
import { api, del, post } from "../../api";
import { blockerLabels, type CapabilitiesSnapshot, type ModelItem, type ModelPlan } from "../../capabilities";

const stageLabels: Record<string, string> = {
  waiting: "等待连接",
  downloading: "正在下载",
  verifying: "校验完整性",
  cancelling: "正在暂停",
  ready: "已就绪",
  cached: "已缓存",
  missing: "未下载",
  cancelled: "已暂停（可续传）",
  failed: "下载失败",
  external: "未配置扩展环境",
  builtin: "内置开箱即用",
};

function formatBytes(bytes: number) {
  if (bytes <= 0) return "内置";
  return bytes >= 1024 ** 3 ? `${(bytes / 1024 ** 3).toFixed(2)} GB` : `${(bytes / 1024 ** 2).toFixed(0)} MB`;
}

function ModelProgress({ model }: { model: ModelItem }) {
  const percent = model.expected_bytes > 0 ? Math.min(100, (100 * model.completed_bytes) / model.expected_bytes) : 0;
  return (
    <div className="model-download-progress" aria-live="polite">
      <LinearProgress variant={model.stage === "downloading" ? "determinate" : "indeterminate"} value={percent} />
      <Typography variant="caption" color="text.secondary">
        {model.completed_bytes ? formatBytes(model.completed_bytes) : "0 B"} / {formatBytes(model.expected_bytes)} · {stageLabels[model.stage] || model.stage}
      </Typography>
    </div>
  );
}

export function ModelPreparationPanel({ plan, busy }: { plan: ModelPlan; busy: boolean }) {
  return (
    <Stack spacing={1.5}>
      {plan.canDownload ? (
        <Typography variant="body2" color="text.secondary">
          只需准备以下模型，已有文件会复用。下载并校验完成后将自动继续。
        </Typography>
      ) : plan.blockers.length > 0 && (
        <Alert severity="warning">
          {[...new Set(plan.blockers.map((item) => blockerLabels[item.code] || blockerLabels.unavailable))]
            .map((message) => <div key={message}>{message}</div>)}
          请在「设置 → 本地模型」检查运行环境。
        </Alert>
      )}
      {plan.models.map((model) => (
        <div key={model.id}>
          <Typography variant="subtitle1">{model.label}</Typography>
          <Typography variant="body2" color="text.secondary">
            {model.source} · 完整大小 {formatBytes(model.expected_bytes)}
            {model.partial_bytes > 0 && !busy ? ` · 可续传 ${formatBytes(model.partial_bytes)}` : ""}
          </Typography>
        </div>
      ))}
      {busy && plan.active && (
        <div>
          <Typography variant="body2">正在准备：{plan.active.label}</Typography>
          <ModelProgress model={plan.active} />
          <Typography variant="caption" color="text.secondary">
            取消操作后，当前下载会继续，可在「设置 → 本地模型」暂停。
          </Typography>
        </div>
      )}
    </Stack>
  );
}

export default function RuntimePanel({ preferredModel = "turbo" }: { preferredModel?: string }) {
  const [data, setData] = useState<CapabilitiesSnapshot>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [showExtensions, setShowExtensions] = useState(false);

  const load = async () => {
    try {
      const snapshot = await api<CapabilitiesSnapshot>("/capabilities");
      setData(snapshot);
      setError("");
    } catch (cause) {
      setError((cause as Error).message);
    }
  };

  useEffect(() => {
    void load();
  }, []);

  useEffect(() => {
    if (!data?.active) return;
    const timer = setInterval(() => void load(), 1200);
    return () => clearInterval(timer);
  }, [data?.active]);

  const toggleDownload = async (model: ModelItem, cancel = false) => {
    setBusy(true);
    setError("");
    try {
      const path = `/models/${encodeURIComponent(model.id)}/download`;
      if (cancel) await del(path);
      else await post(path);
      await load();
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const primaryIds = new Set(["vocal", "gender", "3dspeaker-timbre", "turbo", "small", "large-v3"]);
  const primaryModels = (data?.models || []).filter((item) => primaryIds.has(item.id));
  const extensionModels = (data?.models || []).filter((item) => !primaryIds.has(item.id));

  const renderModelCard = (model: ModelItem) => {
    const running = model.status === "running" || data?.active === model.id;
    const ready = model.installed === true || model.status === "builtin" || model.runtime_ready === true;
    const highlighted = model.id === preferredModel;

    return (
      <div key={model.id} className={`model-card ${highlighted ? "focused" : ""}`}>
        <div className="model-card-main">
          <div>
            <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap" }}>
              <Typography variant="subtitle1">{model.label}</Typography>
              {model.id === preferredModel && <Chip size="small" label="当前默认" color="primary" variant="outlined" />}
              <Chip
                size="small"
                color={ready ? "success" : running ? "primary" : "default"}
                icon={ready ? <CheckCircleOutlineRounded /> : undefined}
                label={stageLabels[running ? model.stage : model.status] || (ready ? "已就绪" : "未下载")}
                variant={ready ? "filled" : "outlined"}
              />
            </Stack>
            <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>
              {model.description}
            </Typography>
            <Typography variant="caption" color="text.secondary">
              {model.source} · {formatBytes(model.expected_bytes)}
              {model.partial_bytes > 0 && !running ? ` · 已缓存 ${formatBytes(model.partial_bytes)} 可断点续传` : ""}
            </Typography>
          </div>
          <div className="model-card-actions">
            {running ? (
              <Button
                variant="outlined"
                color="warning"
                startIcon={<PauseCircleOutlineRounded />}
                disabled={busy || model.stage === "cancelling"}
                onClick={() => void toggleDownload(model, true)}
              >
                暂停
              </Button>
            ) : model.download_available ? (
              <Button
                variant={ready ? "outlined" : "contained"}
                startIcon={<CloudDownloadOutlined />}
                disabled={busy || !!data?.active}
                onClick={() => void toggleDownload(model)}
              >
                {model.status === "failed" ? "重试下载" : model.partial_bytes > 0 && !ready ? "继续下载" : ready ? "重新校验" : "一键下载"}
              </Button>
            ) : null}
          </div>
        </div>
        {running && <ModelProgress model={model} />}
        {model.error && model.status === "failed" && (
          <Alert severity="warning" sx={{ mt: 1 }}>
            {model.error}
          </Alert>
        )}
      </div>
    );
  };

  return (
    <section className="panel settings-panel full-width">
      <div className="section-heading">
        <div>
          <Typography variant="h6">本地 AI 模型</Typography>
          <Typography variant="body2" color="text.secondary">
            按需一键下载到本机，支持断点续传与完整性校验；处理歌曲时全程离线运行，不上传你的音视频。
          </Typography>
        </div>
        <Button size="small" disabled={busy} onClick={() => void load()}>
          刷新状态
        </Button>
      </div>
      {error && (
        <Alert severity="warning" sx={{ mb: 2 }} onClose={() => setError("")}>
          {error}
        </Alert>
      )}
      {data && (
        <>
          <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap", mb: 2 }}>
            <Chip label={`已占用磁盘 ${formatBytes(data.model_bytes)}`} variant="outlined" />
            <Chip
              color={Object.values(data.dependencies).some(Boolean) ? "secondary" : "default"}
              label={
                Object.values(data.dependencies).every(Boolean)
                  ? "AI 推理组件已就绪"
                  : "当前为核心轻量环境（可运行 install-ai 开启本地分离/识别）"
              }
              variant="outlined"
            />
          </Stack>
          <Stack spacing={1.5}>{primaryModels.map(renderModelCard)}</Stack>
          {extensionModels.length > 0 && (
            <div style={{ marginTop: 16 }}>
              <Button size="small" onClick={() => setShowExtensions((v) => !v)}>
                {showExtensions ? "收起可选扩展与和声模型" : `展开可选扩展与和声模型（${extensionModels.length}）`}
              </Button>
              {showExtensions && (
                <Stack spacing={1.5} sx={{ mt: 1.5 }}>
                  {extensionModels.map(renderModelCard)}
                </Stack>
              )}
            </div>
          )}
        </>
      )}
    </section>
  );
}
