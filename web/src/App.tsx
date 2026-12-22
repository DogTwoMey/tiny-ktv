import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Alert,
  Badge,
  Button,
  Chip,
  CircularProgress,
  CssBaseline,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Snackbar,
  Stack,
  TextField,
  ThemeProvider,
  Typography,
  createTheme,
  useMediaQuery,
} from "@mui/material";
import {
  EqualizerRounded,
  GraphicEqRounded,
  LibraryMusicRounded,
  MicRounded,
  SchoolOutlined,
  SettingsOutlined,
  TuneRounded,
} from "@mui/icons-material";
import { api, ApiError, post, readToken, setToken, subscribeEvents } from "./api";
import {
  modelPlan,
  prepareModels,
  type ModelPlan,
  type CapabilitiesSnapshot,
  type OperationContext,
  type OperationRequest,
  type Preflight,
} from "./capabilities";
import GettingStarted, { shouldStartGuide, rememberGuide } from "./features/library/GettingStarted";
import LibraryView, { JobListPanel } from "./features/library/LibraryView";
import PartyRoom from "./features/room/PartyRoom";
import { ModelPreparationPanel } from "./features/settings/RuntimePanel";
import { jobDestination, jobTitle, processingJobs, projectAsset } from "./jobs";
import { newRequestId, type SingingQueue } from "./party";
import { rememberLibraryView, restoreLibraryView } from "./preferences";
import { defaults, type Asset, type Job, type StudioPage, type StudioState, type StudioTab, type WorkspaceTask } from "./types";
import {
  parseRoute,
  readLocal,
  rememberSong,
  songContext,
  writeLocal,
  type EditActions,
  type WorkspaceRoute,
} from "./workspace";

const SongStudio = lazy(() => import("./features/studio/SongStudio"));
const SettingsView = lazy(() => import("./features/settings/SettingsView"));

const LyricsSettingsDialog = lazy(async () => ({
  default: (await import("./features/settings/SettingsView")).LyricsSettingsDialog,
}));

const EMPTY_STATE: StudioState = {
  jobs: [],
  library: [],
  settings: defaults,
  capabilities: { sources: [], dlna: false },
};

export default function App() {
  const [state, setState] = useState<StudioState>(EMPTY_STATE);
  const [ready, setReady] = useState(false);
  const [connected, setConnected] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [completion, setCompletion] = useState<Job>();
  const [failure, setFailure] = useState<Job>();
  const [currentRoute, setCurrentRoute] = useState<WorkspaceRoute>({ page: "library" });
  const [libraryState, setLibraryState] = useState(restoreLibraryView);
  const [dirty, setDirty] = useState(false);
  const [pendingNav, setPendingNav] = useState<(() => void) | undefined>(undefined);
  const [navSaving, setNavSaving] = useState(false);
  const [navError, setNavError] = useState("");
  const [jobsOpen, setJobsOpen] = useState(false);
  const [guideOpen, setGuideOpen] = useState(false);
  const [lyricsSettingsOpen, setLyricsSettingsOpen] = useState(false);
  const [authOpen, setAuthOpen] = useState(false);
  const [tokenInput, setTokenInput] = useState("");
  const [currentStageSongId, setCurrentStageSongId] = useState("");
  const [autoPlayEntry, setAutoPlayEntry] = useState("");
  const [preparation, setPreparation] = useState<{
    requests: OperationRequest[];
    plan: ModelPlan;
    context?: OperationContext;
  }>();
  const [preparationBusy, setPreparationBusy] = useState(false);
  const [preparationError, setPreparationError] = useState("");

  const routeRef = useRef<WorkspaceRoute>(currentRoute);
  const editActionsRef = useRef<EditActions | undefined>(undefined);
  const prepResolveRef = useRef<((ok: boolean) => void) | undefined>(undefined);
  const initialisedRef = useRef(false);
  const seenJobsRef = useRef<Map<string, string> | undefined>(undefined);
  const pendingWorkspaceRef = useRef<{ jobId: string; sourceId: string; tab: StudioTab; task?: WorkspaceTask } | undefined>(undefined);
  const openingWorkspaceRef = useRef(false);
  const queueAddLocks = useRef(new Set<string>());

  routeRef.current = currentRoute;
  const onActions = useCallback((actions: EditActions) => {
    editActionsRef.current = actions;
  }, []);

  // #region Theme
  const compact = useMediaQuery("(max-width:680px)");
  const systemDark = useMediaQuery("(prefers-color-scheme: dark)");
  const dark = state.settings.theme === "system" ? systemDark : state.settings.theme === "dark";
  const theme = useMemo(
    () =>
      createTheme({
        palette: {
          mode: dark ? "dark" : "light",
          primary: { main: dark ? "#8acbc4" : "#146e6b" },
          secondary: { main: dark ? "#a4bdde" : "#42648e" },
          success: { main: dark ? "#799588" : "#4e7b67" },
          warning: { main: dark ? "#a59271" : "#8f7650" },
          error: { main: dark ? "#b3827b" : "#a9534d" },
          background: {
            default: dark ? "#101719" : "#f6fafc",
            paper: dark ? "#182225" : "#ffffff",
          },
          text: {
            primary: dark ? "#e2eaed" : "#20333c",
            secondary: dark ? "#afc0c4" : "#536b77",
          },
          divider: dark ? "#2d3b40" : "#dce7ec",
        },
        shape: { borderRadius: 12 },
        typography: {
          fontFamily: '"Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif',
          h4: { fontWeight: 700, fontSize: "1.6rem", letterSpacing: "-0.02em" },
          h5: { fontWeight: 650, fontSize: "1.22rem" },
          h6: { fontWeight: 650, fontSize: "1.05rem" },
          subtitle1: { fontWeight: 600 },
          button: { textTransform: "none", fontWeight: 600 },
          body2: { lineHeight: 1.65 },
        },
        components: {
          MuiButton: {
            defaultProps: { disableElevation: true },
            styleOverrides: { root: { borderRadius: 10, paddingInline: 16 } },
          },
          MuiChip: { styleOverrides: { root: { fontSize: 11, fontWeight: 550 } } },
          MuiOutlinedInput: { styleOverrides: { root: { fontSize: 14 } } },
          MuiPaper: {
            styleOverrides: {
              root: {
                backgroundImage: "none",
                backgroundColor: dark ? "#182225" : "#ffffff",
              },
            },
          },
          MuiTooltip: { defaultProps: { arrow: true } },
        },
      }),
    [dark],
  );

  useEffect(() => {
    document.documentElement.dataset.theme = dark ? "dark" : "light";
    document.querySelector('meta[name="theme-color"]')?.setAttribute("content", dark ? "#101719" : "#f6fafc");
  }, [dark]);
  // #endregion

  // #region State Sync (SSE + Visibility Fallback)
  const refreshInFlightRef = useRef(false);
  const refreshQueuedRef = useRef(false);

  const refresh = useCallback(async () => {
    if (refreshInFlightRef.current) {
      refreshQueuedRef.current = true;
      return;
    }
    refreshInFlightRef.current = true;
    try {
      do {
        refreshQueuedRef.current = false;
        const value = await api<StudioState>("/state");
        setState({ ...value, settings: { ...defaults, ...value.settings } });
        setConnected(true);
        setError("");
        setReady(true);
        setAuthOpen(false);
      } while (refreshQueuedRef.current);
    } catch (cause) {
      setConnected(false);
      const problem = cause as ApiError;
      if (problem.status === 401 || problem.status === 403) setAuthOpen(true);
      else setError(problem.message);
    } finally {
      refreshInFlightRef.current = false;
    }
  }, []);

  useEffect(() => {
    readToken();
    void refresh();
    const unsubscribe = subscribeEvents(() => void refresh());
    const timer = setInterval(() => {
      if (document.visibilityState === "visible") void refresh();
    }, 10000);
    return () => {
      unsubscribe();
      clearInterval(timer);
    };
  }, [refresh]);

  useEffect(() => {
    if (!ready) return;
    const prev = seenJobsRef.current;
    seenJobsRef.current = new Map(state.jobs.map((j) => [j.id, j.status]));
    if (prev) {
      const finished = state.jobs.find(
        (j) =>
          (j.status === "completed" || j.status === "review") &&
          prev.has(j.id) &&
          ["queued", "running"].includes(prev.get(j.id)!),
      );
      if (finished) {
        setCompletion(finished);
        setFailure(undefined);
      }
      const errored = state.jobs.find(
        (j) => j.status === "failed" && prev.has(j.id) && ["queued", "running"].includes(prev.get(j.id)!),
      );
      if (errored) {
        setFailure(errored);
        setCompletion(undefined);
      }
    }
  }, [state.jobs, ready]);

  useEffect(() => {
    if (!completion) return;
    const timer = window.setTimeout(() => setCompletion(undefined), 8000);
    return () => window.clearTimeout(timer);
  }, [completion]);
  // #endregion

  // #region Preflight & Model Preparation
  const cancelPreparation = () => {
    prepResolveRef.current?.(false);
    prepResolveRef.current = undefined;
    setPreparation(undefined);
    setPreparationError("");
  };

  useEffect(() => () => {
    prepResolveRef.current?.(false);
    prepResolveRef.current = undefined;
  }, []);

  const preflight: Preflight = async (input, context) => {
    if (Array.isArray(input) && !input.length) return true;
    const originRoute = routeRef.current;
    const query = Array.isArray(input) ? "" : "?" + new URLSearchParams(input);
    const caps = await api<CapabilitiesSnapshot>("/capabilities" + query);
    const requests = Array.isArray(input) ? input : caps.requested_operations;
    if (!requests) throw new Error("无法确认所需模型，请刷新工作室后重试。");
    if (originRoute !== routeRef.current || (context?.isCurrent && !context.isCurrent())) return false;
    const plan = modelPlan(caps, requests);
    if (!plan.blockers.length) return true;
    prepResolveRef.current?.(false);
    setPreparationBusy(false);
    setPreparationError("");
    setPreparation({ requests, plan, context });
    return new Promise<boolean>((resolve) => {
      prepResolveRef.current = resolve;
    });
  };

  const continuePreparation = async () => {
    if (!preparation || preparationBusy) return;
    const { requests, plan, context } = preparation;
    const resolver = prepResolveRef.current;
    if (!resolver) return;
    const isCurrent = () => resolver === prepResolveRef.current && (context?.isCurrent?.() ?? true);
    setPreparationBusy(true);
    setPreparationError("");
    try {
      const approved = plan.canDownload ? plan.models : [];
      const ready = await prepareModels(requests, approved, isCurrent, (progress) =>
        setPreparation({ requests, plan: progress, context }),
      );
      if (!ready || !isCurrent()) return;
      if (context?.assetId && context.revision) {
        const current = await api<{ revision: string }>(`/assets/${context.assetId}/${context.revisionPath || "project"}`);
        if (!isCurrent()) return;
        if (current.revision !== context.revision) throw new Error("工程已更新，请关闭此窗口，核对工程后重新操作。");
      }
      prepResolveRef.current = undefined;
      setPreparation(undefined);
      resolver(true);
    } catch (cause) {
      if (resolver === prepResolveRef.current) setPreparationError((cause as Error).message);
    } finally {
      if (resolver === prepResolveRef.current) {
        if (!isCurrent()) cancelPreparation();
        setPreparationBusy(false);
      }
    }
  };
  // #endregion

  // #region Routing & Navigation Guard
  const applyRoute = useCallback(
    (target: WorkspaceRoute, replaceHistory = false, library = state.library) => {
      let resolvedAsset = target.assetId ? library.find((a) => a.id === target.assetId) : undefined;
      if (resolvedAsset && target.page === "studio") {
        resolvedAsset = projectAsset(resolvedAsset, library);
        target = { ...target, assetId: resolvedAsset.id, tab: target.tab || "lyrics" };
      }
      if (target.page === "studio" && (!resolvedAsset || resolvedAsset.kind !== "project")) {
        target = { page: "library" };
      }
      cancelPreparation();
      setGuideOpen(false);
      pendingWorkspaceRef.current = undefined;
      setCompletion(undefined);
      if (target.page !== "library") window.scrollTo(0, 0);
      if (target.page !== "stage") setAutoPlayEntry("");
      setDirty(false);
      editActionsRef.current = undefined;
      setCurrentRoute(target);
      routeRef.current = target;

      const query = new URLSearchParams({
        page: target.page,
        ...(target.assetId ? { song: target.assetId } : {}),
        ...(target.tab ? { tab: target.tab } : {}),
        ...(target.task ? { task: target.task } : {}),
      });
      const url = `${window.location.pathname}${window.location.search}#${query}`;
      if (replaceHistory) history.replaceState({ workspace: target }, "", url);
      else history.pushState({ workspace: target }, "", url);

      if (target.assetId && target.page === "studio") {
        writeLocal("biliktv-last-studio", target);
      }
      if (resolvedAsset) {
        rememberSong(resolvedAsset.id, { openedAt: Date.now() }, true);
      }
    },
    [state.library],
  );

  const guardedNavigate = (action: () => void) => {
    if (dirty) {
      setNavError("");
      setPendingNav(() => action);
    } else {
      action();
    }
  };

  useEffect(() => {
    if (!ready || initialisedRef.current) return;
    initialisedRef.current = true;
    const params = new URLSearchParams(window.location.hash.slice(1));
    const requested = parseRoute({
      page: params.get("page") || undefined,
      assetId: params.get("song") || undefined,
      tab: params.get("tab") || undefined,
      task: params.get("task") || undefined,
    });
    const initial = requested || { page: "library" };
    applyRoute(initial, true);
    setGuideOpen(shouldStartGuide(initial.page, state.capabilities.packaged || import.meta.env.MODE === "release"));
  }, [ready, applyRoute, state.capabilities.packaged]);

  useEffect(() => {
    if (!dirty) return;
    const beforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = true;
    };
    window.addEventListener("beforeunload", beforeUnload);
    return () => window.removeEventListener("beforeunload", beforeUnload);
  }, [dirty]);

  useEffect(() => {
    const onPopState = (event: PopStateEvent) => {
      const target = parseRoute(event.state?.workspace);
      if (!target) return;
      if (dirty) {
        const curr = routeRef.current;
        history.pushState(
          { workspace: curr },
          "",
          `#${new URLSearchParams({ page: curr.page, ...(curr.assetId ? { song: curr.assetId } : {}), ...(curr.tab ? { tab: curr.tab } : {}), ...(curr.task ? { task: curr.task } : {}) })}`,
        );
        guardedNavigate(() => applyRoute(target, true));
      } else {
        applyRoute(target, true);
      }
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, [dirty, applyRoute]);

  const openStudio = (asset: Asset, tab: StudioTab = "mix", task?: WorkspaceTask) =>
    guardedNavigate(() => {
      const proj = projectAsset(asset, state.library);
      if (proj.kind === "project") {
        applyRoute({ page: "studio", assetId: proj.id, tab, ...(task ? { task } : {}) });
        return;
      }
      if (openingWorkspaceRef.current) return;
      openingWorkspaceRef.current = true;
      const origin = routeRef.current;
      void (async () => {
        try {
          const res = await post<{ asset?: Asset; job?: Job }>(`/assets/${asset.id}/workspace`);
          if (routeRef.current !== origin) {
            void refresh();
            return;
          }
          if (res.asset) {
            const nextLib = [res.asset, ...state.library.filter((item) => item.id !== res.asset!.id)];
            setState((prev) => ({ ...prev, library: nextLib }));
            rememberSong(res.asset.id, songContext(asset.id), true);
            applyRoute({ page: "studio", assetId: res.asset.id, tab, task }, false, nextLib);
          } else if (res.job) {
            pendingWorkspaceRef.current = { jobId: res.job.id, sourceId: asset.id, tab, task };
            handleNewJob(res.job);
            setNotice("正在准备工程，完成后会自动打开。");
          }
        } catch (cause) {
          setNotice((cause as Error).message);
        } finally {
          openingWorkspaceRef.current = false;
        }
      })();
    });

  useEffect(() => {
    const pending = pendingWorkspaceRef.current;
    if (!pending) return;
    const job = state.jobs.find((j) => j.id === pending.jobId);
    if (!job || ["queued", "running"].includes(job.status)) return;
    if (job.status === "completed" && !state.library.some((a) => a.id === job.asset_id)) return;
    pendingWorkspaceRef.current = undefined;
    if (job.status === "completed" && job.asset_id && !dirty) {
      rememberSong(job.asset_id, songContext(pending.sourceId), true);
      applyRoute({ page: "studio", assetId: job.asset_id, tab: pending.tab, task: pending.task });
      setNotice("");
    }
  }, [state.jobs, state.library, dirty, applyRoute]);
  // #endregion

  // #region Jobs & Queue Helpers
  const handleNewJob = (job: Job) => {
    setCompletion(undefined);
    setFailure(undefined);
    setState((prev) => ({ ...prev, jobs: [job, ...prev.jobs.filter((item) => item.id !== job.id)] }));
    void refresh();
  };

  const addQueue = async (asset: Asset) => {
    if (queueAddLocks.current.has(asset.id)) return;
    queueAddLocks.current.add(asset.id);
    try {
      const current = await api<SingingQueue>("/party/queue");
      const saved = await post<SingingQueue>("/party/queue", {
        operation: "add",
        revision: current.revision,
        request_id: newRequestId(),
        entry: { asset_id: asset.id },
      });
      setState((prev) => ({ ...prev, queue: saved }));
      setNotice(`已将「${asset.title}」加入欢唱队列`);
      return saved;
    } catch (cause) {
      setNotice((cause as Error).message);
    } finally {
      queueAddLocks.current.delete(asset.id);
    }
  };

  const singNow = (asset: Asset) =>
    guardedNavigate(() => {
      void (async () => {
        const origin = routeRef.current;
        const saved = await addQueue(asset);
        if (!saved || routeRef.current !== origin) return;
        const entry = saved.entries.at(-1);
        applyRoute({ page: "stage", assetId: asset.id });
        if (entry && !saved.entries.some((item) => ["current", "preparing"].includes(item.status))) {
          try {
            const started = await post<SingingQueue>("/party/queue", {
              operation: "start",
              revision: saved.revision,
              request_id: newRequestId(),
              entry_id: entry.id,
            });
            setState((prev) => ({ ...prev, queue: started }));
            setAutoPlayEntry(entry.id);
          } catch (cause) {
            setNotice(`已加入队列，请点击开唱（${(cause as Error).message}）`);
          }
        }
      })();
    });

  const openJob = (job: Job) => {
    const dest = jobDestination(job, state.library);
    if (dest) guardedNavigate(() => applyRoute(dest.route));
    else void refresh();
  };
  // #endregion

  const studioAsset = useMemo(() => {
    if (currentRoute.page === "studio" && currentRoute.assetId) {
      return state.library.find((a) => a.id === currentRoute.assetId);
    }
    return undefined;
  }, [currentRoute, state.library]);

  const lastStudioTarget = useMemo(() => {
    const last = parseRoute(readLocal("biliktv-last-studio"));
    const fromSaved = last?.assetId ? state.library.find((a) => a.id === last.assetId && a.kind === "project") : undefined;
    if (fromSaved) return { asset: fromSaved, tab: last?.tab || ("mix" as StudioTab) };
    return undefined;
  }, [state.library]);

  const activeQueueCount = useMemo(
    () =>
      (state.queue?.entries || []).filter((e) => ["queued", "current", "preparing", "pending"].includes(e.status))
        .length,
    [state.queue],
  );
  const runningJobCount = processingJobs(state.jobs).length;

  useEffect(() => {
    if (runningJobCount === 0) return;
    const fastTimer = setInterval(() => {
      if (document.visibilityState === "visible") void refresh();
    }, 2000);
    return () => clearInterval(fastTimer);
  }, [runningJobCount, refresh]);

  const navItems: { id: StudioPage; label: string; short: string; icon: React.ReactNode }[] = [
    { id: "library", label: "我的曲库", short: "曲库", icon: <LibraryMusicRounded /> },
    { id: "stage", label: "欢唱房", short: "欢唱房", icon: <MicRounded /> },
    { id: "settings", label: "设置", short: "设置", icon: <SettingsOutlined /> },
  ];

  const isNavActive = (pageId: StudioPage) =>
    pageId === "library"
      ? currentRoute.page === "library" || currentRoute.page === "studio"
      : currentRoute.page === pageId;

  const handleNavClick = (pageId: StudioPage) => {
    if (pageId === currentRoute.page) return;
    guardedNavigate(() => applyRoute({ page: pageId }));
  };

  return (
    <ThemeProvider theme={theme}>
      <CssBaseline />
      <div className="app-shell">
        <aside className="sidebar">
          <a
            className="brand"
            href="#page=library"
            onClick={(e) => {
              e.preventDefault();
              handleNavClick("library");
            }}
          >
            <span className="brand-icon">
              <GraphicEqRounded />
            </span>
            <span>
              tiny<span className="brand-accent">-ktv</span>
              <small>本地卡拉OK工作室</small>
            </span>
          </a>

          <nav aria-label="主导航">
            {navItems.map((item) => (
              <button
                key={item.id}
                type="button"
                data-guide={item.id}
                aria-current={isNavActive(item.id) ? "page" : undefined}
                className={`nav-item ${isNavActive(item.id) ? "active" : ""}`}
                onClick={() => handleNavClick(item.id)}
              >
                {item.icon}
                <span>{item.label}</span>
                {item.id === "stage" && activeQueueCount > 0 && <span className="nav-count">{activeQueueCount}</span>}
              </button>
            ))}
          </nav>

          <div className="sidebar-footer">
            <span className={`connection-dot ${connected ? "online" : ""}`} />
            <span>{connected ? "本地服务运行中" : "正在重连本地服务…"}</span>
          </div>
        </aside>

        <div className="workspace">
          <header className="topbar">
            <div className="breadcrumb">
              {currentRoute.page === "studio" && studioAsset ? (
                <>
                  <button type="button" className="breadcrumb-link" onClick={() => handleNavClick("library")}>
                    我的曲库
                  </button>
                  <span>/</span>
                  <strong title={studioAsset.title}>{studioAsset.title}</strong>
                </>
              ) : (
                <>
                  <span>tiny-ktv</span>
                  <span>/</span>
                  <strong>{navItems.find((n) => n.id === currentRoute.page)?.label}</strong>
                </>
              )}
            </div>

            <div className="topbar-right">
              {lastStudioTarget && currentRoute.page !== "studio" && (
                <Chip
                  size="small"
                  variant="outlined"
                  icon={<TuneRounded />}
                  className="resume-edit"
                  title={lastStudioTarget.asset.title}
                  label={compact ? "继续编辑" : `继续编辑：${lastStudioTarget.asset.title.slice(0, 16)}${lastStudioTarget.asset.title.length > 16 ? "…" : ""}`}
                  onClick={() => openStudio(lastStudioTarget.asset, lastStudioTarget.tab)}
                />
              )}
              {!compact && currentStageSongId && currentRoute.page !== "stage" && (
                <Chip
                  size="small"
                  color="secondary"
                  icon={<MicRounded />}
                  label="返回欢唱房"
                  onClick={() => handleNavClick("stage")}
                />
              )}
              {ready && currentRoute.page === "library" && (
                <Chip
                  size="small"
                  variant="outlined"
                  color="primary"
                  icon={<SchoolOutlined />}
                  label="新手教程"
                  aria-haspopup="dialog"
                  onClick={() => setGuideOpen(true)}
                />
              )}
              {ready && (
                <Chip
                  size="small"
                  data-guide="jobs"
                  className="jobs-shortcut"
                  icon={<EqualizerRounded />}
                  color={runningJobCount > 0 ? "primary" : "default"}
                  variant={runningJobCount > 0 ? "filled" : "outlined"}
                  label={runningJobCount > 0 ? `${runningJobCount} 个任务处理中` : "任务记录"}
                  onClick={() => setJobsOpen(true)}
                />
              )}
            </div>
          </header>

          <main>
            {error && (
              <Alert severity="warning" sx={{ mb: 2 }} action={<Button onClick={() => void refresh()}>重试连接</Button>}>
                {error}
              </Alert>
            )}
            {failure && (
              <Alert
                severity="error"
                sx={{ mb: 2 }}
                onClose={() => setFailure(undefined)}
                action={
                  failure.retryable ? (
                    <Button
                      color="inherit"
                      size="small"
                      onClick={async () => {
                        const targetId = failure.id;
                        try {
                          if (!(await preflight({ check: "retry", target: targetId }, { label: "重试任务" }))) return;
                          setFailure(undefined);
                          handleNewJob(await post<Job>(`/jobs/${targetId}/retry`));
                        } catch (cause) {
                          setError((cause as Error).message);
                        }
                      }}
                    >
                      立即重试
                    </Button>
                  ) : undefined
                }
              >
                「{jobTitle(failure, state.library)}」处理未完成：{failure.error || "请检查网络或本地运行环境后重试"}
              </Alert>
            )}
            {completion &&
              (() => {
                const dest = jobDestination(completion, state.library);
                const sameActiveWorkbench =
                  currentRoute.page === "studio" &&
                  dest?.route.page === "studio" &&
                  dest.route.assetId === currentRoute.assetId &&
                  !dest.route.task &&
                  dest.route.tab === (currentRoute.tab || "mix");
                if (sameActiveWorkbench) return null;
                return (
                  <Alert
                    severity="success"
                    sx={{ mb: 2 }}
                    onClose={() => setCompletion(undefined)}
                    action={
                      <Button
                        size="small"
                        onClick={() => {
                          openJob(completion);
                          setCompletion(undefined);
                        }}
                      >
                        {dest?.label || "立即查看"}
                      </Button>
                    }
                  >
                    「{jobTitle(completion, state.library)}」处理已完成！
                  </Alert>
                );
              })()}

            <Suspense
              fallback={
                <div className="loading">
                  <CircularProgress />
                  <Typography color="text.secondary">正在加载界面…</Typography>
                </div>
              }
            >
              {!ready ? (
                <div className="loading">
                  <CircularProgress />
                  <Typography color="text.secondary">正在连接本地 tiny-ktv 服务…</Typography>
                </div>
              ) : (
                <>
                  {currentRoute.page === "library" && (
                    <LibraryView
                      assets={state.library}
                      jobs={state.jobs}
                      settings={state.settings}
                      capabilities={state.capabilities}
                      queue={state.queue}
                      onNotice={setNotice}
                      onOpenRoom={() => handleNavClick("stage")}
                      view={libraryState}
                      onView={(next) => {
                        setLibraryState(next);
                        rememberLibraryView(libraryState, next);
                      }}
                      onSing={singNow}
                      onOpenStudio={(asset, tab, task) => openStudio(asset, tab, task)}
                      onQueue={(asset) => void addQueue(asset)}
                      onJob={handleNewJob}
                      onOpenJob={openJob}
                      onOpenSettings={() => setLyricsSettingsOpen(true)}
                      preflight={preflight}
                      refresh={refresh}
                    />
                  )}

                  {currentRoute.page === "studio" && studioAsset && (
                    <SongStudio
                      key={studioAsset.id}
                      onRefresh={refresh}
                      asset={studioAsset}
                      assets={state.library}
                      settings={state.settings}
                      capabilities={state.capabilities}
                      jobs={state.jobs}
                      tab={currentRoute.tab || "lyrics"}
                      initialTask={currentRoute.task}
                      pauseAutoSave={Boolean(pendingNav || preparation)}
                      onTabChange={(nextTab) =>
                        guardedNavigate(() =>
                          applyRoute({ page: "studio", assetId: studioAsset.id, tab: nextTab }, nextTab === currentRoute.tab),
                        )
                      }
                      onBack={() => handleNavClick("library")}
                      onSing={singNow}
                      onDirty={setDirty}
                      onActions={onActions}
                      onJob={handleNewJob}
                      onOpenSettings={() => setLyricsSettingsOpen(true)}
                      preflight={preflight}
                    />
                  )}

                  {currentRoute.page === "settings" && (
                    <SettingsView
                      onOpenLyrics={() => setLyricsSettingsOpen(true)}
                      onDirty={setDirty}
                      onActions={onActions}
                      settings={state.settings}
                      capabilities={state.capabilities}
                      onSave={(saved) => setState((prev) => ({ ...prev, settings: saved }))}
                    />
                  )}

                  <div hidden={currentRoute.page !== "stage"}>
                    <PartyRoom
                      jobs={state.jobs}
                      onJob={handleNewJob}
                      preflight={preflight}
                      assets={state.library}
                      queue={state.queue}
                      settings={state.settings}
                      capabilities={state.capabilities}
                      suspended={currentRoute.page !== "stage"}
                      keyboardEnabled={currentRoute.page === "stage"}
                      autoPlayEntry={autoPlayEntry}
                      onQueue={(saved) => setState((prev) => ({ ...prev, queue: saved }))}
                      onAdd={addQueue}
                      onOpenStudio={(asset) => openStudio(asset, "mix")}
                      goLibrary={() => handleNavClick("library")}
                      setCurrentId={setCurrentStageSongId}
                      onRefresh={refresh}
                    />
                  </div>
                </>
              )}
            </Suspense>

            <footer className="page-footer">
              <span>tiny-ktv Studio</span>
              <span>本地制作 · 自由欢唱</span>
            </footer>
          </main>
        </div>

        {/* Mobile Bottom Navigation */}
        <nav className="mobile-nav" aria-label="移动端导航">
          {navItems.map((item) => (
            <button
              key={item.id}
              type="button"
              data-guide={item.id}
              aria-current={isNavActive(item.id) ? "page" : undefined}
              className={isNavActive(item.id) ? "active" : ""}
              onClick={() => handleNavClick(item.id)}
            >
              <Badge color="secondary" variant="dot" invisible={item.id !== "stage" || activeQueueCount === 0}>
                {item.icon}
              </Badge>
              <span>{item.short}</span>
            </button>
          ))}
        </nav>

        <Snackbar
          key={notice}
          open={!!notice}
          autoHideDuration={5500}
          onClose={(_, reason) => { if (reason !== "clickaway") setNotice(""); }}
          anchorOrigin={{ vertical: "bottom", horizontal: "center" }}
          sx={{ bottom: { xs: "calc(88px + env(safe-area-inset-bottom))", md: 24 } }}
          message={notice}
          action={<Button color="inherit" size="small" onClick={() => setNotice("")}>关闭</Button>}
        />

        {guideOpen && !authOpen && (
          <GettingStarted
            onClose={() => {
              rememberGuide();
              setGuideOpen(false);
            }}
          />
        )}

        {lyricsSettingsOpen && (
          <Suspense fallback={<Dialog open><DialogContent>正在读取搜词设置…</DialogContent></Dialog>}>
            <LyricsSettingsDialog
              onClose={() => setLyricsSettingsOpen(false)}
              onSaved={() => {
                setLyricsSettingsOpen(false);
                setNotice("搜词配置已保存");
                void refresh();
              }}
            />
          </Suspense>
        )}

        <Dialog open={Boolean(preparation)} onClose={cancelPreparation} fullWidth maxWidth="sm">
          <DialogTitle>
            {preparation?.plan.canDownload ? "准备本地模型" : "检查运行环境"} · {preparation?.context?.label || "处理"}
          </DialogTitle>
          <DialogContent>
            {preparationError && (
              <Alert severity="error" sx={{ mb: 2 }}>
                {preparationError}
              </Alert>
            )}
            {preparation && <ModelPreparationPanel plan={preparation.plan} busy={preparationBusy} />}
          </DialogContent>
          <DialogActions>
            <Button onClick={cancelPreparation}>{preparationBusy ? "取消操作" : "稍后再说"}</Button>
            <Button variant="contained" disabled={preparationBusy} onClick={() => void continuePreparation()}>
              {preparationBusy ? "正在准备…" : preparation?.plan.canDownload ? "下载并继续" : "重新检查并继续"}
            </Button>
          </DialogActions>
        </Dialog>

        {/* Unsaved Changes Navigation Guard */}
        <Dialog open={Boolean(pendingNav)} onClose={() => !navSaving && setPendingNav(undefined)} maxWidth="xs" fullWidth>
          <DialogTitle>{dirty ? "保存更改后离开？" : "更改已保存，继续离开？"}</DialogTitle>
          <DialogContent>
            {dirty && (
              <Typography variant="body2" color="text.secondary">
                {currentRoute.page === "settings" ? "使用偏好" : "当前歌曲"}有未保存的更改。
              </Typography>
            )}
            {dirty && navError && (
              <Alert severity="error" sx={{ mt: 2 }}>
                {navError}
              </Alert>
            )}
          </DialogContent>
          <DialogActions disableSpacing sx={{ gap: 1, "@media(max-width:400px)": { flexDirection: "column-reverse", alignItems: "stretch" } }}>
            <Button disabled={navSaving} onClick={() => setPendingNav(undefined)}>
              留在此页
            </Button>
            {dirty && (
              <Button
                color="inherit"
                disabled={navSaving}
                onClick={() => {
                  if (editActionsRef.current?.isSaving?.()) {
                    setNavError("保存请求已发出，请等它完成后再操作。");
                    return;
                  }
                  editActionsRef.current?.discard();
                  setPendingNav(undefined);
                  pendingNav?.();
                }}
              >
                放弃修改
              </Button>
            )}
            <Button
              variant="contained"
              disabled={navSaving || !editActionsRef.current}
              onClick={async () => {
                setNavSaving(true);
                setNavError("");
                try {
                  if (dirty) await editActionsRef.current!.save();
                  const action = pendingNav;
                  setPendingNav(undefined);
                  action?.();
                } catch (cause) {
                  setNavError((cause as Error).message);
                } finally {
                  setNavSaving(false);
                }
              }}
            >
              {navSaving ? "正在保存…" : dirty ? "保存并离开" : "继续离开"}
            </Button>
          </DialogActions>
        </Dialog>

        {/* Global Job History Dialog */}
        <Dialog open={jobsOpen} onClose={() => setJobsOpen(false)} fullWidth maxWidth="md">
          <DialogTitle>后台任务</DialogTitle>
          <DialogContent>
            <Stack sx={{ pt: 1 }}>
              <JobListPanel
                preflight={preflight}
                history
                jobs={state.jobs}
                assets={state.library}
                onOpenJob={(job) => {
                  setJobsOpen(false);
                  openJob(job);
                }}
                onRefresh={refresh}
              />
            </Stack>
          </DialogContent>
          <DialogActions>
            <Button onClick={() => setJobsOpen(false)}>关闭</Button>
          </DialogActions>
        </Dialog>

        {/* Remote Access Token Dialog */}
        <Dialog open={authOpen} fullWidth maxWidth="xs">
          <DialogTitle>输入访问令牌</DialogTitle>
          <DialogContent>
            <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
              请使用主机「设置 → 网络与维护」中的多设备管理链接打开，或粘贴访问令牌。
            </Typography>
            <TextField
              fullWidth
              autoFocus
              type="password"
              size="small"
              label="访问令牌 (Bearer Token)"
              value={tokenInput}
              onChange={(e) => setTokenInput(e.target.value)}
              autoComplete="off"
            />
          </DialogContent>
          <DialogActions>
            <Button
              variant="contained"
              disabled={!tokenInput.trim()}
              onClick={() => {
                setToken(tokenInput);
                void refresh();
              }}
            >
              连接工作室
            </Button>
          </DialogActions>
        </Dialog>
      </div>
    </ThemeProvider>
  );
}
