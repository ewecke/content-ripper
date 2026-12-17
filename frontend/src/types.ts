/** Pipeline stage labels shared with the backend run model. */
export type RunStage = "crawl" | "analyze" | "synthesize" | "build";
/** Run states returned by the API from creation through completion or failure. */
export type RunStatus = "queued" | "running" | "completed" | "failed" | "cancelled";
/** Priority values used to sort and filter generated recommendations. */
export type Priority = "high" | "medium" | "low";

/** One validated improvement item shown in the completed-run report. */
export interface Improvement {
  priority: Priority;
  issue: string;
  // Page IDs link a recommendation to the source pages it concerns.
  pages: string[];
  suggestion: string;
  effort: "low" | "medium" | "high";
}

/** Progress snapshot returned by the run status and event-stream endpoints. */
export interface RunProgress {
  run_id: string;
  status: RunStatus;
  stage: RunStage | null;
  pages_done: number;
  pages_total: number;
  pages_crawled: number;
  pages_analyzed: number;
  // These collections contain the final run warnings and recommendations.
  warnings: string[];
  error_code: string | null;
  error_message: string | null;
  improvements: Improvement[];
  created_at: string;
  updated_at: string;
}

/** Acknowledgment returned after a crawl request is accepted. */
export interface RunAccepted {
  run_id: string;
  status: RunStatus;
}

/** Metadata for one downloadable file generated in the Rebuild Pack. */
export interface GeneratedFile {
  id: string;
  path: string;
  size_bytes: number;
  media_type: string;
}
