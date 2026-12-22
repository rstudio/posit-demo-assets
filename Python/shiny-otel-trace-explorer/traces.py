# Parse and summarize the OpenTelemetry traces that Posit Connect retains for a content item.
#
# Connect's "Get content traces" API (GET /__api__/v1/content/{guid}/traces) returns NDJSON: one
# OTLP JSON object (an export batch) per line, newest first. A trace can span several batches, so
# spans are flattened first and regrouped by trace ID. Nothing here does I/O; see app.py.

from __future__ import annotations

import json
import math
from collections import defaultdict
from dataclasses import dataclass, field

# Spans from Connect's auto-instrumentation of the ASGI server and HTTP clients (GET ..., /websocket/ ...).
# They are real but noisy (one per websocket message), so the explorer hides them unless asked.
AUTO_SCOPE_PREFIX = "opentelemetry.instrumentation."


def _value(v: dict):
    """OTLP AnyValue -> Python value."""
    if "stringValue" in v:
        return v["stringValue"]
    if "intValue" in v:
        return int(v["intValue"])
    if "doubleValue" in v:
        return float(v["doubleValue"])
    if "boolValue" in v:
        return bool(v["boolValue"])
    if "arrayValue" in v:
        return [_value(x) for x in v["arrayValue"].get("values", [])]
    if "kvlistValue" in v:
        return _attrs(v["kvlistValue"].get("values", []))
    return None


def _attrs(items: list[dict] | None) -> dict:
    return {a["key"]: _value(a.get("value", {})) for a in items or []}


@dataclass
class Span:
    trace_id: str
    span_id: str
    parent_id: str
    name: str
    scope: str
    start_ns: int
    end_ns: int
    status: str  # "ok" | "error" | "unset"
    status_message: str = ""
    attributes: dict = field(default_factory=dict)
    events: list[dict] = field(default_factory=list)
    resource: dict = field(default_factory=dict)

    @property
    def duration_ms(self) -> float:
        return (self.end_ns - self.start_ns) / 1e6

    @property
    def is_auto(self) -> bool:
        return self.scope.startswith(AUTO_SCOPE_PREFIX)


_STATUS = {1: "ok", 2: "error"}


def parse_ndjson(text: str) -> list[Span]:
    """Flatten every span in an NDJSON body. Blank or malformed lines are skipped."""
    spans: list[Span] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            batch = json.loads(line)
        except json.JSONDecodeError:
            continue
        for rs in batch.get("resourceSpans", []):
            resource = _attrs(rs.get("resource", {}).get("attributes"))
            for ss in rs.get("scopeSpans", []):
                scope = ss.get("scope", {}).get("name", "")
                for s in ss.get("spans", []):
                    st = s.get("status") or {}
                    spans.append(
                        Span(
                            trace_id=s.get("traceId", ""),
                            span_id=s.get("spanId", ""),
                            parent_id=s.get("parentSpanId", ""),
                            name=s.get("name", ""),
                            scope=scope,
                            start_ns=int(s.get("startTimeUnixNano", 0)),
                            end_ns=int(s.get("endTimeUnixNano", 0)),
                            status=_STATUS.get(st.get("code"), "unset"),
                            status_message=st.get("message", ""),
                            attributes=_attrs(s.get("attributes")),
                            events=[
                                {"name": e.get("name", ""), "time_ns": int(e.get("timeUnixNano", 0)),
                                 "attributes": _attrs(e.get("attributes"))}
                                for e in s.get("events", [])
                            ],
                            resource=resource,
                        )
                    )
    return spans


def by_trace(spans: list[Span]) -> dict[str, list[Span]]:
    out: dict[str, list[Span]] = defaultdict(list)
    for s in spans:
        out[s.trace_id].append(s)
    return out


@dataclass
class TraceSummary:
    trace_id: str
    root: Span
    start_ns: int
    duration_ms: float
    n_spans: int
    n_errors: int
    store: str | None
    session_id: str | None


def summarize(spans: list[Span], include_auto: bool = False) -> list[TraceSummary]:
    """One row per trace, newest first. Traces made only of auto-instrumentation spans are dropped
    unless include_auto is set."""
    rows = []
    for tid, group in by_trace(spans).items():
        shown = group if include_auto else [s for s in group if not s.is_auto]
        if not shown:
            continue
        ids = {s.span_id for s in shown}
        roots = [s for s in shown if s.parent_id not in ids]
        root = min(roots or shown, key=lambda s: s.start_ns)
        start = min(s.start_ns for s in shown)
        end = max(s.end_ns for s in shown)
        store = next((s.attributes["bakery.store"] for s in shown if "bakery.store" in s.attributes), None)
        session = next((s.attributes["session.id"] for s in shown if "session.id" in s.attributes), None)
        rows.append(
            TraceSummary(
                trace_id=tid,
                root=root,
                start_ns=start,
                duration_ms=(end - start) / 1e6,
                n_spans=len(shown),
                n_errors=sum(s.status == "error" for s in shown),
                store=store,
                session_id=session,
            )
        )
    rows.sort(key=lambda r: r.start_ns, reverse=True)
    return rows


def percentile(values: list[float], p: float) -> float:
    """Nearest-rank percentile (p in 0..100); nan for an empty list."""
    if not values:
        return math.nan
    v = sorted(values)
    k = max(0, math.ceil(p / 100 * len(v)) - 1)
    return v[k]


@dataclass
class SpanStats:
    key: str
    count: int
    errors: int
    p50_ms: float
    p95_ms: float
    max_ms: float

    @property
    def error_pct(self) -> float:
        return 100 * self.errors / self.count if self.count else 0.0


def stats_by(spans: list[Span], span_name: str, attribute: str) -> list[SpanStats]:
    """Latency and error stats for one span name, grouped by an attribute (e.g. db.query_orders by
    bakery.store). Sorted slowest p95 first."""
    groups: dict[str, list[Span]] = defaultdict(list)
    for s in spans:
        if s.name == span_name:
            groups[str(s.attributes.get(attribute, "(none)"))].append(s)
    out = []
    for key, g in groups.items():
        d = [s.duration_ms for s in g]
        out.append(SpanStats(key, len(g), sum(s.status == "error" for s in g),
                             percentile(d, 50), percentile(d, 95), max(d)))
    out.sort(key=lambda r: r.p95_ms, reverse=True)
    return out


def root_cause_errors(spans: list[Span]) -> list[Span]:
    """The first failure in each trace, newest first. Shiny also marks every output that reads a
    failed calc as an error (ancestors and later siblings of the failing span); this keeps the error
    span with no failing descendant that ended first, i.e. where the failure started."""
    parents = {s.span_id: s.parent_id for s in spans}
    failing_ancestors: set[str] = set()
    for s in spans:
        if s.status != "error":
            continue
        p, seen = s.parent_id, set()
        while p and p not in seen:
            seen.add(p)
            failing_ancestors.add(p)
            p = parents.get(p, "")
    first: dict[str, Span] = {}
    for s in spans:
        if s.status == "error" and s.span_id not in failing_ancestors:
            cur = first.get(s.trace_id)
            if cur is None or s.end_ns < cur.end_ns:
                first[s.trace_id] = s
    return sorted(first.values(), key=lambda s: s.start_ns, reverse=True)


@dataclass
class WaterfallRow:
    span: Span
    depth: int
    offset_pct: float  # bar start, % of the trace's duration
    width_pct: float


def waterfall(group: list[Span], include_auto: bool = False) -> list[WaterfallRow]:
    """Depth-first span tree for one trace, children ordered by start time. Spans whose parent is
    missing (hidden or not retained) are shown as roots."""
    shown = group if include_auto else [s for s in group if not s.is_auto]
    if not shown:
        return []
    ids = {s.span_id for s in shown}
    children: dict[str, list[Span]] = defaultdict(list)
    roots = []
    for s in shown:
        (children[s.parent_id] if s.parent_id in ids else roots).append(s)
    t0 = min(s.start_ns for s in shown)
    total = max(max(s.end_ns for s in shown) - t0, 1)
    rows: list[WaterfallRow] = []

    def walk(s: Span, depth: int):
        off = 100 * (s.start_ns - t0) / total
        width = max(100 * (s.end_ns - s.start_ns) / total, 0.4)
        rows.append(WaterfallRow(s, depth, off, min(width, 100 - off)))
        for c in sorted(children.get(s.span_id, []), key=lambda c: c.start_ns):
            walk(c, depth + 1)

    for r in sorted(roots, key=lambda s: s.start_ns):
        walk(r, 0)
    return rows
