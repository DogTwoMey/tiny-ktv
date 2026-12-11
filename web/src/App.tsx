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
  SettingsOutlined,
  TuneRounded,
} from "@mui/icons-material";
import { api, ApiError, post, readToken, setToken, subscribeEvents } from "./api";
import {
  blockerLabels,
  operationBlockers,
  type Blocker,
  type CapabilitiesSnapshot,
  type OperationContext,
  type OperationRequest,
  type Preflight,
} from "./capabilities";
import LibraryView, { JobListPanel } from "./features/library/LibraryView";
import PartyRoom from "./features/room/PartyRoom";
import RuntimePanel from "./features/settings/RuntimePanel";
import { jobDestination, jobTitle, processingJobs, projectAsset } from "./jobs";
import { newRequestId, type SingingQueue } from "./party";
import { defaults, type Asset, type Job, type StudioPage, type StudioState, type StudioTab, type WorkspaceTask } from "./types";
import {
  libraryView,
  parseRoute,
  readLocal,
  readSession,
  rememberSong,
  songContext,
  writeLocal,
  writeSession,
  type EditActions,
  type LibraryFilterState,
  type WorkspaceRoute,
} from "./workspace";

const SongStudio = lazy(() => import("./features/studio/SongStudio"));
const SettingsView = lazy(() => import("./features/settings/SettingsView"));

const EMPTY_STATE: StudioState = {
  jobs: [],
  library: [],
  settings: defaults,
  capabilities: { sources: [], bilibili: false, dlna: false },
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
  const [libraryState, setLibraryState] = useState(() => libraryView(readSession("biliktv-library-view")));
  const [dirty, setDirty] = useState(false);
  const [pendingNav, setPendingNav] = useState<(() => void) | undefined>(undefined);
  const [navSaving, setNavSaving] = useState(false);
  const [navError, setNavError] = useState("");
  const [jobsOpen, setJobsOpen] = useState(false);
  const [authOpen, setAuthOpen] = useState(false);
  const [tokenInput, setTokenInput] = useState("");
  const [currentStageSongId, setCurrentStageSongId] = useState("");
  const [autoPlayEntry, setAutoPlayEntry] = useState("");
  const [preparation, setPreparation] = useState<{
    requests: OperationRequest[];
    blockers: Blocker[];
    context?: OperationContext;
    snapshot?: CapabilitiesSnapshot;
  }>();
  const [preparationBusy, setPreparationBusy] = useState(false);
  const [preparationError, setPreparationError] = useState("");

  const routeRef = useRef<WorkspaceRoute>(currentRoute);
  const editActionsRef = useRef<EditActions | undefined>(undefined);
  const prepResolveRef = useRef<((ok: boolean) => void) | undefined>(undefined);
  const initialisedRef = useRef(false);
  const seenJobsRef = useRef<Map<string, string> | undefined>(undefined);
  const pendingWorkspaceRef = useRef<{ jobId: string; sourceId: string; tab: StudioTab } | undefined>(undefined);
  const openingWorkspaceRef = useRef(false);
  const queueAddLocks = useRef(new Set<string>());

  routeRef.current = currentRoute;
  const onActions = useCallback((actions: EditActions) => {
    editActionsRef.current = actions;
  }, []);

  // #region Theme
  const systemDark = useMediaQuery("(prefers-color-scheme: dark)");
  const dark = state.settings.theme === "system" ? systemDark : state.settings.theme === "dark";
  const theme = useMemo(
    () =>
      createTheme({
        palette: {
          mode: dark ? "dark" : "light",
          primary: { main: dark ? "#8fa6af" : "#3b7794" },
          secondary: { main: dark ? "#8da39a" : "#527d71" },
          success: { main: dark ? "#799588" : "#4e7b67" },
          warning: { main: dark ? "#a59271" : "#8f7650" },
          error: { main: dark ? "#b3827b" : "#a9534d" },
          background: {
            default: dark ? "#101719" : "#f6fafc",
            paper: dark ? "#182225" : "#ffffff",
          },
          text: {
            primary: dark ? "#e2eaed" : "#20333c",
            secondary: dark ? "#8e9fa5" : "#6c818b",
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

  useEffect(() => () => prepResolveRef.current?.(false), []);

  const preflight: Preflight = async (requests, context) => {
    if (!requests.length) return true;
    const originRoute = routeRef.current;
    const caps = await api<CapabilitiesSnapshot>("/capabilities");
    if (originRoute !== routeRef.current || (context?.isCurrent && !context.isCurrent())) return false;
    // Cached weights on disk are verified by the worker subprocess on launch without blocking UI.
    const blockers = operationBlockers(caps.operations, requests).filter((b) => b.code !== "unverified_weights");
    if (!blockers.length) return true;
    prepResolveRef.current?.(false);
    setPreparationError("");
    setPreparation({ requests, blockers, context, snapshot: caps });
    return new Promise<boolean>((resolve) => {
      prepResolveRef.current = resolve;
    });
  };

  const continuePreparation = async () => {
    if (!preparation || preparationBusy) return;
    const pending = preparation;
    const resolver = prepResolveRef.current;
    setPreparationBusy(true);
    setPreparationError("");
    try {
      const caps = await api<CapabilitiesSnapshot>("/capabilities");
      if (resolver !== prepResolveRef.current) return;
      const blockers = operationBlockers(caps.operations, pending.requests).filter((b) => b.code !== "unverified_weights");
      if (blockers.length) {
        setPreparation({ ...pending, blockers, snapshot: caps });
        return;
      }
      prepResolveRef.current = undefined;
      setPreparation(undefined);
      resolver?.(true);
    } catch (cause) {
      if (resolver === prepResolveRef.current) setPreparationError((cause as Error).message);
    } finally {
      setPreparationBusy(false);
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
      setCompletion(undefined);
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
    applyRoute(requested || { page: "library" }, true);
  }, [ready, applyRoute]);

  useEffect(() => {
    const onPopState = (event: PopStateEvent) => {
      const target = parseRoute(event.state?.workspace);
      if (!target) return;
      if (dirty) {
        const curr = routeRef.current;
        history.pushState(
          { workspace: curr },
          "",
          `#${new URLSearchParams({ page: curr.page, ...(curr.assetId ? { song: curr.assetId } : {}), ...(curr.tab ? { tab: curr.tab } : {}) })}`,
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
      void (async () => {
        try {
          const res = await post<{ asset?: Asset; job?: Job }>(`/assets/${asset.id}/workspace`);
          if (res.asset) {
            const nextLib = [res.asset, ...state.library.filter((item) => item.id !== res.asset!.id)];
            setState((prev) => ({ ...prev, library: nextLib }));
            rememberSong(res.asset.id, songContext(asset.id), true);
            applyRoute({ page: "studio", assetId: res.asset.id, tab }, false, nextLib);
          } else if (res.job) {
            pendingWorkspaceRef.current = { jobId: res.job.id, sourceId: asset.id, tab };
            handleNewJob(res.job);
            setNotice("正在为该媒体初始化可编辑工作台，稍候将自动打开…");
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
      applyRoute({ page: "studio", assetId: job.asset_id, tab: pending.tab });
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
        const saved = await addQueue(asset);
        if (!saved) return;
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
    { id: "stage", label: "KTV 欢唱房", short: "欢唱房", icon: <MicRounded /> },
    { id: "settings", label: "设置与模型", short: "设置", icon: <SettingsOutlined /> },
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
              Bili<span className="brand-accent">KTV</span>
              <small>本地卡拉OK工作室</small>
            </span>
          </a>

          <div className="nav-label">主功能区</div>
          <nav aria-label="主导航">
            {navItems.map((item) => (
              <button
                key={item.id}
                type="button"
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
                  <strong>{studioAsset.title}</strong>
                </>
              ) : (
                <>
                  <span>BiliKTV</span>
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
                  label={`继续编辑：${lastStudioTarget.asset.title.slice(0, 16)}${lastStudioTarget.asset.title.length > 16 ? "…" : ""}`}
                  onClick={() => openStudio(lastStudioTarget.asset, lastStudioTarget.tab)}
                />
              )}
              {currentStageSongId && currentRoute.page !== "stage" && (
                <Chip
                  size="small"
                  color="secondary"
                  icon={<MicRounded />}
                  label="返回正在演唱"
                  onClick={() => handleNavClick("stage")}
                />
              )}
              {(runningJobCount > 0 || state.jobs.length > 0) && (
                <Chip
                  size="small"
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
            {notice && (
              <Alert severity="info" sx={{ mb: 2 }} onClose={() => setNotice("")}>
                {notice}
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
                        setFailure(undefined);
                        try {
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
                  <Typography color="text.secondary">正在连接本地 BiliKTV 服务…</Typography>
                </div>
              ) : (
                <>
                  {currentRoute.page === "library" && (
                    <LibraryView
                      assets={state.library}
                      jobs={state.jobs}
                      settings={state.settings}
                      capabilities={state.capabilities}
                      view={libraryState}
                      onView={(next: LibraryFilterState) => {
                        setLibraryState(next);
                        writeSession("biliktv-library-view", next);
                      }}
                      onSing={singNow}
                      onOpenStudio={(asset, tab, task) => openStudio(asset, tab, task)}
                      onQueue={(asset) => void addQueue(asset)}
                      onJob={handleNewJob}
                      onOpenJob={openJob}
                      onOpenSettings={() => handleNavClick("settings")}
                      preflight={preflight}
                      refresh={refresh}
                    />
                  )}

                  {currentRoute.page === "studio" && studioAsset && (
                    <SongStudio
                      key={studioAsset.id}
                      asset={studioAsset}
                      assets={state.library}
                      settings={state.settings}
                      capabilities={state.capabilities}
                      jobs={state.jobs}
                      tab={currentRoute.tab || "lyrics"}
                      initialTask={currentRoute.task}
                      onTabChange={(nextTab) =>
                        guardedNavigate(() =>
                          applyRoute({ page: "studio", assetId: studioAsset.id, tab: nextTab }),
                        )
                      }
                      onBack={() => handleNavClick("library")}
                      onSing={singNow}
                      onDirty={setDirty}
                      onActions={onActions}
                      onJob={handleNewJob}
                      onOpenSettings={() => handleNavClick("settings")}
                      preflight={preflight}
                    />
                  )}

                  {currentRoute.page === "settings" && (
                    <SettingsView
                      settings={state.settings}
                      capabilities={state.capabilities}
                      onSave={(saved) => setState((prev) => ({ ...prev, settings: saved }))}
                    />
                  )}

                  <div hidden={currentRoute.page !== "stage"}>
                    <PartyRoom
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
                    />
                  </div>
                </>
              )}
            </Suspense>

            <footer className="page-footer">
              <span>BiliKTV STUDIO</span>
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

        {/* AI Model Preflight Dialog */}
        <Dialog open={Boolean(preparation)} onClose={cancelPreparation} fullWidth maxWidth="lg">
          <DialogTitle>开始「{preparation?.context?.label || "处理"}」前需要准备本地 AI 模型</DialogTitle>
          <DialogContent>
            {preparationError && (
              <Alert severity="error" sx={{ mb: 2 }}>
                {preparationError}
              </Alert>
            )}
            <Alert severity="info" sx={{ mb: 2 }}>
              {preparation?.blockers.map((b, idx) => (
                <div key={idx}>{blockerLabels[b.code] || blockerLabels.unavailable}</div>
              ))}
            </Alert>
            {preparation && (
              <RuntimePanel
                initialSnapshot={preparation.snapshot}
                preferredModel={
                  preparation.requests.find((r) => ["transcribe", "align"].includes(r.id))?.model_id ||
                  state.settings.model
                }
                focusModel={
                  preparation.blockers.find((b) => b.model_id)?.model_id ||
                  preparation.requests.find((r) => r.model_id)?.model_id
                }
              />
            )}
          </DialogContent>
          <DialogActions>
            <Button onClick={cancelPreparation}>稍后再说</Button>
            <Button variant="contained" disabled={preparationBusy} onClick={() => void continuePreparation()}>
              {preparationBusy ? "正在检查…" : "模型已就绪，继续执行"}
            </Button>
          </DialogActions>
        </Dialog>

        {/* Unsaved Changes Navigation Guard */}
        <Dialog open={Boolean(pendingNav)} onClose={() => !navSaving && setPendingNav(undefined)} maxWidth="xs" fullWidth>
          <DialogTitle>尚未完成保存</DialogTitle>
          <DialogContent>
            <Typography variant="body2" color="text.secondary">
              当前歌曲还有刚改动的修改尚未完成保存，是否在离开前立即保存？
            </Typography>
            {navError && (
              <Alert severity="error" sx={{ mt: 2 }}>
                {navError}
              </Alert>
            )}
          </DialogContent>
          <DialogActions>
            <Button disabled={navSaving} onClick={() => setPendingNav(undefined)}>
              留在此页
            </Button>
            <Button
              color="inherit"
              disabled={navSaving}
              onClick={() => {
                editActionsRef.current?.discard();
                const action = pendingNav;
                setPendingNav(undefined);
                action?.();
              }}
            >
              放弃修改
            </Button>
            <Button
              variant="contained"
              disabled={navSaving || !editActionsRef.current}
              onClick={async () => {
                setNavSaving(true);
                setNavError("");
                try {
                  await editActionsRef.current!.save();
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
              {navSaving ? "正在保存…" : "保存并跳转"}
            </Button>
          </DialogActions>
        </Dialog>

        {/* Global Job History Dialog */}
        <Dialog open={jobsOpen} onClose={() => setJobsOpen(false)} fullWidth maxWidth="md">
          <DialogTitle>后台任务中心</DialogTitle>
          <DialogContent>
            <Stack sx={{ pt: 1 }}>
              <JobListPanel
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
              请使用主机「系统设置 → 存储、网络与诊断」中的多设备管理链接打开，或粘贴访问令牌。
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
