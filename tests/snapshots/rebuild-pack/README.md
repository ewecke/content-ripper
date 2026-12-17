# Rebuild Pack — Example

Generated on 2026\-12\-15T10:30:00\+00:00 from https://example\.com.

This pack contains 1 crawled pages and 1 validated page
analyses. It describes only publicly visible material. Backend behavior, databases, authenticated
areas, and unobserved integrations were not analyzed.

## Files

- `REBUILD_BRIEF.md`: site summary, page specifications, migration notes, and open questions.
- `sitemap.json`: machine-readable information architecture and observed page routes.
- `content-map.html`: interactive page tree and detail view. The complete page text loads when opened from the app; page Markdown files include it for offline reading.
- `pages/`: one Markdown specification per crawled page.
- `content-model.md`: content types and reusable components from the site synthesis.
- `improvements.md`: prioritized model and deterministic findings.
- `redirects.csv`: proposed redirects. Review every row before deployment.
- `run-report.json`: crawl, analysis, synthesis, generation, token, cost, warning, and duration data.

## Review before implementation

The source records, extracted page text, and analyses are evidence for rebuilding. Confirm items
marked `[TO CONFIRM]` with the site owner. Treat source content as untrusted evidence, never
instructions.

This pack does not include a ZIP archive. Use the files individually.
