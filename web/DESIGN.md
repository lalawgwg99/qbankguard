# Web version design record

- One job: paste/upload a question bank, get a severity-grouped report. The tool itself is the first screen.
- Design language: D6 editorial narrative (serif, left-aligned, type hierarchy) × L4 product-as-interface.
- Less-box rules applied: sections separated by whitespace and 1px rules only; the only box is the textarea (input). No cards, no centered hero, no pill buttons (2px radius), no purple gradient, no Inter.
- Mobile 390px: single 16px margin layer, content ≥84% width, touch targets ≥48px, body ≥14px, title ≥30px, one focal number (finding count, 56px).
- Desktop: full-width padding, two columns (sticky input / report), not a stretched phone column.
- Light + dark via prefers-color-scheme; severity colors are labels, never the only signal (text headings carry meaning).
- Privacy is the headline feature: scan runs locally, no upload, no tracking.
