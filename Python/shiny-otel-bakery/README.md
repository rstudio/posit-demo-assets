# OpenTelemetry traces with Shiny for Python

A bakery order dashboard (generated data) that emits OpenTelemetry traces on Posit Connect. View them with
[`shiny-otel-trace-explorer`](../shiny-otel-trace-explorer/).

The app has no tracing setup. Shiny emits spans for sessions, reactive updates and outputs, and the app adds one
custom span, `db.query_orders`, with a simulated database latency and error rate that you control in the sidebar.

## Requirements

The Connect server needs content tracing turned on (Connect 2026.02.0 or later):

```ini
[OpenTelemetry]
Enabled = true
```

If you deployed the app before turning this on, deploy it again. Until then its log shows
`OTel: baseline ... not yet provisioned; skipping` and no traces are collected.

## Run locally

Prints spans to the console:

```bash
OTEL_SERVICE_NAME=bakery-orders uv run opentelemetry-instrument --traces_exporter console shiny run app.py
```

## Deploy

```bash
uv run rsconnect deploy manifest manifest.json
```

Then turn on **Settings > Monitoring > Traces** for the content. Do not set
`OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`, or Connect sends the traces elsewhere and keeps no copy.

## Update the manifest

`requirements.txt` must not contain `opentelemetry-sdk`. If the bundle ships it, Connect does not inject its own SDK.

```bash
uv export --no-dev --no-hashes -o requirements.txt
uvx --from rsconnect-python rsconnect write-manifest shiny --overwrite --override-python-version 3.14.11 --exclude pyproject.toml --exclude uv.lock .
```
