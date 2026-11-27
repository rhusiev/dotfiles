# Vercel Web Interface Guidelines, pinned copy

Source: https://github.com/vercel-labs/web-interface-guidelines at commit
434b7f91364665f2f733b310ec54809bf8f37937 (2026-10-05), fetched 26 Nov 2026. MIT license: `LICENSE`.
`AGENTS.md` and `README.md` are unmodified upstream files; `SHA256SUMS` holds their digests.
Update only by fetching a newer commit whole and reviewing the diff against `../../design.md`.

`../../design.md` decides where this checklist and my preferences differ:

- "Inline help first; tooltips last resort": essential facts stay visible; optional explanation goes in "?" hints with the behavior `design.md` defines
- Curly quotes, shadows, borders, radii and APCA versus WCAG 2: the product's design language decides; lines and outlines only sparingly
- Optimistic UI: only where a failure cannot leave a wrong figure on screen; data truth comes first
- React, hydration and Next.js items: only for products built with them
