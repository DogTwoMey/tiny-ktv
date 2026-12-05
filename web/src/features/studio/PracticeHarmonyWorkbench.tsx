import { useRef, useState } from "react";
import { Alert, Button, Stack, ToggleButton, ToggleButtonGroup, Typography } from "@mui/material";
import { AudiotrackRounded, EditNoteRounded, MicExternalOnRounded } from "@mui/icons-material";
import { put } from "../../api";
import type { Preflight } from "../../capabilities";
import Harmony from "../../Harmony";
import type { PlaybackClock } from "../../output";
import Player from "../../Player";
import RecordingReview from "../../RecordingReview";
import type { Asset, Job, PracticeBookmark, Project, Settings } from "../../types";
import { rememberSong, songContext, type EditActions, type StudioTab, type WorkspaceTask } from "../../workspace";

interface Props {
  asset: Asset;
  project: Project;
  assets: Asset[];
  settings: Settings;
  jobs: Job[];
  initialTask?: WorkspaceTask;
  onProjectChange: (project: Project) => void;
  onRefreshProject?: () => void;
  onDirty: (dirty: boolean) => void;
  onActions?: (actions: EditActions) => void;
  onJob: (job: Job) => void;
  onSwitchTab: (tab: StudioTab) => void;
  onBackToLibrary: () => void;
  preflight: Preflight;
}

export default function PracticeHarmonyWorkbench({
  asset,
  project,
  assets,
  settings,
  jobs,
  initialTask,
  onProjectChange,
  onRefreshProject,
  onDirty,
  onActions,
  onJob,
  onSwitchTab,
  onBackToLibrary,
  preflight,
}: Props) {
  const [subTab, setSubTab] = useState<"drill" | "harmony">(() =>
    initialTask === "harmony-review" ? "harmony" : songContext(asset.id).practiceSubTab || "drill",
  );
  const [reviewPlaying, setReviewPlaying] = useState(false);
  const [savingBookmarks, setSavingBookmarks] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const clock = useRef<PlaybackClock>({ time: 0, playing: false, rate: 1 });

  const switchSubTab = (next: "drill" | "harmony") => {
    setSubTab(next);
    rememberSong(asset.id, { practiceSubTab: next }, true);
  };

  const saveBookmarks = async (bookmarks: PracticeBookmark[]) => {
    if (savingBookmarks) return;
    setSavingBookmarks(true);
    setError("");
    try {
      const saved = await put<Project>(`/assets/${asset.id}/edits`, {
        revision: project.revision,
        practice_bookmarks: bookmarks,
      });
      onProjectChange(saved);
      setMessage("A-B 练习片段书签已保存。");
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setSavingBookmarks(false);
    }
  };

  return (
    <Stack spacing={2.5} className="practice-harmony-workbench">
      <div className="panel studio-subbar">
        <ToggleButtonGroup
          exclusive
          size="small"
          value={subTab}
          onChange={(_, value: "drill" | "harmony" | null) => {
            if (value) switchSubTab(value);
          }}
        >
          <ToggleButton value="drill">
            <MicExternalOnRounded fontSize="small" sx={{ mr: 0.75 }} />
            A-B 慢速跟唱与录音音准
          </ToggleButton>
          <ToggleButton value="harmony">
            <AudiotrackRounded fontSize="small" sx={{ mr: 0.75 }} />
            和弦级数与扒谱校对
          </ToggleButton>
        </ToggleButtonGroup>

        {subTab === "drill" && (
          <Button size="small" startIcon={<EditNoteRounded />} onClick={() => onSwitchTab("lyrics")}>
            微调歌词时间轴
          </Button>
        )}
      </div>

      {error && (
        <Alert severity="error" onClose={() => setError("")}>
          {error}
        </Alert>
      )}
      {message && (
        <Alert severity="success" onClose={() => setMessage("")}>
          {message}
        </Alert>
      )}

      {subTab === "drill" ? (
        <div>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 1.5 }}>
            使用播放器下方的循环练习栏设置 A-B 区间、慢速倍速与预备拍；下方可录制清唱并对比原曲音高曲线。
          </Typography>
          <Player
            asset={asset}
            project={project}
            settings={settings}
            suspended={reviewPlaying}
            initialTime={songContext(asset.id).time}
            onClock={(value) => {
              clock.current = value;
            }}
            onSavePractice={(bookmarks) => void saveBookmarks(bookmarks)}
            practiceSaving={savingBookmarks}
          />
          <RecordingReview
            asset={asset}
            project={project}
            jobs={jobs}
            onJob={onJob}
            clock={clock}
            onReplay={setReviewPlaying}
          />
        </div>
      ) : (
        <Harmony
          embedded
          initialTask={initialTask}
          assets={assets}
          initialAssetId={asset.id}
          jobs={jobs}
          onJob={onJob}
          onDirty={onDirty}
          onSaved={onRefreshProject}
          onActions={onActions}
          onCreate={onBackToLibrary}
          onSettings={(model) => {
            void preflight([{ id: "harmony", model_id: model }]).catch((c) => setError((c as Error).message));
          }}
          preflight={preflight}
        />
      )}
    </Stack>
  );
}
