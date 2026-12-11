# Optional native Exa and Perplexity search

These DeepSeek Harness `0.2.2-rc.1` providers use the installed `ctx.web` and `web_search`. Both npm archives and MIT notices remain original. Exa is unchanged. For Perplexity, installation requires GNU `patch` and applies a pinned GXDE correction to the extracted response mapper, not to the Host, its dependencies or the user's profile.

For a single Perplexity query, `[n]` names the provider's nth citation URL, not its nth search result. Titles, snippets and dates come only from a matching URL. Empty metadata leaves URL-only links. Repeated citations keep their positions. If a numbered slot cannot safely be shown, the result is an explicit error, not a link to a different source. A nonblank answer with no usable source is not presented as a successful web card. No citation link is fetched by the mapper.

F094 preserves the answer's original Markdown while validating prose citations outside matched backtick spans, backtick/tilde fences and indented code. Standard fence indentation, explicit blockquotes and space-padded nested lists are supported. Unmatched inline ticks remain prose; unclosed fences end with their container. This is a focused code-boundary scanner, not a full Markdown renderer.

Both provider archives are published by DeepSeek, Copyright (c) 2026 DeepSeek, under MIT. The complete original notices are also provided in `exa/LICENSE` and `perplexity/LICENSE`. The installer reuses the deployment Host’s compatible dependencies; it does not force older peers or install an MCP alias.

Build once with Python 3.12+ (`pack` retrieves only the pinned public npm releases; `--archives DIR` uses verified local tarballs):

```sh
python3 release.py pack vendor-search.tar.gz
```

Extract that archive into a new directory and run the following from its `vendor-search/` directory. Use a trusted, complete installation and a new add-on directory outside it. Keep both paths stable: the add-on links only the required managed Host dependencies and the registration files name the installed adapter entries.

```sh
python3 release.py install "$HOST" "$ADDON"
"$HOST/node_modules/node/bin/node" "$HOST/scripts/start-host.mjs" --patch "$ADDON/both.patch.json"
```

Pass `exa.patch.json` or `perplexity.patch.json` instead to register only one provider. The stock provider reads its own `EXA_API_KEY` or `PERPLEXITY_API_KEY` from the launch environment; never put a key in a distributable patch or receipt. Select `exa` or `perplexity` through authenticated DSH `settings/update` on namespace `web`, field `searchProvider`, with the current `expectedRevision` from `settings/describe`. The registration overlay does not override this field. Omitting the overlay on restart removes these registrations, not the user's saved selection. Select an available provider through settings if necessary. The stock Web search switch is for DeepSeek; this package does not change the UI.

Server verification (Linux, `bwrap`, independent network/mount/PID namespaces, same installed Host). Each run requires a new evidence directory:

```sh
sh run.sh "$HOST" "$NEW_EVIDENCE" all
```

Replace `all` with `F093`, `F094` or `F095` for one row. Inputs include synthetic Exa and Perplexity HTTP responses, separate credentials and a third unselected receiver. Native error codes and source/answer projections are observed without translating them. Selecting a provider is not a grant to use another after an error, and this adapter kit does not provide a paid fallback chain or a per-session search budget.

The replay records the Node exit (`F094.node.exit` for F094), the validated stage exit (`F094.exit`) and the overall exit (`run.exit`). A stage passes only after Host shutdown, receiver drain and verification of its complete result file. A missing or partially written result is a failure, even if the Host exited zero.

To check the exit contract, pass a known-good F094 fixture file and a private copy with only the first expected source order reversed (not the provider response). `python3 check-exit.py "$HOST" "$NEW_PRIVATE_OUTPUT" "$POSITIVE_FIXTURE" "$WRONG_ORDER_FIXTURE"` passes only if the positive run succeeds and the unchanged verifier rejects the negative run at all exit boundaries.

### Follow the sources on the installed search card

On Linux, give the isolated replay the directory containing a Playwright-compatible Chromium `chrome` executable and its resources. Use the verified adapter tarballs included in the kit. From `vendor-search/`, run

```sh
sh run.sh "$HOST" "$NEW_EVIDENCE" cited-sources "$PWD/tarballs" "$CHROMIUM_DIR"
```

The stock DSH client opens two source links for Exa and two for Perplexity. The providers list the same two local documents in different orders. The test checks the card title and excerpt, the URL including its query and fragment, the received GET, the HTTP response bytes, and the visible text at the destination. The Perplexity response supplies metadata in reverse citation order. `cited-sources.json` records the four visits and the number of visits before each pair of clicks. `cited-sources.node.exit`, `cited-sources.exit` and `run.exit` record the process, receipt-check and outer exits.

The Linux server runner supplies the browser's isolation. It starts headless Chromium with a disposable profile inside the existing unprivileged bubblewrap namespace. The browser uses that outer sandbox with its nested Chromium sandbox disabled. The two source documents live on a separate loopback address from the authenticated Host.
