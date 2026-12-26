## graphify

This project has a knowledge graph at graphify-out/ with god nodes, community structure, and cross-file relationships.

When the user types `/graphify`, use the installed graphify skill or instructions before doing anything else.

Rules:
- When graphify-out/graph.json exists, use the graph before your first grep, search or source-file read for a codebase question, and put this rule in every subagent prompt that explores code. For a precise structural lookup, run a terse `file:line` command — `graphify def NAME`, `graphify callers NAME` / `graphify callees NAME` (add `--depth 3` for callers of callers), `graphify chain FROM TO`, `graphify importers FILE`, `graphify tests NAME`, or `graphify outline FILE`; `callers` already cross-checks with rg, so do not grep again to confirm. Use `graphify query "<question>"` for a broad question about how a feature spans files. Read raw files only for the lines these commands point to. Use `graphify path "<A>" "<B>"` for relationships and `graphify explain "<concept>"` for focused concepts. When the answer is under a Markdown heading, `graphify section "<heading>"` prints that section's text, so the .md need not be opened. These return a scoped subgraph, usually much smaller than GRAPH_REPORT.md or raw grep output.
- Dirty graphify-out/ files are expected after hooks or incremental updates; dirty graph files are not a reason to skip graphify. Only skip graphify if the task is about stale or incorrect graph output, or the user explicitly says not to use it.
- If graphify-out/wiki/index.md exists, use it for broad navigation instead of raw source browsing.
- Read graphify-out/GRAPH_REPORT.md only for broad architecture review or when query/path/explain do not surface enough context.
- After modifying code, run `graphify update .` to keep the graph current (AST-only, no API cost).
- A committed graphify-out/graph.json is rewritten whole on every build, so a large diff to it in a pull request is expected. Do not flag it as churn or suggest skipping the graph rebuild or its hooks.

# graphify
- **graphify** — use the installed graphify skill for any input to knowledge graph. Trigger: `/graphify`
When the user types `/graphify`, use the installed graphify skill or instructions before doing anything else.

## Documentation

Feature documentation lives in `docs/` and is the source of truth for how a feature works. The site has four sections, all in `mkdocs.yml` navigation:

- Quick starts at `docs/index.md` and `docs/quickstart/`;
- Learn concepts in `docs/learn/` and `docs/auto-book.md`;
- task guides in `docs/guides/`;
- hand-written reference entries in `docs/reference/`.

Rules:
- Whenever you change a feature's behaviour, API calls, data model, configuration, error handling, or known pitfalls, update the matching document in `docs/` in the same change.
- Before finishing a task, check whether any document in `docs/` describes the changed logic and update it; never leave documentation contradicting the code.
- A fact lives in one home. Configuration environment variables live in `docs/reference/configuration.md`, console entry points in `docs/reference/cli.md`, Telegram commands in `docs/reference/telegram.md`, tables in `docs/reference/data-model.md`, and domain terms in `docs/reference/glossary.md` (`GLOSSARY.md` is a pointer). Other pages link to those entries instead of repeating them.
- When adding a documented feature, add or extend its page in `docs/`, place it in `mkdocs.yml` navigation, and link it from `README.md` when it is a top-level entry point.
- When adding or renaming a domain term, update `docs/reference/glossary.md` and every document that uses the term.
- After changing docs, run `uv run python scripts/check_docs.py` and `uv run --group docs mkdocs build --strict`. If you add or rename a page or heading, update the URL list with `uv run python scripts/check_docs.py --update-urls` and add a redirect to `docs/_redirects.txt` for any removed URL.
- After modifying code, run `graphify update .` to keep the graph current.
