import { Alert, Button, Stack, Typography } from "@mui/material";
import type { LocalDraft } from "./workspace";

export default function DraftRecovery<T>({ draft, matches, onRestore, onDiscard }: { draft: LocalDraft<T>; matches: boolean; onRestore: () => void; onDiscard: () => void }) {
  return <Alert severity={matches ? "info" : "warning"} sx={{ my: 2 }}>
    <Typography>{matches ? "发现本机未提交草稿，可以恢复继续编辑。" : "本机草稿与当前工程或音源版本不同，请预览并核对。"}</Typography>
    <details><summary>预览恢复内容</summary><pre className="draft-preview">{JSON.stringify(draft.value, null, 2)}</pre></details>
    <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap" }}>
      {matches && <Button onClick={onRestore}>恢复草稿</Button>}
      <Button onClick={() => {
        const url = URL.createObjectURL(new Blob([JSON.stringify(draft, null, 2)], { type: "application/json" }));
        const link = document.createElement("a"); link.href = url; link.download = "song-draft.json"; link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
      }}>下载草稿</Button>
      <Button onClick={onDiscard}>放弃本机草稿</Button>
    </Stack>
  </Alert>;
}
