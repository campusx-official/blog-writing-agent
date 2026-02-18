from __future__ import annotations

import json
import os
import re
import zipfile
from datetime import date
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, Optional, List, Iterator, Tuple

import pandas as pd
import streamlit as st

# -----------------------------
# Import your compiled LangGraph app
# -----------------------------
from bwa_backend import app


# -----------------------------
# Helpers
# -----------------------------
def safe_slug(title: str) -> str:
    s = title.strip().lower()
    s = re.sub(r"[^a-z0-9 _-]+", "", s)
    s = re.sub(r"\s+", "_", s).strip("_")
    return s or "blog"


def bundle_zip(md_text: str, md_filename: str, images_dir: Path) -> bytes:
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr(md_filename, md_text.encode("utf-8"))

        if images_dir.exists() and images_dir.is_dir():
            for p in images_dir.rglob("*"):
                if p.is_file():
                    z.write(p, arcname=str(p))
    return buf.getvalue()


def images_zip(images_dir: Path) -> Optional[bytes]:
    if not images_dir.exists() or not images_dir.is_dir():
        return None
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for p in images_dir.rglob("*"):
            if p.is_file():
                z.write(p, arcname=str(p))
    return buf.getvalue()


def try_stream(graph_app, inputs: Dict[str, Any]) -> Iterator[Tuple[str, Any]]:
    """
    Stream graph progress if available; else invoke once.
    Yields ("values"/"final", payload).
    """
    try:
        last_state = None
        for step in graph_app.stream(inputs, stream_mode="values"):
            last_state = step
            yield ("values", step)
        out = last_state if last_state is not None else graph_app.invoke(inputs)
        yield ("final", out)
        return
    except Exception:
        pass

    out = graph_app.invoke(inputs)
    yield ("final", out)


def extract_latest_state(current_state: Dict[str, Any], step_payload: Any) -> Dict[str, Any]:
    if isinstance(step_payload, dict):
        if len(step_payload) == 1 and isinstance(next(iter(step_payload.values())), dict):
            inner = next(iter(step_payload.values()))
            current_state.update(inner)
        else:
            current_state.update(step_payload)
    return current_state


# -----------------------------
# Markdown renderer that supports local images
# -----------------------------
_MD_IMG_RE = re.compile(r"!\[(?P<alt>[^\]]*)\]\((?P<src>[^)]+)\)")
_CAPTION_LINE_RE = re.compile(r"^\*(?P<cap>.+)\*$")


def _resolve_image_path(src: str) -> Path:
    src = src.strip().lstrip("./")
    return Path(src).resolve()


def render_markdown_with_local_images(md: str):
    matches = list(_MD_IMG_RE.finditer(md))
    if not matches:
        st.markdown(md, unsafe_allow_html=False)
        return

    parts: List[Tuple[str, str]] = []
    last = 0
    for m in matches:
        before = md[last : m.start()]
        if before:
            parts.append(("md", before))

        alt = (m.group("alt") or "").strip()
        src = (m.group("src") or "").strip()
        parts.append(("img", f"{alt}|||{src}"))
        last = m.end()

    tail = md[last:]
    if tail:
        parts.append(("md", tail))

    i = 0
    while i < len(parts):
        kind, payload = parts[i]

        if kind == "md":
            st.markdown(payload, unsafe_allow_html=False)
            i += 1
            continue

        alt, src = payload.split("|||", 1)

        caption = None
        if i + 1 < len(parts) and parts[i + 1][0] == "md":
            nxt = parts[i + 1][1].lstrip()
            if nxt.strip():
                first_line = nxt.splitlines()[0].strip()
                mcap = _CAPTION_LINE_RE.match(first_line)
                if mcap:
                    caption = mcap.group("cap").strip()
                    rest = "\n".join(nxt.splitlines()[1:])
                    parts[i + 1] = ("md", rest)

        if src.startswith("http://") or src.startswith("https://"):
            st.image(src, caption=caption or (alt or None), use_column_width=True)
        else:
            img_path = _resolve_image_path(src)
            if img_path.exists():
                st.image(str(img_path), caption=caption or (alt or None), use_column_width=True)
            else:
                st.warning(f"Image not found: `{src}` (looked for `{img_path}`)")

        i += 1


# -----------------------------
# ✅ NEW: Past blogs helpers
# -----------------------------
def list_past_blogs() -> List[Path]:
    """
    Returns .md files in current working directory, newest first.
    Filters out obvious non-blog markdown files if needed.
    """
    cwd = Path(".")
    files = [p for p in cwd.glob("*.md") if p.is_file()]
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return files


def read_md_file(p: Path) -> str:
    return p.read_text(encoding="utf-8", errors="replace")


def extract_title_from_md(md: str, fallback: str) -> str:
    """
    Use first '# ' heading as title if present.
    """
    for line in md.splitlines():
        if line.startswith("# "):
            t = line[2:].strip()
            return t or fallback
    return fallback


# -----------------------------
# Streamlit UI
# -----------------------------
st.set_page_config(page_title="LangGraph Blog Writer", layout="wide")

st.title("Blog Writing Agent")

with st.sidebar:
    st.header("Generate New Blog")
    topic = st.text_area(
        "Topic",
        height=120,
    )
    
    # New: Language Selector
    target_lang = st.selectbox(
        "Target Language",
        ["English", "Spanish", "French", "German", "Hindi", "Assamese", "Hinglish", "Chinese", "Japanese"],
        index=0
    )
    
    as_of = st.date_input("As-of date", value=date.today())
    
    # New: Research Timeframe
    timeframe = st.selectbox(
        "Research Timeframe",
        ["Auto (Agent Decides)", "Last 7 Days", "Last 30 Days", "Last Year", "All Time (5 Years)"],
        index=0
    )
    caption_font_path = st.text_input(
        "Caption Font Path (optional)",
        value=os.getenv("CAPTION_FONT_PATH", ""),
        help="Optional TTF/TTC path for multilingual image captions. Leave blank to use auto-detected fallback fonts.",
    )
    hitl_enabled = st.checkbox("Enable HITL approval before run", value=True)
    
    run_btn = st.button("🚀 Generate Blog", type="primary")

    # ✅ NEW: Past blogs list (keeps everything else intact)
    st.divider()
    st.subheader("Past blogs")

    past_files = list_past_blogs()
    if not past_files:
        st.caption("No saved blogs found (*.md in current folder).")
        selected_md_file = None
    else:
        # Build labels from file name + (optional) parsed title
        options: List[str] = []
        file_by_label: Dict[str, Path] = {}
        for p in past_files[:50]:
            try:
                md_text = read_md_file(p)
                title = extract_title_from_md(md_text, p.stem)
            except Exception:
                title = p.stem
            label = f"{title}  ·  {p.name}"
            options.append(label)
            file_by_label[label] = p

        selected_label = st.radio(
            "Select a blog to load",
            options=options,
            index=0,
            label_visibility="collapsed",
        )
        selected_md_file = file_by_label.get(selected_label)

        if st.button("📂 Load selected blog"):
            if selected_md_file:
                md_text = read_md_file(selected_md_file)
                # Load into session_state as if it were a run output
                st.session_state["last_out"] = {
                    "plan": None,          # old files don't include plan
                    "evidence": [],        # old files don't include evidence
                    "image_specs": [],     # optional (not persisted)
                    "final": md_text,      # markdown body (assumed final translated if saved)
                    "final_translated_blog": md_text, 
                    "final_english_blog": md_text # Fallback for old files
                }
                # also update the topic input to the title (best-effort) without changing UI
                st.session_state["topic_prefill"] = extract_title_from_md(md_text, selected_md_file.stem)

    

# Keep your topic input as-is; optionally prefill for next run after loading a blog
if "topic_prefill" in st.session_state and isinstance(st.session_state["topic_prefill"], str):
    # Do not mutate widgets; just keep as a hint.
    pass

# Storage for latest run
if "last_out" not in st.session_state:
    st.session_state["last_out"] = None
if "pending_inputs" not in st.session_state:
    st.session_state["pending_inputs"] = None
if "approved_to_run" not in st.session_state:
    st.session_state["approved_to_run"] = False

# Layout
tab_plan, tab_evidence, tab_preview, tab_images, tab_logs = st.tabs(
    ["🧩 Plan", "🔎 Evidence", "📝 Markdown Preview", "🖼️ Images", "🧾 Logs"]
)

logs: List[str] = []


def log(msg: str):
    logs.append(msg)


if run_btn:
    if not topic.strip():
        st.warning("Please enter a topic.")
        st.stop()

    prepared_inputs: Dict[str, Any] = {
        "input_topic": topic.strip(),
        "topic": topic.strip(), # Will be updated by topic_translation_node
        "target_language": target_lang,
        "mode": "",
        "needs_research": False,
        "queries": [],
        "evidence": [],
        "plan": None,
        "as_of": as_of.isoformat(),
        "recency_days": 7,
        "sections": [],
        "merged_md": "",
        "md_with_placeholders": "",
        "image_specs": [],
        "final": "",
        "final_english_blog": "",
        "final_translated_blog": "",
        "forced_recency": timeframe,
    }
    st.session_state["pending_inputs"] = prepared_inputs

    if hitl_enabled:
        st.session_state["approved_to_run"] = False
    else:
        st.session_state["approved_to_run"] = True

pending_inputs = st.session_state.get("pending_inputs")
if hitl_enabled and pending_inputs and not st.session_state.get("approved_to_run"):
    with st.expander("HITL approval required", expanded=True):
        st.write("Review and approve this run request before execution.")
        st.json(
            {
                "topic": pending_inputs.get("input_topic"),
                "target_language": pending_inputs.get("target_language"),
                "as_of": pending_inputs.get("as_of"),
                "research_timeframe": pending_inputs.get("forced_recency"),
            }
        )
        col_a, col_b = st.columns(2)
        if col_a.button("✅ Approve and Run"):
            st.session_state["approved_to_run"] = True
            st.rerun()
        if col_b.button("❌ Cancel"):
            st.session_state["pending_inputs"] = None
            st.session_state["approved_to_run"] = False
            st.rerun()

if st.session_state.get("approved_to_run") and st.session_state.get("pending_inputs"):
    inputs = st.session_state["pending_inputs"]
    st.session_state["approved_to_run"] = False
    st.session_state["pending_inputs"] = None
    if caption_font_path.strip():
        os.environ["CAPTION_FONT_PATH"] = caption_font_path.strip()
    else:
        os.environ.pop("CAPTION_FONT_PATH", None)
    status = st.status("Running graph…", expanded=True)
    progress_area = st.empty()
    current_state: Dict[str, Any] = {}
    last_node = None

    for kind, payload in try_stream(app, inputs):
        if kind in ("values",):
            node_name = None
            if isinstance(payload, dict) and len(payload) == 1 and isinstance(next(iter(payload.values())), dict):
                node_name = next(iter(payload.keys()))
            if node_name and node_name != last_node:
                status.write(f"➡️ Node: `{node_name}`")
                last_node = node_name

            current_state = extract_latest_state(current_state, payload)

            summary = {
                "english_topic": current_state.get("english_topic"),
                "mode": current_state.get("mode"),
                "needs_research": current_state.get("needs_research"),
                "queries": current_state.get("queries", [])[:5] if isinstance(current_state.get("queries"), list) else [],
                "evidence_count": len(current_state.get("evidence", []) or []),
                "tasks": len((current_state.get("plan") or {}).get("tasks", [])) if isinstance(current_state.get("plan"), dict) else None,
                "images": len(current_state.get("image_specs", []) or []),
                "sections_done": len(current_state.get("sections", []) or []),
            }
            progress_area.json(summary)

            log(f"[{kind}] {json.dumps(payload, default=str)[:1200]}")

        elif kind == "final":
            out = payload
            st.session_state["last_out"] = out
            status.update(label="✅ Done", state="complete", expanded=False)
            log("[final] received final state")

# Render last result (if any)
out = st.session_state.get("last_out")
if out:
    # --- Plan tab ---
    with tab_plan:
        st.subheader("Plan")
        plan_obj = out.get("plan")
        if not plan_obj:
            st.info("No plan found in output.")
        else:
            if hasattr(plan_obj, "model_dump"):
                plan_dict = plan_obj.model_dump()
            elif isinstance(plan_obj, dict):
                plan_dict = plan_obj
            else:
                plan_dict = json.loads(json.dumps(plan_obj, default=str))

            st.write("**Title:**", plan_dict.get("blog_title"))
            cols = st.columns(3)
            cols[0].write("**Audience:** " + str(plan_dict.get("audience")))
            cols[1].write("**Tone:** " + str(plan_dict.get("tone")))
            cols[2].write("**Blog kind:** " + str(plan_dict.get("blog_kind", "")))

            tasks = plan_dict.get("tasks", [])
            if tasks:
                df = pd.DataFrame(
                    [
                        {
                            "id": t.get("id"),
                            "title": t.get("title"),
                            "target_words": t.get("target_words"),
                            "requires_research": t.get("requires_research"),
                            "requires_citations": t.get("requires_citations"),
                            "requires_code": t.get("requires_code"),
                            "tags": ", ".join(t.get("tags") or []),
                        }
                        for t in tasks
                    ]
                ).sort_values("id")
                st.dataframe(df, use_container_width=True, hide_index=True)

                with st.expander("Task details"):
                    st.json(tasks)

    # --- Evidence tab ---
    with tab_evidence:
        st.subheader("Evidence")
        evidence = out.get("evidence") or []
        if not evidence:
            st.info("No evidence returned (maybe closed_book mode or no Tavily key/results).")
        else:
            rows = []
            for e in evidence:
                if hasattr(e, "model_dump"):
                    e = e.model_dump()
                rows.append(
                    {
                        "title": e.get("title"),
                        "published_at": e.get("published_at"),
                        "source": e.get("source"),
                        "url": e.get("url"),
                    }
                )
            st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

    # --- Preview tab ---
    with tab_preview:
        st.subheader("Markdown Preview")
        
        # Determine what to show
        final_eng = out.get("final_english_blog") or ""
        final_trans = out.get("final_translated_blog") or ""
        final_main = out.get("final") or "" # Likely same as final_trans due to router/reducer logic
        plan_obj = out.get("plan")
        if hasattr(plan_obj, "blog_title"):
            title_base = plan_obj.blog_title
        elif isinstance(plan_obj, dict):
            title_base = plan_obj.get("blog_title", "blog")
        else:
            title_base = extract_title_from_md(final_trans or final_eng or final_main, "blog")
        
        if not final_trans and final_main:
             final_trans = final_main

        if not final_eng and not final_trans:
            st.warning("No final markdown found.")
        else:
            # Tabs for languages
            subtab_trans, subtab_eng = st.tabs(["Translated / Final", "English Source"])
            
            with subtab_trans:
                if final_trans:
                    render_markdown_with_local_images(final_trans)
                    st.divider()
                    
                    # Download buttons
                    fname_trans = f"{safe_slug(title_base)}_translated.md"
                    st.download_button(
                        "⬇️ Download Translated Markdown",
                        data=final_trans.encode("utf-8"),
                        file_name=fname_trans,
                        mime="text/markdown",
                    )
                    
                    bundle = bundle_zip(final_trans, fname_trans, Path("images"))
                    st.download_button(
                        "📦 Download Translated Bundle (MD + images)",
                        data=bundle,
                        file_name=f"{safe_slug(title_base)}_translated_bundle.zip",
                        mime="application/zip",
                    )
                else:
                    st.info("No translated content available.")

            with subtab_eng:
                if final_eng:
                    # Note: Local images might not show up perfectly if placeholders weren't replaced in English version 
                    # (logic puts images in final_translated/merged_md).
                    # But we can still show the text.
                    st.markdown(final_eng)
                    st.divider()
                    
                    fname_eng = f"{safe_slug(title_base)}_english.md"
                    st.download_button(
                        "⬇️ Download English Markdown",
                        data=final_eng.encode("utf-8"),
                        file_name=fname_eng,
                        mime="text/markdown",
                    )
                else:
                    st.info("No English content available (or legacy run).")


    # --- Images tab ---
    with tab_images:
        st.subheader("Images")
        specs = out.get("image_specs") or []
        images_dir = Path("images")

        if not specs and not images_dir.exists():
            st.info("No images generated for this blog.")
        else:
            if specs:
                st.write("**Image plan:**")
                st.json(specs)

            if images_dir.exists():
                files = [p for p in images_dir.iterdir() if p.is_file()]
                if not files:
                    st.warning("images/ exists but is empty.")
                else:
                    for p in sorted(files):
                        if p.stat().st_size > 100:  # simplistic check for non-empty/non-trivial files
                            st.image(str(p), caption=p.name, use_column_width=True)

                z = images_zip(images_dir)
                if z:
                    st.download_button(
                        "⬇️ Download Images (zip)",
                        data=z,
                        file_name="images.zip",
                        mime="application/zip",
                    )

    # --- Logs tab ---
    with tab_logs:
        st.subheader("Logs")
        if "logs" not in st.session_state:
            st.session_state["logs"] = []
        if logs:
            st.session_state["logs"].extend(logs)

        st.text_area("Event log", value="\n\n".join(st.session_state["logs"][-80:]), height=520)
else:
    st.info("Enter a topic and click **Generate Blog**.")
