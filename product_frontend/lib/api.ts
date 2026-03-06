export type JobStatus = "queued" | "running" | "completed" | "failed";

export type JobRequest = {
  topic: string;
  target_language: string;
  as_of?: string;
  research_timeframe: string;
};

export type JobSummary = {
  id: string;
  status: JobStatus;
  created_at: string;
  updated_at: string;
};

export type JobDetail = JobSummary & {
  input: Record<string, unknown>;
  output?: Record<string, unknown> | null;
  error?: string | null;
};

export type LangGraphResponse = {
  main_mermaid: string;
  reducer_mermaid: string;
};

export const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers || {})
    },
    cache: "no-store"
  });

  if (!res.ok) {
    const message = await res.text();
    throw new Error(message || `Request failed: ${res.status}`);
  }

  return (await res.json()) as T;
}

export async function createJob(payload: JobRequest): Promise<JobSummary> {
  return request<JobSummary>("/v1/jobs", {
    method: "POST",
    body: JSON.stringify(payload)
  });
}

export async function getJob(id: string): Promise<JobDetail> {
  return request<JobDetail>(`/v1/jobs/${id}`);
}

export async function listJobs(limit = 20): Promise<JobSummary[]> {
  const data = await request<{ items: JobSummary[] }>(`/v1/jobs?limit=${limit}`);
  return data.items || [];
}

export async function getLangGraph(): Promise<LangGraphResponse> {
  return request<LangGraphResponse>("/v1/langgraph");
}
