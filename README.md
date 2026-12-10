# Sanjeev Patil – academic website

Plain HTML site for GitHub Pages (no build step).

## Publish
1. Create a public repo named `<username>.github.io`.
2. Add `index.html`, `.nojekyll` and `cv.pdf` to the repo root and push.
3. The site goes live at `https://<username>.github.io` within a minute or two.

## Still to add



- Optional custom domain: add a `CNAME` file containing the domain

## Automatic DOI, volume and page updates
`.github/workflows/doi-watch.yml` runs every day at 09:00 IST (and from the Actions tab with "Run workflow"). It asks Crossref about each paper in `.github/doi-watch.json` that is not yet final and, once the DOI exists and later once the volume and pages exist, rewrites that paper's entry in `publications.html` (and its structured data), the news link on `index.html` and `sitemap.xml`, then commits and publishes. To watch a newly accepted paper, add its entry to the list with `"state": "accepted"` and `"doi": null`.

Google Scholar figures (citations, h-index, i10-index, per-paper "cited N×") are updated by hand, because Scholar refuses requests from GitHub's servers. `.github/scripts/scholar_sync.py --page profile.html` applies them from a saved copy of the profile page. "Run workflow" with *dry run* ticked shows what the DOI check would change without publishing.
