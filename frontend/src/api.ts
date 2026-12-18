import type { GeneratedFile, RunAccepted, RunProgress } from "./types";

/** Attach the HTTP status to a user-safe API error message. */
export class ApiError extends Error {
  status: number;

  /** Create an API error with the status returned by the backend. */
  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

/** Fetch JSON and normalize network, validation, and HTTP errors for the UI. */
async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(url, init);
  } catch {
    throw new ApiError("The service could not be reached. Check that the backend is running.", 0);
  }
  if (!response.ok) {
    // FastAPI validation details may be either a string or an array of field errors.
    const body = (await response.json().catch(() => null)) as { detail?: unknown } | null;
    const detail = body?.detail;
    const message =
      typeof detail === "string"
        ? detail
        : Array.isArray(detail)
          ? detail.map((item) => (typeof item === "object" && item && "msg" in item ? item.msg : "Invalid input")).join(". ")
          : `The request failed with status ${response.status}.`;
    throw new ApiError(message, response.status);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

/** Start an authorized crawl with the user's selected options. */
export function createRun(input: {
  url: string;
  max_pages: number;
  max_depth: number;
  render_js: boolean;
  output_language: string | null;
  authorization_confirmed: true;
}): Promise<RunAccepted> {
  return requestJson<RunAccepted>("/runs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
}

/** Read the latest progress snapshot for a run. */
export function getRun(runId: string): Promise<RunProgress> {
  return requestJson<RunProgress>(`/runs/${encodeURIComponent(runId)}`);
}

/** List generated files that are available for this run. */
export function getRunFiles(runId: string): Promise<GeneratedFile[]> {
  return requestJson<GeneratedFile[]>(`/runs/${encodeURIComponent(runId)}/files`);
}

/** Load the complete extracted text for one page in a run. */
export async function getPageText(runId: string, pageId: string): Promise<string> {
  let response: Response;
  try {
    response = await fetch(
      `/runs/${encodeURIComponent(runId)}/pages/${encodeURIComponent(pageId)}/text`,
    );
  } catch {
    throw new ApiError("The page text could not be loaded. Check that the backend is running.", 0);
  }
  if (!response.ok) {
    // Error payloads from the API may contain a detail string or structured field errors.
    const body = (await response.json().catch(() => null)) as { detail?: unknown } | null;
    throw new ApiError(
      typeof body?.detail === "string" ? body.detail : `The request failed with status ${response.status}.`,
      response.status,
    );
  }
  return response.text();
}

/** Describe the final result returned after Google Sheets export. */
export interface GoogleExportResult {
  status: "success" | "failed" | "cleanup_failed";
  spreadsheet_url: string | null;
  run_id: string | null;
  source_url: string | null;
}

/** Build the backend URL that begins Google OAuth for this run. */
export function googleExportUrl(runId: string): string {
  return `/runs/${encodeURIComponent(runId)}/exports/google-sheets`;
}

/** Retrieve the export result saved for the current browser session. */
export function getGoogleExportResult(): Promise<GoogleExportResult> {
  return requestJson<GoogleExportResult>("/oauth/google/result?restore_context=1");
}

/** Fetch the generated pack as a ZIP archive. */
export async function getPackArchive(runId: string): Promise<Blob> {
  let response: Response;
  try {
    response = await fetch(`/runs/${encodeURIComponent(runId)}/archive`);
  } catch {
    throw new ApiError("The service could not be reached. Check that the backend is running.", 0);
  }
  if (!response.ok) {
    // Preserve a human-readable backend detail when the archive request fails.
    const body = (await response.json().catch(() => null)) as { detail?: unknown } | null;
    throw new ApiError(
      typeof body?.detail === "string" ? body.detail : `The request failed with status ${response.status}.`,
      response.status,
    );
  }
  return response.blob();
}

/** Delete a run and its generated data from the local service. */
export function deleteRun(runId: string): Promise<void> {
  return requestJson<void>(`/runs/${encodeURIComponent(runId)}`, { method: "DELETE" });
}

/** Build the URL for an individual output file, optionally requesting inline display. */
export function fileUrl(runId: string, fileId: string, inline = false): string {
  const base = `/runs/${encodeURIComponent(runId)}/files/${encodeURIComponent(fileId)}`;
  return inline ? `${base}?inline=true` : base;
}
