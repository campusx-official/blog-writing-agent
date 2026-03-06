"use client";

import { useEffect, useMemo, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

import {
  API_BASE_URL,
  createJob,
  getJob,
  getLangGraph,
  listJobs,
  type JobDetail,
  type JobStatus,
  type JobSummary
} from "../lib/api";

const LANGUAGES = [
  "English",
  "Hindi",
  "Assamese",
  "Gujarati",
  "Bengali",
  "Tamil",
  "Telugu",
  "Kannada",
  "Malayalam"
];

const TIMEFRAMES = ["Auto (Agent Decides)", "Last 7 Days", "Last 30 Days", "Last Year", "All Time (5 Years)"];

function statusLabel(status: JobStatus): string {
  if (status === "queued") return "Queued";
  if (status === "running") return "Running";
  if (status === "completed") return "Completed";
  return "Failed";
}

function statusClass(status: JobStatus): string {
  if (status === "queued") return "badge badgeQueued";
  if (status === "running") return "badge badgeRunning";
  if (status === "completed") return "badge badgeCompleted";
  return "badge badgeFailed";
}

function formatDate(value: string): string {
  const dt = new Date(value);
  if (Number.isNaN(dt.getTime())) return value;
  return dt.toLocaleString();
}

function getOutputText(output: Record<string, unknown> | null | undefined, key: string): string {
  const val = output?.[key];
  return typeof val === "string" ? val : "";
}

function downloadText(filename: string, text: string): void {
  const blob = new Blob([text], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

function resolveImageSrc(src: string): string {
  if (!src) return "";
  if (src.startsWith("http://") || src.startsWith("https://")) return src;
  if (src.startsWith("/")) return `${API_BASE_URL}${src}`;
  const cleaned = src.replace(/^\.?\//, "");
  return `${API_BASE_URL}/${cleaned}`;
}

function MarkdownPane({ text, emptyMessage }: { text: string; emptyMessage: string }) {
  if (!text) {
    return <p className="emptyMarkdown">{emptyMessage}</p>;
  }

  return (
    <div className="markdownContent">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          img: ({ src, alt }) => {
            const safeSrc = typeof src === "string" ? resolveImageSrc(src) : "";
            return <img src={safeSrc} alt={alt || "blog visual"} loading="lazy" />;
          },
          a: ({ href, children }) => (
            <a href={href} target="_blank" rel="noreferrer">
              {children}
            </a>
          )
        }}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
}

function toBase64(input: string): string {
  if (!input) return "";
  if (typeof window === "undefined") return "";
  const bytes = new TextEncoder().encode(input);
  let binary = "";
  for (const b of bytes) binary += String.fromCharCode(b);
  return window.btoa(binary);
}

export default function Home() {
  const [topic, setTopic] = useState("");
  const [targetLanguage, setTargetLanguage] = useState("Assamese");
  const [timeframe, setTimeframe] = useState("Last 30 Days");
  const [asOf, setAsOf] = useState(() => new Date().toISOString().slice(0, 10));
  const [recentJobs, setRecentJobs] = useState<JobSummary[]>([]);
  const [activeJob, setActiveJob] = useState<JobDetail | null>(null);
  const [activeTab, setActiveTab] = useState<"translated" | "english">("translated");
  const [error, setError] = useState("");
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [isLoadingJobs, setIsLoadingJobs] = useState(false);
  const [mainMermaid, setMainMermaid] = useState("");
  const [reducerMermaid, setReducerMermaid] = useState("");

  const translatedBlog = useMemo(
    () => getOutputText(activeJob?.output, "final_translated_blog") || getOutputText(activeJob?.output, "final"),
    [activeJob]
  );
  const englishBlog = useMemo(() => getOutputText(activeJob?.output, "final_english_blog"), [activeJob]);

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      try {
        setIsLoadingJobs(true);
        const jobs = await listJobs(20);
        if (cancelled) return;
        setRecentJobs(jobs);
        if (jobs.length > 0) {
          const detail = await getJob(jobs[0].id);
          if (!cancelled) setActiveJob(detail);
        }
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : "Failed to load jobs");
      } finally {
        if (!cancelled) setIsLoadingJobs(false);
      }
    };
    void load();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    const loadGraph = async () => {
      try {
        const graph = await getLangGraph();
        if (cancelled) return;
        setMainMermaid(graph.main_mermaid || "");
        setReducerMermaid(graph.reducer_mermaid || "");
      } catch {
        if (cancelled) return;
        setMainMermaid("");
        setReducerMermaid("");
      }
    };
    void loadGraph();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!activeJob || (activeJob.status !== "queued" && activeJob.status !== "running")) return;
    const timer = window.setInterval(async () => {
      try {
        const detail = await getJob(activeJob.id);
        setActiveJob(detail);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Polling failed");
      }
    }, 2000);
    return () => window.clearInterval(timer);
  }, [activeJob]);

  async function refreshJobList(selectId?: string) {
    const jobs = await listJobs(20);
    setRecentJobs(jobs);
    if (selectId) {
      const detail = await getJob(selectId);
      setActiveJob(detail);
    }
  }

  async function onSubmit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setError("");
    if (topic.trim().length < 3) {
      setError("Topic should be at least 3 characters.");
      return;
    }
    try {
      setIsSubmitting(true);
      const job = await createJob({
        topic: topic.trim(),
        target_language: targetLanguage,
        as_of: asOf,
        research_timeframe: timeframe
      });
      await refreshJobList(job.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Job creation failed");
    } finally {
      setIsSubmitting(false);
    }
  }

  async function openJob(id: string) {
    try {
      setError("");
      const detail = await getJob(id);
      setActiveJob(detail);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to open job");
    }
  }

  return (
    <main className="page">
      <section className="hero">
        <p className="kicker">Product UI</p>
        <h1>Blogger Agent Studio</h1>
        <p className="subhead">
          Generate fresh English blogs with live web research, then publish fluent translations in Assamese, Hindi,
          Gujarati, Bengali, and South Indian languages.
        </p>
      </section>

      <section className="grid">
        <article className="panel panelForm">
          <h2>New Generation Job</h2>
          <form onSubmit={onSubmit} className="form">
            <label>
              Topic
              <textarea
                value={topic}
                onChange={(e) => setTopic(e.target.value)}
                placeholder="Example: Impact of multimodal AI in Indian healthcare startups"
                rows={5}
              />
            </label>

            <div className="row">
              <label>
                Target Language
                <select value={targetLanguage} onChange={(e) => setTargetLanguage(e.target.value)}>
                  {LANGUAGES.map((language) => (
                    <option key={language} value={language}>
                      {language}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                As-of Date
                <input type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} />
              </label>
            </div>

            <label>
              Research Timeframe
              <select value={timeframe} onChange={(e) => setTimeframe(e.target.value)}>
                {TIMEFRAMES.map((tf) => (
                  <option key={tf} value={tf}>
                    {tf}
                  </option>
                ))}
              </select>
            </label>

            <button type="submit" disabled={isSubmitting}>
              {isSubmitting ? "Submitting..." : "Create Job"}
            </button>
          </form>
          {error ? <p className="error">{error}</p> : null}
        </article>

        <article className="panel panelMonitor">
          <h2>Run Monitor</h2>
          {activeJob ? (
            <div className="monitorContent">
              <div className="monitorRow">
                <span>Job ID</span>
                <code>{activeJob.id}</code>
              </div>
              <div className="monitorRow">
                <span>Status</span>
                <span className={statusClass(activeJob.status)}>{statusLabel(activeJob.status)}</span>
              </div>
              <div className="monitorRow">
                <span>Created</span>
                <span>{formatDate(activeJob.created_at)}</span>
              </div>
              <div className="monitorRow">
                <span>Updated</span>
                <span>{formatDate(activeJob.updated_at)}</span>
              </div>
              {activeJob.error ? (
                <div className="errorBlock">
                  <strong>Worker Error</strong>
                  <pre>{activeJob.error}</pre>
                </div>
              ) : null}
            </div>
          ) : (
            <p>No job selected yet.</p>
          )}
        </article>
      </section>

      <section className="grid">
        <article className="panel panelResult">
          <div className="resultHeader">
            <h2>Generated Content</h2>
            <div className="toggle">
              <button
                className={activeTab === "translated" ? "toggleBtn active" : "toggleBtn"}
                onClick={() => setActiveTab("translated")}
                type="button"
              >
                Translated
              </button>
              <button
                className={activeTab === "english" ? "toggleBtn active" : "toggleBtn"}
                onClick={() => setActiveTab("english")}
                type="button"
              >
                English
              </button>
            </div>
          </div>

          <div className="markdownView">
            {activeTab === "translated" ? (
              <MarkdownPane text={translatedBlog} emptyMessage="No translated output yet." />
            ) : null}
            {activeTab === "english" ? <MarkdownPane text={englishBlog} emptyMessage="No English output yet." /> : null}
          </div>

          <div className="downloads">
            <button
              type="button"
              disabled={!translatedBlog}
              onClick={() => downloadText("translated_blog.md", translatedBlog)}
            >
              Download Translated
            </button>
            <button type="button" disabled={!englishBlog} onClick={() => downloadText("english_blog.md", englishBlog)}>
              Download English
            </button>
          </div>
        </article>

        <article className="panel panelRecent">
          <div className="recentHeader">
            <h2>Recent Jobs</h2>
            <button type="button" onClick={() => void refreshJobList()} disabled={isLoadingJobs}>
              {isLoadingJobs ? "Refreshing..." : "Refresh"}
            </button>
          </div>
          <ul>
            {recentJobs.length === 0 ? (
              <li className="muted">No jobs yet.</li>
            ) : (
              recentJobs.map((job) => (
                <li key={job.id}>
                  <button type="button" onClick={() => void openJob(job.id)}>
                    <span className={statusClass(job.status)}>{statusLabel(job.status)}</span>
                    <code>{job.id.slice(0, 8)}</code>
                    <small>{formatDate(job.created_at)}</small>
                  </button>
                </li>
              ))
            )}
          </ul>
        </article>
      </section>

      <section className="graphSection">
        <article className="panel">
          <h2>LangGraph View</h2>
          <p className="graphHint">Main workflow and reducer image workflow from the running backend graph.</p>
          <div className="graphGrid">
            <div className="graphCard">
              <h3>Main Graph</h3>
              {mainMermaid ? (
                <img
                  src={`https://mermaid.ink/img/${toBase64(mainMermaid)}`}
                  alt="Main LangGraph workflow"
                  loading="lazy"
                />
              ) : (
                <p>Graph preview unavailable.</p>
              )}
            </div>
            <div className="graphCard">
              <h3>Reducer Graph</h3>
              {reducerMermaid ? (
                <img
                  src={`https://mermaid.ink/img/${toBase64(reducerMermaid)}`}
                  alt="Reducer LangGraph workflow"
                  loading="lazy"
                />
              ) : (
                <p>Reducer preview unavailable.</p>
              )}
            </div>
          </div>
        </article>
      </section>
    </main>
  );
}
