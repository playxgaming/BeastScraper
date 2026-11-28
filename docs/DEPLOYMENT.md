# Publish BeastScraper: GitHub + Pages + Render

Author: Sarvesh Sehra · Copyright (c) 2026 Sarvesh Sehra.

Repository: [playxgaming/BeastScraper](https://github.com/playxgaming/BeastScraper)

Showcase: [playxgaming.github.io/BeastScraper](https://playxgaming.github.io/BeastScraper/)

The API's Render hostname is assigned by Render. Copy its actual Public URL instead of assuming the Blueprint service name is the final URL.

## 1. Publish a new GitHub repository (PowerShell)

These are first-publication commands. If this repository is already created and pushed, skip to step 2. Subsequent edits use `git add`, `git commit` and `git push`.

```powershell
Set-Location 'D:\projects\hackathon\beast-scraper'
gh auth status
# If needed: gh auth login --hostname github.com --git-protocol https --web

git init -b main
git add .
git status --short
git diff --cached --stat
# Confirm .env, .venv, data/, databases and .preview/ are excluded.
git commit -m "feat: publish BeastScraper v0.3.0 portfolio and deployment setup"
gh repo create playxgaming/BeastScraper --public --source . --remote origin --push --description "Self-hosted scraping and research API with product price history, papers, YouTube, MCP and a live API playground. By Sarvesh Sehra."
```

`playxgaming/beast-scraper` is a separate existing repository. The new project name above is **BeastScraper**, without a hyphen. Do not force-push to or overwrite the existing repository. If you use another owner/name, update README badge URLs and showcase links.

## 2. Enable GitHub Pages

In [Pages settings](https://github.com/playxgaming/BeastScraper/settings/pages), choose **Build and deployment → Source → GitHub Actions**.

Or run these as the repository owner:

```powershell
gh api --method POST repos/playxgaming/BeastScraper/pages -f build_type=workflow
gh workflow run pages.yml --repo playxgaming/BeastScraper --ref main
gh run list --repo playxgaming/BeastScraper --workflow pages.yml --limit 3
```

If Pages already exists, inspect `gh api repos/playxgaming/BeastScraper/pages`; use `--method PUT` rather than POST when changing an existing source to `workflow`.

Wait for **Deploy showcase to GitHub Pages** to succeed, then open [the showcase](https://playxgaming.github.io/BeastScraper/). The workflow uploads `docs-site/` as the artifact root. Relative `styles.css` and `app.js` paths work under the repository Pages URL. It deploys on changes to `docs-site/**` or its workflow on `main`, and supports manual runs.

## 3. Deploy the Render Blueprint

1. Sign into [Render Dashboard](https://dashboard.render.com/).
2. Choose **New → Blueprint**. Connect GitHub and grant access to `playxgaming/BeastScraper` if needed.
3. Select the repository, branch **main**, and repository-root Blueprint path **render.yaml**.
4. Review service `beast-scraper-api`. The included plan is **free**. Create/apply the Blueprint after reviewing any costs shown by Render.
5. Watch the Docker build. The root Dockerfile installs dependencies and matching Playwright Chromium with Linux libraries. Its command expands Render's `PORT` at runtime and binds `0.0.0.0`; leave it unchanged. Health check: `/health`.
6. Once live, copy the service's **Public URL**. It may include a suffix assigned by Render.
7. In **Environment**, retrieve the generated `API_KEY` privately. Never put it in GitHub, Pages source or a screenshot.
8. Set `CORS_ORIGINS=https://playxgaming.github.io` (no trailing slash or `/BeastScraper` path). Append other browser origins separated by commas if needed. Save/redeploy. The supplied `*` works initially; an explicit origin narrows browser access. CORS is not authentication.
9. Test `/health` and `/scrape` using step 4. Studio is at `/`; OpenAPI docs are at `/docs`.

Render runs the API container only. Docker Compose's SearXNG sidecar is local infrastructure. Set `SEARXNG_URL` only if you operate a reachable separate service; otherwise search falls back to `ddgs`. MCP is a separate local stdio process, not a `/mcp` endpoint on Render.

### Durable SQLite storage

Free instances use an ephemeral filesystem and cannot attach disks. Cache, knowledge, jobs and price history can disappear on restarts, redeploys or spin-down. For durable storage, opt into a paid disk-capable plan in `render.yaml`, adding a disk inside the same service, alongside `healthCheckPath` and `envVars`:

```yaml
    # Replace plan: free; do not add a second plan key.
    plan: starter
    disk:
      name: beast-scraper-data
      mountPath: /app/data
      sizeGB: 1
```

Check currently available plans and costs in Render before applying. Relative database paths resolve to `/app/data` because the Docker work directory is `/app`. Preserve those paths, keep a single service instance and back up SQLite data. Durable job records do not make in-flight tasks restart-resumable. Browser/PDF workloads may need more memory than the free instance provides.

## 4. Verify the public API (PowerShell)

Replace the URL with the Public URL from Render. The password prompt avoids putting the literal key in shell history:

```powershell
$apiBase = 'https://YOUR-ACTUAL-SERVICE.onrender.com'
Invoke-RestMethod "$apiBase/health"

$beastKey = Read-Host 'Render API_KEY' -AsSecureString
$beastCredential = [System.Net.NetworkCredential]::new('', $beastKey)
$beastHeaders = @{ 'X-API-Key' = $beastCredential.Password }
$scrapeBody = @{ url = 'https://example.com'; format = 'markdown' } | ConvertTo-Json
Invoke-RestMethod "$apiBase/scrape" -Method Post -Headers $beastHeaders -ContentType 'application/json' -Body $scrapeBody

Remove-Variable beastKey, beastCredential, beastHeaders
```

Open the [Pages playground](https://playxgaming.github.io/BeastScraper/), paste the service origin and send **Health** first. Paste `API_KEY` into its password field before testing **Scrape**, **Price research**, **Paper search** and **Deep research**. Examples use modest request sizes; price tracking and research auto-indexing are disabled in the presets.

Keys authorize administrative operations too. Keep your owner key private. Visitors can test APIs they operate or are authorized to use; the public page does not need a shared demo key. It saves only the URL and redacts keys in exported curl commands.

## 5. Local checks

```powershell
.\.venv\Scripts\python.exe -m pytest -v
node --check docs-site/app.js
.\.venv\Scripts\python.exe -m pip wheel --no-deps --wheel-dir .preview/wheels .
```

If Windows denies access to its default pytest temp directory, use a **fresh** repo-local path, for example `--basetemp=.preview/pytest-check-1`. Use a new name each run; pytest owns and cleans its base directory.

With Docker installed and its daemon running:

```powershell
docker build -t beast-scraper:0.3.0 .
docker run --rm -p 8000:8000 -e PORT=8000 -e API_KEY=local-test-key beast-scraper:0.3.0
# In another terminal:
Invoke-RestMethod http://localhost:8000/health
```

Check Studio `/` too. Python tests do not substitute for a Linux Docker build; inspect the first Render build and runtime logs.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Pages workflow fails before upload | Source must be GitHub Actions. Check `pages: write`, `id-token: write`, the `github-pages` environment and repository policy. |
| Missing CSS/JS | Publish `docs-site/` as artifact root. It uses relative asset paths. |
| Render cannot find Dockerfile | Root directory is the repository root; Blueprint uses `./Dockerfile` and Docker context `.`. |
| Port or health failure | Preserve shell-expanded `${PORT:-8000}`, `0.0.0.0` and `/health`. Check startup logs. |
| HTTP 401 | Supply current `API_KEY` in `X-API-Key`. Health is public. |
| Fetch/CORS error | Check HTTPS, copied URL, service readiness and `CORS_ORIGINS=https://playxgaming.github.io`. A sleeping service can take time to wake. |
| HTTP 422 | Inspect validation response. Product/paper research use GET `query`; deep research uses POST `topic`. |
| Lost history | Free storage is ephemeral; configure the paid disk at `/app/data`. |
| Upstream errors | Providers can throttle or block cloud IPs. Health does not verify every upstream service. |

Official references: [Render Blueprint specification](https://render.com/docs/blueprint-spec), [free instances](https://render.com/docs/free), [disks](https://render.com/docs/disks), [Pages custom workflows](https://docs.github.com/en/pages/getting-started-with-github-pages/using-custom-workflows-with-github-pages).

The full [LICENSE](../LICENSE) applies. This author's public showcase does not grant third parties permission to redistribute or operate a public multi-tenant service.
