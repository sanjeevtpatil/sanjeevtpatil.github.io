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
