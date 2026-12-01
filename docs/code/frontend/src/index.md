# `frontend/src/index.css`

**Source:** [index.css](../../../../frontend/src/index.css)
**In one sentence:** loads Tailwind CSS and adds a few readable default styles for scraped job-description HTML.

## What it does

`@import "tailwindcss"` brings in Tailwind's utility classes, which every component uses for layout
and colour. The rest defines a `.prose-job` class: spacing for paragraphs, lists, tables, quotes and
code blocks; bullets and numbering for `ul`/`ol`; bold headings; blue underlined links; thin borders on
table cells. Tailwind resets those browser defaults, so without this class a job description would
render as one unstyled block. It avoids needing Tailwind's separate typography plugin.

## Where it fits

- Imported once by [main.tsx](main.md).
- `.prose-job` is applied to the sanitised description in [JobDetail](pages/JobDetail.md).
