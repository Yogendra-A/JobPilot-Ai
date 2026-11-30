# Freehire integration

## Authentication options

JobPilot uses hosted Streamable HTTP at `https://freehire.me/api/v1/mcp` with its own OAuth public-client registration. The Python MCP SDK performs discovery, dynamic registration, authorization code exchange with PKCE, state validation, and refresh. A browser is needed for initial approval and later reauthorization if the grant expires or is revoked. The independent live probe verified Freehire's 401 challenge, metadata, client registration and authorization URL. Standalone account consent and authenticated searches have succeeded. See [PROGRESS.md](PROGRESS.md). [Freehire hosted setup](https://freehire.me/mcp) · [Python SDK OAuth documentation](https://py.sdk.modelcontextprotocol.io/client/oauth-clients/)

Freehire also publishes a local Node MCP server that uses a separately generated personal API key. It has different search, profile and detail tool names, uses the API agent endpoint for full-description search, and forwards vacancy checks to hosted MCP. Hosted OAuth keeps the hosted tool contract and avoids a Node dependency. Freehire's source documents full-access keys for forwarded hosted calls. The existing optional `FREEHIRE_TOKEN` Bearer override is reserved for a separately issued key and its coverage across all four required hosted tools remains unverified in JobPilot. Leave it blank for OAuth. [Official local MCP server](https://github.com/strelov1/freehire-mcp#local-server-authentication) · [Hosted forwarding implementation](https://github.com/strelov1/freehire-mcp/blob/main/src/client.ts)

Public REST search remains an explicitly enabled fallback. The legacy direct probe is available as `python -m backend.scripts.freehire_rest_probe`. Set `FREEHIRE_ALLOW_REST_FALLBACK=true` in the project environment to allow diagnostic search fallback on a classified MCP authentication or availability error. Each result has a transport source and preserves the catalog source separately. The fallback report also includes the MCP failure. REST does not verify MCP vacancy status. [Freehire API reference](https://freehire.me/docs/api)

## Approve JobPilot

1. From the project, run `.\.venv\Scripts\python.exe -m backend.scripts.freehire_diagnostics --login`.
2. Sign in to Freehire if prompted and approve **JobPilot AI**. Use the terminal's authorization URL if your browser did not open.
3. Wait for the browser to return to `http://127.0.0.1:8765/callback` and for the terminal to confirm tool discovery. The default callback port can be set with `FREEHIRE_CALLBACK_PORT` before initial registration.
4. In a later process, run `.\.venv\Scripts\python.exe -m backend.scripts.freehire_diagnostics --search`. The default uses MCP only. The combined `--login --search` command also forces MCP only.

The grant and client registration are encrypted by Windows DPAPI for the current user and persisted atomically in ignored `data/freehire-auth/oauth.dpapi`. The backend uses the stored expiry and discovers the token endpoint on restart to compensate for SDK 1.30's initialization behavior. Refresh requires a refresh token issued by Freehire. If refresh is unavailable or rejected, run `--login` again. If changing the callback port or resetting a stale registration, remove the local grant file yourself before rerunning login. Revoke the authorization from Freehire's connected devices when retiring the integration. Run a single search process with a given grant at a time to avoid concurrent refresh rotation across processes.

## Tools and search contract

The diagnostic discovers the tool schemas from the application connection. It expects `get_profile`, `search_jobs`, `get_job`, and `check_jobs_open`, and uses the returned input and output schemas where available. Standalone discovery confirmed these tools and their schemas. Profile reads stay in memory and are omitted from the diagnostic report.

- Posting window defaults to three days. Allowed windows are 3, 7, 14 and 30 days. Reports use the source posting date, which a source may refresh.
- Search supports the hosted top-level input fields `seniority`, `employment_type`, `limit`, `offset`, `cities`, `countries` and `work_mode` subject to live schema validation. Remote India and Bengaluru/Chennai should be separate calls because geography is a union. The default diagnostic searches all India by title without a seniority filter to exercise the connection.
- Pagination uses an offset and advances by the raw page length, before duplicate slugs are removed. Exact totals and short pages stop pagination. Lower-bound totals are kept as lower bounds. The diagnostic caps each search at two pages with a limit of 30.
- Tool calls start at most twice per second per search session. Full detail requests default to two concurrent calls, share successful results by slug within the session, and avoid duplicate in-flight downloads. Vacancy checks accept up to 50 distinct slugs. Timeouts default to 20 seconds per attempt with two retries for transient conditions. HTTP 429 honors numeric `Retry-After` when it fits the timeout budget and otherwise reports throttling. The official REST reference documents an additional IP limit of two paginated requests per second and a shared plan-dependent request budget. See the progress log for measured standalone runs. [Freehire rate limits](https://freehire.me/docs/api#api-plans)

Catalog tags may conflict with descriptions. Exact experience, graduation year, CGPA and paid internship requirements need description-level review. The diagnostic saves one complete description under ignored `data/jobs/`. The report prints a short summary and vacancy status.

## Storage

Configuration and artifacts stay in the project on E:. Setup restores session-level pip, npm, uv, Hugging Face, and temporary-directory paths. No global packages or system-wide variables are needed. Windows manages the DPAPI master key and the browser manages its usual profile, session and history storage separately. Keep the grant, optional `.env` key, and diagnostic payloads out of Git.

## Persistent ingestion

Run the `job_catalog ingest` subcommand to persist hosted MCP results. It validates every request against the discovered schema, groups role search terms into sets of at most five OR alternatives, queries city and Remote India scopes separately, and stores per-query totals and lower-bound flags. The live schema advertises intern and junior. There is no separate entry-level value. Detail requests use bounded concurrency, and vacancy checks use batches of up to 50 slugs. Persistent ingestion uses MCP only. The Phase 1 diagnostic retains its separately configured REST fallback.

The catalog preserves discovery dates and observed closure, repost and ghost signals. Company websites are unavailable in the current hosted search/detail schemas. Read [database design](DATABASE.md) for storage layout and run accounting.


## Finalization

See docs/FINAL_AUDIT.md for measured coverage and release limitations. Use Start-JobPilot.cmd for managed local startup and docs/BACKUP_RESTORE.md for verified database snapshots.
