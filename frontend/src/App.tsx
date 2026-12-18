import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import {
  ApiError,
  createRun,
  fileUrl,
  getPageText,
  getGoogleExportResult,
  getPackArchive,
  getRun,
  getRunFiles,
  googleExportUrl,
} from "./api";
import type { GeneratedFile, Improvement, Priority, RunProgress, RunStage } from "./types";

// Keep progress labels in the same order as the backend pipeline stages.
const stages: { id: RunStage; label: string; detail: string }[] = [
  { id: "crawl", label: "Crawl", detail: "Reading pages allowed by robots.txt" },
  { id: "analyze", label: "Analyze", detail: "Checking each page against its source" },
  { id: "synthesize", label: "Synthesize", detail: "Building the site model and recommendations" },
  { id: "build", label: "Build", detail: "Writing the individual Rebuild Pack files" },
];

// These options drive the recommendation filter shown after a run completes.
const priorityOptions: { value: "all" | Priority; label: string }[] = [
  { value: "all", label: "All priorities" },
  { value: "high", label: "High" },
  { value: "medium", label: "Medium" },
  { value: "low", label: "Low" },
];

/** Coordinate the crawl form, live progress, generated files, and export actions. */
function App() {
  const [url, setUrl] = useState("");
  const [maxPages, setMaxPages] = useState(50);
  const [outputLanguage, setOutputLanguage] = useState("");
  const [renderJs, setRenderJs] = useState(true);
  const [authorized, setAuthorized] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [run, setRun] = useState<RunProgress | null>(null);
  const [files, setFiles] = useState<GeneratedFile[]>([]);
  const [priorityFilter, setPriorityFilter] = useState<"all" | Priority>("all");
  const [formError, setFormError] = useState<string | null>(null);
  const [resultsError, setResultsError] = useState<string | null>(null);
  const [archiveLoading, setArchiveLoading] = useState(false);
  const [sheetsLoading, setSheetsLoading] = useState(false);
  const [sheetsUrl, setSheetsUrl] = useState<string | null>(null);
  const [sheetsMessage, setSheetsMessage] = useState<string | null>(null);
  const loadedResultsFor = useRef<string | null>(null);
  const mapFrameRef = useRef<HTMLIFrameElement | null>(null);

  /** Refresh run progress and load its output list once it completes. */
  const loadSnapshot = useCallback(async (runId: string) => {
    try {
      const snapshot = await getRun(runId);
      setRun(snapshot);
      if (snapshot.status === "completed" && loadedResultsFor.current !== runId) {
        const generatedFiles = await getRunFiles(runId);
        setFiles(generatedFiles);
        loadedResultsFor.current = runId;
      }
      if (snapshot.status === "failed") setResultsError(snapshot.error_message || "This run failed.");
    } catch (error) {
      setResultsError(error instanceof Error ? error.message : "Run status could not be loaded.");
    }
  }, []);

  // Subscribe to server events and retain polling as a recovery path for dropped streams.
  useEffect(() => {
    if (!run || run.status === "completed" || run.status === "failed" || run.status === "cancelled") {
      return;
    }
    const source = new EventSource(`/runs/${encodeURIComponent(run.run_id)}/events`);
    /** Apply a progress event and stop listening after the run reaches a terminal state. */
    const handleProgress = (event: MessageEvent<string>) => {
      try {
        const next = JSON.parse(event.data) as RunProgress;
        setRun(next);
        if (next.status === "completed" || next.status === "failed" || next.status === "cancelled") {
          source.close();
          void loadSnapshot(next.run_id);
        }
      } catch {
        setResultsError("Progress updates could not be read. Run status will keep refreshing.");
      }
    };
    source.addEventListener("progress", handleProgress as EventListener);
    source.onerror = () => {
      void loadSnapshot(run.run_id);
    };
    const refresh = window.setInterval(() => void loadSnapshot(run.run_id), 5000);
    return () => {
      source.close();
      window.clearInterval(refresh);
    };
  }, [run?.run_id, run?.status, loadSnapshot]);

  // The sandboxed content map can request only page text from the current completed run.
  useEffect(() => {
    /** Validate a content-map message before returning the requested page text. */
    function handleMapMessage(event: MessageEvent<unknown>) {
      const target = mapFrameRef.current?.contentWindow;
      // The sandbox gives the map an opaque origin; accept messages only from this iframe.
      if (!target || event.source !== target) return;
      if (!event.data || typeof event.data !== "object") return;
      const request = event.data as Record<string, unknown>;
      if (
        request.type !== "rebuild-pack:request-page-text" ||
        typeof request.page_id !== "string" ||
        !/^[A-Za-z0-9_-]{1,64}$/.test(request.page_id) ||
        typeof request.request_id !== "string" ||
        !/^\d{1,10}$/.test(request.request_id)
      ) return;

      const runId = run?.run_id;
      if (!runId || run.status !== "completed") return;
      const { page_id: pageId, request_id: requestId } = request as {
        page_id: string;
        request_id: string;
      };
      void getPageText(runId, pageId)
        .then((text) => {
          target.postMessage(
            { type: "rebuild-pack:page-text", page_id: pageId, request_id: requestId, text },
            "*",
          );
        })
        .catch(() => {
          target.postMessage(
            {
              type: "rebuild-pack:page-text",
              page_id: pageId,
              request_id: requestId,
              text: "The extracted text could not be loaded. Try selecting the page again.",
            },
            "*",
          );
        });
    }

    window.addEventListener("message", handleMapMessage);
    return () => window.removeEventListener("message", handleMapMessage);
  }, [run?.run_id, run?.status]);

  // Restore the run context and show a result message after Google's OAuth redirect.
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const exportStatus = params.get("google_export");
    if (!exportStatus) return;

    const pendingRunId = window.sessionStorage.getItem("google_export_run");
    // sessionStorage is scoped by port; use the callback's run ID if OAuth changed origins.
    const returnedRunId = params.get("run_id");
    const pendingUrl = window.sessionStorage.getItem("google_export_source_url");
    const runId = pendingRunId || returnedRunId;
    window.sessionStorage.removeItem("google_export_run");
    window.sessionStorage.removeItem("google_export_source_url");
    window.history.replaceState({}, "", window.location.pathname);
    if (pendingUrl) setUrl(pendingUrl);
    if (runId) void loadSnapshot(runId);

    if (exportStatus === "success") {
      setSheetsLoading(true);
      void getGoogleExportResult()
        .then((result) => {
          if (!runId && result.run_id) void loadSnapshot(result.run_id);
          if (!pendingUrl && result.source_url) setUrl(result.source_url);
          if (result.status === "success" && result.spreadsheet_url) {
            setSheetsUrl(result.spreadsheet_url);
            setSheetsMessage("Your private spreadsheet is ready.");
          } else if (result.status === "cleanup_failed") {
            setSheetsMessage(
              "The export did not finish. An incomplete private spreadsheet may remain in your Google Drive.",
            );
          } else {
            setSheetsMessage("Google Sheets could not complete the export. Try again.");
          }
        })
        .catch((error) => {
          setSheetsMessage(error instanceof Error ? error.message : "The export result could not be loaded.");
        })
        .finally(() => setSheetsLoading(false));
    } else if (exportStatus === "cleanup_failed") {
      setSheetsMessage(
        "The export did not finish. An incomplete private spreadsheet may remain in your Google Drive.",
      );
    } else if (exportStatus === "cancelled") {
      setSheetsMessage("Google authorization was cancelled. Your pack is still available to download.");
    } else if (exportStatus === "unavailable") {
      setSheetsMessage("Google Sheets export is not configured on this server yet.");
    } else if (exportStatus === "run_unavailable") {
      setSheetsMessage("This pack has expired or is no longer available in this browser session.");
    } else if (exportStatus === "not_ready") {
      setSheetsMessage("Wait for the pack to finish before exporting it to Google Sheets.");
    } else if (exportStatus === "in_progress") {
      setSheetsMessage("A Google Sheets export for this pack is already in progress. Wait for it to finish.");
    } else {
      setSheetsMessage("Google Sheets could not complete the export. Check the setup and try again.");
    }
  }, [loadSnapshot]);

  // Filter the server recommendations locally without changing the run result.
  const filteredImprovements = useMemo(() => {
    const items = run?.improvements ?? [];
    return priorityFilter === "all" ? items : items.filter((item) => item.priority === priorityFilter);
  }, [priorityFilter, run?.improvements]);

  /** Validate the form state and start a new authorized crawl. */
  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!authorized || submitting) return;
    setSubmitting(true);
    setFormError(null);
    setResultsError(null);
    setSheetsUrl(null);
    setSheetsMessage(null);
    setRun(null);
    setFiles([]);
    loadedResultsFor.current = null;
    try {
      const accepted = await createRun({
        url: url.trim(),
        max_pages: maxPages,
        max_depth: 3,
        render_js: renderJs,
        output_language: outputLanguage.trim() || null,
        authorization_confirmed: true,
      });
      await loadSnapshot(accepted.run_id);
    } catch (error) {
      setFormError(errorMessage(error));
    } finally {
      setSubmitting(false);
    }
  }

  /** Clear the completed result so the user can submit another site. */
  function startAnotherRun() {
    setRun(null);
    setFiles([]);
    setFormError(null);
    setResultsError(null);
    setSheetsUrl(null);
    setSheetsMessage(null);
    loadedResultsFor.current = null;
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  const mapFile = files.find((file) => file.path === "content-map.html");

  /** Download the completed pack and release the temporary browser object URL. */
  async function handleArchiveDownload() {
    if (!run || archiveLoading) return;
    setArchiveLoading(true);
    setResultsError(null);
    try {
      const blob = await getPackArchive(run.run_id);
      const objectUrl = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = objectUrl;
      anchor.download = `rebuild-pack-${run.run_id.slice(0, 8)}.zip`;
      document.body.append(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
    } catch (error) {
      setResultsError(error instanceof Error ? error.message : "The pack archive could not be downloaded.");
    } finally {
      setArchiveLoading(false);
    }
  }

  /** Save the run context before redirecting the user to Google OAuth. */
  function beginSheetsExport() {
    if (!run || sheetsLoading) return;
    setSheetsUrl(null);
    setSheetsMessage(null);
    window.sessionStorage.setItem("google_export_run", run.run_id);
    window.sessionStorage.setItem("google_export_source_url", url);
    window.location.assign(googleExportUrl(run.run_id));
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <a className="brand" href="/" aria-label="Rebuild Pack Generator home">
          <span className="brand-mark" aria-hidden="true">
            <svg viewBox="0 0 28 28" fill="none">
              <path d="M6 20.5c.7-7.2 5.1-12 15.5-13-1 10.4-5.7 14.8-13 15.5" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
              <path d="M7 21c2.8-3.3 6.3-6.1 11.3-9.1" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
            </svg>
          </span>
          <span>Rebuild Pack</span>
        </a>
        <div className="topbar-note">
          <span className="status-dot" aria-hidden="true" />
          Evidence-grounded site documentation
        </div>
      </header>

      <main className="main-content">
        <section className="intro" aria-labelledby="page-title">
          <div className="intro-copy">
            <h1 id="page-title">A clear starting point for your rebuild.</h1>
            <p className="intro-description">
              Map the public pages, understand what they contain, and get a practical set of files for the next build.
            </p>
          </div>
          <div className="intro-rule" aria-hidden="true">
            <span />
            <span />
            <span />
            <span />
          </div>
        </section>

        {!run && (
          <section className="request-section" aria-labelledby="request-heading">
            <div className="section-heading">
              <div>
                <h2 id="request-heading">Start a site analysis</h2>
                <p>Use a public site you own or have permission to analyze.</p>
              </div>
              <span className="step-label">One URL · Individual files</span>
            </div>

            <form className="request-form" onSubmit={handleSubmit}>
              <div className="field-block">
                <label htmlFor="site-url">Website URL</label>
                <div className="url-input-wrap">
                  <svg viewBox="0 0 20 20" fill="none" aria-hidden="true">
                    <circle cx="10" cy="10" r="7.25" stroke="currentColor" strokeWidth="1.5" />
                    <path d="M2.9 10h14.2M10 2.75c1.8 1.9 2.7 4.3 2.7 7.25S11.8 15.35 10 17.25C8.2 15.35 7.3 12.95 7.3 10S8.2 4.65 10 2.75Z" stroke="currentColor" strokeWidth="1.35" />
                  </svg>
                  <input
                    id="site-url"
                    type="url"
                    name="url"
                    placeholder="https://example.com"
                    value={url}
                    onChange={(event) => setUrl(event.target.value)}
                    required
                    autoComplete="url"
                    spellCheck={false}
                    aria-describedby="url-help"
                  />
                </div>
                <p className="field-help" id="url-help">Only public pages allowed by the site’s robots.txt are included.</p>
              </div>

              <div className="form-options">
                <div className="field-block">
                  <label htmlFor="max-pages">Page limit</label>
                  <div className="select-wrap">
                    <select
                      id="max-pages"
                      value={maxPages}
                      onChange={(event) => setMaxPages(Number(event.target.value))}
                    >
                      {[1, 10, 20, 50, 100].map((count) => (
                        <option value={count} key={count}>
                          {count} {count === 1 ? "page" : "pages"}
                        </option>
                      ))}
                    </select>
                    <svg viewBox="0 0 16 16" fill="none" aria-hidden="true">
                      <path d="m4 6 4 4 4-4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
                    </svg>
                  </div>
                </div>
                <div className="field-block">
                  <label htmlFor="output-language">Output language <span>Optional</span></label>
                  <input
                    id="output-language"
                    type="text"
                    inputMode="text"
                    autoCapitalize="off"
                    autoCorrect="off"
                    placeholder="For example, pt-BR"
                    value={outputLanguage}
                    onChange={(event) => setOutputLanguage(event.target.value)}
                    aria-describedby="language-help"
                  />
                  <p className="field-help" id="language-help">Leave blank to use the language detected on the site.</p>
                </div>
              </div>

              <label className="check-row" htmlFor="render-js">
                <input
                  id="render-js"
                  type="checkbox"
                  checked={renderJs}
                  onChange={(event) => setRenderJs(event.target.checked)}
                />
                <span className="custom-check" aria-hidden="true">
                  <svg viewBox="0 0 16 16" fill="none"><path d="m3.5 8.2 2.8 2.7 6.3-6" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" /></svg>
                </span>
                <span className="check-copy">
                  <strong>Render JavaScript pages</strong>
                  <small>Use a browser renderer where a page needs it. This may take longer.</small>
                </span>
              </label>

              <label className="authorization-row" htmlFor="authorization">
                <input
                  id="authorization"
                  type="checkbox"
                  checked={authorized}
                  onChange={(event) => setAuthorized(event.target.checked)}
                  required
                />
                <span>I own this website or have permission to analyze it.</span>
              </label>

              {formError && <InlineError message={formError} onDismiss={() => setFormError(null)} />}

              <div className="form-actions">
                <p>Analysis stays within the public pages you authorize.</p>
                <button className="primary-button" type="submit" disabled={!authorized || !url.trim() || submitting}>
                  {submitting ? <><span className="button-spinner" aria-hidden="true" /> Starting…</> : <>Start analysis <ArrowIcon /></>}
                </button>
              </div>
            </form>
          </section>
        )}

        {run && (
          <section className="run-section" aria-labelledby="run-heading">
            <div className="section-heading run-heading">
              <div>
                <h2 id="run-heading">{run.status === "completed" ? "Your Rebuild Pack is ready" : "Analysis progress"}</h2>
                <p className="run-source">{url}</p>
              </div>
              <button className="quiet-button" type="button" onClick={startAnotherRun}>New analysis</button>
            </div>

            {(run.status === "queued" || run.status === "running") && <ProgressView run={run} />}
            {run.status === "failed" && <RunFailureView run={run} />}
            {run.status === "cancelled" && <div className="state-message">This analysis was stopped and its files were removed.</div>}
            {run.warnings.length > 0 && <WarningList warnings={run.warnings} />}
            {resultsError && <InlineError message={resultsError} onDismiss={() => setResultsError(null)} />}

            {run.status === "completed" && (
              <div className="results-content">
                <div className="result-summary">
                  <div><strong>{run.pages_crawled}</strong><span>pages crawled</span></div>
                  <div><strong>{run.pages_analyzed}</strong><span>pages analyzed</span></div>
                  <div><strong>{files.length}</strong><span>individual files</span></div>
                </div>

                <section className="result-section" aria-labelledby="map-heading">
                  <div className="result-section-heading">
                    <div>
                      <h3 id="map-heading">Content map</h3>
                      <p>Explore the page hierarchy and inspect each page’s source details.</p>
                    </div>
                    {mapFile && <a className="text-link" href={fileUrl(run.run_id, mapFile.id)} target="_blank" rel="noreferrer">Open map separately <ArrowIcon /></a>}
                  </div>
                  {mapFile ? (
                    <iframe
                      ref={mapFrameRef}
                      className="map-frame"
                      title="Interactive content map"
                      src={fileUrl(run.run_id, mapFile.id, true)}
                      sandbox="allow-scripts"
                      loading="lazy"
                    />
                  ) : <div className="empty-result">The content map file is not available.</div>}
                </section>

                <ImprovementsSection
                  improvements={run.improvements}
                  selectedFilter={priorityFilter}
                  onFilterChange={setPriorityFilter}
                  items={filteredImprovements}
                />

                <section className="result-section files-section" aria-labelledby="files-heading">
                  <div className="result-section-heading">
                    <div>
                      <h3 id="files-heading">Pack files</h3>
                      <p>Each file is available on its own. Review the brief before rebuilding.</p>
                    </div>
                  </div>
                  <div className="pack-actions">
                    <button
                      className="primary-button"
                      type="button"
                      onClick={() => void handleArchiveDownload()}
                      disabled={archiveLoading || !files.length}
                    >
                      {archiveLoading ? "Preparing ZIP…" : "Download pack (.zip)"}
                    </button>
                    <button
                      className="quiet-button"
                      type="button"
                      onClick={beginSheetsExport}
                      disabled={sheetsLoading || !files.length}
                    >
                      {sheetsLoading ? "Connecting to Google…" : "Send to Google Sheets"}
                    </button>
                  </div>
                  <p className="export-note">
                    Google authorization creates a new private spreadsheet with structured summaries
                    and the extracted page text.
                  </p>
                  {sheetsMessage && (
                    <div className="state-message" role="status">
                      {sheetsMessage}{" "}
                      {sheetsUrl && <a href={sheetsUrl} target="_blank" rel="noreferrer">Open spreadsheet</a>}
                    </div>
                  )}
                  {files.length ? (
                    <ul className="file-list">
                      {files.map((file) => (
                        <li key={file.id}>
                          <span className="file-symbol" aria-hidden="true"><FileIcon /></span>
                          <div className="file-description">
                            <strong>{file.path}</strong>
                            <span>{formatBytes(file.size_bytes)}</span>
                          </div>
                          <a className="download-link" href={fileUrl(run.run_id, file.id)} download>
                            Download <DownloadIcon />
                          </a>
                        </li>
                      ))}
                    </ul>
                  ) : <div className="empty-result">Pack files could not be listed.</div>}
                </section>

                <aside className="limitations" aria-label="Analysis limitations">
                  <span className="limitations-mark" aria-hidden="true"><InfoIcon /></span>
                  <div>
                    <strong>What this analysis cannot see</strong>
                    <p>The pack describes public pages only. It does not inspect login areas, backend behavior, databases, or hidden integrations. Confirm assumptions and recommendations with the site owner.</p>
                  </div>
                </aside>
              </div>
            )}
          </section>
        )}

        <footer className="page-footer">
          <span>Public-page documentation for authorized rebuilds.</span>
          <a href="/docs" target="_blank" rel="noreferrer">API reference</a>
        </footer>
      </main>
    </div>
  );
}

/** Show the current pipeline stage, page count, and completed stages. */
function ProgressView({ run }: { run: RunProgress }) {
  const currentIndex = run.stage ? stages.findIndex((stage) => stage.id === run.stage) : 0;
  const pageLabel =
    run.stage === "analyze"
      ? "pages analyzed"
      : run.stage === "synthesize"
        ? "pages in the site model"
        : run.stage === "build"
          ? "pages in the pack"
          : "pages crawled";
  return (
    <div className="progress-area" role="status" aria-live="polite">
      <div className="progress-topline">
        <div>
          <span className="live-mark"><span />{run.status === "queued" ? "Waiting for a worker" : "Working"}</span>
          <p>{run.status === "queued" ? "Your run is in the queue." : stages.find((stage) => stage.id === run.stage)?.detail}</p>
        </div>
        <div className="page-count"><strong>{run.pages_done}</strong><span>/ {run.pages_total} {pageLabel}</span></div>
      </div>
      <ol className="stage-list">
        {stages.map((stage, index) => {
          const isComplete = index < currentIndex || run.status === "completed";
          const isCurrent = index === currentIndex && run.status === "running";
          return (
            <li key={stage.id} className={isComplete ? "complete" : isCurrent ? "current" : "upcoming"}>
              <span className="stage-marker" aria-hidden="true">{isComplete ? <CheckIcon /> : <span />}</span>
              <span className="stage-label">{stage.label}</span>
              {isCurrent && <span className="stage-status">In progress</span>}
            </li>
          );
        })}
      </ol>
    </div>
  );
}

/** Map stable backend failure codes to recovery guidance for the user. */
function RunFailureView({ run }: { run: RunProgress }) {
  // Keep copy keyed by stable error codes so backend messages need not expose internals.
  const copy: Record<string, { title: string; recovery: string }> = {
    blocked_by_robots: { title: "The site does not allow this crawl.", recovery: "The crawler stopped because robots.txt blocks access. Ask the site owner to review its crawl policy." },
    unreachable: { title: "The site could not be reached.", recovery: "Check that the URL is correct and that the site is publicly available, then try again." },
    no_pages_found: { title: "No readable pages were found.", recovery: "Check the URL and robots.txt, or try a page that returns public HTML." },
    configuration_error: { title: "Analysis is not configured on this server.", recovery: "Ask the operator to configure the language model before starting another run." },
    analysis_failed: { title: "Page analysis could not be completed.", recovery: "Try the run again later. Any valid pages will need to pass evidence checks before the pack can be built." },
    synthesis_failed: { title: "The site model could not be validated.", recovery: "Try the run again. The pack is only written after the site model passes validation." },
    generation_failed: { title: "The Rebuild Pack could not be written.", recovery: "Try the run again later. The output is validated before it is made available." },
  };
  const message = copy[run.error_code ?? ""] ?? {
    title: run.error_message || "This run could not be completed.",
    recovery: "Review the URL and authorization, then start another analysis.",
  };
  return (
    <div className="failure-panel" role="alert">
      <span className="failure-symbol" aria-hidden="true"><AlertIcon /></span>
      <div><h3>{message.title}</h3><p>{message.recovery}</p></div>
    </div>
  );
}

/** Render recommendations and let the user filter them by priority. */
function ImprovementsSection({
  improvements,
  selectedFilter,
  onFilterChange,
  items,
}: {
  improvements: Improvement[];
  selectedFilter: "all" | Priority;
  onFilterChange: (filter: "all" | Priority) => void;
  items: Improvement[];
}) {
  return (
    <section className="result-section" aria-labelledby="improvements-heading">
      <div className="result-section-heading improvement-heading">
        <div>
          <h3 id="improvements-heading">Recommended improvements</h3>
          <p>{improvements.length ? `${improvements.length} items from synthesis and deterministic checks.` : "No improvement items were returned for this run."}</p>
        </div>
        <label className="filter-control">
          <span>Priority</span>
          <select value={selectedFilter} onChange={(event) => onFilterChange(event.target.value as "all" | Priority)}>
            {priorityOptions.map((option) => <option value={option.value} key={option.value}>{option.label}</option>)}
          </select>
        </label>
      </div>
      {items.length ? (
        <div className="table-scroll">
          <table className="improvements-table">
            <thead><tr><th scope="col">Priority</th><th scope="col">Issue</th><th scope="col">Recommendation</th><th scope="col">Effort</th></tr></thead>
            <tbody>
              {items.map((item, index) => (
                <tr key={`${item.issue}-${index}`}>
                  <td><span className={`priority-tag priority-${item.priority}`}>{item.priority}</span></td>
                  <td><strong>{item.issue}</strong>{item.pages.length > 0 && <span className="affected-pages">Pages: {item.pages.join(", ")}</span>}</td>
                  <td>{item.suggestion}</td>
                  <td className="effort-cell">{item.effort}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : <div className="empty-result">{improvements.length ? "No items match this priority." : "There are no recommendations to show."}</div>}
    </section>
  );
}

/** Present non-fatal crawl and analysis notes in a collapsible list. */
function WarningList({ warnings }: { warnings: string[] }) {
  return (
    <details className="warning-list">
      <summary>{warnings.length} note{warnings.length === 1 ? "" : "s"} from this run</summary>
      <ul>{warnings.map((warning, index) => <li key={`${warning}-${index}`}>{warning}</li>)}</ul>
    </details>
  );
}

/** Render a dismissible error message for a form or result action. */
function InlineError({ message, onDismiss }: { message: string; onDismiss: () => void }) {
  return (
    <div className="inline-error" role="alert">
      <span>{message}</span>
      <button type="button" onClick={onDismiss} aria-label="Dismiss error"><CloseIcon /></button>
    </div>
  );
}

/** Turn API and runtime exceptions into a message suitable for the interface. */
function errorMessage(error: unknown): string {
  if (!(error instanceof ApiError)) return error instanceof Error ? error.message : "The request could not be submitted.";
  if (error.status === 429) return "Too many analyses were started recently. Wait a minute and try again.";
  if (error.status === 400) return error.message;
  return error.message;
}

/** Format a byte count using units that fit the generated-file list. */
function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/** Render the forward arrow used by the crawl submission action. */
function ArrowIcon() {
  return <svg className="arrow-icon" viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="M3.5 10h12m-5-5 5 5-5 5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" /></svg>;
}

/** Render the check mark used for completed progress stages. */
function CheckIcon() {
  return <svg viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="m3.3 8.2 2.8 2.7 6.5-6.2" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" /></svg>;
}

/** Render the document glyph used beside generated files. */
function FileIcon() {
  return <svg viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="M5 2.75h6.3L16 7.4v9.85H5V2.75Z" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" /><path d="M11 3v4.5h4.5M7.5 11h6M7.5 13.7h6" stroke="currentColor" strokeWidth="1.35" strokeLinecap="round" /></svg>;
}

/** Render the download glyph used by archive and file links. */
function DownloadIcon() {
  return <svg viewBox="0 0 18 18" fill="none" aria-hidden="true"><path d="M9 2.75v8.1m-3-3 3 3 3-3M3.5 12.25v2.5h11v-2.5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" /></svg>;
}

/** Render the information glyph used beside explanatory copy. */
function InfoIcon() {
  return <svg viewBox="0 0 20 20" fill="none" aria-hidden="true"><circle cx="10" cy="10" r="7.25" stroke="currentColor" strokeWidth="1.5" /><path d="M10 9v4m0-6.5h.01" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" /></svg>;
}

/** Render the alert glyph used for failed runs. */
function AlertIcon() {
  return <svg viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="m10 2.75 7.2 13H2.8l7.2-13Z" stroke="currentColor" strokeWidth="1.45" strokeLinejoin="round" /><path d="M10 7v4m0 2.5h.01" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" /></svg>;
}

/** Render the close glyph used by dismissible messages. */
function CloseIcon() {
  return <svg viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="m4 4 8 8m0-8-8 8" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" /></svg>;
}

export default App;
