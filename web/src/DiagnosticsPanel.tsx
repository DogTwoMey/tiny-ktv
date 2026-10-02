import { useState } from "react";
import { Alert, Button, Typography } from "@mui/material";
import { api } from "./api";

export default function DiagnosticsPanel() {
  const [report, setReport] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  return <section className="panel" style={{ padding: 20, marginBottom: 20 }}>
    <Typography variant="h6">运行诊断</Typography>
    <Typography variant="body2" sx={{ my: 1 }}>预览版本、能力、任务错误类别和输出会话数量，可下载后自行分享。</Typography>
    <Button disabled={busy} onClick={async () => {
      setBusy(true); setError("");
      try { setReport(JSON.stringify(await api("/diagnostics"), null, 2)); }
      catch (cause) { setError((cause as Error).message); }
      finally { setBusy(false); }
    }}>生成诊断预览</Button>
    {report && <><Button onClick={() => {
      const url = URL.createObjectURL(new Blob([report], { type: "application/json" }));
      const link = document.createElement("a"); link.href = url; link.download = "biliktv-diagnostics.json"; link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
    }}>下载诊断</Button><pre style={{ overflowX: "auto", maxHeight: 320 }}>{report}</pre></>}
    {error && <Alert severity="error">{error}</Alert>}
  </section>;
}
