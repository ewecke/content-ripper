import type { GeneratedFile, RunAccepted, RunProgress } from "./types";

export class ApiError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(url, init);
  } catch {
    throw new ApiError("The service could not be reached. Check that the backend is running.", 0);
  }
  if (!response.ok) {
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

export function getRun(runId: string): Promise<RunProgress> {
  return requestJson<RunProgress>(`/runs/${encodeURIComponent(runId)}`);
}

export function getRunFiles(runId: string): Promise<GeneratedFile[]> {
  return requestJson<GeneratedFile[]>(`/runs/${encodeURIComponent(runId)}/files`);
}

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
    const body = (await response.json().catch(() => null)) as { detail?: unknown } | null;
    throw new ApiError(
      typeof body?.detail === "string" ? body.detail : `The request failed with status ${response.status}.`,
      response.status,
    );
  }
  return response.text();
}

export interface GoogleExportResult {
  status: "success" | "failed" | "cleanup_failed";
  spreadsheet_url: string | null;
}

export function googleExportUrl(runId: string): string {
  return `/runs/${encodeURIComponent(runId)}/exports/google-sheets`;
}

export function getGoogleExportResult(): Promise<GoogleExportResult> {
  return requestJson<GoogleExportResult>("/oauth/google/result");
}

export async function getPackArchive(runId: string): Promise<Blob> {
  let response: Response;
  try {
    response = await fetch(`/runs/${encodeURIComponent(runId)}/archive`);
  } catch {
    throw new ApiError("The service could not be reached. Check that the backend is running.", 0);
  }
  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as { detail?: unknown } | null;
    throw new ApiError(
      typeof body?.detail === "string" ? body.detail : `The request failed with status ${response.status}.`,
      response.status,
    );
  }
  return response.blob();
}

export function deleteRun(runId: string): Promise<void> {
  return requestJson<void>(`/runs/${encodeURIComponent(runId)}`, { method: "DELETE" });
}

export function fileUrl(runId: string, fileId: string, inline = false): string {
  const base = `/runs/${encodeURIComponent(runId)}/files/${encodeURIComponent(fileId)}`;
  return inline ? `${base}?inline=true` : base;
}
