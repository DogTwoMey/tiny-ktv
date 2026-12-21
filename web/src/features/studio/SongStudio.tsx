import { useCallback, useEffect, useRef, useState } from "react";
import { Alert, Button, Chip, CircularProgress, Stack, Tab, Tabs, Typography } from "@mui/material";
import {
  ArrowBackRounded,
  CheckCircleOutlineRounded,
  FileDownloadOutlined,
  GraphicEqRounded,
  MicRounded,
  QueueMusicRounded,
  SubtitlesOutlined,
} from "@mui/icons-material";
import { api } from "../../api";
import type { Preflight } from "../../capabilities";
import { projectExports } from "../../jobs";
import type { Asset, Job, Project, Settings, StudioCapabilities } from "../../types";
import type { EditActions, StudioTab, WorkspaceTask } from "../../workspace";
import ExportDialog from "./ExportDialog";
import HarmonyPanel from "./HarmonyPanel";
import LyricsWorkbench from "./LyricsWorkbench";
import MixWorkbench from "./MixWorkbench";

interface Props {
  asset: Asset;
  assets: Asset[];
  settings: Settings;
  capabilities: StudioCapabilities;
  jobs: Job[];
  tab: StudioTab;
  initialTask?: WorkspaceTask;
  pauseAutoSave: boolean;
  onTabChange: (tab: StudioTab) => void;
  onBack: () => void;
  onRefresh: () => Promise<void>;
  onSing: (asset: Asset) => void;
  onDirty: (dirty: boolean) => void;
  onActions?: (actions: EditActions) => void;
  onJob: (job: Job) => void;
  onOpenSettings: () => void;
  preflight: Preflight;
}

const SAVE_STATUS_LABELS: Record<"saved" | "saving" | "dirty" | "error", string> = {
  saved: "已自动保存",
  saving: "正在保存…",
  dirty: "修改待保存",
  error: "保存异常",
};

export default function SongStudio({
  asset,
  assets,
  settings,
  capabilities,
  jobs,
  tab,
  initialTask,
  pauseAutoSave,
  onTabChange,
  onBack,
  onRefresh,
  onSing,
  onDirty,
  onActions,
  onJob,
  onOpenSettings,
  preflight,
}: Props) {
  const [project, setProject] = useState<Project>();
  const [error, setError] = useState("");
  const [saveStatus, setSaveStatus] = useState<"saved" | "saving" | "dirty" | "error">("saved");
  const [exportOpen, setExportOpen] = useState(false);
  const loadSeq = useRef(0);
  const seenJobStatusesRef = useRef<Map<string, Job["status"]>>(new Map());
  const pendingReloadRef = useRef(false);
  const localActionsRef = useRef<EditActions | undefined>(undefined);

  const registerActions = useCallback(
    (actions: EditActions) => {
      localActionsRef.current = actions;
      onActions?.(actions);
    },
    [onActions],
  );

  const updateProject = useCallback((value: Project) => {
    loadSeq.current++;
    setProject(value);
  }, []);

  const updateSaveStatus = useCallback((status: keyof typeof SAVE_STATUS_LABELS) => {
    if (status !== "saved") loadSeq.current++;
    setSaveStatus(status);
  }, []);

  const loadProject = async () => {
    const seq = ++loadSeq.current;
    setError("");
    try {
      const value = await api<Project>(`/assets/${asset.id}/project`);
      if (seq !== loadSeq.current) return;
      setProject(value);
      setSaveStatus("saved");
    } catch (cause) {
      if (seq === loadSeq.current) setError((cause as Error).message);
    }
  };

  useEffect(() => {
    setProject(undefined);
    seenJobStatusesRef.current = new Map(jobs.map((j) => [j.id, j.status]));
    pendingReloadRef.current = false;
    void loadProject();
    return () => {
      loadSeq.current++;
    };
  }, [asset.id]);

  // Reload project seamlessly when background AI operations complete and editor is clean.
  useEffect(() => {
    const prev = seenJobStatusesRef.current;
    for (const j of jobs) {
      if (
        (j.project_id || j.source_asset_id || j.asset_id) === asset.id &&
        ["singers", "align", "separate", "stem", "lyrics", "harmony"].includes(j.operation || "") &&
        j.status === "completed" &&
        prev.get(j.id) !== "completed"
      ) {
        pendingReloadRef.current = true;
      }
    }
    seenJobStatusesRef.current = new Map(jobs.map((j) => [j.id, j.status]));
    if (!pendingReloadRef.current || saveStatus !== "saved") return;
    pendingReloadRef.current = false;
    void loadProject();
  }, [jobs, asset.id, saveStatus]);

  if (!project) {
    return (
      <Stack spacing={2} className="page-enter">
        <Button startIcon={<ArrowBackRounded />} onClick={onBack} sx={{ alignSelf: "flex-start" }}>
          返回我的曲库
        </Button>
        {error ? (
          <Alert severity="error" action={<Button onClick={() => void loadProject()}>重试</Button>}>
            {error}
          </Alert>
        ) : (
          <div className="loading">
            <CircularProgress />
            <Typography color="text.secondary">正在打开「{asset.title}」…</Typography>
          </div>
        )}
      </Stack>
    );
  }

  const activeExportJob = jobs.find(
    (j) =>
      (j.project_id || j.source_asset_id || j.asset_id) === asset.id &&
      ["produce", "export"].includes(j.operation || "") &&
      (j.status === "queued" || j.status === "running"),
  );
  const exportCount = projectExports(asset.id, assets).length;

  return (
    <div className="song-studio page-enter">
      <header className="panel studio-header">
        <div className="studio-header-top">
          <Stack direction="row" spacing={1.5} sx={{ alignItems: "center", minWidth: 0 }}>
            <Button size="small" startIcon={<ArrowBackRounded />} onClick={onBack}>
              曲库
            </Button>
            <div style={{ minWidth: 0 }}>
              <Typography variant="h5" noWrap title={project.title || asset.title}>
                {project.title || asset.title}
              </Typography>
              <Stack direction="row" spacing={1} sx={{ alignItems: "center", mt: 0.25, flexWrap: "wrap" }}>
                <Chip
                  size="small"
                  icon={saveStatus === "saved" ? <CheckCircleOutlineRounded /> : undefined}
                  color={saveStatus === "error" ? "error" : saveStatus === "saved" ? "success" : "default"}
                  variant="outlined"
                  label={SAVE_STATUS_LABELS[saveStatus]}
                />
                <Typography variant="caption" color="text.secondary">
                  {project.cues.length} 句歌词 ·{" "}
                  {project.stems && (project.stems.instrumental || project.stems.vocals) ? "已分离伴奏" : "原声媒体"}
                  {Object.keys(project.singers || {}).length > 0 ? ` · ${Object.keys(project.singers || {}).length} 个角色` : ""}
                  {project.harmony?.analysis?.segments?.length ? " · 含和弦谱" : ""}
                </Typography>
              </Stack>
            </div>
          </Stack>

          <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexShrink: 0 }}>
            <Button
              variant="outlined"
              startIcon={activeExportJob ? <CircularProgress size={16} /> : <FileDownloadOutlined />}
              onClick={() => setExportOpen(true)}
            >
              {activeExportJob ? "正在导出…" : exportCount > 0 ? `导出 (${exportCount})` : "导出"}
            </Button>
            <Button variant="contained" startIcon={<MicRounded />} onClick={() => onSing(asset)}>
              去欢唱
            </Button>
          </Stack>
        </div>

        <Tabs
          value={tab}
          onChange={(_, next: StudioTab) => onTabChange(next)}
          variant="scrollable"
          scrollButtons="auto"
          className="studio-tabs"
        >
          <Tab value="mix" icon={<GraphicEqRounded fontSize="small" />} iconPosition="start" label="伴奏与混音" />
          <Tab value="lyrics" icon={<SubtitlesOutlined fontSize="small" />} iconPosition="start" label="歌词与打轴" />
          <Tab value="harmony" icon={<QueueMusicRounded fontSize="small" />} iconPosition="start" label="和弦谱面" />
        </Tabs>
      </header>

      {error && (
        <Alert severity="error" action={
          <Button disabled={saveStatus !== "saved"} onClick={() => void loadProject()}>重新载入</Button>
        }>
          工程刷新失败：{error}
        </Alert>
      )}

      <div className="studio-body">
        {tab === "mix" && (
          <MixWorkbench
            asset={asset}
            project={project}
            settings={settings}
            jobs={jobs}
            onProjectChange={updateProject}
            onSaveStatus={updateSaveStatus}
            pauseAutoSave={pauseAutoSave}
            onDirty={onDirty}
            onActions={registerActions}
            onJob={onJob}
            preflight={preflight}
          />
        )}
        {tab === "lyrics" && (
          <LyricsWorkbench
            asset={asset}
            project={project}
            settings={settings}
            capabilities={capabilities}
            jobs={jobs}
            initialTask={initialTask}
            onProjectChange={updateProject}
            onSaveStatus={updateSaveStatus}
            pauseAutoSave={pauseAutoSave}
            onDirty={onDirty}
            onActions={registerActions}
            onJob={onJob}
            onOpenSettings={onOpenSettings}
            preflight={preflight}
          />
        )}
        {tab === "harmony" && (
          <HarmonyPanel
            asset={asset}
            project={project}
            initialTask={initialTask}
            jobs={jobs}
            onJob={onJob}
            onDirty={(dirty) => {
              onDirty(dirty);
              updateSaveStatus(dirty ? "dirty" : "saved");
            }}
            onSaved={() => {
              setSaveStatus("saved");
              void loadProject();
            }}
            onActions={registerActions}
            onSettings={(model) => {
              void preflight([{ id: "harmony", model_id: model }]).catch((c) => setError((c as Error).message));
            }}
            preflight={preflight}
          />
        )}
      </div>

      <ExportDialog
        open={exportOpen || initialTask === "output"}
        startOnResults={initialTask === "output" && exportCount > 0}
        onRefresh={onRefresh}
        onClose={() => {
          setExportOpen(false);
          if (initialTask === "output") onTabChange(tab);
        }}
        asset={asset}
        project={project}
        assets={assets}
        jobs={jobs}
        onProjectChange={updateProject}
        onFlushPendingSave={saveStatus === "saved" ? undefined : async () => {
          if (!localActionsRef.current) throw new Error("编辑器尚未就绪，请稍后重试。");
          const saved = await localActionsRef.current.save();
          if (saved && typeof saved === "object" && "cues" in saved) return saved as Project;
          return api<Project>(`/assets/${asset.id}/project`);
        }}
        onJob={onJob}
        onSing={onSing}
        onSwitchTab={(next) => {
          setExportOpen(false);
          onTabChange(next);
        }}
        preflight={preflight}
      />
    </div>
  );
}
