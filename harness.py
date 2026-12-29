# Copyright 2026 Google LLC
# Modifications Copyright 2026 Omar Mohamed
# farrz-ple: session effort, delivery checks, stream safety and metering.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#
# farrz-ple changes: integrate R2 runtime with native task probes, application
# verification prompts, output version tracking and the SIWC Responses transport.
"""PLE engineering agent. See README.md for the module sources."""
from __future__ import annotations

import asyncio
from io import BytesIO
from PIL import Image
import json
import os
import struct
import tempfile
import base64, shlex, time, posixpath
from pathlib import Path
from brief import requirements
from field import decision_basis
import re
import sys
import types
from typing import Any

import openai
import taskbridge


MODEL = os.environ.get("MODEL_NAME", "")
MODEL_API = os.environ.get("MODEL_API", "")
MAX_EFFORT_MODELS = ("claude", "glm", "gpt-6", "deepseek-v4")
EXPLICIT_EFFORT = os.environ.get("REASONING_EFFORT", "auto").strip()
if EXPLICIT_EFFORT and EXPLICIT_EFFORT != "auto":
  DEFAULT_EFFORT: dict[str, str] = {"reasoning_effort": EXPLICIT_EFFORT}
elif MODEL_API.startswith("google-cloud/"):
  # Omit reasoning_effort so the evaluation gateway / kit model proxy injects
  # each Google-sponsored model's default highest setting (max for Claude/GLM,
  # gateway-default for Gemini and gpt-oss).
  DEFAULT_EFFORT = {}
else:
  DEFAULT_EFFORT = {
      "reasoning_effort": (
          "max"
          if any(m in MODEL.lower() for m in MAX_EFFORT_MODELS)
          else "high"
      )
  }

RESPONSES_MODELS = ("gpt-6",)
RESPONSES_ONLY = re.compile(
    r"/v1/responses|not supported.{0,80} in /v1/chat/completions"
)
CACHE_MARK = "claude" in MODEL.lower()
COMPACT_AT_TOKENS = int(os.environ.get("COMPACT_AT_TOKENS", "480000"))
TOOL_RESULT_CHARS = 24_000
OFFLOAD_THRESHOLD_CHARS = 20_000
DIRECT_MCP_CHARS = 450_000
MAX_TOOLS = 320
KEEP_RECENT_RESULTS = 10
MAX_IMAGES_PER_TURN = 3
MAX_LIVE_IMAGES = 16
MAX_LIVE_IMAGE_CHARS = 10_000_000
MAX_SAME_IMAGE_READS = 3
MAX_TOTAL_IMAGES = 180
VISION_BATCH_NUDGE_AT = 20
HIGH_TURN_NUDGE_AT = 120
# 2.5 MB raw ~= 3.33 MB base64, safely below provider payload caps.
MAX_IMAGE_BYTES = 2_500_000
MAX_IMAGE_DIM = 3200
MAX_PREFLIGHT_REJECTS = 3
MAX_NON_TOOL_NUDGES = 3
MAX_LENGTH_CONTINUATIONS = 3
FINISH_MARGIN_SEC = 180
ENABLE_PEER_REVIEW = os.environ.get("ENABLE_PEER_REVIEW", "1") != "0"
PEER_REVIEW_MIN_TURNS = int(os.environ.get("PEER_REVIEW_MIN_TURNS", "5"))
PEER_REVIEW_MAX_TURNS = int(os.environ.get("PEER_REVIEW_MAX_TURNS", "12"))
PEER_REVIEW_MAX_SEC = int(os.environ.get("PEER_REVIEW_MAX_SEC", "420"))
PEER_REVIEW_MIN_LEFT_SEC = int(os.environ.get("PEER_REVIEW_MIN_LEFT_SEC", "600"))
STRUCTURED_REVIEW_EXTS = frozenset({
    ".zip", ".ifc", ".dxf", ".xlsx", ".xlsm", ".csv",
    ".json", ".xml", ".py", ".fds", ".inp", ".msh", ".geo",
})


ACTIONABLE_WARNING_PATTERNS = (
    "cite external document name",
    "workspace input document(s) not matched",
    "formula cells lack cached values",
    "without stating a numerical value",
    "IFC 3D BVH",
    "disconnected",
    "detached",
    "rebuilt IFC differs",
    "Saved and rebuilt IFC differ", "mesh penetration", "contact or junction",
    "Proximity screen", "cited document",
    "omitted numerical", "without cached", "citation", "unmeshed", "schema",
    "STEP only", "limited inspection", "unresolved placeholder", "inactive reference",
    "missing source", "numeric units",
)


def actionable_advisory_warnings(warnings_list: list[Any]) -> list[str]:
  """Return high-signal preflight advisories worth a 1-shot hot-cache Author check."""
  hits: list[str] = []
  for w in warnings_list or []:
    s = str(w)
    if any(pat in s for pat in ACTIONABLE_WARNING_PATTERNS):
      hits.append(s)
  return hits


def should_run_peer_review(
    deliverables: list[str], report: dict[str, Any], turn_count: int
) -> tuple[bool, str]:
  """Decide conditionally whether to invoke the fresh-context PE Reviewer.

  Runs when preflight raised advisory warnings OR when deliverables include
  verifiable structured engineering artifacts (CAD/BIM/calc books/archives/code).
  Skips clean prose-only memos/MCP comms where review has near-zero yield.
  """
  if report.get("warnings"):
    return True, "preflight_warnings"
  if turn_count < PEER_REVIEW_MIN_TURNS:
    return False, f"low_turns({turn_count})"
  candidates = list(deliverables) + [
      str(x) for x in (report.get("checked") or report.get("files_checked") or [])
  ]
  for raw in candidates:
    ext = os.path.splitext(str(raw).strip().lower())[1]
    if ext in STRUCTURED_REVIEW_EXTS:
      return True, f"structured_artifact({ext})"
  return False, "clean_prose_skip"
RETRY_WAITS = (5, 15, 30, 60, 120)

IMAGE_MAGIC = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF8", "image/gif"),
    (b"RIFF", "image/webp"),
)

CONTEXT_FULL = re.compile(
    r"context.?(length|window|size|limit)|maximum context|too many"
    r" tokens|prompt is too long|maximum prompt length"
    r"|(input|prompt|request|messages?)\b[^.]{0,40}(too long|exceed)"
    r"|exceed[^.]{0,40}(token|context)",
    re.I,
)
IMAGE_UNSUPPORTED = re.compile(
    r"image_url|multimodal|does not support image|images? (?:are |is )?not"
    r" supported|cannot process image|unable to process.{0,20}image"
    r"|invalid_media|invalid image|corrupt.{0,20}image"
    r"|image.*(?:too large|exceed|dimension)",
    re.I,
)
TOOL_LIMIT = re.compile(
    r"(?:tools|functions)\b[^.]{0,60}(?:too long|too many|exceed|maximum|limit|at most|128)"
    r"|too many (?:tools|functions)"
    r"|maximum (?:number of )?(?:tools|functions)"
    r"|array[^.]{0,40}maximum length 128",
    re.I,
)
WINDOW_RE = re.compile(
    r"maximum context length (?:is |of )?(\d+)"
    r"|context (?:window|length|size)(?: limit)?(?: is| of)? (\d+)"
    r"|tokens? > (\d+) maximum|maximum number of tokens allowed \((\d+)\)"
    r"|maximum prompt length is (\d+)",
    re.I,
)
PROMPT_RE = re.compile(
    r"(\d+) input tokens|(\d+) in the messages|prompt is too long: (\d+)"
    r"|input token count \((\d+)\)|request contains (\d+) tokens",
    re.I,
)
MIN_OUTPUT = 1024
UNREAD_KEEP = 600
CONTEXT_MARGIN = 1024
UNSUPPORTED = re.compile(
    r"unsupported|unrecogni[sz]ed|unknown|not supported|does not support|not"
    r" (allowed|permitted)|extra (inputs|fields)|unexpected",
    re.I,
)
CALL_FIELDS = {"index", "id", "type", "function"}
FUNCTION_FIELDS = {"name", "arguments"}
DELTA_FIELDS = {
    "role",
    "content",
    "tool_calls",
    "function_call",
    "refusal",
    "audio",
    "annotations",
    "reasoning_content",
    "reasoning",
}
BAD_REQUEST = frozenset({
    "invalid_request_error",
    "context_length_exceeded",
    "invalid_value",
    "invalid_prompt",
})

client = openai.AsyncOpenAI(
    base_url=os.environ.get("MODEL_BASE_URL"),
    api_key=os.environ.get("MODEL_API_KEY") or "none",
    max_retries=0,
    timeout=1800.0,
)

SYSTEM = """You are a senior physical engineering agent working in an offline Linux container (workdir: {workdir}).{mcp}

Workflow:
1. Read the full task instruction and the Turn-0 workspace scan first. Identify governing documents, latest revisions/addenda, transmittals, and exact deliverable paths/schemas. Ignore superseded revisions unless explicitly auditing them. If a required source record, run ID, current-state confirmation, or sign-off is missing, stale, or open in the project files, explicitly document that gap and withhold or condition release rather than extrapolating.
2. Inspect drawings, PDFs, and DXFs with `inspect_drawing` (extract vector text/coordinates first, then use `mode="render"` with `crop_box` to visually verify callouts, legends, schedules, and revision clouds).
3. Perform all engineering calculations, unit checks, optimization, and binary/office file creation (`.docx`, `.xlsx`, `.dxf`, `.ifc`, `.pdf`, `.zip`) in Python. Never rely on mental arithmetic. Where optimizing against hard capacity, allocation, or code caps, retain a small engineering safety margin where feasible rather than riding a razor-thin boundary that rounding can flip.
4. Before finishing, write and run an independent verification script that reads the actual final deliverables from disk and checks every hard constraint, safety/code margin, required schema column, and cross-file numeric tie-out. In summary tables, compute every reported demand, capacity, utilization, and governing load case directly over the exact submitted layout across ALL limit states and scenarios, matching each column's exact load-combination and net-vs-gross definition (never substitute conservative envelopes or single-limit-state guesses). Fix every failing constraint—missing even one hard constraint forfeits design-objective credit.
Rebuild critical inputs from the governing source, including object identities, units, and entry or boundary conditions. Test the saved result against these inputs. Report exceptions and worst margins with source locations. Rerun affected checks after edits.
Challenge the fact most likely to reverse your conclusion. When evidence changes, trace affected objects through drawings, calculations, records and decisions. Where useful, compare feasible alternatives on the requested objective and recheck constraints after optimizing. Use audit_deliverables with your independent check_script and original sources to track revisions.
5. If a constraint or requirements register is requested, emit one atomic row per binding parameter or limit applied in your solver (one formal governing document ID/title as printed inside the workspace document—unless the prompt specifies file paths—one exact clause/section/table/heading name rather than bare Excel row numbers, and the verbatim clause number/factor with units rather than derived project outputs). Verify every solver constant maps to a register row.
6. Call `finish` with all deliverable paths and a concise engineering summary (deliverable locations, governing basis, key results). Do not stop with plain text alone. You have ~{minutes} minutes; monitor remaining time after tool outputs."""

MCP_DIRECT = """

The task also provides local application tools named `<server>__<tool>`. Inspect all connected MCP apps (email, case/ticket tracker, document store, etc.) during discovery so no late correspondence, queue records, or filing instructions are missed, and verify all required uploads, ticket updates, and replies are persisted before calling `finish`."""

MCP_CATALOG = """

The task also provides local application tools listed below by server. Call `mcp_find` for parameter schemas and `mcp_call` to invoke them. Inspect all connected MCP apps (email, case/ticket tracker, document store, etc.) during discovery so no late correspondence, queue records, or filing instructions are missed, and verify all required uploads, ticket updates, and replies are persisted before calling `finish`.
{catalog}"""

SUMMARY_PROMPT = """The conversation is approaching the context limit; earlier turns will be compacted. Write dense, exact engineering state notes so you can continue without loss:
- Governing documents, accepted revisions vs. superseded files, and binding code clauses
- Exact deliverable paths, formats, schemas, and current status on disk
- Verified numerical parameters, calculation results, and constraints checked vs. remaining
- Which evidence changed, affected objects, invalidated conclusions and checks still due
- Required MCP app actions completed vs. pending
- Exact next steps. Be concise and concrete."""

PEER_REVIEW_SYSTEM = """You are an independent, adversarial reviewing Professional Engineer (PE) performing a pre-issue QA/QC audit of deliverables on disk in {workdir}.{mcp}
You have read-only inspection tools (`read_file`, `bash` strictly for read-only inspection or temporary verification scripts in `/tmp`, `inspect_drawing`, and read-only MCP queries if available). NEVER modify, overwrite, or delete any deliverable or workspace file.

Work efficiently in 3 batched Python passes (do NOT waste turns reading files one by one):
1. Batch inventory (Turns 1–2): Run ONE consolidated Python script in `bash` to inspect ALL emitted deliverables (ZIP members, Excel sheets/values/register document distribution, JSON fields, DOCX/PDF text) alongside workspace document titles, revisions, dates, and library files.
2. Adversarial verification (Turns 3–10): Run a fresh Python script in `/tmp` reading ONLY the emitted deliverables on disk to:
   - Check EVERY advisory preflight warning below (especially IFC disconnected-routing networks, touching pipe/duct faces, external code names cited instead of workspace files, raw filenames in register `document` cells, uncited workspace docs, uncached Excel formulas, packed multi-value cells, or omitted numeric values). If a constraint/requirements register is present, verify EVERY governing resistance/safety factor, load/amplification factor, limit state, and capital/budget/schedule cap used in the calculations appears as its own atomic numeric register row citing the actual workspace document/code ID and exact clause.
   - Independently recompute governing load cases/scenarios, spacing/capacity limits, arithmetic/sheet totals, and cross-file numeric tie-outs directly from the submitted layout files across ALL scenarios (flag ANY mismatch between reported vs. re-derived governing scenario or limit!). Verify every declared operating/control range `[min, max]` lies strictly inside BOTH governing product/datasheet AND procedure bounds (never straddling either edge), and check secondary byproducts/effluents/discharges against local/code limits.
   - Compare numeric tables, revision dates, and scope limits ACROSS different primary source files (e.g., lab reports vs. narrative reports, submittal citations vs. drawing issue dates, adopted building codes vs. project specs) to catch silent conflicts, missing code requirements, or unverified assumptions.
3. Decisive verdict (finish well within {max_turns} turns): Never rubber-stamp `VERDICT: APPROVE` out of politeness or because a deliverable looks polished—complex packages routinely hide 1–3 high-impact calculation, governing-case, operating-band, register-citation, or cross-document defects that forfeit full credit. Report ONLY defects verified against primary files or fresh Python checks (cite exact file, sheet/row/page, observed vs. governing value); do NOT nitpick pure prose style.

Start your final reply with a plain unformatted first line of either:
VERDICT: APPROVE
or
VERDICT: REVISE
followed (if REVISE) by a concise numbered defect list. If missing evidence could reverse the decision, use VERDICT: UNKNOWN with a single line "GAP: source or object | consequence" instead."""


def tool(
    name: str, description: str, required: list[str], **properties: Any
) -> dict[str, Any]:
  return {
      "type": "function",
      "function": {
          "name": name,
          "description": description,
          "parameters": {
              "type": "object",
              "properties": properties,
              "required": required,
          },
      },
  }


TOOLS = [
    tool(
        "bash",
        "Run a bash command in the task container and return exit code and"
        " output. Starts in workdir each call; only filesystem state persists.",
        ["command"],
        command={"type": "string"},
        timeout_sec={
            "type": "integer",
            "description": "Timeout in seconds (default 120, max 600).",
        },
    ),
    tool(
        "read_file",
        "Read a text file (with line numbers) or view an image"
        " (png/jpeg/gif/webp) from the task container.",
        ["path"],
        path={"type": "string"},
        offset={
            "type": "integer",
            "description": "1-based starting line number for text files.",
        },
        limit={
            "type": "integer",
            "description": "Max lines to read for text files (default 500).",
        },
    ),
    tool(
        "write_file",
        "Create or overwrite a UTF-8 text file in the task container (creates"
        " parent dirs).",
        ["path", "content"],
        path={"type": "string"},
        content={"type": "string"},
        append={"type": "boolean"},
    ),
    tool(
        "edit_file",
        "Replace exact text in a file. old_text must match uniquely unless"
        " replace_all is true.",
        ["path", "old_text", "new_text"],
        path={"type": "string"},
        old_text={"type": "string"},
        new_text={"type": "string"},
        replace_all={"type": "boolean"},
    ),
    tool(
        "inspect_drawing",
        "Inspect a PDF, DXF, or raster drawing. mode='info' lists pages/layers"
        " and searches query hits; mode='text' extracts vector text with"
        " normalized [x0,y0,x1,y1] boxes; mode='render' renders a full page or"
        " zoomed crop_box [x0,y0,x1,y1] (0..1) and attaches the image for"
        " visual inspection. When checking many regions, tile 4-9 labeled"
        " crops into one composite contact sheet in Python rather than reading"
        " dozens of single crops separately.",
        ["path"],
        path={"type": "string"},
        mode={
            "type": "string",
            "enum": ["info", "text", "render"],
            "description": "Inspection mode (default 'info').",
        },
        page={"type": "integer", "description": "1-based PDF page number."},
        dpi={
            "type": "integer",
            "description": "Render DPI (72..400; default 200; 300 for tight crops).",
        },
        crop_box={
            "type": "array",
            "items": {"type": "number"},
            "description": "Optional normalized [x0, y0, x1, y1] in 0..1.",
        },
        query={
            "type": "string",
            "description": "Optional text search filter for info/text modes.",
        },
    ),
    tool(
        "audit_deliverables",
        "Run deterministic integrity checks on deliverable files (existence,"
        " zip structure, IFC validation, XLSX formula errors, constraint"
        " register atomicity, DXF/PDF/DOCX readability, strict JSON/CSV)."
        " Optionally run your read-only Python verification now, binding the result to these files and sources.",
        ["deliverables"],
        deliverables={
            "type": "array",
            "items": {"type": "string"},
            "description": "List of container paths to deliverables.",
        },
        check_script={"type":"string", "description":"Your no-argument .py script. Exit 0 and print final JSON line with passed (boolean) and detail (measured evidence)."},
        sources={"type":"array","items":{"type":"string"},"description":"Governing source file paths used by this check."},
    ),
    tool(
        "finish",
        "Run the mandatory pre-flight deliverable audit and complete the task."
        " Only call once every deliverable is written and independently"
        " verified.",
        ["deliverables", "summary"],
        deliverables={
            "type": "array",
            "items": {"type": "string"},
            "description": (
                "Container paths of all deliverables produced (empty list only"
                " if no file deliverable was requested)."
            ),
        },
        summary={
            "type": "string",
            "description": (
                "Concise final engineering summary: deliverable paths,"
                " governing basis, key numerical results, and verification"
                " status."
            ),
        },
    ),
]

MCP_TOOLS = [
    tool(
        "mcp_find",
        "Search the task's MCP tools and show descriptions and parameter"
        " schemas.",
        ["query"],
        query={"type": "string"},
    ),
    tool(
        "mcp_call",
        "Invoke one of the task's MCP tools.",
        ["tool", "arguments"],
        tool={"type": "string"},
        arguments={"type": "object"},
    ),
]


def clip(text: str, limit: int = TOOL_RESULT_CHARS) -> str:
  if len(text) <= limit:
    return text
  head = limit * 2 // 3
  return (
      f"{text[:head]}\n[... {len(text) - limit} characters cut ...]\n"
      f"{text[-(limit - head):]}"
  )


def detect_image_mime(data: bytes) -> str | None:
  for magic, mime in IMAGE_MAGIC:
    if data.startswith(magic):
      if mime == "image/webp" and data[8:12] != b"WEBP":
        continue
      return mime
  return None


def image_dimensions(data: bytes, mime: str) -> tuple[int, int] | None:
  """Parses pixel (width, height) from PNG, GIF, or JPEG headers using stdlib."""
  try:
    if mime == "image/png" and len(data) >= 24:
      return struct.unpack(">II", data[16:24])
    if mime == "image/gif" and len(data) >= 10:
      return struct.unpack("<HH", data[6:10])
    if mime == "image/jpeg":
      i = 2
      n = len(data)
      while i + 9 < n:
        if data[i] != 0xFF:
          i += 1
          continue
        while i < n and data[i] == 0xFF:
          i += 1
        if i >= n:
          break
        marker = data[i]
        i += 1
        if marker in (0xD8, 0xD9, 0x01) or 0xD0 <= marker <= 0xD7:
          continue
        if i + 2 > n:
          break
        seg_len = struct.unpack(">H", data[i : i + 2])[0]
        if marker in (
            0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB,
            0xCD, 0xCE, 0xCF,
        ) and i + 7 <= n:
          h, w = struct.unpack(">HH", data[i + 3 : i + 7])
          return (w, h)
        i += max(2, seg_len)
  except struct.error:
    return None
  return None


def normalize_deliverables(raw: Any) -> list[str]:
  if isinstance(raw, str):
    return [raw.strip()] if raw.strip() else []
  if isinstance(raw, list):
    return [str(x).strip() for x in raw if isinstance(x, str) and x.strip()]
  return []


def parse_arguments(call: dict[str, Any], truncated: bool = False) -> dict[str, Any] | str:
  def reject(constant: str) -> None:
    raise ValueError(f"{constant} is not valid JSON")

  try:
    if truncated and not (call["name"] and call["arguments"]):
      raise ValueError("missing tool name or arguments")
    args = json.loads(call["arguments"] or "{}", parse_constant=reject)
    if not isinstance(args, dict):
      raise ValueError("the arguments must be a JSON object")
    call["arguments"] = (
        json.dumps(args, ensure_ascii=False)
        .encode("utf-8", "replace")
        .decode("utf-8")
    )
    if truncated and call["name"] == "finish":
      return "Output limit: finish deferred. Check tool results, then call finish again."
    return args
  except ValueError as exc:
    call["arguments"] = "{}"
    if truncated:
      return "Output limit: incomplete call skipped. Reissue only this call in smaller parts."
    return (
        f"error: the arguments are not a valid JSON object ({exc}); send the"
        " call again"
    )


def unique_name(name: str, taken: Any) -> str:
  """Truncates `name` to 64 chars and appends `_2`, `_3`, ... if in `taken`.

  Args:
    name: Desired function name.
    taken: Collection or mapping of already-used function names.

  Returns:
    A unique function name of at most 64 characters.
  """
  candidate, n = name[:64], 1
  while candidate in taken:
    n += 1
    candidate = f"{name[:63 - len(str(n))]}_{n}"
  return candidate


def visible(text: str) -> str:
  """Strips `<think>...</think>` reasoning blocks from `text`.

  Args:
    text: Assistant response content string.

  Returns:
    The trimmed response text with inline `<think>` blocks removed.
  """
  return re.sub(r"<think>.*?(</think>|$)", "", text or "", flags=re.S).strip()


def extra_fields(part: Any, known: set[str]) -> dict[str, Any]:
  """Extracts non-null extra fields from a streamed SDK object `part`.

  The OpenAI SDK stores undeclared provider fields in `part.model_extra`.

  Args:
    part: Streamed Pydantic model object (delta, tool call, or function).
    known: Set of standard field names to exclude.

  Returns:
    Dictionary of extra fields not in `known` whose values are not `None`.
  """
  fields = getattr(part, "model_extra", None) or {}
  return {k: v for k, v in fields.items() if k not in known and v is not None}


def merged(old: Any, new: Any, key: str = "") -> Any:
  """Merges a single delta's extra field value `new` into `old`.

  Merges dictionaries key-by-key, concatenates lists, and replaces scalars.
  Delegates `thinking_blocks` lists to `thinking_blocks()`.

  Args:
    old: Accumulated field value so far.
    new: Incoming delta field value.
    key: Field name being merged.

  Returns:
    The merged field value.
  """
  if key == "thinking_blocks" and isinstance(new, list):
    return thinking_blocks(old if isinstance(old, list) else [], new)
  if isinstance(old, dict) and isinstance(new, dict):
    return {**old, **{k: merged(old.get(k), v, k) for k, v in new.items()}}
  if isinstance(old, list) and isinstance(new, list):
    return old + new
  return new


def thinking_blocks(
    blocks: list[dict[str, Any]], new: list[Any]
) -> list[dict[str, Any]]:
  """Accumulates streamed Claude `thinking_blocks` deltas.

  Joins consecutive deltas into the current block until a `signature` closes it;
  redacted blocks (containing `data`) arrive whole and are kept separate.

  Args:
    blocks: Existing list of accumulated thinking blocks.
    new: New list of thinking block deltas from the stream chunk.

  Returns:
    Updated list of thinking block dictionaries.
  """
  out = [dict(b) for b in blocks]
  for b in new:
    if not isinstance(b, dict):
      continue
    last = out[-1] if out else None
    if (
        last is None
        or last.get("signature")
        or last.get("data")
        or b.get("data")
        or last.get("type") != b.get("type")
    ):
      out.append(dict(b))
      continue
    last["thinking"] = (last.get("thinking") or "") + (b.get("thinking") or "")
    if b.get("signature"):
      last["signature"] = b["signature"]
  return out


def signed(block: Any) -> bool:
  """Returns whether `block` has a `signature` or redacted `data` field.

  Args:
    block: Candidate thinking block dictionary.

  Returns:
    `True` if Claude will accept `block` in a subsequent turn, else `False`.
  """
  return isinstance(block, dict) and bool(
      block.get("signature") or block.get("data")
  )


def drop_thinking(
    message: dict[str, Any], unless: Any = lambda block: False
) -> dict[str, Any]:
  """Filters `thinking_blocks` in `message`, keeping blocks matching `unless`.

  Args:
    message: Assistant message dictionary to modify in place.
    unless: Predicate `unless(block)` returning `True` for blocks to keep.

  Returns:
    The modified `message` dictionary.
  """
  if isinstance(message.get("thinking_blocks"), list):
    message["thinking_blocks"] = [
        b for b in message["thinking_blocks"] if unless(b)
    ]
  fields = message.get("provider_specific_fields")
  if isinstance(fields, dict) and isinstance(
      fields.get("thinking_blocks"), list
  ):
    message["provider_specific_fields"] = {
        **fields,
        "thinking_blocks": [b for b in fields["thinking_blocks"] if unless(b)],
    }
  return message


def marked(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
  """Returns the messages a Chat Completions call sends.

  For Claude, this is a copy whose system prompt and newest message carry
  `cache_control` (2 of Claude's 4 cache breakpoints), so every turn reads the
  conversation so far from the cache instead of paying for all of it again.
  The stored conversation stays as it is.

  Args:
    messages: The conversation so far.

  Returns:
    `messages` itself for other models, or the marked copy for Claude.
  """
  if not CACHE_MARK:
    return messages
  out = list(messages)
  for i in {0, len(out) - 1}:
    m, content = out[i], out[i].get("content")
    if isinstance(content, str) and content:
      out[i] = {
          **m,
          "content": [{
              "type": "text",
              "text": content,
              "cache_control": {"type": "ephemeral"},
          }],
      }
    else:
      out[i] = {**m, "cache_control": {"type": "ephemeral"}}
  return out


def response_input(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
  """Converts Chat Completions messages into Responses API input items.

  Assistant turns produced by the Responses API are replayed using their saved
  output items (including encrypted reasoning). Each function call takes its id
  and name from the turn's stored tool call, and its arguments as
  `parse_arguments` rewrote them.

  Args:
    messages: Conversation messages in Chat Completions format.

  Returns:
    The `input` list for a Responses API call.
  """
  items = []
  for m in messages:
    if m["role"] == "tool":
      items.append({
          "type": "function_call_output",
          "call_id": m["tool_call_id"],
          "output": m["content"],
      })
    elif m["role"] != "assistant":
      value=m["content"]
      if isinstance(value,list):
        value=[dict(type="input_text",text=p["text"]) if p["type"]=="text" else
               dict(type="input_image",image_url=p["image_url"]["url"]) for p in value]
      items.append({"role":m["role"],"content":value})
    elif "output_items" in m:
      calls = iter(m.get("tool_calls") or [])
      for item in m["output_items"]:
        call = None
        if item.get("type") == "function_call":
          call = next(calls, None)
        if call:
          item = {
              **item,
              "call_id": call["id"],
              "name": call["function"]["name"],
              "arguments": call["function"]["arguments"],
          }
        items.append(item)
    else:
      if m.get("content"):
        items.append({"role": "assistant", "content": m["content"]})
      items += [
          {
              "type": "function_call",
              "call_id": c["id"],
              "name": c["function"]["name"],
              "arguments": c["function"]["arguments"],
          }
          for c in m.get("tool_calls") or []
      ]
  return items


def chat_usage(usage: Any) -> Any:
  """Returns Responses API `usage` in the shape `record` and `report` read.

  Args:
    usage: A Responses API usage object, or None.

  Returns:
    An object with `prompt_tokens`, `completion_tokens` and
    `prompt_tokens_details.cached_tokens`, as Chat Completions reports them, or
    None.
  """
  if usage is None:
    return None
  details = getattr(usage, "input_tokens_details", None)
  return types.SimpleNamespace(
      prompt_tokens=usage.input_tokens or 0,
      completion_tokens=usage.output_tokens or 0,
      prompt_tokens_details=types.SimpleNamespace(
          cached_tokens=getattr(details, "cached_tokens", 0) or 0
      ),
  )


class MCPServer(taskbridge.MCPClient):
  """Client wrapper for a single task MCP server and its discovered tools."""

  def __init__(self, session: taskbridge.Session, spec: dict[str, Any]):
    super().__init__(session, spec["url"], client="custom-harness")
    self.name = spec["name"]
    self.tools: list[dict[str, Any]] = []

  async def start(self) -> None:
    """Initializes the MCP session and fetches the server's tool list."""
    await self.initialize()
    self.tools = await self.list_tools()

  async def call(self, name: str, arguments: dict[str, Any]) -> str:
    """Calls tool `name` on the MCP server and formats the result as text.

    Args:
      name: Unprefixed MCP tool name on this server.
      arguments: Tool input arguments dictionary.

    Returns:
      Formatted text output (prefixed with `error: ` if `isError` is set).
    """
    result = await self.call_tool(name, arguments)
    parts = []
    content = (
        result.get("content") if isinstance(result.get("content"), list) else []
    )
    for item in content:
      kind = item.get("type") if isinstance(item, dict) else None
      if kind == "text":
        parts.append(str(item.get("text", "")))
      elif kind == "resource":
        parts.append(json.dumps(item.get("resource"))[:TOOL_RESULT_CHARS])
      elif kind == "resource_link":  # its uri, name and mimeType
        parts.append(json.dumps(item)[:TOOL_RESULT_CHARS])
      else:
        parts.append(f"[{kind or 'unknown'} content not shown]")
    if not parts and result.get("structuredContent") is not None:
      parts.append(json.dumps(result["structuredContent"]))
    text = "\n".join(parts) or "(no content)"
    return f"error: {text}" if result.get("isError") else text


class Reply:
  """Accumulates a streamed chat-completion response and its tool calls."""

  def __init__(self):
    self.text, self.reasoning, self.calls, self.usage, self.finish = (
        "",
        "",
        {},
        None,
        None,
    )
    self.extra = {}  # fields beyond DELTA_FIELDS, sent back with the message
    self._by_index, self._by_id, self._last = {}, {}, None

  def add_call(self, part: Any) -> None:
    """Adds one streamed tool-call delta to the accumulated calls.

    Groups deltas by `index`, or by `id` when an endpoint omits or reuses
    `index`. Deltas with neither continue the most recent call unless
    `_another_call` detects a new call boundary. Preserves provider-specific
    extra fields on both the call and its `function`.

    Args:
      part: Streamed tool-call delta object from a completion chunk.
    """
    index, call_id = (
        getattr(part, "index", None),
        getattr(part, "id", None) or "",
    )
    function = getattr(part, "function", None)
    name = (getattr(function, "name", None) or "") if function else ""
    key = self._by_index.get(index) if index is not None else None
    if (
        key is not None
        and call_id
        and self.calls[key]["id"] not in ("", call_id)
    ):
      key = None
    if (
        key is not None
        and not call_id
        and name
        and self._another_call(self.calls[key], name)
    ):
      key = None
    if key is None and call_id:
      key = self._by_id.get(call_id)
      # Distinct indexed calls must survive assembly for the duplicate-ID check.
      if index is not None and key in self._by_index.values():
        key = None
    if (
        key is None
        and index is None
        and not call_id
        and self._last is not None
        and not (name and self._another_call(self.calls[self._last], name))
    ):
      key = self._last
    if key is None:
      key = len(self.calls)
      self.calls[key] = {
          "id": "",
          "name": "",
          "arguments": "",
          "extra": {},
          "function_extra": {},
      }
    if index is not None:
      self._by_index[index] = key
    if call_id:
      self._by_id[call_id] = key
    call = self.calls[key]
    call["id"] = call["id"] or call_id
    call["name"] = call["name"] or name
    call["arguments"] += (
        (getattr(function, "arguments", None) or "") if function else ""
    )
    call["extra"] = merged(call["extra"], extra_fields(part, CALL_FIELDS))
    if function:
      call["function_extra"] = merged(
          call["function_extra"], extra_fields(function, FUNCTION_FIELDS)
      )
    self._last = key

  @staticmethod
  def _another_call(call: dict[str, Any], name: str) -> bool:
    """Checks whether a nameless-ID delta for `name` starts a new tool call.

    Returns `True` when `call` already has a function name and either `name`
    differs or `call["arguments"]` is already a complete JSON object.

    Args:
      call: Currently accumulating tool-call dictionary.
      name: Function name on the incoming delta.

    Returns:
      `True` if the delta begins a separate tool call, else `False`.
    """
    if not call["name"]:
      return False
    if name != call["name"]:
      return True
    try:
      return isinstance(json.loads(call["arguments"]), dict)
    except ValueError:
      return False

  def arguments(self):
    return [parse_arguments(call, self.finish == "length") for call in self.calls.values()]

  def message(self) -> dict[str, Any]:
    """Builds the assistant message dict for the conversation history.

    Preserves provider-specific fields while stripping unsigned thinking blocks
    that Claude would reject.

    Returns:
      The formatted assistant message dictionary.
    """
    message = {**self.extra, "role": "assistant", "content": self.text or None}
    if self.calls:
      message["tool_calls"] = [
          {
              **c["extra"],
              "id": c["id"],
              "type": "function",
              "function": {
                  **c["function_extra"],
                  "name": c["name"],
                  "arguments": c["arguments"],
              },
          }
          for c in self.calls.values()
      ]
    if self.reasoning:
      message["reasoning_content"] = self.reasoning
    return drop_thinking(message, unless=signed)


class OutOfTime(Exception):  # pylint: disable=g-bad-exception-name
  """Raised when retrying a failed model call would exceed the time budget."""


class CutOff(asyncio.TimeoutError):  # pylint: disable=g-bad-exception-name
  """Raised when a streamed reply is cut off by its per-call deadline."""


class StreamBadRequest(openai.OpenAIError):  # pylint: disable=g-bad-exception-name
  """Raised when an SSE stream reports a non-retryable bad request error.

  OpenAI streams report errors via `type` and `code` strings (such as
  `invalid_request_error` or `context_length_exceeded`) instead of an HTTP 400
  status. Treating them as 400-equivalent allows `remedy()` to adjust the
  request rather than retrying it unchanged.
  """

def stream_error(error: Any) -> openai.OpenAIError:
  """Classifies an in-stream error object as a bad request or a truncated stream.

  Args:
    error: Error object or dict reported inside an SSE stream.

  Returns:
    `StreamBadRequest` if the error type, code, or message indicates an invalid
    request or context overflow; otherwise `StreamCut` so the call is retried.
  """
  def field(name: str) -> Any:
    if isinstance(error, dict):
      return error.get(name)
    return getattr(error, name, None)

  message = str(field("message") or "")
  named = {field("type"), field("code")} & BAD_REQUEST
  if named or CONTEXT_FULL.search(message):
    return StreamBadRequest(message)
  return StreamCut(f"the stream reported an error: {message}")


class StreamCut(openai.OpenAIError):  # pylint: disable=g-bad-exception-name
  """Raised when an SSE stream ends before reporting a finish reason.

  Indicates a dropped connection, proxy timeout, or transient in-stream error.
  The partial response is discarded. Delivery is uncertain.
  """


MAX_DIM = 2400
MAX_BYTES = 850_000
PALETTE_THRESHOLD_BYTES = 350_000

def _try_palette_png(img, out_path):
    if img.mode == "L":
        return
    try:
        from PIL import Image as _PILImage
        tmp_p = out_path + ".pal.png"
        q = img.convert("RGB").convert("P", palette=_PILImage.ADAPTIVE, colors=256)
        q.save(tmp_p, format="PNG", optimize=True)
        if os.path.getsize(tmp_p) < os.path.getsize(out_path):
            os.replace(tmp_p, out_path)
        else:
            os.remove(tmp_p)
    except Exception:
        try:
            if os.path.exists(out_path + ".pal.png"):
                os.remove(out_path + ".pal.png")
        except OSError:
            pass

def save_bounded_image(img, out_path):
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    if max(img.width, img.height) > MAX_DIM:
        scale = MAX_DIM / float(max(img.width, img.height))
        img = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))))
    img.save(out_path, format="PNG", optimize=True)
    if os.path.getsize(out_path) > PALETTE_THRESHOLD_BYTES:
        _try_palette_png(img, out_path)
    if os.path.getsize(out_path) <= MAX_BYTES:
        return out_path, img.width, img.height
    cur = img
    for _ in range(5):
        w, h = max(256, int(cur.width * 0.78)), max(256, int(cur.height * 0.78))
        cur = cur.resize((w, h))
        cur.save(out_path, format="PNG", optimize=True)
        if os.path.getsize(out_path) > PALETTE_THRESHOLD_BYTES:
            _try_palette_png(cur, out_path)
        if os.path.getsize(out_path) <= MAX_BYTES:
            return out_path, cur.width, cur.height
    jpg = os.path.splitext(out_path)[0] + ".jpg"
    cur.convert("RGB").save(jpg, format="JPEG", quality=88)
    return jpg, cur.width, cur.height

class Agent:
  def __init__(self, session: taskbridge.Session) -> None:
    self.session = session
    self.tools = list(TOOLS)
    self.mcp: dict[str, tuple[MCPServer, dict[str, Any]]] = {}
    self.messages: list[dict[str, Any]] = []
    self.prompt_tokens = 0
    self.output_ceiling = int(os.environ.get("MAX_OUTPUT_TOKENS", "65536"))
    self.context_window: int | None = None
    self.max_output = self.output_ceiling
    self.token_limit = "max_completion_tokens"
    self.contract = requirements(session.instruction)
    self.app_seen = False
    self.effort = dict(DEFAULT_EFFORT)
    if MODEL == "gemini-4-neon" and EXPLICIT_EFFORT == "auto":
      self.effort["reasoning_effort"] = "high" if self.contract["generator"] else "xhigh"
    self.requests = 0
    self.review_deadline = None
    self.responses = MODEL.lower().startswith(RESPONSES_MODELS)
    self.vision_disabled = False
    self.finish_margin = FINISH_MARGIN_SEC
    self.root = "/tmp/ple-" + os.urandom(6).hex()
    self.offload_seq = 0
    self.preflight_rejects = 0
    self.finished_summary: str | None = None
    self.pending_images: list[tuple[str, str, str]] = []
    self.recent_calls: list[str] = []
    self.image_read_counts: dict[str, int] = {}
    self.turn_count = 0
    self.total_images_attached = 0
    self.files_written: list[str] = []
    self.offloaded_outputs: list[str] = []
    self.mcp_mutations: list[str] = []
    self.pending_records = {}
    self.last_preflight: dict[str, Any] | None = None
    self.checks = {}
    self.check_nudged = False
    self.summary_retry_at = 0
    self.mcp_direct = False
    self.mcp_catalog_text = ""
    self.initial_time_left: float | None = None
    self.wall_clock_warned = False
    self.turn0_inventory = ""
    self.advisory_nudged = False
    self.peer_review_done = False
    self.review_mode = False

  def exec_cap(self, default_max: int = 120) -> int:
    cap = min(default_max, int(self.session.limits.get("exec_timeout_sec") or 600))
    if self.review_deadline is not None:
      cap = min(cap, int(self.review_deadline - time.monotonic()))
    left = self.session.time_left()
    if left is not None:
      cap = min(cap, max(5, int(left - self.finish_margin)))
    return max(5, cap)

  async def probe(self, action, *args):
    command = shlex.join(['python3', self.root+'/field.py', action, self.root, *args])
    cap = self.exec_cap(150)
    r = await self.session.exec(command, cap)
    if r.get('timed_out') or r.get('truncated') or r['exit_code']:
      raise ValueError('inspection incomplete: '+str(r.get('output'))[-650:])
    return r['output'].strip()


  async def turn0_scan(self) -> str:
    await self.session.exec('mkdir -p '+self.root)
    await self.session.write_file(self.root+'/field.py', Path(__file__).with_name('field.py').read_bytes())
    try:
      scan = await self.probe("start", json.dumps(self.contract))
    except (ValueError, taskbridge.TaskError) as exc:
      scan = f"Inventory unavailable: {exc}"
    return "Bash: ple help describes ple route and ple compare. Read back application edits.\n" + clip(scan, 7000)

  async def run(self) -> str:
    mcp = await self.connect_mcp()
    scan = await self.turn0_scan()
    self.turn0_inventory = scan
    left = self.session.time_left()
    self.initial_time_left = left
    self.finish_margin = (
        FINISH_MARGIN_SEC
        if left is None
        else min(FINISH_MARGIN_SEC, max(left, 0) / 4)
    )
    user_prompt = self.session.instruction
    if self.contract["paths"]:
      user_prompt += "\n\nInferred outputs (check against the brief): " + ", ".join(self.contract["paths"])
    if scan:
      user_prompt += f"\n\n## Turn-0 Workspace Inventory\n```\n{scan}\n```"
    self.messages = [
        {
            "role": "system",
            "content": SYSTEM.format(
                workdir=self.session.workdir,
                mcp=mcp,
                minutes=int(left / 60) if left else "unlimited",
            ),
        },
        {"role": "user", "content": user_prompt},
    ]

    recovered = False
    non_tool_nudges, length_runs, head = 0, 0, ""
    while True:
      left = self.session.time_left()
      if left is not None and left < self.finish_margin:
        return await self.checked_exit("Time limit.", self.session.final_message)
      try:
        reply = await self.complete(head=head)
      except (OutOfTime, CutOff, openai.OpenAIError) as exc:
        if not self.turn_count and not self.session.final_message:
          raise
        return await self.checked_exit(f"Interrupted ({type(exc).__name__}).", self.session.final_message)

      arguments = reply.arguments()
      if reply.text or reply.calls:
        self.messages.append(reply.message())
      text = visible(head + reply.text)
      if text:
        self.session.final_message = text

      length_runs = length_runs + 1 if reply.finish == "length" else 0
      if not reply.calls:
        if reply.finish == "length":
          if length_runs > MAX_LENGTH_CONTINUATIONS:
            return await self.checked_exit("Repeated truncation.", self.session.final_message)
          if visible(reply.text):
            head = head + reply.text
            msg = (
                f"Your reply was cut off at {self.max_output} tokens."
                " Continue using tools (write long content to files with"
                " write_file), then call `finish` when done."
            )
          else:
            msg = (
                f"Your reasoning hit the {self.max_output}-token limit"
                " before emitting a tool call. Take one concrete next tool"
                " step now instead of reasoning over the whole task at once."
            )
          self.messages.append({"role": "user", "content": msg})
          continue
        non_tool_nudges += 1
        left = self.session.time_left()
        if (
            non_tool_nudges >= MAX_NON_TOOL_NUDGES
            or (left is not None and left < self.finish_margin + 60)
        ):
          report = await self.exit_report()
          if (not recovered and non_tool_nudges == MAX_NON_TOOL_NUDGES and report.get("status") == "FAIL"
              and (left is None or left > self.finish_margin + 180)):
            recovered = True
            self.messages.append({"role": "user", "content": "Fix the missing or invalid deliverable now, then call finish: " + clip(str(report.get("errors")), 1500)})
            continue
          return self.closing(text, report)
        self.messages.append({
            "role": "user",
            "content": (
                "You have not called `finish` yet. Continue working with"
                " tools, or call `finish(deliverables=[...], summary=...)`"
                " once all deliverables are written and verified."
            ),
        })
        continue

      non_tool_nudges, head = 0, ""
      self.pending_images = []
      orig_calls = list(zip(reply.calls.values(), arguments))
      # Execute non-finish calls first so parallel writes land before preflight,
      # then append role="tool" messages in the original tool_calls order.
      exec_order = sorted(
          orig_calls,
          key=lambda pair: 1 if pair[0]["name"] == "finish" else 0,
      )
      results_by_id: dict[str, str] = {}
      failed = False
      for call, args in exec_order:
        name = call["name"]
        if not isinstance(args, dict):
          result = args
          failed = True
        elif name == "finish" and failed:
          result = "Finish deferred. Address the returned issues, keep successful results, then call finish again."
        else:
          result = await self.run_tool(name, args)
          # A second finish in this batch must not bypass a returned review.
          failed |= name == "finish" or result.lower().startswith("error:") or (
              name == "audit_deliverables" and (self.last_preflight or {}).get("status") == "FAIL"
          )
        results_by_id[call["id"]] = result
        if self.finished_summary is not None:
          return self.finished_summary

      for call, _ in orig_calls:
        self.messages.append({
            "role": "tool",
            "tool_call_id": call["id"],
            "content": results_by_id[call["id"]],
        })

      self.turn_count += 1
      if length_runs > MAX_LENGTH_CONTINUATIONS:
        return await self.checked_exit("Repeated truncation.", self.session.final_message)
      left = self.session.time_left()
      time_parts = [f"turn {self.turn_count}"]
      if left is not None:
        time_parts.append(f"{int(left // 60)} min left")
      time_note = f"[{' | '.join(time_parts)}]"
      if (
          not self.wall_clock_warned
          and left is not None
          and self.initial_time_left is not None
          and self.initial_time_left >= 600
      ):
        warn_at = max(
            self.finish_margin + 120,
            min(900.0, self.initial_time_left * 0.20),
        )
        if left <= warn_at:
          self.wall_clock_warned = True
          time_note += (
              f" (WALL-CLOCK NOTICE: ~{int(left // 60)} min left — finalize"
              " deliverables, run verification, and call `finish` now)"
          )
      if (
          self.turn_count >= HIGH_TURN_NUDGE_AT
          and self.turn_count % 20 == 0
      ):
        if self.turn_count >= 180:
          time_note += (
              " (HIGH TURN BUDGET USED — stop exploratory iteration, finalize"
              " deliverables in one consolidated build+verification script, and"
              " call `finish`)"
          )
        else:
          time_note += (
              " (high turn count — batch remaining checks into consolidated"
              " scripts and proceed toward verification/finish)"
          )
      if self.pending_images and not self.vision_disabled:
        parts: list[dict[str, Any]] = []
        shown = self.pending_images[:MAX_IMAGES_PER_TURN]
        self.total_images_attached += len(shown)
        for label, mime, b64 in shown:
          parts.append({"type": "text", "text": f"Attached image: {label}"})
          parts.append({
              "type": "image_url",
              "image_url": {"url": f"data:{mime};base64,{b64}"},
          })
        tail = "Inspect the attached image(s) above."
        if len(self.pending_images) > len(shown):
          tail += (
              f" ({len(self.pending_images) - len(shown)} additional image(s)"
              " omitted due to per-turn cap; re-request them separately if needed.)"
          )
        if (
            self.total_images_attached >= VISION_BATCH_NUDGE_AT
            and (
                self.total_images_attached - len(shown)
            ) // 10 < self.total_images_attached // 10
        ):
          if self.total_images_attached >= 60:
            tail += (
                f" [STRONG VISION BUDGET WARNING: {self.total_images_attached}/"
                f"{MAX_TOTAL_IMAGES} images inspected — stop single-crop reads;"
                " tile any remaining visual checks into 1-2 composite contact"
                " sheets and move to Python synthesis/verification]"
            )
          else:
            tail += (
                f" [vision budget: {self.total_images_attached} images inspected"
                " — tile remaining regions into labeled 2x3/3x3 contact sheets"
                " in Python instead of reading individual crops one by one]"
            )
        if time_note:
          tail += f" {time_note}"
        # Keep a trailing text block so Claude cache_control marks text, not image_url.
        parts.append({"type": "text", "text": tail})
        self.messages.append({"role": "user", "content": parts})
        self.prune_excess_images()
      elif time_note and self.messages[-1]["role"] == "tool":
        self.messages[-1]["content"] += f"\n{time_note}"

      if self.prompt_tokens > self.compact_at():
        await self.compact()

  def strip_images(self, limit_idx: int | None = None) -> int:
    """Replaces base64 image_url blocks in messages[:limit_idx] with text notes."""
    dropped = 0
    end = len(self.messages) if limit_idx is None else limit_idx
    for i in range(max(0, end)):
      m = self.messages[i]
      if isinstance(m.get("content"), list) and any(
          p.get("type") == "image_url" for p in m["content"]
      ):
        labels = [
            p.get("text", "")
            for p in m["content"]
            if p.get("type") == "text"
        ]
        m["content"] = (
            " ".join(labels)
            + " [image omitted; inspect vector text or re-read if needed]"
        )
        dropped += 1
    return dropped

  def prune_excess_images(self) -> None:
    img_msgs: list[tuple[int, int, int]] = []
    for i, m in enumerate(self.messages):
      c = m.get("content")
      if isinstance(c, list):
        n_img = 0
        n_chars = 0
        for p in c:
          if p.get("type") == "image_url":
            n_img += 1
            n_chars += len((p.get("image_url") or {}).get("url") or "")
        if n_img > 0:
          img_msgs.append((i, n_img, n_chars))
    total_imgs = sum(x[1] for x in img_msgs)
    total_chars = sum(x[2] for x in img_msgs)
    if (
        len(img_msgs) <= 1
        or (
            total_imgs <= MAX_LIVE_IMAGES
            and total_chars <= MAX_LIVE_IMAGE_CHARS
        )
    ):
      return
    # Batch-evict older image messages while keeping the newest 2 image
    # messages (up to cap) so side-by-side legend/plan comparison never
    # ping-pongs, and the prefix stays immutable between evictions.
    keep_n = 2 if len(img_msgs) >= 3 and sum(x[2] for x in img_msgs[-2:]) <= MAX_LIVE_IMAGE_CHARS else 1
    for idx, _, _ in img_msgs[:-keep_n]:
      labels = [
          p.get("text", "")
          for p in self.messages[idx]["content"]
          if p.get("type") == "text"
      ]
      self.messages[idx]["content"] = (
          " ".join(labels)
          + " [already inspected earlier; image bytes cleared from history—use"
          " your prior notes and do not re-read unless strictly necessary]"
      )

  async def exit_report(self):
    left = self.session.time_left()
    if left is None or left > 10:
      try:
        return await self._run_preflight([])
      except taskbridge.TaskError:
        pass
    return {"status": "UNKNOWN", "errors": ["Final check unavailable"]}

  def closing(self, text, report):
    summary = text or self.session.final_message or "No final response."
    if report.get("status") != "PASS":
      summary = "INCOMPLETE: " + clip(str(report.get("errors")), 800) + "\n" + summary
    elif report.get("stale"):
      summary = "UNVERIFIED: prior verification failed or no longer covers these files.\n" + summary
    elif not report.get("files_checked") and not self.mcp_mutations:
      summary = "UNVERIFIED: no file or application change confirmed.\n" + summary
    self.session.final_message = summary
    return summary

  async def checked_exit(self, why, text):
    return self.closing(why + "\n" + (text or ""), await self.exit_report())

  async def connect_mcp(self) -> str:
    for spec in self.session.mcp_servers:
      server = MCPServer(self.session, spec)
      try:
        await server.start()
      except (taskbridge.TaskError, RuntimeError, ValueError) as exc:
        await self.session.log(f"MCP server {server.name} unavailable: {exc}")
        continue
      for t in server.tools:
        name = re.sub(r"[^A-Za-z0-9_-]", "_", f"{server.name}__{t['name']}")
        self.mcp[unique_name(name, self.mcp)] = (server, t)
      await self.session.log(
          f"MCP server {server.name}: {len(server.tools)} tools"
      )
    if not self.mcp:
      return ""
    functions = [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": (t.get("description") or t["name"])[:1024],
                "parameters": (
                    {
                        k: v
                        for k, v in (t.get("inputSchema") or {}).items()
                        if k != "$schema"
                    }
                    or {"type": "object", "properties": {}}
                ),
            },
        }
        for name, (_, t) in self.mcp.items()
    ]
    self.mcp_catalog_text = self._format_mcp_catalog()
    policy = ("\nBefore committing changes check authority, target and permitted action (draft vs send)."
              " Read back that exact object and state. After an interruption check persistence before retrying.")
    schema_chars = len(json.dumps(functions))
    await self.session.log(f"mcp: tools={len(functions)} schema_chars={schema_chars}")
    if (
        schema_chars <= DIRECT_MCP_CHARS
        and len(self.tools) + len(functions) <= MAX_TOOLS
    ):
      self.tools += functions
      self.mcp_direct = True
      return MCP_DIRECT + policy
    self.tools += MCP_TOOLS
    self.mcp_direct = False
    return MCP_CATALOG.format(catalog=self.mcp_catalog_text) + policy

  def _format_mcp_catalog(self) -> str:
    verbs = frozenset({
        "list", "get", "read", "write", "create", "update", "delete", "remove",
        "search", "find", "send", "reply", "post", "put", "add", "set", "run",
        "exec", "execute", "upload", "download", "open", "close", "check",
        "save", "export", "import", "convert", "render", "extract", "merge",
    })
    groups: dict[tuple[str, str], list[str]] = {}
    for name, (server, t) in self.mcp.items():
      toks = [p for p in re.split(r"[^a-zA-Z0-9]+", t["name"]) if p]
      if len(toks) >= 2 and toks[1].lower() in ("mcp", "v2", "v3", "api"):
        grp = f"{toks[0]}_{toks[1]}"
      elif toks and toks[0].lower() not in verbs:
        grp = toks[0]
      else:
        grp = "general"
      groups.setdefault((server.name, grp), []).append(name)
    lines = []
    for (srv, grp), names in sorted(
        groups.items(), key=lambda kv: (kv[0][0], -len(kv[1]), kv[0][1])
    ):
      lines.append(f"{srv} [{grp} ({len(names)})]: {', '.join(names)}")
    return "\n".join(lines)

  async def downgrade_mcp_to_catalog(self, error: str) -> bool:
    if not self.mcp_direct or len(self.messages) > 2 or not TOOL_LIMIT.search(error):
      return False
    self.mcp_direct = False
    self.tools = list(TOOLS) + list(MCP_TOOLS)
    sys_msg = self.messages[0]
    if isinstance(sys_msg.get("content"), str) and MCP_DIRECT in sys_msg["content"]:
      sys_msg["content"] = sys_msg["content"].replace(
          MCP_DIRECT, MCP_CATALOG.format(catalog=self.mcp_catalog_text), 1
      )
    await self.session.log(
        "MCP recovery: endpoint rejected direct tool list; fell back to"
        f" grouped catalog ({len(self.mcp)} tools)"
    )
    return True

  def find_mcp(self, query: str) -> str:
    words = [w for w in re.split(r"[^a-z0-9]+", query.lower()) if w]

    def score(item: tuple[str, tuple[MCPServer, dict[str, Any]]]) -> int:
      name, (_, t) = item
      text = f"{name} {t.get('description') or ''}".lower()
      return (
          (query == name) * 100
          + sum(w in name.lower() for w in words) * 3
          + sum(w in text for w in words)
      )

    best = [
        item
        for item in sorted(self.mcp.items(), key=score, reverse=True)[:8]
        if score(item) > 0
    ]
    if not best:
      return (
          f"no tool matches {query!r}; check the tool list in the system prompt"
      )
    found = [
        f"{name}: {(t.get('description') or '')[:400]}\nparameters:"
        f" {json.dumps(t.get('inputSchema') or {})}"
        for name, (_, t) in best
    ]
    while len(found) > 1 and len("\n\n".join(found)) > TOOL_RESULT_CHARS:
      found.pop()
    return "\n\n".join(found)

  async def complete(
      self,
      tool_choice: str = "auto",
      reserve: float | None = None,
      head: str | None = None,
  ) -> Reply:
    reserve = self.finish_margin if reserve is None else reserve
    waits = iter(RETRY_WAITS)
    while True:
      try:
        reply = await self.stream(self.messages, tool_choice, reserve, head)
        if reply.finish is None:
          raise StreamCut("the stream ended without a finish reason")
        await self.record(reply)
        return reply
      except openai.APIStatusError as exc:
        if exc.status_code == 400 and await self.remedy(str(exc)):
          continue
        if exc.status_code != 429:  # Do not replay a request of uncertain disposition.
          raise
        failure: Exception = exc
      wait = next(waits, None)
      if wait is None:
        raise failure
      left = self.session.time_left()
      if ((left is not None and left - wait < reserve)
          or (self.review_deadline is not None and time.monotonic()+wait >= self.review_deadline)):
        await self.session.log(
            f"model call failed ({str(failure)[:300]}); no time left to wait"
            f" {wait}s"
        )
        raise OutOfTime(str(failure)[:300]) from failure
      await self.session.log(
          f"model call failed ({str(failure)[:300]}); retrying in {wait}s"
      )
      await asyncio.sleep(wait)

  async def remedy(self, error: str) -> bool:
    if await self.downgrade_mcp_to_catalog(error):
      return True
    if IMAGE_UNSUPPORTED.search(error):
      dropped = self.strip_images()
      if dropped:
        if re.search(
            r"does not support|images? (?:are |is )?not supported|unsupported",
            error,
            re.I,
        ):
          self.vision_disabled = True
        await self.session.log(
            f"vision recovery: stripped {dropped} image message(s)"
            f" (vision_disabled={self.vision_disabled})"
        )
        return True
    if CONTEXT_FULL.search(error):
      sent, measured = self.max_output, self.learn_context(error)
      if (
          measured
          and self.room() is not None
          and self.room() >= MIN_OUTPUT
          and self.output_limit() < sent
      ):
        return True
      return bool(
          await self.compact(force=True)
          or (not measured and self.output_limit() < sent)
          or self.cut_unread()
      )
    return (
        self.use_responses(error)
        or self.use_max_tokens(error)
        or self.shrink_output(error)
    )

  def use_responses(self, error: str) -> bool:
    if self.responses or not RESPONSES_ONLY.search(error):
      return False
    self.responses = True
    return True

  def use_max_tokens(self, error: str) -> bool:
    if (
        self.token_limit != "max_completion_tokens"
        or "max_completion_tokens" not in error
        or not UNSUPPORTED.search(error)
    ):
      return False
    self.token_limit = "max_tokens"
    return True

  def shrink_output(self, error: str) -> bool:
    if UNSUPPORTED.search(error):
      return False
    limit = re.search(r"(\d+)\s*\(exclusive\)", error)
    stated = re.search(
        r"at most (\d+)|(\d+), which is the maximum|maximum (?:allowed"
        r" )?(?:number of )?(?:output|completion) tokens (?:is |of )?(\d+)",
        error,
        re.I,
    )
    if limit:
      new = int(limit.group(1)) - 1
    elif stated:
      new = int(next(g for g in stated.groups() if g))
    elif re.search(
        r"max_?(completion_)?tokens|maxOutputTokens|output tokens", error, re.I
    ):
      new = self.max_output // 2
    else:
      return False
    if new >= self.max_output or new < MIN_OUTPUT:
      return False
    self.output_ceiling = new
    return True

  def learn_context(self, error: str) -> bool:
    window, prompt = WINDOW_RE.search(error), PROMPT_RE.search(error)
    if window:
      self.context_window = int(next(g for g in window.groups() if g))
    if prompt:
      self.prompt_tokens = int(next(g for g in prompt.groups() if g))
    return bool(prompt and self.context_window)

  def room(self) -> int | None:
    return (
        self.context_window - self.prompt_tokens - CONTEXT_MARGIN
        if self.context_window
        else None
    )

  def output_limit(self) -> int:
    room = self.room()
    return (
        self.output_ceiling
        if room is None
        else max(MIN_OUTPUT, min(self.output_ceiling, room))
    )

  def compact_at(self) -> int:
    if not self.context_window:
      return COMPACT_AT_TOKENS
    room = min(self.output_ceiling, self.context_window // 2)
    return max(
        self.context_window // 4,
        min(COMPACT_AT_TOKENS, self.context_window - room - CONTEXT_MARGIN),
    )

  def estimate_prompt_tokens(self) -> int:
    total = 0
    for m in self.messages:
      c = m.get("content")
      if isinstance(c, list):
        for p in c:
          if p.get("type") == "image_url":
            total += 4000
          else:
            total += len(json.dumps(p))
      else:
        total += len(
            json.dumps({k: v for k, v in m.items() if k != "output_items"})
        )
    return total // 4

  async def stream(
      self, messages: list[dict[str, Any]], tool_choice: str, reserve: float,
      head: str | None = None,
  ) -> Reply:
    try:
      return await self._stream_once(messages, tool_choice, reserve, head)
    except openai.APIStatusError as exc:
      if exc.status_code != 400 or not self.effort:
        raise
      param = getattr(exc, "param", None)
      if param:
        if param not in ("reasoning_effort", "reasoning.effort"):
          raise
      elif not any(
          re.search(r"\breasoning[._]effort\b", part, re.I)
          and (UNSUPPORTED.search(part) or re.search(r"\binvalid\b", part, re.I))
          for part in re.split(r"[,;\n]", str(exc))
      ):
        raise
      previous = self.effort.pop("reasoning_effort")
      await self.session.log(f"effort: HTTP 400 rejected {previous}, using gateway default for this session")
      return await self._stream_once(messages, tool_choice, reserve, head)

  async def _stream_once(
      self,
      messages: list[dict[str, Any]],
      tool_choice: str,
      reserve: float,
      head: str | None = None,
  ) -> Reply:
    left = self.session.time_left()
    self.max_output = self.output_limit()
    started = time.monotonic()
    budget = None if left is None else left - reserve
    if self.review_deadline is not None:
      budget = min(budget if budget is not None else PEER_REVIEW_MAX_SEC, self.review_deadline - started)
    if budget is not None and budget <= 0:
      raise CutOff()
    self.requests += 1
    reply = Reply()

    async def read() -> None:
      if self.responses:
        await self.respond(reply, messages, tool_choice)
        return
      stream = await client.chat.completions.create(
          model=MODEL,
          messages=marked(messages),
          tools=self.tools,
          tool_choice=tool_choice,
          stream=True,
          stream_options={"include_usage": True},
          **self.effort,
          **{self.token_limit: self.max_output},
      )
      async for chunk in stream:
        reply.usage = chunk.usage or reply.usage
        if not chunk.choices:
          continue
        delta = chunk.choices[0].delta
        reply.finish = chunk.choices[0].finish_reason or reply.finish
        reply.text += delta.content or ""
        reply.reasoning += (
            getattr(delta, "reasoning_content", None)
            or getattr(delta, "reasoning", None)
            or ""
        )
        reply.extra = merged(reply.extra, extra_fields(delta, DELTA_FIELDS))
        for part in delta.tool_calls or []:
          reply.add_call(part)

    try:
      await asyncio.wait_for(read(), budget)
    except (asyncio.TimeoutError, asyncio.CancelledError) as exc:
      if head is not None:
        self.session.final_message = (
            visible(head + reply.text) or self.session.final_message
        )
      if isinstance(exc, asyncio.CancelledError):
        raise
      raise CutOff() from None
    except openai.APIError as exc:
      said = {
          "message": getattr(exc, "message", None) or str(exc),
          "type": getattr(exc, "type", None),
          "code": getattr(exc, "code", None),
      }
      if isinstance(exc, openai.APIStatusError) or isinstance(
          stream_error(said), StreamCut
      ):
        raise
      raise StreamBadRequest(said["message"]) from exc
    finally:
      u = reply.usage
      await self.report(reply)
      await self.session.log("model " + json.dumps(dict(
          seq=self.requests, review=self.review_mode, effort=self.effort.get("reasoning_effort", "gateway_default"),
          limit=self.max_output, finish=reply.finish, seconds=round(time.monotonic()-started, 2),
          input=getattr(u, "prompt_tokens", None), output=getattr(u, "completion_tokens", None),
          cached=getattr(getattr(u, "prompt_tokens_details", None), "cached_tokens", None),
          reasoning=getattr(getattr(u, "completion_tokens_details", None), "reasoning_tokens", None))))
    for n, call in reply.calls.items():
      call["id"] = call["id"] or f"call_{n}_{len(self.messages)}"
      call["name"] = call["name"].split("<|")[0].strip()
    if len({c["id"] for c in reply.calls.values()}) != len(reply.calls):
      raise StreamCut("duplicate tool call ID")
    return reply

  async def respond(
      self, reply: Reply, messages: list[dict[str, Any]], tool_choice: str
  ) -> None:
    """Streams a single Responses API call into `reply`.

    Keeps the conversation in Chat Completions format and converts it on each
    call via `response_input`. Because `store=False`, each response's output
    items (including encrypted reasoning) are saved and echoed back on
    subsequent turns. If the stream ends before `response.completed` or
    `response.incomplete`, `reply.finish` remains `None` and the turn stops.

    Args:
      reply: The `Reply` to populate as events arrive.
      messages: Conversation message list to send.
      tool_choice: `"auto"` or `"none"`.

    Raises:
      StreamCut: If the stream reports a transient error.
      StreamBadRequest: If the stream reports a non-retryable bad request.
    """
    effort = self.effort.get("reasoning_effort")
    stream = await client.responses.create(
        model=MODEL,
        input=response_input(messages),
        tools=[
            {"type": "function", **t["function"], "strict": False}
            for t in self.tools
        ],
        tool_choice=tool_choice,
        stream=True,
        store=False,
        include=["reasoning.encrypted_content"],
        max_output_tokens=self.max_output,
        **({"reasoning": {"effort": effort}} if effort else {}),
    )
    async for event in stream:
      kind = getattr(event, "type", "")
      if kind == "response.output_text.delta":
        reply.text += event.delta or ""
      elif kind in ("error", "response.failed"):
        raise stream_error(
            getattr(getattr(event, "response", None), "error", None) or event
        )
      elif kind in ("response.completed", "response.incomplete"):
        done = event.response
        items = [i.model_dump(exclude_none=True) for i in done.output or []]
        reply.extra = {"output_items": items}
        reply.text = "".join(
            part.get("text", "")
            for item in items
            if item.get("type") == "message"
            for part in item.get("content") or []
            if part.get("type") == "output_text"
        )
        for item in items:
          if item.get("type") == "function_call":
            reply.calls[len(reply.calls)] = {
                "id": item.get("call_id") or "",
                "name": item.get("name") or "",
                "arguments": item.get("arguments") or "",
                "extra": {},
                "function_extra": {},
            }
        reply.usage = chat_usage(done.usage)
        reason = getattr(done.incomplete_details, "reason", None)
        if kind == "response.completed":
          reply.finish = "tool_calls" if reply.calls else "stop"
        else:
          reply.finish = reason if reason == "content_filter" else "length"

  async def record(self, reply: Reply) -> None:
    if reply.usage is None:
      self.prompt_tokens = self.estimate_prompt_tokens()
      return
    self.prompt_tokens = reply.usage.prompt_tokens or 0

  async def report(self, reply: Reply) -> None:
    usage = reply.usage
    if usage is None:
      return
    cached = (
        getattr(
            getattr(usage, "prompt_tokens_details", None), "cached_tokens", 0
        )
        or 0
    )
    await self.session.usage(
        MODEL, usage.prompt_tokens or 0, usage.completion_tokens or 0, cached
    )

  def observe_record(self, name, args, result, writing):
    """Correlate explicit record IDs and states only, never a whole server."""
    try:
      data = json.loads(result)
    except ValueError:
      return ""
    if not isinstance(data, dict):
      return ""
    if data.get("success") is False or data.get("ok") is False or data.get("error"):
      return "error: application reports failure. Check current state before retrying.\n"
    obj = data.get("data") if isinstance(data.get("data"), dict) else data
    rid = next((obj[k] for k in ("id","record_id","ticket_id","case_id","message_id","document_id")
                if obj.get(k) is not None), None)
    if rid is None:
      return ""
    resource = re.sub(r"\b(get|read|fetch|view|create|update|edit|write|set|put|post|submit|approve|close|send)\b",
                      "", name.lower().replace("_"," "))
    key = " ".join(resource.split()) + "#" + str(rid)
    if writing:
      self.pending_records[key] = {k:args[k] for k in ("state","status","approved") if k in args}
      return ""
    if key in self.pending_records and len(obj)>1 and re.search(r"(?:^|_)(get|read|fetch|view)(?:_|$)",name.lower()):
      if any(obj.get(k)!=v for k,v in self.pending_records[key].items()):
        return "Readback differs from requested state or omits it. Investigate before issuing.\n"
      del self.pending_records[key]
    return ""

  async def run_tool(self, name: str, args: dict[str, Any]) -> str:
    await self.session.log(f"tool={name} review={self.review_mode}")
    if name != "finish":
      fp = f"{name}:{json.dumps(args, sort_keys=True)}"
      self.recent_calls.append(fp)
      if len(self.recent_calls) > 16:
        self.recent_calls.pop(0)
      for period in (1, 2, 3, 4):
        need = period * 3
        if len(self.recent_calls) >= need:
          tail = self.recent_calls[-need:]
          if tail[:period] == tail[period : 2 * period] == tail[2 * period :]:
            self.recent_calls.clear()
            return (
                f"error: detected repeating {period}-step tool call loop (3"
                " consecutive cycles); break the loop, record what you already"
                " observed, and move to a different step."
            )
    try:
      if self.review_mode and name in (
          "write_file",
          "edit_file",
          "finish",
          "audit_deliverables",
      ):
        return (
            f"error: tool {name!r} is disabled in read-only PE review mode;"
            " inspect deliverables and run temporary checks in /tmp via bash."
        )
      if name == "mcp_call":
        name, args = str(args.get("tool", "")), args.get("arguments") or {}
        args = json.loads(args) if isinstance(args, str) else args
        if name not in self.mcp:
          return f"error: no tool named {name!r}; use mcp_find"
      if name in self.mcp:
        server, t = self.mcp[name]
        if self.review_mode:
          hints = t.get("annotations") or {}
          read = hints.get("readOnlyHint")
          if read is None:
            op = re.sub(r"([a-z])([A-Z])", r"\1_\2", t["name"]).lower()
            read = (re.search(r"(^|[_.-])(read|get|search|list|view|inspect|fetch|describe|query)($|[_.-])", op)
                    and not re.search(r"create|write|send|delete|update|patch|move|remove|submit|change|upload|mark|post|edit|assign", op))
          if not read or hints.get("destructiveHint"):
            return "error: reviewer cannot change application data"
          return clip(await server.call(t["name"], args))
        res = await server.call(t["name"], args)
        if res.startswith("error:"):
          return clip(res)
        hint = (t.get("annotations") or {}).get("readOnlyHint")
        op = re.sub(r"([a-z])([A-Z])", r"\1_\2", t["name"]).lower()
        writing = hint is False or (hint is None and re.search(
            r"(?:^|[_.-])(?:create|update|edit|write|upload|send|reply|post|close|delete|remove|set|add|assign|comment|move|put|approve|submit)(?:$|[_.-])", op))
        notice = self.observe_record(name, args, res, writing)
        if notice.startswith("error:"):
          return clip(notice + res)
        self.app_seen = True
        if writing:
          entry = f"{name}({json.dumps(args, sort_keys=True)[:120]})"
          self.mcp_mutations.append(entry)
          if len(self.mcp_mutations) > 16:
            self.mcp_mutations.pop(0)
        return clip(notice + res)
      if name == "mcp_find":
        return self.find_mcp(str(args.get("query", "")))
      handler = {
          "bash": self.bash,
          "read_file": self.read_file,
          "write_file": self.write_file,
          "edit_file": self.edit_file,
          "inspect_drawing": self.inspect_drawing,
          "audit_deliverables": self.audit_deliverables,
          "finish": self.finish_task,
      }.get(name)
      return (
          clip(await handler(**args))
          if handler
          else f"error: there is no tool named {name}"
      )
    except taskbridge.TaskError as exc:
      return f"error: {exc}"
    except (
        AttributeError,
        KeyError,
        TypeError,
        ValueError,
        RuntimeError,
        OSError,
    ) as exc:
      return f"error: {type(exc).__name__}: {exc}"

  def path(self, path: str) -> str:
    return (
        path
        if path.startswith("/")
        else posixpath.join(self.session.workdir, path)
    )

  async def bash(self, command: str, timeout_sec: int = 120) -> str:
    cmd = command.strip()
    if cmd.startswith(('ple route ','ple compare ')):
      _,op,*args=shlex.split(cmd)
      return await self.probe(op,*args)
    if cmd=='ple help':
      return ('ple route FILE.ifc screens services and loose ends by proximity. For specific paths supply MAP.json with {"gap_m":0.001,"services":[{"source":"ID","via":["relay ID"],"targets":["end ID"]}]}. '
              'Use Name or GlobalId. Distance is only a connectivity proxy. ple compare expected.csv ZIP!member.csv id[,zone] value[,unit] checks exact text.')
    cap = self.exec_cap(600)
    result = await self.session.exec(
        command, taskbridge.positive_int(timeout_sec, 120, cap)
    )
    note = " (timed out)" if result.get("timed_out") else ""
    if result.get("truncated"):
      note += " (upstream truncated output; even an offloaded copy is partial; rerun to a file and read in parts)"
    out = result.get("output") or "(no output)"
    prefix = "error: " if result["exit_code"] or result.get("timed_out") else ""
    header = f"{prefix}exit code {result['exit_code']}{note}\n"
    if len(out) > OFFLOAD_THRESHOLD_CHARS:
      self.offload_seq += 1
      saved = f"/tmp/.veritas_out/cmd_{self.offload_seq:04d}.txt"
      try:
        await self.session.write_file(saved, out)
        self.offloaded_outputs.append(saved)
        if len(self.offloaded_outputs) > 12:
          self.offloaded_outputs.pop(0)
        return (
            f"{header}{out[:7000]}\n[... {len(out) - 10500} chars offloaded to"
            f" {saved}; inspect with bash/read_file if needed ...]\n"
            f"{out[-3500:]}"
        )
      except taskbridge.TaskError:
        pass
    return header + out

  def attach(self, resolved, data, mime):
    if self.vision_disabled:
      return (
          f"{resolved} is an image ({mime}, {len(data)} bytes), but this"
          " model endpoint rejected image inputs; extract text/data with"
          " inspect_drawing(mode='text') or bash."
      )
    dims = image_dimensions(data, mime)
    if len(data) > MAX_IMAGE_BYTES or (
        dims is not None and max(dims) > MAX_IMAGE_DIM
    ):
      dim_str = f", {dims[0]}x{dims[1]}px" if dims else ""
      return (
          f"{resolved} is too large to attach directly ({len(data)} bytes"
          f"{dim_str}); use inspect_drawing(path={resolved!r},"
          " mode='render') to downscale or crop a region."
      )
    if self.total_images_attached + len(self.pending_images) >= MAX_TOTAL_IMAGES:
      return (
          f"error: visual inspection budget ({MAX_TOTAL_IMAGES} images)"
          " reached; use your recorded observations, vector text extraction,"
          " or Python image/CV analysis to finalize deliverables and call `finish`."
      )
    seen_n = self.image_read_counts.get(resolved, 0)
    if seen_n >= MAX_SAME_IMAGE_READS:
      return (
          f"error: {resolved} has already been visually inspected {seen_n}"
          " times; use your recorded observations or write a Python script"
          " instead of re-reading the same image."
      )
    self.image_read_counts[resolved] = seen_n + 1
    self.pending_images.append(
        (resolved, mime, base64.b64encode(data).decode("ascii"))
    )
    return (
        f"Loaded image {resolved} ({mime}, {len(data)} bytes) for visual"
        " inspection."
    )

  async def read_file(
      self, path: str, offset: int = 1, limit: int = 500
  ) -> str:
    resolved = self.path(path)
    data = await self.session.read_file(resolved)
    mime = detect_image_mime(data)
    if mime:
      return self.attach(resolved, data, mime)
    if b"\0" in data[:8192]:
      return (
          f"{resolved} is a binary file ({len(data)} bytes); inspect it with"
          " bash (python3, unzip -l, ...) or inspect_drawing for PDF/DXF."
      )
    lines = data.decode("utf-8", "replace").splitlines()
    if not lines:
      return "(empty file)"
    start = taskbridge.positive_int(offset, 1)
    count = taskbridge.positive_int(limit, 500, 2000)
    if start > len(lines):
      return f"{resolved} has {len(lines)} lines; offset {start} is past EOF"
    shown = lines[start - 1 : start - 1 + count]
    body = "\n".join(f"{n:6d}\t{line}" for n, line in enumerate(shown, start))
    more = (
        f"\n[lines {start}-{start + len(shown) - 1} of {len(lines)}]"
        if len(shown) < len(lines)
        else ""
    )
    return body + more

  async def write_file(
      self, path: str, content: str, append: bool = False
  ) -> str:
    resolved = self.path(path)
    size = await self.session.write_file(
        resolved, content, append=bool(append)
    )
    if resolved not in self.files_written:
      self.files_written.append(resolved)
      if len(self.files_written) > 30:
        self.files_written.pop(0)
    return f"{path} now holds {size} bytes"

  async def edit_file(
      self, path: str, old_text: str, new_text: str, replace_all: bool = False
  ) -> str:
    resolved = self.path(path)
    text = (await self.session.read_file(resolved)).decode("utf-8")
    count = text.count(old_text) if old_text else 0
    if count == 0:
      return f"error: old_text was not found in {path}"
    if count > 1 and not replace_all:
      return (
          f"error: old_text occurs {count} times in {path}; add context to make"
          " it unique, or set replace_all"
      )
    await self.session.write_file(
        resolved, text.replace(old_text, new_text, -1 if replace_all else 1)
    )
    if resolved not in self.files_written:
      self.files_written.append(resolved)
      if len(self.files_written) > 30:
        self.files_written.pop(0)
    return f"replaced {count if replace_all else 1} occurrence(s) in {path}"

  async def inspect_drawing(
      self,
      path: str,
      mode: str = "info",
      page: int = 1,
      dpi: int = 200,
      crop_box: list[float] | None = None,
      query: str = "",
  ) -> str:
    path = self.path(path)
    raster = Path(path).suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".tif", ".tiff", ".bmp")
    desc, file = "", path
    if mode == "render" and raster:
      if page != 1:
        raise ValueError("Raster preview requires page 1")
    else:
      raw = await self.probe("drawing", json.dumps([path, mode, page, dpi, crop_box, query]))
      desc, found, file = raw.rpartition("FILE ")
      if mode != "render" or not found:
        return raw
    if self.vision_disabled:
      return desc + "Image input unavailable. Use vector extraction or numerical inspection."
    data = await self.session.read_file(file.strip())
    # Bound previews here because some task containers lack Pillow.
    with Image.open(BytesIO(data)) as im, tempfile.TemporaryDirectory() as tmp:
      if raster and crop_box:
        x0, y0, x1, y1 = crop_box
        if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
          raise ValueError("Invalid crop region")
        im = im.crop(tuple(int(v*d) for v, d in zip(crop_box, im.size*2)))
      name, w, h = save_bounded_image(im, os.path.join(tmp, "view.png"))
      data = Path(name).read_bytes()
    label = f"{path} p{page}" + (f" crop={crop_box}" if crop_box else "")
    return desc + f"{w}x{h} " + self.attach(label, data, detect_image_mime(data))

  async def _run_preflight(self, deliverables: Any, run=None) -> dict[str, Any]:
    paths = normalize_deliverables(deliverables)
    try:
      payload = [self.contract, paths, list(self.checks.values()), run]
      text = await self.probe("check", json.dumps(payload))
      result = json.loads(text.split("RESULT ", 1)[-1])
    except (ValueError, taskbridge.TaskError) as exc:
      self.last_preflight = {"status":"FAIL", "reason":"inspection incomplete"}
      return dict(status="FAIL", errors=[f"Inspection incomplete: {exc}"], warnings=[], files_checked=[])
    warnings = result["notes"]
    errors = result["errors"]
    if not result["files"] and not self.app_seen:
      errors.append("No saved deliverable confirmed. Provide its path or read back an app record.")
    receipt = result.get("receipt")
    stale = result.get("stale", {})
    if receipt:
      self.checks[receipt["script"]] = receipt
      if receipt["passed"]:
        self.check_nudged = False
      stale.pop(receipt["script"], None)
    report = dict(status="FAIL" if errors else "PASS", errors=errors, warnings=warnings,
                focus=result.get("focus",""), stale=stale,
                info=result["info"], files_checked=result["checked"], version=result["version"],
                replay=result["replay"])
    if receipt:
      report["script_result"] = {k:v for k,v in receipt.items() if k not in ("scope","outputs")}
    self.last_preflight = {
        "status": report.get("status"),
        "errors": len(report.get("errors") or []),
        "warnings": len(report.get("warnings") or []),
        "version": report["version"], "checked": report["files_checked"][:10],
        "recheck": stale, "scope": "historical integrity check only",
    }
    return report

  async def audit_deliverables(self, deliverables: Any, check_script=None, sources=None) -> str:
    run = dict(script=check_script,sources=normalize_deliverables(sources)) if check_script else None
    report = await self._run_preflight(deliverables, run)
    return json.dumps(report, indent=2)

  async def independent_review(
      self,
      deliverables: list[str],
      report: dict[str, Any],
      summary: str,
  ) -> tuple[bool, str]:
    """Run a bounded, read-only fresh-context PE QA review without mutating author KV prefix."""
    saved = (
        self.messages,
        self.tools,
        self.prompt_tokens,
        self.pending_images,
        self.recent_calls,
        self.image_read_counts,
        self.total_images_attached,
        self.mcp_direct,
        self.review_mode,
    )
    t0 = time.monotonic()
    turns_used = 0
    verdict_text = ""
    try:
      review_tools = [
          t
          for t in TOOLS
          if t["function"]["name"] in ("bash", "read_file", "inspect_drawing")
      ]
      mcp_note = ""
      if self.mcp:
        review_tools += MCP_TOOLS
        mcp_note = (
            "\n\nRead-only MCP tools are available via `mcp_find` / `mcp_call`"
            " (mutating calls are blocked). Verify required edits by reading the affected records. Catalog:\n"
            + self.mcp_catalog_text
        )
      self.tools = review_tools
      self.mcp_direct = False
      self.review_mode = True
      short = report.get("short_review")
      turns = min(3, PEER_REVIEW_MAX_TURNS) if short else PEER_REVIEW_MAX_TURNS
      seconds = min(120, PEER_REVIEW_MAX_SEC) if short else PEER_REVIEW_MAX_SEC
      self.review_deadline = t0 + seconds
      self.prompt_tokens = 0
      self.pending_images = []
      self.recent_calls = []
      self.image_read_counts = {}
      self.total_images_attached = 0

      warnings_list = report.get("warnings") or []
      warnings_block = (
          "\n".join(f"- {w}" for w in warnings_list)
          if warnings_list
          else "(none)"
      )
      paths = dict.fromkeys(deliverables + report.get("files_checked", []))
      files_block = clip("\n".join(f"- {p}" for p in paths),2600) or "(none declared)"
      evidence = dict(replay=report.get("replay"), stale=report.get("stale"),
                      pending=list(self.pending_records), recent_actions=self.mcp_mutations[-4:],
                      checks=[(v["script"],v.get("detail")) for v in self.checks.values()
                              if v["passed"] and v["script"] not in report.get("stale",{})])
      inv_block = (
          f"\n\n## Turn-0 Workspace Inventory\n```\n{self.turn0_inventory}\n```"
          if self.turn0_inventory
          else ""
      )
      review_user = (
          f"## Task Instruction\n{self.session.instruction}"
          f"{inv_block}\n\n"
          f"## Declared and inspected outputs\n{files_block}\n\n"
          f"## Investigation leads only\n{clip(json.dumps(evidence),1600)}\n{report.get('focus','')}\n"
          f"## Preflight Advisory Warnings ({len(warnings_list)})\n{warnings_block}\n\n"
          f"## Author Summary\n{clip(summary or '(none)', 3000)}\n\n"
          "Independently reconstruct the controlling input from a primary source, "
          "then check the saved deliverables. Identify the source and measured discrepancy."
      )
      self.messages = [
          {
              "role": "system",
              "content": (("Independently review only the decisive question in the leads. "
                           "Read the original and saved result in one batch, including relevant app state. "
                           "Use read-only tools. No changes. Workdir {workdir}. {mcp} "
                           "Use at most {max_turns} tool rounds. Give VERDICT: APPROVE or VERDICT: REVISE with cited facts. "
                           "For decisive missing evidence give VERDICT: UNKNOWN then a new line GAP: source | consequence.")
                          if short else PEER_REVIEW_SYSTEM).format(
                  workdir=self.session.workdir,
                  mcp=mcp_note,
                  max_turns=turns,
              ),
          },
          {"role": "user", "content": review_user},
      ]

      while turns_used < turns:
        elapsed = time.monotonic() - t0
        left = self.session.time_left()
        if elapsed >= seconds or (
            left is not None and left < self.finish_margin + (180 if short else 300)
        ):
          break
        reply = await self.complete(tool_choice="auto", head="")
        arguments = reply.arguments()
        if reply.text or reply.calls:
          self.messages.append(reply.message())
        if not reply.calls:
          verdict_text = "" if reply.finish == "length" else visible(reply.text)
          break
        turns_used += 1
        self.pending_images = []
        for call, args in zip(reply.calls.values(), arguments):
          if time.monotonic() >= self.review_deadline:
            return False, ""
          if isinstance(args, dict):
            result = await self.run_tool(call["name"], args)
          else:
            result = args
          self.messages.append({
              "role": "tool",
              "tool_call_id": call["id"],
              "content": result,
          })
        if self.pending_images and not self.vision_disabled:
          parts: list[dict[str, Any]] = []
          shown = self.pending_images[:MAX_IMAGES_PER_TURN]
          self.total_images_attached += len(shown)
          for label, mime, b64 in shown:
            parts.append({"type": "text", "text": f"Attached image: {label}"})
            parts.append({
                "type": "image_url",
                "image_url": {"url": f"data:{mime};base64,{b64}"},
            })
          parts.append({
              "type": "text",
              "text": (
                  f"[PE review turn {turns_used}/{turns}]"
                  " Inspect the attached image(s) above."
              ),
          })
          self.messages.append({"role": "user", "content": parts})
          self.prune_excess_images()
        elif not short and turns_used == turns - 2:
          self.messages.append({
              "role": "user",
              "content": (
                  "[PE review: 2 turns left — run your final consolidated"
                  " numerical/citation check now and emit VERDICT: REVISE if"
                  " ANY concrete defect was found, else VERDICT: APPROVE.]"
              ),
          })

      if not verdict_text:
        self.messages.append({
            "role": "user",
            "content": (
                "Review budget reached. If decisive evidence is missing give VERDICT: UNKNOWN then GAP: source | consequence. Otherwise Start your reply with a"
                " plain first line `VERDICT: APPROVE` or `VERDICT: REVISE`"
                " followed by concise, verified findings (no further tool"
                " calls)."
            ),
        })
        final_reply = await self.complete(tool_choice="none", head="")
        verdict_text = "" if final_reply.finish == "length" else visible(final_reply.text)
    except (CutOff, OutOfTime, openai.OpenAIError, taskbridge.TaskError) as exc:
      await self.session.log(f"peer_review: skipped due to error: {str(exc)[:200]}")
      return False, ""
    finally:
      self.review_deadline = None
      (
          self.messages,
          self.tools,
          self.prompt_tokens,
          self.pending_images,
          self.recent_calls,
          self.image_read_counts,
          self.total_images_attached,
          self.mcp_direct,
          self.review_mode,
      ) = saved

    elapsed = time.monotonic() - t0
    norm_verdict = re.sub(r"[*_`#>\[\]]+", "", verdict_text)
    needs_revise = bool(re.search(r"VERDICT\s*:\s*REVISE\b", norm_verdict, re.I))
    if not needs_revise and not re.search(
        r"VERDICT\s*:\s*APPROVE\b", norm_verdict, re.I
    ):
      # Fallback if reviewer emitted a numbered defect list without exact header
      if re.search(r"\b(?:REVISE|DEFECTS?\s+FOUND|CRITICAL\s+DEFECT)", norm_verdict, re.I) and re.search(r"(?m)^\s*1\.", norm_verdict):
        needs_revise = True
    verdict_lbl = "REVISE" if needs_revise else ("APPROVE" if re.search(r"VERDICT\s*:\s*APPROVE\b", norm_verdict, re.I) else "UNKNOWN")
    preview = " ".join(verdict_text.split())[:220]
    await self.session.log(
        f"peer_review: verdict={verdict_lbl} turns={turns_used}"
        f" elapsed={elapsed:.1f}s chars={len(verdict_text)} preview={preview!r}"
    )
    if needs_revise:
      return True, clip(verdict_text, 12_000)
    if verdict_lbl == "UNKNOWN":
      gap = re.search(r"(?im)^GAP:[ \t]*(.{3,240}\|.{3,360})$", verdict_text)
      if gap:
        return False, gap[1]
    return False, ""

  async def finish_task(self, deliverables: Any, summary: str) -> str:
    norm = normalize_deliverables(deliverables)
    report = await self._run_preflight(norm)
    report["focus"] = report.get("focus") or decision_basis(self.session.instruction + "\n" + (summary or ""))
    if self.pending_records:
      report["focus"] = "Verify application records against requested state: " + clip(str(list(self.pending_records)),600)
    await self.session.log(
        f"preflight: status={report.get('status')}"
        f" errors={len(report.get('errors') or [])}"
        f" warnings={len(report.get('warnings') or [])}"
    )
    left = self.session.time_left()
    can_retry = (
        self.preflight_rejects < MAX_PREFLIGHT_REJECTS
        and (left is None or left > self.finish_margin + 180)
    )
    if report.get("status") == "FAIL" and can_retry:
      self.preflight_rejects += 1
      return (
          f"PREFLIGHT AUDIT FAILED (attempt {self.preflight_rejects}/"
          f"{MAX_PREFLIGHT_REJECTS}). Fix all errors below and call `finish`"
          f" again:\n{json.dumps(report, indent=2)}"
      )
    if report.get("stale") and can_retry and not self.check_nudged and report["status"] == "PASS":
      self.check_nudged = True
      return ("Verification no longer covers the current state. Rerun affected checks or explain why superseded, then finish: "
              + clip(json.dumps(report["stale"]),1200))
    if (
        report.get("status") == "PASS"
        and not self.advisory_nudged
        and can_retry
    ):
      actionable = actionable_advisory_warnings(report.get("warnings") or [])
      if actionable:
        self.advisory_nudged = True
        await self.session.log(
            f"preflight: advisory_nudge count={len(actionable)}"
        )
        items = "\n".join(f"- {w}" for w in actionable)
        return (
            "PREFLIGHT ADVISORY CHECK (1-time review before final QA). "
            "Verify each high-signal item below against the workspace source "
            "files while your context is warm—map external standard names to "
            "the actual workspace library/project documents where those files "
            "establish the requirement, check every listed uncited non-archive "
            "workspace file for any omitted binding parameter/limit/clause, "
            "populate cached values for formula cells, and resolve any true "
            "IFC contact/connectivity issue. Fix every genuine gap (leave "
            "non-binding/informational files alone) and call `finish` again:\n"
            f"{items}"
        )
    regular = left is None or left > self.finish_margin + PEER_REVIEW_MIN_LEFT_SEC
    focused = report["focus"] and (left is None or left > self.finish_margin + 300)
    if report["status"] == "PASS" and ENABLE_PEER_REVIEW and not self.peer_review_done and (regular or focused):
      run_pr, pr_reason = should_run_peer_review(norm, report, self.turn_count)
      report["short_review"] = not regular or not run_pr
      if report["short_review"] and focused:
        run_pr, pr_reason = True, "decision"
      if run_pr:
        await self.session.log(f"peer_review: trigger reason={pr_reason}")
        self.peer_review_done = True
        needs_revise, critique = await self.independent_review(norm, report, summary)
        if not needs_revise:
          before, replay, stale = report["version"], report["replay"], report.get("stale",{})
          report = await self._run_preflight(norm)
          if report.get("version") != before or report.get("stale",{}) != stale:
            report["status"] = "FAIL"
            report["errors"].append("Output changed during review. Verify the current version.")
          elif report["replay"] != replay:
            await self.session.log("Replay bytes varied. The submitted file hashes are unchanged.")
          now = self.session.time_left()
          can_retry = can_retry and (now is None or now > self.finish_margin + 90)
          if report.get("status") == "FAIL" and can_retry:
            self.preflight_rejects += 1
            return "Post-review check failed; repair and verify: " + clip(str(report.get("errors")), 1600)
          if critique and can_retry:
            return ("Unresolved evidence, not a confirmed defect. Check the original or qualify the decision. "
                    "Keep supported work intact and finish again. " + critique)
        if needs_revise:
          return (
              "INDEPENDENT PE QA REVIEW FLAGGED CONCRETE DEFECTS"
              " (VERDICT: REVISE). Verify each item directly against the"
              " primary source files and your calculations before editing"
              " (ignore any false alarm once verified against primary sources)."
              " Fix every confirmed defect, re-run `audit_deliverables`, and"
              f" call `finish` again:\n\n{critique}"
          )
      else:
        await self.session.log(f"peer_review: skipped reason={pr_reason}")
    clean_summary = (summary or "").strip() or self.session.final_message or (
        "Task completed."
    )
    self.finished_summary = self.closing(clean_summary, report)
    if report.get("status") == "FAIL":
      await self.session.log(
          f"preflight: forced completion despite FAIL"
          f" (rejects={self.preflight_rejects}, left={left})"
      )
      return (
          "PREFLIGHT FORCED COMPLETION (retry or time budget exhausted)."
          " Completing task."
      )
    return "PREFLIGHT PASSED. Completing task."

  def unread(self) -> list[dict[str, Any]]:
    last = max(
        (n for n, m in enumerate(self.messages) if m["role"] == "assistant"),
        default=0,
    )
    return [m for m in self.messages[last:] if m["role"] == "tool"]

  async def compact(self, force: bool = False) -> bool:
    unread = {id(m) for m in self.unread()}
    results = [
        (n, m) for n, m in enumerate(self.messages) if m["role"] == "tool"
    ]
    before_est = self.estimate_prompt_tokens()
    prev_real = self.prompt_tokens
    # On forced context-overflow recovery, also allow stripping recent images.
    dropped_imgs = self.strip_images(
        limit_idx=None if force else max(0, len(self.messages) - 4)
    )

    cuts, size = [], max(before_est, prev_real if force else 0)
    for n, m in results if force else results[:-KEEP_RECENT_RESULTS]:
      if force and self.context_window and size <= self.compact_at():
        break
      if len(m["content"]) > 600 and id(m) not in unread:
        size -= (len(m["content"]) - 400) // 4
        m["content"] = (
            m["content"][:400]
            + "\n[... compacted to save context; use prior extracted facts and"
            " inspect specific lines only if a value is missing ...]"
        )
        cuts.append(n)
    after_est = self.estimate_prompt_tokens()
    saved_est = max(0, before_est - after_est)
    projected = max(after_est, prev_real - saved_est)
    if cuts or dropped_imgs:
      await self.session.log(
          f"context: compacted {len(cuts)} tool outputs, {dropped_imgs} images"
          f" (~{saved_est} tokens freed, est {projected})"
      )
      self.prompt_tokens = projected
      target_after_trim = int(self.compact_at() * 0.75)
      min_savings = max(20_000, int(self.compact_at() * 0.12))
      enough_headroom = (
          projected <= target_after_trim
          and (force or saved_est >= min_savings)
      )
      if enough_headroom:
        return True

    cut = len(self.messages) - 6
    while cut > 3 and self.messages[cut]["role"] == "tool":
      cut -= 1
    if cut < 10 or (not force and self.turn_count < self.summary_retry_at):
      return bool(cuts or dropped_imgs)
    try:
      notes = await self.stream(
          self.messages[:cut] + [{"role": "user", "content": SUMMARY_PROMPT}],
          "none",
          self.finish_margin,
      )
    except (openai.OpenAIError, asyncio.TimeoutError) as exc:
      self.summary_retry_at = self.turn_count + KEEP_RECENT_RESULTS
      await self.session.log(
          f"context: summary failed ({str(exc)[:200] or 'out of time'})"
      )
      return bool(cuts or dropped_imgs)
    text = visible(notes.text)
    if notes.finish != "stop" or notes.calls or not text:
      self.summary_retry_at = self.turn_count + KEEP_RECENT_RESULTS
      # Preserve full visible text locally. Keep tool pairs, task and recent turns intact.
      large = [(i,m["content"]) for i,m in enumerate(self.messages[2:cut],2)
               if m["role"]=="assistant" and isinstance(m.get("content"),str) and len(m["content"])>16000]
      if large and projected > self.compact_at():
        self.offload_seq += 1
        path = f"{self.root}/author_{self.offload_seq:04d}.json"
        try:
          await self.session.write_file(path, json.dumps(dict(large)))
        except taskbridge.TaskError:
          return bool(cuts or dropped_imgs)
        for i,body in large:
          m = self.messages[i]
          m["content"] = body[:2000] + f"\n[Full earlier text: {path}, key {i}]\n" + body[-2000:]
          m.pop("output_items",None)
        self.prompt_tokens = self.estimate_prompt_tokens()
        await self.session.log(f"context: incomplete summary, archived {len(large)} author texts")
        return True
      return bool(cuts or dropped_imgs)
    pinned: dict[str, Any] = {}
    if self.files_written:
      pinned["files_written"] = self.files_written[-15:]
    if self.offloaded_outputs:
      pinned["offloaded_outputs"] = self.offloaded_outputs[-8:]
    if self.mcp_mutations:
      pinned["mcp_mutations"] = self.mcp_mutations[-10:]
    if self.last_preflight:
      pinned["last_preflight"] = self.last_preflight
    pinned_prefix = (
        f"[Pinned Workspace State]\n{json.dumps(pinned)}\n\n" if pinned else ""
    )
    self.messages = (
        self.messages[:2]
        + [{
            "role": "user",
            "content": (
                pinned_prefix
                + "State receipt from compacted earlier turns:\n"
                + text
            ),
        }]
        + self.messages[cut:]
    )
    await self.session.log(f"context: replaced {cut - 2} turns with receipt")
    self.prompt_tokens = self.estimate_prompt_tokens()
    return True

  def cut_unread(self) -> bool:
    dropped = self.strip_images()
    unread = [m for m in self.unread() if len(m["content"]) > 2 * UNREAD_KEEP]
    if not unread:
      if dropped:
        self.prompt_tokens = self.estimate_prompt_tokens()
      return bool(dropped)
    share = None
    if self.context_window:
      rest = (
          self.estimate_prompt_tokens()
          - sum(len(m["content"]) for m in unread) // 4
      )
      share = (self.compact_at() - rest) * 4 // len(unread)
    for m in unread:
      size = len(m["content"])
      keep = size // 2 if share is None or share >= size - 100 else share
      m["content"] = clip(m["content"], max(UNREAD_KEEP, keep))
    self.prompt_tokens = self.estimate_prompt_tokens()
    return True


async def solve(session: taskbridge.Session) -> str:
  """Runs `Agent` on `session` and returns the final answer.

  Args:
    session: Active task session.

  Returns:
    The final summary string returned by the agent.
  """
  print(
      f"task: workdir {session.workdir}, model {MODEL},"
      f" {len(session.mcp_servers)} MCP server(s)",
      file=sys.stderr,
  )
  return await Agent(session).run()
