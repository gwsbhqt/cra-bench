# Build and host a Cra-Bench results site

After a batch finishes and its `runs_verified.jsonl` is ready, build the site on macOS or Linux:

```bash
cra-bench build-site --run runs/baseline_v1_88x10_regrade_v3 --out-dir site --overwrite
```

`--run` also accepts a published archive directory such as `results/core_v1`. A bare ID must match exactly one directory under `runs/` or `results/`. If you omit `--run`, the builder uses `results/index.json` when available. `--overwrite` replaces the previous site only after the new one passes all checks.

## Add another run

Once the full v2 run has finished and been reviewed, add it from a published archive with an unprotected ID (for example, `apex-release-v2`). Do not point the builder at the protected `full_v2_118x10` working batch; use an approved archive for that run instead.

```bash
cra-bench build-site \
  --run runs/baseline_v1_88x10_regrade_v3 \
  --run results/apex-release-v2 \
  --label '1=Regraded baseline' --version 1=v1 \
  --label '2=Apex-30 release' --version 2=v2 \
  --timestamp 2=2026-12-30T12:00:00Z --git-sha 2=12ab34cd \
  --out-dir site --overwrite
```

Replace the sample timestamp and SHA with the run's actual UTC timestamp and commit. Each `N=` refers to the position of `--run` on the command line, before the site sorts runs chronologically. A display version does not change which suite the builder detects. History shows both full-suite changes and like-for-like comparisons on tasks shared by each leaderboard.

## Public build or local preview

- **Public (default):** refuses an open P0 circuit breaker or blocking judge verdicts (`DISPUTED`, `BAD_TASK`, `JUDGE_ERROR`).
- **Preview (`--preview`):** allows inspecting those runs and adds a `noindex` robots directive. This does not restrict access; keep preview builds local or behind authentication.
- **Both:** verify input integrity and run the streaming `scripts/check-sanitize.py` gate over the staged site. A finding, skipped file, or scan error stops publication. Add local terms with `--extra-deny-file PATH` (one term per line; blank lines and `#` comments are ignored).

Serve the output over HTTP so the browser can fetch its JSON:

```bash
python3 -m http.server 8080 --directory site
```

Open <http://localhost:8080>. Add `--bind 127.0.0.1` to keep the server off the local network.

## Deploy the public build

Publish the contents of `site/` as the host's document root. Keep the relative paths and do not upload the input batches or archives. The generated directory is ignored by Git; upload it as a build artifact rather than committing it to your source branch.

| Host | Deployment |
| --- | --- |
| GitHub Pages | Choose GitHub Actions as the Pages source. Build `site/` in the workflow, upload it with `actions/upload-pages-artifact`, and deploy it with `actions/deploy-pages`. Keep the generated `.nojekyll` in the site root. |
| Cloudflare Pages | Create a Direct Upload project and upload `site/`, or use `wrangler pages deploy site --project-name YOUR_PROJECT`. |
| Netlify | Drag `site/` into Netlify Drop, or run `netlify deploy --prod --dir site` from a linked project. |

## What the site contains

- `data/manifest.json`: run metadata, history summaries, and relative paths to each run's data.
- `data/runs/<slug>/bundle.json`: leaderboards, breakdowns, diagnostics, Pareto points, and the task-by-contender matrix.
- `data/runs/<slug>/tasks/<task_id>.json`: compact, sanitized per-task trial details and selected grading evidence, fetched on demand.

The output contains only static assets and the public data projection. It does not copy raw LLM transcripts, raw grading traces, private reasoning, or blind bundles. The builder redacts sensitive strings, then independently scans every staged output file with `scripts/check-sanitize.py` before replacing the destination. Input files are not modified.
