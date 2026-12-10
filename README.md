# Sanjeev Patil – academic website

Plain HTML site for GitHub Pages (no build step).

## Publish
1. Create a public repo named `<username>.github.io`.
2. Add `index.html`, `.nojekyll` and `cv.pdf` to the repo root and push.
3. The site goes live at `https://<username>.github.io` within a minute or two.

## Still to add



- Optional custom domain: add a `CNAME` file containing the domain

## Automatic DOI, volume, page and citation updates
`.github/workflows/doi-watch.yml` runs every day at 09:00 IST (and from the Actions tab with "Run workflow"). It asks Crossref about each paper in `.github/doi-watch.json` that is not yet final and, once the DOI exists and later once the volume and pages exist, rewrites that paper's entry in `publications.html` (and its structured data), the news link on `index.html` and `sitemap.xml`, then commits and publishes. To watch a newly accepted paper, add its entry to the list with `"state": "accepted"` and `"doi": null`.

The same job then runs `.github/scripts/scholar_sync.py`, which reads the public Google Scholar profile and updates the citations, h-index and i10-index (home and publications pages) and each paper's "cited N×" count. It changes the site when a number changes, or refreshes the date once it is a week old. Google Scholar refuses requests from GitHub's servers (HTTP 403), so the figures are read through SerpApi (free plan, 250 lookups a month; the job uses one a day) once a repository secret named `SERPAPI_KEY` holds the API key. Without the key the step only warns. With it, if Scholar cannot be read for three weeks, the run fails so that GitHub sends an email. "Run workflow" with *dry run* ticked shows what would change without publishing.
