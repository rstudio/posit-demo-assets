# Trace explorer for Posit Connect

Displays the OpenTelemetry traces that Posit Connect keeps for one content item, read from the
[Get content traces API](https://docs.posit.co/connect/api/#get-/v1/content/-guid-/traces): recent traces, a span
waterfall, span attributes and exceptions, and database latency and errors by store for
[`shiny-otel-bakery`](../shiny-otel-bakery/).

## Set up

1. Deploy `shiny-otel-bakery`, turn on its **Traces** setting, and use the app to make some traces.
2. Deploy this app. Leave Traces off for it.

   ```bash
   uv run rsconnect deploy manifest manifest.json
   ```

3. In this app's settings on Connect, open the **Runtime** tab and add a **Connect Visitor API Key** integration.
   If the server has none, an administrator needs to create one.
4. On the **Vars** tab, set `TRACES_CONTENT_GUID` to the bakery app's GUID. The app doesn't start without it.

A viewer without access to those traces gets a notice instead.

Each viewer sees traces with their own permissions, not the app owner's. They must sign in, so don't set access to
**Anyone - no login required**. Reading a content item's traces takes Reviewer or higher access to it (or an
administrator's permission to view app settings); the integration's maximum role also limits what the app can do.

## Run locally

Set `CONNECT_SERVER`, `CONNECT_API_KEY` and `TRACES_CONTENT_GUID`, then run the app. It reads traces with your key.

```bash
uv run shiny run app.py
```

## Update the manifest

```bash
uv export --no-hashes -o requirements.txt
uvx --from rsconnect-python rsconnect write-manifest shiny --overwrite --override-python-version 3.14.11 --exclude pyproject.toml --exclude uv.lock .
```
