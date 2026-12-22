# Trace explorer: browse the OpenTelemetry traces Posit Connect keeps for one content item.
#
# Connect stores content traces (Settings -> Monitoring -> Traces) and serves them from the
# "Get content traces" API. This app reads that API as the person viewing it, using a Connect API
# (visitor API key) integration, and shows recent traces, a span waterfall, span attributes and errors,
# and per-store database latency for the companion app, ../shiny-otel-bakery.
# Leave Traces off for this app itself: it doesn't need to trace its own reads.
#
# Set TRACES_CONTENT_GUID to the content to explore.
# Local run, with CONNECT_SERVER and CONNECT_API_KEY also set:  shiny run app.py

import html
import math
import os
import time
from datetime import datetime, timedelta, timezone

import traces
from posit.connect import Client
from posit.connect.errors import ClientError
from shiny import reactive
from shiny.express import input, render, session, ui

REFRESH_SECONDS = 10
DB_SPAN, DB_KEY = "db.query_orders", "bakery.store"
WINDOWS = {"15": "Last 15 minutes", "60": "Last hour", "1440": "Last 24 hours"}

CONTENT_GUID = os.environ.get("TRACES_CONTENT_GUID")
if not CONTENT_GUID:
    raise RuntimeError("Set TRACES_CONTENT_GUID to the GUID of the content whose traces you want to explore.")

client = Client()  # reads CONNECT_SERVER and CONNECT_API_KEY

ui.page_opts(title="Trace explorer", fillable=False)

ui.head_content(
    ui.tags.style(
        """
        :root { --tx-blue: #447099; --tx-red: #c0392b; --tx-grey: #e9ecef; }
        .tx-table { width: 100%; font-size: .9rem; }
        .tx-table td, .tx-table th { padding: .3rem .5rem; vertical-align: middle; }
        .tx-table tbody tr.tx-click { cursor: pointer; }
        .tx-table tbody tr.tx-click:hover { background: #f1f5f9; }
        .tx-table tbody tr.tx-selected { background: #e3edf7; }
        .tx-num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
        .tx-badge-error { background: var(--tx-red); color: #fff; border-radius: .25rem; padding: 0 .4rem; font-size: .8rem; }
        .tx-badge-ok { color: #2e7d32; font-size: .8rem; }
        .tx-bar-track { background: var(--tx-grey); height: .8rem; border-radius: .2rem; position: relative; min-width: 4rem; }
        .tx-bar { background: var(--tx-blue); height: 100%; border-radius: .2rem; position: absolute; top: 0; }
        .tx-bar.tx-err { background: var(--tx-red); }
        .tx-wf-name { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 18rem; }
        .tx-wf-name code { color: inherit; }
        .tx-scroll { max-height: 22rem; overflow-y: auto; }
        .tx-attrs td:first-child { color: #555; white-space: nowrap; }
        .tx-attrs td:last-child { word-break: break-all; }
        .tx-stack { font-size: .75rem; max-height: 12rem; overflow: auto; background: #f8f9fa; padding: .5rem; }
        .tx-muted { color: #6c757d; }
        .tx-table td, .tx-table th { white-space: nowrap; }
        .tx-table td.tx-msg { white-space: normal; }
        .tx-attrs td:last-child { white-space: normal; }
        """
    )
)


def _click(input_id: str, value: str) -> str:
    return f"Shiny.setInputValue('{input_id}', '{value}', {{priority: 'event'}})"


def _ago(ns: int) -> str:
    s = max(0, time.time() - ns / 1e9)
    if s < 60:
        return f"{s:.0f} s ago"
    if s < 3600:
        return f"{s / 60:.0f} min ago"
    return f"{s / 3600:.1f} h ago"


def _ms(v: float) -> str:
    if math.isnan(v):
        return "–"
    return f"{v / 1000:.2f} s" if v >= 1000 else f"{v:.0f} ms"


with ui.sidebar(width=340):
    @render.ui
    def content_title():
        title = fetched()["title"]
        if title:
            return ui.h5(title)

    ui.input_radio_buttons("window", "Time range", WINDOWS, selected="15")
    ui.input_switch("auto", f"Refresh every {REFRESH_SECONDS} s", True)
    ui.input_switch("auto_spans", "Show web server spans", False)
    ui.input_action_button("refresh", "Refresh traces", class_="btn-primary")

    @render.ui
    def source_note():
        if fetched()["error"]:
            return None
        n = fetched()["records"]
        return ui.p(f"{n:,} trace records from Connect's traces API.", class_="tx-muted small mt-2")


@reactive.calc
def viewer():
    """A Connect client with the permissions of the person viewing the app."""
    if os.environ.get("POSIT_PRODUCT") != "CONNECT":
        return client  # local development uses your own API key
    # On Connect, don't fall back to the owner's key: it would show viewers the owner's traces.
    token = session.http_conn.headers.get("Posit-Connect-User-Session-Token")
    return client.with_user_session_token(token)


@reactive.calc
def fetched():
    input.refresh()
    if input.auto():
        reactive.invalidate_later(REFRESH_SECONDS)
    since = datetime.now(timezone.utc) - timedelta(minutes=int(input.window()))
    params = {"from": since.strftime("%Y-%m-%dT%H:%M:%SZ"), "limit": 2000}
    try:
        response = viewer().get(f"v1/content/{CONTENT_GUID}/traces", params=params)
        content = viewer().content.get(CONTENT_GUID)
    except ClientError as e:
        error = e.error_message
        if e.http_status == 403:
            error = "You don't have access to these traces. Ask the content's owner to add you as a collaborator."
        return {"spans": [], "records": 0, "title": None, "error": error}
    spans = traces.parse_ndjson(response.content.decode("utf-8"))
    total = int(response.headers.get("X-Total-Count", 0))
    cutoff = since.timestamp() * 1e9
    title = content["title"] or content["name"]
    return {"spans": [s for s in spans if s.start_ns >= cutoff], "records": total, "title": title, "error": None}


@reactive.calc
def summaries():
    return traces.summarize(fetched()["spans"], include_auto=input.auto_spans())


@reactive.calc
def db_spans():
    return [s for s in fetched()["spans"] if s.name == DB_SPAN]


selected_trace = reactive.value(None)
selected_span = reactive.value(None)


@reactive.effect
@reactive.event(input.trace)
def _pick_trace():
    selected_trace.set(input.trace())
    selected_span.set(None)


@reactive.effect
@reactive.event(input.span)
def _pick_span():
    selected_span.set(input.span())


@reactive.calc
def current_trace():
    rows = summaries()
    ids = {r.trace_id for r in rows}
    tid = selected_trace()
    if tid in ids:
        return tid
    # Default: the newest trace that reached the database.
    return next((r.trace_id for r in rows if r.store), rows[0].trace_id if rows else None)


@render.ui
def fetch_error():
    err = fetched()["error"]
    if err:
        # The panels would only be empty, so hide them.
        return ui.div(
            ui.div(err, class_="alert alert-danger"),
            ui.tags.style("#dashboard { display: none !important; }"),
        )


with ui.div(id="dashboard"):
    with ui.layout_columns(col_widths=[3, 3, 3, 3]):
        with ui.value_box(max_height="120px"):
            "Traces"

            @render.text
            def n_traces():
                return f"{len(summaries()):,}"

        with ui.value_box(max_height="120px"):
            "Spans"

            @render.text
            def n_spans():
                spans = fetched()["spans"]
                if not input.auto_spans():
                    spans = [s for s in spans if not s.is_auto]
                return f"{len(spans):,}"

        with ui.value_box(max_height="120px"):
            "DB query p95"

            @render.text
            def db_p95():
                return _ms(traces.percentile([s.duration_ms for s in db_spans()], 95))

        with ui.value_box(max_height="120px"):
            "DB errors"

            @render.ui
            def db_errors():
                d = db_spans()
                if not d:
                    return "–"
                n = sum(s.status == "error" for s in d)
                return ui.span(f"{n:,}", ui.span(f" / {len(d):,}", class_="tx-muted", style="font-size:.55em"))


    with ui.layout_columns(col_widths=[7, 5]):
        with ui.card():
            ui.card_header("Database queries by store")

            @render.ui
            def by_store():
                stats = traces.stats_by(fetched()["spans"], DB_SPAN, DB_KEY)
                if not stats:
                    return ui.p(f"No {DB_SPAN} spans in this time range.", class_="tx-muted")
                top = max(s.max_ms for s in stats) or 1
                rows = []
                for s in stats:
                    bar = ui.div(
                        ui.div(class_="tx-bar" + (" tx-err" if s.errors else ""),
                               style=f"left:0;width:{100 * s.p95_ms / top:.1f}%"),
                        class_="tx-bar-track",
                    )
                    rows.append(
                        ui.tags.tr(
                            ui.tags.td(s.key),
                            ui.tags.td(f"{s.count}", class_="tx-num"),
                            ui.tags.td(_ms(s.p50_ms), class_="tx-num"),
                            ui.tags.td(_ms(s.p95_ms), class_="tx-num"),
                            ui.tags.td(bar, style="width:22%"),
                            ui.tags.td(
                                ui.span(f"{s.error_pct:.0f}%", class_="tx-badge-error") if s.errors else "0%",
                                class_="tx-num",
                            ),
                        )
                    )
                return ui.tags.table(
                    ui.tags.thead(ui.tags.tr(
                        ui.tags.th("Store"), ui.tags.th("Queries", class_="tx-num"), ui.tags.th("p50", class_="tx-num"),
                        ui.tags.th("p95", class_="tx-num"), ui.tags.th("p95 latency"), ui.tags.th("Errors", class_="tx-num"),
                    )),
                    ui.tags.tbody(*rows),
                    class_="tx-table",
                )

        with ui.card():
            ui.card_header("Recent errors")

            @render.ui
            def errors():
                errs = traces.root_cause_errors(fetched()["spans"])[:8]
                if not errs:
                    return ui.p("No errors in this time range.", class_="tx-muted")
                rows = [
                    ui.tags.tr(
                        ui.tags.td(_ago(s.start_ns), class_="tx-muted", style="white-space:nowrap"),
                        ui.tags.td(s.attributes.get(DB_KEY, ""), style="white-space:nowrap"),
                        ui.tags.td(s.status_message, class_="tx-msg"),
                        class_="tx-click",
                        onclick=_click("trace", s.trace_id) + ";" + _click("span", s.span_id),
                    )
                    for s in errs
                ]
                return ui.div(ui.tags.table(ui.tags.tbody(*rows), class_="tx-table"), class_="tx-scroll")


    with ui.layout_columns(col_widths=[6, 6]):
        with ui.card():
            ui.card_header("Recent traces")

            @render.ui
            def trace_list():
                rows = summaries()[:50]
                if not rows:
                    return ui.p("No traces in this time range. Use the app to make some.", class_="tx-muted")
                cur = current_trace()
                body = []
                for r in rows:
                    body.append(
                        ui.tags.tr(
                            ui.tags.td(_ago(r.start_ns), class_="tx-muted", style="white-space:nowrap"),
                            ui.tags.td(r.store or ui.tags.code(r.root.name)),
                            ui.tags.td(_ms(r.duration_ms), class_="tx-num"),
                                                    ui.tags.td(
                                ui.span("error", class_="tx-badge-error") if r.n_errors else ui.span("ok", class_="tx-badge-ok")
                            ),
                            class_="tx-click" + (" tx-selected" if r.trace_id == cur else ""),
                            onclick=_click("trace", r.trace_id),
                        )
                    )
                return ui.div(
                    ui.tags.table(
                        ui.tags.thead(ui.tags.tr(
                            ui.tags.th("Started"), ui.tags.th("Store / span"),
                            ui.tags.th("Duration", class_="tx-num"), ui.tags.th("Status"),
                        )),
                        ui.tags.tbody(*body),
                        class_="tx-table",
                    ),
                    class_="tx-scroll",
                )


        with ui.card():

            @render.ui
            def trace_header():
                tid = current_trace()
                return ui.card_header(ui.span("Trace "), ui.tags.code(tid) if tid else "")

            @render.ui
            def trace_waterfall():
                tid = current_trace()
                if not tid:
                    return ui.p("Pick a trace.", class_="tx-muted")
                group = traces.by_trace(fetched()["spans"]).get(tid, [])
                rows = traces.waterfall(group, include_auto=input.auto_spans())
                sel = selected_span()
                body = []
                for w in rows:
                    s = w.span
                    body.append(
                        ui.tags.tr(
                            ui.tags.td(
                                ui.div(ui.tags.code(s.name), class_="tx-wf-name",
                                       style=f"padding-left:{w.depth * 1.1:.1f}rem", title=s.name)
                            ),
                            ui.tags.td(
                                ui.div(
                                    ui.div(class_="tx-bar" + (" tx-err" if s.status == "error" else ""),
                                           style=f"left:{w.offset_pct:.2f}%;width:{w.width_pct:.2f}%"),
                                    class_="tx-bar-track",
                                ),
                                style="width:55%",
                            ),
                            ui.tags.td(_ms(s.duration_ms), class_="tx-num"),
                            class_="tx-click" + (" tx-selected" if s.span_id == sel else ""),
                            onclick=_click("span", s.span_id),
                        )
                    )
                return ui.div(ui.tags.table(ui.tags.tbody(*body), class_="tx-table"), class_="tx-scroll")



    with ui.card():
        ui.card_header("Span details")

        @render.ui
        def span_detail():
            tid = current_trace()
            group = traces.by_trace(fetched()["spans"]).get(tid, []) if tid else []
            if not group:
                return ui.p("Pick a span in the trace.", class_="tx-muted")
            sel = selected_span()
            s = next((x for x in group if x.span_id == sel), None)
            if s is None:  # default: the database span, else the root
                s = next((x for x in group if x.name == DB_SPAN), None) or min(group, key=lambda x: x.start_ns)
            info = {
                "span": s.name,
                "duration": _ms(s.duration_ms),
                "status": {"unset": "unset (no error)"}.get(s.status, s.status)
                + (f": {s.status_message}" if s.status_message else ""),
                "scope": s.scope,
                **{k: v for k, v in s.attributes.items()},
                "service.name": s.resource.get("service.name", ""),
                "job.key": s.resource.get("job.key", ""),
            }
            parts = [
                ui.tags.table(
                    ui.tags.tbody(*[ui.tags.tr(ui.tags.td(k), ui.tags.td(str(v))) for k, v in info.items()]),
                    class_="tx-table tx-attrs",
                )
            ]
            for e in s.events:
                a = e["attributes"]
                parts.append(ui.h6(f"Event: {e['name']}", class_="mt-3"))
                if "exception.type" in a:
                    parts.append(ui.p(ui.tags.b(a["exception.type"]), ": ", a.get("exception.message", "")))
                if "exception.stacktrace" in a:
                    parts.append(ui.tags.pre(html.unescape(a["exception.stacktrace"]), class_="tx-stack"))
            return ui.div(*parts)
