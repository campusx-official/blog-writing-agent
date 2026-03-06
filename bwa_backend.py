from __future__ import annotations

import html
import operator
import os
import re
import textwrap
from datetime import date, timedelta
from pathlib import Path
from typing import TypedDict, List, Optional, Literal, Annotated

from pydantic import BaseModel, Field

from langgraph.graph import StateGraph, START, END
from langgraph.types import Send

from langchain_openai import ChatOpenAI
from langchain_core.messages import SystemMessage, HumanMessage
from dotenv import load_dotenv

load_dotenv()

# ============================================================
# Blog Writer (Router → (Research?) → Orchestrator → Workers → ReducerWithImages)
# Patches image capability using your 3-node reducer flow:
#   merge_content -> decide_images -> generate_and_place_images
# ============================================================


# -----------------------------
# 1) Schemas
# -----------------------------
class Task(BaseModel):
    id: int
    title: str
    goal: str = Field(..., description="One sentence describing what the reader should do/understand.")
    bullets: List[str] = Field(..., min_length=3, max_length=6)
    target_words: int = Field(..., description="Target words (120–550).")

    tags: List[str] = Field(default_factory=list)
    requires_research: bool = False
    requires_citations: bool = False
    requires_code: bool = False


class Plan(BaseModel):
    blog_title: str
    audience: str
    tone: str
    blog_kind: Literal["explainer", "tutorial", "news_roundup", "comparison", "system_design"] = "explainer"
    constraints: List[str] = Field(default_factory=list)
    tasks: List[Task]


class EvidenceItem(BaseModel):
    title: str
    url: str
    published_at: Optional[str] = None  # ISO "YYYY-MM-DD" preferred
    snippet: Optional[str] = None
    source: Optional[str] = None


class RouterDecision(BaseModel):
    needs_research: bool
    mode: Literal["closed_book", "hybrid", "open_book"]
    reason: str
    queries: List[str] = Field(default_factory=list)
    max_results_per_query: int = Field(5)


class EvidencePack(BaseModel):
    evidence: List[EvidenceItem] = Field(default_factory=list)


# ---- Image planning schema (ported from your image flow) ----
class ImageSpec(BaseModel):
    placeholder: str = Field(..., description="e.g. [[IMAGE_1]]")
    filename: str = Field(..., description="Save under images/, e.g. qkv_flow.png")
    alt: str
    caption: str
    prompt: str = Field(..., description="Prompt to send to the image model.")
    size: Literal["1024x1024", "1024x1536", "1536x1024"] = "1024x1024"
    quality: Literal["low", "medium", "high"] = "medium"


class GlobalImagePlan(BaseModel):
    md_with_placeholders: str
    images: List[ImageSpec] = Field(default_factory=list)

class State(TypedDict):
    # Inputs
    input_topic: str
    target_language: str
    
    # Internal usage
    english_topic: str
    topic: str  # Kept for backward compatibility, will be equal to english_topic

    # routing / research
    mode: str
    needs_research: bool
    queries: List[str]
    evidence: List[EvidenceItem]
    plan: Optional[Plan]

    # user override
    forced_recency: Optional[str]

    # recency
    as_of: str
    recency_days: int

    # workers
    sections: Annotated[List[tuple[int, str]], operator.add]  # (task_id, section_md)

    # reducer/image
    merged_md: str
    md_with_placeholders: str
    image_specs: List[dict]

    # Outputs
    final_english_blog: str
    final_translated_blog: str
    final: str


# -----------------------------
# 2) LLM
# -----------------------------
llm = ChatOpenAI(model="gpt-4.1-mini")
translation_llm = ChatOpenAI(model=os.getenv("TRANSLATION_MODEL", "gpt-4.1"))

ASSAMESE_TRANSLATION_PROVIDER = os.getenv(
    "ASSAMESE_TRANSLATION_PROVIDER", "anthropic"
).strip().lower()
ANTHROPIC_TRANSLATION_MODEL = os.getenv(
    "ANTHROPIC_TRANSLATION_MODEL", "claude-3-5-sonnet-20241022"
).strip()

# -----------------------------
# 3) Router
# -----------------------------
# -----------------------------
# 2.5) Translation (Input)
# -----------------------------
def topic_translation_node(state: State) -> dict:
    """
    Translates input_topic to English if target_language != English
    or if the topic itself is detected as non-English.
    """
    input_topic = state.get("input_topic") or state.get("topic") or ""
    target_lang = state.get("target_language", "English")

    # Simple heuristic: if target is English, assume input is English 
    # (or user wants it treated as such). 
    # But for a robust "multilingual input -> english research" flow, 
    # we should always normalize to English for the researcher.
    
    # We'll ask the LLM to Normalize.
    
    system_prompt = (
        "You are a helpful assistant. "
        "Translate the user's blog topic into clear, concise English for research purposes. "
        "Output ONLY the English topic. "
        "If it is already English, output it exactly as is."
    )
    
    english_topic = llm.invoke(
        [
            SystemMessage(content=system_prompt),
            HumanMessage(content=f"Topic: {input_topic}"),
        ]
    ).content.strip()
    
    return {
        "english_topic": english_topic,
        "topic": english_topic, # sync legacy field
    }

# -----------------------------
# 3) Router
# -----------------------------
ROUTER_SYSTEM = """You are a routing module for a technical blog planner.

Decide whether web research is needed BEFORE planning.

Modes:
- closed_book (needs_research=false): evergreen concepts.
- hybrid (needs_research=true): evergreen + needs up-to-date examples/tools/models.
- open_book (needs_research=true): volatile weekly/news/"latest"/pricing/policy.

If needs_research=true:
- Output 3–10 high-signal, scoped queries.
- For open_book weekly roundup, include queries reflecting last 7 days.
"""

def router_node(state: State) -> dict:
    decider = llm.with_structured_output(RouterDecision)
    # Use english_topic for decision
    topic_for_router = state.get("english_topic") or state.get("topic")
    
    decision = decider.invoke(
        [
            SystemMessage(content=ROUTER_SYSTEM),
            HumanMessage(content=f"Topic: {topic_for_router}\nAs-of date: {state['as_of']}"),
        ]
    )

    if decision.mode == "open_book":
        recency_days = 7
    elif decision.mode == "hybrid":
        recency_days = 45
    else:
        recency_days = 3650
        
    # User override logic
    forced_str = state.get("forced_recency")
    if forced_str:
        if "Last 7 Days" in forced_str:
            recency_days = 7
            # If user explicitly wants recent news, force open_book to ensure search happens
            decision.needs_research = True
        elif "Last 30 Days" in forced_str:
            recency_days = 30
            decision.needs_research = True
        elif "Last Year" in forced_str:
            recency_days = 365
            decision.needs_research = True
        elif "All Time" in forced_str:
            recency_days = 365 * 10 
            decision.needs_research = True
        # "Auto" falls through to original logic

    return {
        "needs_research": decision.needs_research,
        "mode": decision.mode,
        "queries": decision.queries,
        "recency_days": recency_days,
    }

def route_next(state: State) -> str:
    return "research" if state["needs_research"] else "orchestrator"

# -----------------------------
# 4) Research (Tavily)
# -----------------------------
def _tavily_search(query: str, max_results: int = 5) -> List[dict]:
    if not os.getenv("TAVILY_API_KEY"):
        return []
    try:
        from langchain_community.tools.tavily_search import TavilySearchResults  # type: ignore
        tool = TavilySearchResults(max_results=max_results)
        results = tool.invoke({"query": query})
        out: List[dict] = []
        for r in results or []:
            out.append(
                {
                    "title": r.get("title") or "",
                    "url": r.get("url") or "",
                    "snippet": r.get("content") or r.get("snippet") or "",
                    "published_at": r.get("published_date") or r.get("published_at"),
                    "source": r.get("source"),
                }
            )
        return out
    except Exception:
        return []

def _iso_to_date(s: Optional[str]) -> Optional[date]:
    if not s:
        return None
    try:
        return date.fromisoformat(s[:10])
    except Exception:
        return None

RESEARCH_SYSTEM = """You are a research synthesizer.

Given raw web search results, produce EvidenceItem objects.

Rules:
- Only include items with a non-empty url.
- Prefer relevant + authoritative sources.
- Normalize published_at to ISO YYYY-MM-DD if reliably inferable; else null (do NOT guess).
- Keep snippets short.
- Deduplicate by URL.
"""

def research_node(state: State) -> dict:
    queries = (state.get("queries") or [])[:10]
    raw: List[dict] = []
    for q in queries:
        raw.extend(_tavily_search(q, max_results=6))

    if not raw:
        return {"evidence": []}

    extractor = llm.with_structured_output(EvidencePack)
    pack = extractor.invoke(
        [
            SystemMessage(content=RESEARCH_SYSTEM),
            HumanMessage(
                content=(
                    f"As-of date: {state['as_of']}\n"
                    f"Recency days: {state['recency_days']}\n\n"
                    f"Raw results:\n{raw}"
                )
            ),
        ]
    )

    dedup = {}
    for e in pack.evidence:
        if e.url:
            dedup[e.url] = e
    evidence = list(dedup.values())

    if state.get("mode") == "open_book":
        as_of = date.fromisoformat(state["as_of"])
        cutoff = as_of - timedelta(days=int(state["recency_days"]))
        evidence = [e for e in evidence if (d := _iso_to_date(e.published_at)) and d >= cutoff]

    return {"evidence": evidence}

# -----------------------------
# 5) Orchestrator (Plan)
# -----------------------------
ORCH_SYSTEM = """You are a senior technical writer and developer advocate.
Produce a highly actionable outline for a technical blog post.

Requirements:
- 5–9 tasks, each with goal + 3–6 bullets + target_words.
- Tags are flexible; do not force a fixed taxonomy.

Grounding:
- closed_book: evergreen, no evidence dependence.
- hybrid: use evidence for up-to-date examples; mark those tasks requires_research=True and requires_citations=True.
- open_book: weekly/news roundup:
  - Set blog_kind="news_roundup"
  - No tutorial content unless requested
  - If evidence is weak, plan should explicitly reflect that (don’t invent events).

Output must match Plan schema.
"""

def orchestrator_node(state: State) -> dict:
    planner = llm.with_structured_output(Plan)
    mode = state.get("mode", "closed_book")
    evidence = state.get("evidence", [])

    forced_kind = "news_roundup" if mode == "open_book" else None

    plan = planner.invoke(
        [
            SystemMessage(content=ORCH_SYSTEM),
            HumanMessage(
                content=(
                    f"Topic: {state['topic']}\n"
                    f"Mode: {mode}\n"
                    f"As-of: {state['as_of']} (recency_days={state['recency_days']})\n"
                    f"{'Force blog_kind=news_roundup' if forced_kind else ''}\n\n"
                    f"Evidence:\n{[e.model_dump() for e in evidence][:16]}"
                )
            ),
        ]
    )
    if forced_kind:
        plan.blog_kind = "news_roundup"

    return {"plan": plan}


# -----------------------------
# 6) Fanout
# -----------------------------
def fanout(state: State):
    assert state["plan"] is not None
    return [
        Send(
            "worker",
            {
                "task": task.model_dump(),
                "topic": state["topic"],
                "mode": state["mode"],
                "as_of": state["as_of"],
                "recency_days": state["recency_days"],
                "plan": state["plan"].model_dump(),
                "evidence": [e.model_dump() for e in state.get("evidence", [])],
            },
        )
        for task in state["plan"].tasks
    ]

# -----------------------------
# 7) Worker
# -----------------------------
WORKER_SYSTEM = """You are a senior technical writer and developer advocate.
Write ONE section of a technical blog post in Markdown.

Constraints:
- Cover ALL bullets in order.
- Target words ±15%.
- Output only section markdown starting with "## <Section Title>".

Scope guard:
- If blog_kind=="news_roundup", do NOT drift into tutorials (scraping/RSS/how to fetch).
  Focus on events + implications.

Grounding:
- If mode=="open_book": do not introduce any specific event/company/model/funding/policy claim unless supported by provided Evidence URLs.
  For each supported claim, attach a Markdown link ([Source](URL)).
  If unsupported, write "Not found in provided sources."
- If requires_citations==true (hybrid tasks): cite Evidence URLs for external claims.

Code:
- If requires_code==true, include at least one minimal snippet.
"""

def worker_node(payload: dict) -> dict:
    task = Task(**payload["task"])
    plan = Plan(**payload["plan"])
    evidence = [EvidenceItem(**e) for e in payload.get("evidence", [])]

    bullets_text = "\n- " + "\n- ".join(task.bullets)
    evidence_text = "\n".join(
        f"- {e.title} | {e.url} | {e.published_at or 'date:unknown'}"
        for e in evidence[:20]
    )

    section_md = llm.invoke(
        [
            SystemMessage(content=WORKER_SYSTEM),
            HumanMessage(
                content=(
                    f"Blog title: {plan.blog_title}\n"
                    f"Audience: {plan.audience}\n"
                    f"Tone: {plan.tone}\n"
                    f"Blog kind: {plan.blog_kind}\n"
                    f"Constraints: {plan.constraints}\n"
                    f"Topic: {payload['topic']}\n"
                    f"Mode: {payload.get('mode')}\n"
                    f"As-of: {payload.get('as_of')} (recency_days={payload.get('recency_days')})\n\n"
                    f"Section title: {task.title}\n"
                    f"Goal: {task.goal}\n"
                    f"Target words: {task.target_words}\n"
                    f"Tags: {task.tags}\n"
                    f"requires_research: {task.requires_research}\n"
                    f"requires_citations: {task.requires_citations}\n"
                    f"requires_code: {task.requires_code}\n"
                    f"Bullets:{bullets_text}\n\n"
                    f"Evidence (ONLY cite these URLs):\n{evidence_text}\n"
                )
            ),
        ]
    ).content.strip()

    return {"sections": [(task.id, section_md)]}

# ============================================================
# 8) ReducerWithImages (subgraph)
#    merge_content -> translate_content -> decide_images -> generate_and_place_images
# ============================================================
def merge_content(state: State) -> dict:
    plan = state["plan"]
    if plan is None:
        raise ValueError("merge_content called without plan.")
    ordered_sections = [md for _, md in sorted(state["sections"], key=lambda x: x[0])]
    body = "\n\n".join(ordered_sections).strip()

    # Ensure each blog has a visual quick-scan table for readability.
    table_rows = []
    for t in plan.tasks:
        title = str(t.title).replace("|", "\\|")
        goal = str(t.goal).replace("|", "\\|")
        table_rows.append(f"| {title} | {goal} |")
    summary_table = (
        "## Quick Overview\n\n"
        "| Section | What You Will Learn |\n"
        "| --- | --- |\n"
        + "\n".join(table_rows)
    )

    merged_md = f"# {plan.blog_title}\n\n{summary_table}\n\n{body}\n"
    return {
        "merged_md": merged_md,
        "final_english_blog": merged_md
    }


def _translate_with_openai(source_md: str, target_lang: str) -> str:
    system_prompt = (
        f"You are a professional translator. Translate the following technical blog post into {target_lang}. "
        "Preserve all Markdown formatting exactly (headers, code blocks, bold/italic, links, lists). "
        "Do not translate code snippets, but do translate comments if appropriate. "
        "Maintain the technical tone and factual meaning."
    )
    return translation_llm.invoke(
        [
            SystemMessage(content=system_prompt),
            HumanMessage(content=source_md),
        ]
    ).content.strip()


def _assamese_qc_with_openai(translated_md: str) -> str:
    assamese_qc_prompt = (
        "You are an expert Assamese (Asomiya) editor. "
        "Rewrite the markdown in standard Assamese with correct grammar, spelling, syntax, and natural fluency. "
        "Keep all original meaning, facts, headings, links, and markdown structure unchanged. "
        "Do not translate code blocks. "
        "Use Assamese script consistently. "
        "Output only final corrected markdown."
    )
    return translation_llm.invoke(
        [
            SystemMessage(content=assamese_qc_prompt),
            HumanMessage(content=translated_md),
        ]
    ).content.strip()


def _translate_assamese_with_anthropic(source_md: str) -> str:
    api_key = (os.getenv("ANTHROPIC_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY is not set.")

    try:
        from anthropic import Anthropic  # type: ignore
    except Exception as exc:
        raise RuntimeError("anthropic package is not installed.") from exc

    client = Anthropic(api_key=api_key)
    message = client.messages.create(
        model=ANTHROPIC_TRANSLATION_MODEL,
        max_tokens=8192,
        temperature=0,
        system=(
            "You are a professional Assamese (Asomiya) translator and editor.\n"
            "Translate the full markdown technical blog from English to standard Assamese.\n"
            "Rules:\n"
            "1) Preserve Markdown structure exactly (headings, tables, links, lists, emphasis).\n"
            "2) Keep code blocks unchanged; translate only explanatory natural language.\n"
            "3) Use correct Assamese spelling, grammar, and natural phrasing.\n"
            "4) Keep factual meaning unchanged; do not add or remove claims.\n"
            "5) Output only the final Assamese markdown."
        ),
        messages=[
            {"role": "user", "content": source_md},
        ],
    )

    text_parts: List[str] = []
    for part in message.content:
        if getattr(part, "type", "") == "text":
            text = getattr(part, "text", "")
            if text:
                text_parts.append(text)

    translated_md = "\n".join(text_parts).strip()
    if not translated_md:
        raise RuntimeError("Anthropic returned empty translation output.")
    return translated_md

def translate_content(state: State) -> dict:
    source_md = state["merged_md"]
    target_lang = state.get("target_language", "English")
    
    if target_lang.lower() == "english":
        return {
            "final_translated_blog": source_md,
            # We keep merged_md as the active one for image placement
            "merged_md": source_md
        }

    target_norm = target_lang.strip().lower()
    is_assamese = "assamese" in target_norm or "অসম" in target_lang
    use_anthropic_for_assamese = (
        is_assamese and ASSAMESE_TRANSLATION_PROVIDER == "anthropic"
    )

    if use_anthropic_for_assamese:
        try:
            translated_md = _translate_assamese_with_anthropic(source_md)
        except Exception as exc:
            print(
                "[translate_content] Anthropic Assamese translation failed; "
                f"falling back to OpenAI. Error: {exc}"
            )
            translated_md = _translate_with_openai(source_md, target_lang)
            translated_md = _assamese_qc_with_openai(translated_md)
    else:
        translated_md = _translate_with_openai(source_md, target_lang)
        if is_assamese:
            translated_md = _assamese_qc_with_openai(translated_md)
    
    return {
        "final_translated_blog": translated_md,
        "merged_md": translated_md  # Update merged_md so image logic sees translated text
    }


DECIDE_IMAGES_SYSTEM = """You are an expert technical editor.
Decide if images/diagrams are needed for THIS blog.

Rules:
- Max 3 images total.
- Each image must materially improve understanding (diagram/flow/table-like visual).
- Insert placeholders exactly: [[IMAGE_1]], [[IMAGE_2]], [[IMAGE_3]].
- If no images needed: md_with_placeholders must equal input and images=[].
- Avoid decorative images; prefer technical diagrams with short labels.

Multilingual Instructions:
- The blog content provided is in the TARGET LANGUAGE.
- Generate `caption` in the TARGET LANGUAGE.
- Generate `prompt` in ENGLISH (for the image generator).
- `alt` text should be in the TARGET LANGUAGE.

Return strictly GlobalImagePlan.
"""

def decide_images(state: State) -> dict:
    planner = llm.with_structured_output(GlobalImagePlan)
    merged_md = state["merged_md"]
    plan = state["plan"]
    assert plan is not None
    
    # We need to know the language for the prompt instructions, 
    # though the system prompt handles it if we pass the text.
    target_lang = state.get("target_language", "English")

    image_plan = planner.invoke(
        [
            SystemMessage(content=DECIDE_IMAGES_SYSTEM),
            HumanMessage(
                content=(
                    f"Blog kind: {plan.blog_kind}\n"
                    f"Topic: {state['topic']}\n"
                    f"Target Language: {target_lang}\n\n"
                    "Insert placeholders + propose image prompts.\n\n"
                    f"{merged_md}"
                )
            ),
        ]
    )

    md_with_placeholders = image_plan.md_with_placeholders
    image_specs = [img.model_dump() for img in image_plan.images]

    # Fallback: keep at least one visual slot so outputs are not pure text walls.
    if not image_specs:
        placeholder = "[[IMAGE_1]]"
        if placeholder not in md_with_placeholders:
            if "\n\n" in md_with_placeholders:
                md_with_placeholders = md_with_placeholders.replace("\n\n", f"\n\n{placeholder}\n\n", 1)
            else:
                md_with_placeholders = f"{md_with_placeholders}\n\n{placeholder}\n"
        image_specs = [
            {
                "placeholder": placeholder,
                "filename": "blog_overview.png",
                "alt": "Blog overview visual",
                "caption": "Visual summary of the blog topic",
                "prompt": (
                    "Create a clean editorial infographic summarizing this topic: "
                    f"{state.get('topic', 'technical blog')}."
                ),
                "size": "1536x1024",
                "quality": "medium",
            }
        ]

    return {
        "md_with_placeholders": md_with_placeholders,
        "image_specs": image_specs,
    }


def _gemini_generate_image_bytes(prompt: str) -> bytes:
    """
    Returns raw image bytes generated by Gemini.
    Requires: pip install google-genai
    Env var: GOOGLE_API_KEY
    """
    from google import genai
    from google.genai import types

    api_key = os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        raise RuntimeError("GOOGLE_API_KEY is not set.")

    client = genai.Client(api_key=api_key)

    resp = client.models.generate_content(
        model="gemini-2.5-flash-image",
        contents=prompt,
        config=types.GenerateContentConfig(
            response_modalities=["IMAGE"],
            safety_settings=[
                types.SafetySetting(
                    category="HARM_CATEGORY_DANGEROUS_CONTENT",
                    threshold="BLOCK_ONLY_HIGH",
                )
            ],
        ),
    )

    # Depending on SDK version, parts may hang off resp.candidates[0].content.parts
    parts = getattr(resp, "parts", None)
    if not parts and getattr(resp, "candidates", None):
        try:
            parts = resp.candidates[0].content.parts
        except Exception:
            parts = None

    if not parts:
        raise RuntimeError("No image content returned (safety/quota/SDK change).")

    for part in parts:
        inline = getattr(part, "inline_data", None)
        if inline and getattr(inline, "data", None):
            return inline.data

    raise RuntimeError("No inline image bytes found in response.")


def _safe_slug(title: str) -> str:
    s = title.strip().lower()
    s = re.sub(r"[^a-z0-9 _-]+", "", s)
    s = re.sub(r"\s+", "_", s).strip("_")
    return s or "blog"


def _safe_image_filename(filename: str) -> str:
    """Force model-provided filenames to a safe basename under images/."""
    name = Path((filename or "").strip()).name
    stem = _safe_slug(Path(name).stem)
    suffix = Path(name).suffix.lower()
    if suffix not in {".png", ".jpg", ".jpeg", ".webp"}:
        suffix = ".png"
    return f"{stem or 'image'}{suffix}"


def _image_generation_enabled() -> bool:
    val = os.getenv("ENABLE_IMAGE_GENERATION", "true").strip().lower()
    return val not in {"0", "false", "no", "off"}


def _wrap_text_for_width(text: str, max_chars: int = 42) -> List[str]:
    cleaned = " ".join((text or "").split())
    if not cleaned:
        return []
    wrapped = textwrap.wrap(cleaned, width=max_chars)
    return wrapped or [cleaned]


def _load_caption_font(image_width: int):
    from PIL import ImageFont

    font_size = max(14, min(42, image_width // 28))
    candidates = []
    env_path = os.getenv("CAPTION_FONT_PATH")
    if env_path:
        candidates.append(env_path)
    candidates.extend(
        [
            "/System/Library/Fonts/Supplemental/NotoSansDevanagari-Regular.ttf",
            "/System/Library/Fonts/Supplemental/NotoSansBengali-Regular.ttf",
            "/System/Library/Fonts/Supplemental/NotoSansCJK-Regular.ttc",
            "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
            "/Library/Fonts/Arial Unicode.ttf",
        ]
    )
    for font_path in candidates:
        try:
            return ImageFont.truetype(font_path, size=font_size)
        except Exception:
            continue
    return ImageFont.load_default()


def _embed_caption_overlay(image_path: Path, caption: str) -> None:
    """
    Draw translated caption directly into the image file.
    Uses Pillow default font as a portable baseline.
    """
    if not caption.strip():
        return

    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError as exc:
        raise RuntimeError("Pillow is required for caption overlay.") from exc

    with Image.open(image_path).convert("RGBA") as im:
        draw = ImageDraw.Draw(im)
        font = _load_caption_font(im.width)
        lines = _wrap_text_for_width(caption, max_chars=42)
        if not lines:
            return

        line_boxes = [draw.textbbox((0, 0), ln, font=font) for ln in lines]
        line_heights = [(box[3] - box[1]) for box in line_boxes]
        line_widths = [(box[2] - box[0]) for box in line_boxes]
        text_block_h = sum(line_heights) + (4 * (len(lines) - 1))
        overlay_pad = 10
        box_h = text_block_h + 2 * overlay_pad
        y0 = max(0, im.height - box_h)

        overlay = Image.new("RGBA", im.size, (0, 0, 0, 0))
        odraw = ImageDraw.Draw(overlay)
        odraw.rectangle([(0, y0), (im.width, im.height)], fill=(0, 0, 0, 170))

        y = y0 + overlay_pad
        for idx, line in enumerate(lines):
            w = line_widths[idx]
            x = max(overlay_pad, (im.width - w) // 2)
            odraw.text((x, y), line, fill=(255, 255, 255, 255), font=font)
            y += line_heights[idx] + 4

        composed = Image.alpha_composite(im, overlay)
        out = composed.convert("RGB") if image_path.suffix.lower() in {".jpg", ".jpeg"} else composed
        out.save(image_path)


def _write_placeholder_svg(image_path: Path, title: str, subtitle: str) -> None:
    width = 1400
    height = 900
    title_lines = _wrap_text_for_width(title or "Visual Placeholder", max_chars=40)[:3]
    subtitle_lines = _wrap_text_for_width(subtitle or "", max_chars=58)[:5]

    def _svg_text(lines: List[str], x: int, y: int, size: int, step: int) -> str:
        out = []
        for i, line in enumerate(lines):
            safe = html.escape(line)
            yy = y + i * step
            out.append(
                f"<text x='{x}' y='{yy}' fill='#ffffff' font-family='Arial, Helvetica, sans-serif' "
                f"font-size='{size}' font-weight='700'>{safe}</text>"
            )
        return "".join(out)

    svg = (
        f"<svg xmlns='http://www.w3.org/2000/svg' width='{width}' height='{height}' viewBox='0 0 {width} {height}'>"
        "<defs><linearGradient id='bg' x1='0' y1='0' x2='1' y2='1'>"
        "<stop offset='0%' stop-color='#0f4c5c'/><stop offset='100%' stop-color='#1d7874'/>"
        "</linearGradient></defs>"
        "<rect width='100%' height='100%' fill='url(#bg)'/>"
        "<rect x='70' y='90' width='1260' height='720' rx='24' fill='rgba(255,255,255,0.08)' stroke='rgba(255,255,255,0.45)'/>"
        "<text x='110' y='170' fill='#a7f3d0' font-family='Arial, Helvetica, sans-serif' font-size='30' font-weight='700'>BLOG VISUAL</text>"
        f"{_svg_text(title_lines, 110, 260, 54, 70)}"
        f"{_svg_text(subtitle_lines, 110, 520, 30, 46)}"
        "</svg>"
    )
    image_path.write_text(svg, encoding="utf-8")


def generate_and_place_images(state: State) -> dict:
    plan = state["plan"]
    assert plan is not None

    md = state.get("md_with_placeholders") or state["merged_md"]
    image_specs = state.get("image_specs", []) or []
    image_enabled = _image_generation_enabled()

    # If no images requested, just write merged markdown
    if not image_specs:
        filename = f"{_safe_slug(plan.blog_title)}.md"
        Path(filename).write_text(md, encoding="utf-8")
        return {"final": md}

    images_dir = Path("images")
    images_dir.mkdir(exist_ok=True)

    for spec in image_specs:
        placeholder = spec["placeholder"]
        filename = _safe_image_filename(spec.get("filename", "image.png"))
        out_path = images_dir / filename
        caption = str(spec.get("caption", "") or "")

        if not image_enabled:
            fallback_name = f"{Path(filename).stem}_disabled.svg"
            fallback_path = images_dir / fallback_name
            _write_placeholder_svg(
                fallback_path,
                caption or spec.get("alt", "Visual placeholder"),
                "Image generation is disabled in runtime configuration.",
            )
            img_md = f"![{spec['alt']}](images/{fallback_name})\n*{spec['caption']}*"
            md = md.replace(placeholder, img_md)
            continue

        # generate only if needed
        if not out_path.exists():
            try:
                img_bytes = _gemini_generate_image_bytes(spec["prompt"])
                out_path.write_bytes(img_bytes)
            except Exception as e:
                fallback_name = f"{Path(filename).stem}_fallback.svg"
                fallback_path = images_dir / fallback_name
                _write_placeholder_svg(
                    fallback_path,
                    caption or spec.get("alt", "Visual placeholder"),
                    "Image service unavailable. Placeholder inserted automatically.",
                )
                img_md = (
                    f"![{spec['alt']}](images/{fallback_name})\n*{spec['caption']}*\n\n"
                    f"> Image generation fallback used: {str(e)[:220]}"
                )
                md = md.replace(placeholder, img_md)
                continue

        try:
            _embed_caption_overlay(out_path, caption)
        except Exception:
            # Keep flow resilient: image still usable even if overlay fails.
            pass

        img_md = f"![{spec['alt']}](images/{filename})\n*{spec['caption']}*"
        md = md.replace(placeholder, img_md)

    filename = f"{_safe_slug(plan.blog_title)}.md"
    Path(filename).write_text(md, encoding="utf-8")
    return {"final": md}

# build reducer subgraph
reducer_graph = StateGraph(State)
reducer_graph.add_node("merge_content", merge_content)
reducer_graph.add_node("translate_content", translate_content)
reducer_graph.add_node("decide_images", decide_images)
reducer_graph.add_node("generate_and_place_images", generate_and_place_images)

reducer_graph.add_edge(START, "merge_content")
reducer_graph.add_edge("merge_content", "translate_content")
reducer_graph.add_edge("translate_content", "decide_images")
reducer_graph.add_edge("decide_images", "generate_and_place_images")
reducer_graph.add_edge("generate_and_place_images", END)
reducer_subgraph = reducer_graph.compile()

# -----------------------------
# 9) Build main graph
# -----------------------------
g = StateGraph(State)
g.add_node("topic_translation", topic_translation_node)
g.add_node("router", router_node)
g.add_node("research", research_node)
g.add_node("orchestrator", orchestrator_node)
g.add_node("worker", worker_node)
g.add_node("reducer", reducer_subgraph)

g.add_edge(START, "topic_translation")
g.add_edge("topic_translation", "router")
g.add_conditional_edges("router", route_next, {"research": "research", "orchestrator": "orchestrator"})
g.add_edge("research", "orchestrator")

g.add_conditional_edges("orchestrator", fanout, ["worker"])
g.add_edge("worker", "reducer")
g.add_edge("reducer", END)

app = g.compile()
app
