import React from "react";
import ReactDOM from "react-dom/client";
const App = React.lazy(() => import("./App"));
const Guest = React.lazy(() => import("./Guest"));
const OutputReceiver = React.lazy(() => import("./OutputReceiver"));
import "./styles.css";

// Keep a failed page chunk recoverable after a running installation is updated.
class PageBoundary extends React.Component<React.PropsWithChildren, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() {
    if (this.state.failed) return <div className="loading" role="alert"><p>页面暂时无法打开，请重新载入工作室。已保存的工程和后台任务会保留。</p><button onClick={() => location.reload()}>重新载入</button></div>;
    return this.props.children;
  }
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <PageBoundary>
    <React.Suspense fallback={<div className="loading">正在打开工作室…</div>}>
      {new URLSearchParams(location.search).has("output") ? <OutputReceiver /> : new URLSearchParams(location.search).get("page") === "guest" ? <Guest /> : <App />}
    </React.Suspense>
    </PageBoundary>
  </React.StrictMode>,
);

if (
  import.meta.env.PROD &&
  "serviceWorker" in navigator &&
  window.isSecureContext
) {
  window.addEventListener("load", () => {
    navigator.serviceWorker
      .register("/sw.js", { updateViaCache: "none" })
      .then((reg) => reg.update().catch(() => {}))
      .catch(() => {});
  });
}
