# PMS Nexus: brand kit (from aunexus.in)

Taken from https://aunexus.in on 10 Dec 2026 (site CSS variables + logo file).

## Logo
| File | Note |
|---|---|
| `au-nexus-logo-source.png` | 2172×724 PNG: purple "AU" mark + dark-plum "nexus" wordmark |
| `au-nexus-logo-website.svg` | The website's SVG. ⚠ It only **wraps the PNG** (not a true vector), so it goes blurry at big sizes and is 630 KB |

**To do:** get a real vector SVG of the logo from the designer, plus an **AU mark only** (square, no text) for favicons and app icons. Until then, we crop the mark from the PNG.

## Website colours (aunexus.in `:root`)
| Name | Hex | Where it's used on the site |
|---|---|---|
| Purple | `#6539cd` | Logo mark, accents |
| Lavender | `#a496f2` | Logo mark (light half) |
| Cyan | `#38e8f5` | **Main buttons** ("Explore PMS Nexus", "Register your hotel") |
| Ink | `#0c0f0f` | Text, headings |
| Paper | `#f6f8f7` | Page background |
| Muted | `#626969` | Secondary text |
| Green | `#153d31` | Dark sections |
| Coral / Pink / Yellow / Lime | `#f28159` / `#ea7ca4` / `#f4d568` / `#b0eb67` | Illustrations and cards |

Logo wordmark (sampled from the image): dark plum, about `#2b1a40`.

Fonts on the site: **Arial Black** (900) for headings, **Arial** for body. Buttons have a 7 px radius.

## PMS Nexus app palette (for Kamra `frontend/src/index.css`)

Primary = **AU purple**, built as a full 50–950 scale. Cyan stays an **accent** for big call-to-action buttons only, because cyan with white text is hard to read.

```css
@theme {
  /* PMS Nexus brand: AU purple */
  --color-brand-50:  #f4f0fe;
  --color-brand-100: #eae2fc;
  --color-brand-200: #d6c9f8;
  --color-brand-300: #bcaaeb;
  --color-brand-400: #a496f2;  /* lavender */
  --color-brand-500: #7d55e0;
  --color-brand-600: #6539cd;  /* AU purple: buttons, links */
  --color-brand-700: #5229ad;  /* hover, text accents */
  --color-brand-800: #43228c;
  --color-brand-900: #2b1a40;  /* wordmark plum */
  --color-brand-950: #1b1029;

  /* Accent: AU cyan (CTA buttons on booking page / marketing) */
  --color-accent-400: #38e8f5;
  --color-accent-500: #14c9d8;

  /* Neutrals tuned to aunexus.in paper/ink */
  --color-zinc-50:  #f6f8f7;   /* paper */
  --color-zinc-950: #0c0f0f;   /* ink */
}

.dark {
  --color-brand-50:  #1e1533;
  --color-brand-100: #2a1d4a;
  --color-brand-200: #3a2866;
  --color-brand-300: #4f3891;
  --color-brand-400: #7254d6;
  --color-brand-500: #8b6ff0;
  --color-brand-600: #9a80f5;
  --color-brand-700: #b7a3fa;
  --color-brand-800: #d4c8fc;
  --color-brand-900: #ece6ff;
}
```

Hardcoded Kamra colours to map (Login, UpdatePassword, hooks.py, mcp_oauth.py, property.json, accents.ts):
| Kamra | PMS Nexus |
|---|---|
| `#1E7B4F` (green) | `#6539cd` |
| `#00613a` (green hover) | `#5229ad` |
| `#1C3F38` (ink green) | `#2b1a40` |
| `#0f6b54` (accent default) | `#6539cd` |
| `#56C589` (mint) | `#a496f2` |
