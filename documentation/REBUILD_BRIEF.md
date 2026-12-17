# Rebuild Brief template

The canonical generator template is [`templates/REBUILD_BRIEF.md.j2`](../templates/REBUILD_BRIEF.md.j2).
It renders sections 0 through 12 from validated page records and site synthesis. Page-specific
Markdown files contain the extracted text in readable paragraphs and retain a fenced source record
for the remaining fields. Unresolved Jinja placeholders are rejected before output is written.

The Stage 6 output is generated as `REBUILD_BRIEF.md` in each run's `output/` directory.
