import { useLayoutEffect, useState, type CSSProperties } from "react";
import { Button, Dialog, DialogActions, DialogContent, DialogTitle, LinearProgress, Stack, Typography } from "@mui/material";
import { ArrowForwardRounded, MicRounded, PlaylistAddRounded, SchoolOutlined, TuneRounded } from "@mui/icons-material";
import type { StudioPage } from "../../types";
import { readLocal, writeLocal } from "../../workspace";

const GUIDE_KEY = "biliktv-preferences:getting-started";

export function shouldStartGuide(page: StudioPage, release: boolean) {
  return release && page === "library" && readLocal(GUIDE_KEY) !== true;
}

export function rememberGuide() {
  writeLocal(GUIDE_KEY, true);
}

const steps = [
  {
    target: "add",
    title: "添加第一首歌",
    body: "点「上传本地音视频」。曲库已有歌时，先点「添加歌曲」。",
    tip: "手边没有素材？点「一键生成 16 秒离线示例曲」就能试唱。",
  },
  {
    target: "settings",
    title: "选择伴奏和歌词",
    body: "想去掉原唱，选「提取伴奏 + 人声分轨」；已有伴奏，选「保留原声」。导入 LRC 或选「暂不加歌词」，再点「开始制作工程」。",
    tip: "分离人声或 AI 听写需要模型，可按提示准备，也可以到「设置 → 本地模型」下载。",
  },
  {
    target: "jobs",
    title: "查看进度，找到做好的歌",
    body: "点顶部的任务数量或「任务记录」，就能看到制作进度。完成后，回曲库按歌名或歌手搜索。",
    tip: "想调音或改词？点歌曲卡上的「编辑」，在「伴奏与混音」调音量，在「歌词与打轴」校对歌词。点「导出」可制作视频。",
  },
  {
    target: "practice",
    title: "想接着选歌，该点哪个？",
    body: "试试下面的按钮。这是练习卡，不会播放歌曲或修改队列。",
  },
  {
    target: "stage",
    title: "去欢唱房开唱",
    body: "排好歌后，在「欢唱房」点「开始演唱」。若未自动播放，点播放键。在「待唱」调顺序，结束时点「唱完」或「唱完切下首」。",
    tip: "想让朋友用手机点歌？用局域网模式启动，在「设备与邀请 → 扫码点歌」生成二维码。",
  },
];

const actions = [
  { label: "去欢唱", icon: <MicRounded />, hint: "这会点歌并进入欢唱房。房里已有歌在唱时，新歌会排在后面。" },
  { label: "点歌", icon: <PlaylistAddRounded />, hint: "选对了！歌曲加入队列，你可以留在曲库继续挑歌。选完点「进房」就好。" },
  { label: "编辑", icon: <TuneRounded />, hint: "这会打开歌曲工作台，可以调音、改歌词或导出成品。想继续选歌，试试「点歌」。" },
];

function PracticeCard() {
  const [choice, setChoice] = useState<(typeof actions)[number]>();
  return (
    <Stack spacing={1.5} sx={{
      mt: 2,
      "@media(max-height:450px)": {
        mt: 1,
        "& .asset-content": { py: 1 },
        "& strong, & .asset-meta-line": { display: "none" },
      },
    }}>
      <div className="asset-card">
        <div className="asset-content">
          <strong>离线练习示例</strong>
          <div className="asset-meta-line">00:16 · 4 句歌词</div>
          <div className="asset-primary-actions">
            {actions.map(action => (
              <Button
                key={action.label}
                size="small"
                startIcon={action.icon}
                sx={{ minHeight: 38, "@media(max-width:360px)": { minWidth: 0, px: 1, "& .MuiButton-startIcon": { display: "none" } } }}
                variant={choice === action ? "contained" : "outlined"}
                aria-pressed={choice === action}
                onClick={() => setChoice(action)}
              >
                {action.label}
              </Button>
            ))}
          </div>
        </div>
      </div>
      <Typography role="status" variant="body2" color="primary" sx={{ minHeight: "3.3em" }}>
        {choice?.hint || "提示：把这首歌加入队列，但先留在曲库。"}
      </Typography>
    </Stack>
  );
}

function useSpotlight(target: string) {
  const [paper, setPaper] = useState<HTMLDivElement | null>(null);
  const [spot, setSpot] = useState<{ rect: DOMRect; placement: CSSProperties }>();
  useLayoutEffect(() => {
    if (!paper || target === "practice") {
      setSpot(undefined);
      return;
    }
    const selector = `[data-guide="${target}"]`;
    const position = () => {
      const anchor = Array.from(document.querySelectorAll(selector)).find(el => el.getClientRects().length);
      const rect = anchor?.getBoundingClientRect();
      if (!rect || rect.top < 0 || rect.bottom > window.innerHeight) return setSpot(undefined);
      const below = window.innerHeight - rect.bottom;
      if (Math.max(rect.top, below) < paper.offsetHeight + 30) return setSpot(undefined);
      const width = paper.offsetWidth;
      const left = Math.max(12, Math.min(rect.left + (rect.width - width) / 2, window.innerWidth - width - 12));
      const side = below >= rect.top ? { top: rect.bottom + 18 } : { bottom: window.innerHeight - rect.top + 18 };
      setSpot({ rect, placement: { position: "absolute", left, ...side } });
    };
    position();
    const observer = new ResizeObserver(position);
    observer.observe(paper);
    observer.observe(document.body);
    document.querySelectorAll(selector).forEach(el => observer.observe(el));
    window.addEventListener("resize", position);
    window.addEventListener("scroll", position);
    window.addEventListener("animationend", position);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", position);
      window.removeEventListener("scroll", position);
      window.removeEventListener("animationend", position);
    };
  }, [target, paper]);
  return { spot, setPaper };
}

export default function GettingStarted({ onClose }: { onClose: () => void }) {
  const [index, setIndex] = useState(0);
  const step = steps[index];
  const last = index === steps.length - 1;
  const { spot, setPaper } = useSpotlight(step.target);
  return (
    <Dialog
      open
      sx={{
        "@media(max-height:600px)": {
          "& .MuiDialogContent-root, & .MuiDialogActions-root": { py: 1 },
        },
      }}
      onClose={(_, reason) => { if (reason === "escapeKeyDown") onClose(); }}
      aria-labelledby="guide-title"
      aria-describedby="guide-body"
      slotProps={{
        backdrop: { style: spot && {
          background: "transparent", borderRadius: 14,
          left: spot.rect.left - 4, top: spot.rect.top - 4,
          width: spot.rect.width + 8, height: spot.rect.height + 8,
          boxShadow: "0 0 0 3px #68dfcd, 0 0 0 100vmax rgba(8, 21, 28, .62)",
        } },
        paper: {
          ref: setPaper,
          sx: { m: 0, width: "min(420px, 100% - 24px)", maxHeight: "calc(100% - 24px)", borderRadius: "18px" },
          style: spot?.placement,
        },
      }}
    >
      <Stack direction="row" sx={{ alignItems: "center", px: 2.5, py: 1, gap: 1, color: "primary.main" }}>
        <SchoolOutlined fontSize="small" />
        <Typography component="span" variant="subtitle2">新手教程 · {index + 1} / {steps.length}</Typography>
        <Button size="small" color="inherit" sx={{ ml: "auto", px: 0 }} onClick={onClose}>{last ? "关闭" : "跳过教程"}</Button>
      </Stack>
      <LinearProgress variant="determinate" aria-label="教程进度" value={(index + 1) / steps.length * 100} />
      <DialogContent sx={{ px: 2.5, pb: 1 }}>
        <div aria-live="polite" aria-atomic="true">
          <DialogTitle id="guide-title" variant="h5" sx={{ p: 0, mb: 1 }}>{step.title}</DialogTitle>
          <Typography id="guide-body" variant="body2">{step.body}</Typography>
          {step.tip && <Typography variant="body2" color="text.secondary" sx={{ mt: 1.5 }}>{step.tip}</Typography>}
        </div>
        {step.target === "practice" && <PracticeCard />}
      </DialogContent>
      <DialogActions sx={{ px: 2.5, pt: 1.5, pb: 2.5 }}>
        <Button disabled={!index} onClick={() => setIndex(index - 1)}>上一步</Button>
        <Button
          variant="contained"
          endIcon={!last && <ArrowForwardRounded />}
          onClick={last ? onClose : () => setIndex(index + 1)}
        >
          {last ? "完成教程" : "下一步"}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
