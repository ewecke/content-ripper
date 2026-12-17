export type RunStage = "crawl" | "analyze" | "synthesize" | "build";
export type RunStatus = "queued" | "running" | "completed" | "failed" | "cancelled";
export type Priority = "high" | "medium" | "low";

export interface Improvement {
  priority: Priority;
  issue: string;
  pages: string[];
  suggestion: string;
  effort: "low" | "medium" | "high";
}

export interface RunProgress {
  run_id: string;
  status: RunStatus;
  stage: RunStage | null;
  pages_done: number;
  pages_total: number;
  pages_crawled: number;
  pages_analyzed: number;
  warnings: string[];
  error_code: string | null;
  error_message: string | null;
  improvements: Improvement[];
  created_at: string;
  updated_at: string;
}

export interface RunAccepted {
  run_id: string;
  status: RunStatus;
}

export interface GeneratedFile {
  id: string;
  path: string;
  size_bytes: number;
  media_type: string;
}
