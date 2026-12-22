# Bakery order dashboard: a small Shiny app that emits OpenTelemetry traces.
#
# All data is generated (fictional). On Posit Connect, tracing is configured by
# Connect itself (enable "Traces" on the content's Monitoring tab). Deploy with plain
# `shiny` (requirements.txt): if the bundle ships opentelemetry-sdk, Connect doesn't
# inject its own SDK. Locally (needs the dev group, `uv sync`), run:
#
#     OTEL_SERVICE_NAME=bakery-orders opentelemetry-instrument shiny run app.py

import random
import time

from opentelemetry import trace
from shiny import reactive
from shiny.express import input, render, ui

tracer = trace.get_tracer("bakery-orders")

PRODUCTS = ["Everything", "Sesame", "Poppy", "Plain", "Onion", "Cinnamon raisin"]
STORES = ["Park Slope", "Williamsburg", "DUMBO", "Astoria"]

ui.page_opts(title="Bakery orders", fillable=False)

with ui.sidebar():
    ui.input_select("store", "Store", STORES)
    ui.input_slider("n", "Orders to load", 10, 500, 100, step=10)
    ui.input_slider("latency", "Simulated database latency (ms)", 0, 1500, 200, step=50)
    ui.input_slider("error_rate", "Simulated error rate (%)", 0, 50, 0, step=5)
    ui.input_action_button("refresh", "Refresh orders", class_="btn-primary")


@reactive.calc
def orders():
    input.refresh()
    with tracer.start_as_current_span("db.query_orders") as span:
        span.set_attribute("bakery.store", input.store())
        span.set_attribute("bakery.order_count", input.n())
        time.sleep(input.latency() / 1000 * random.uniform(0.6, 1.4))
        if random.random() * 100 < input.error_rate():
            raise RuntimeError("Simulated database timeout")
        rng = random.Random(f"{input.store()}-{input.refresh()}")
        return [
            {
                "order": 1000 + i,
                "product": rng.choice(PRODUCTS),
                "dozens": rng.randint(1, 6),
                "minutes_to_ready": rng.randint(2, 25),
            }
            for i in range(input.n())
        ]


with ui.layout_columns():
    with ui.value_box():
        "Orders"

        @render.text
        def total_orders():
            return f"{len(orders()):,}"

    with ui.value_box():
        "Dozens"

        @render.text
        def total_dozens():
            return f"{sum(o['dozens'] for o in orders()):,}"

    with ui.value_box():
        "Avg. minutes to ready"

        @render.text
        def avg_ready():
            rows = orders()
            return f"{sum(o['minutes_to_ready'] for o in rows) / len(rows):.1f}"


with ui.card():
    ui.card_header("Orders by product")

    @render.ui
    def by_product():
        counts: dict[str, int] = {}
        for o in orders():
            counts[o["product"]] = counts.get(o["product"], 0) + o["dozens"]
        rows = sorted(counts.items(), key=lambda kv: -kv[1])
        return ui.tags.table(
            ui.tags.thead(ui.tags.tr(ui.tags.th("Product"), ui.tags.th("Dozens"))),
            ui.tags.tbody(*[ui.tags.tr(ui.tags.td(p), ui.tags.td(d)) for p, d in rows]),
            class_="table table-sm",
        )
