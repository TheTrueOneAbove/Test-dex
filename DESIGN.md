---
name: Monolith
description: Your phone's desktop on your PC. A quiet, precise Windows utility.
colors:
  accent-default: "#3b82f6"
  ok: "#30d158"
  warn: "#ffd60a"
  bad: "#ff6961"
  slate-bg: "#111317"
  slate-side: "#16181c"
  slate-surface: "#1b1e23"
  slate-raised: "#272b32"
  black-bg: "#000000"
  black-surface: "#141416"
  black-raised: "#2a2a2e"
  ink: "#f5f5f7"
  ink-muted: "#a1a1aa"
  ink-faint: "#9898a4"
typography:
  title:
    fontFamily: "Inter, Segoe UI Variable, system-ui, sans-serif"
    fontSize: "1.75rem"
    fontWeight: 650
    lineHeight: 1.15
    letterSpacing: "-0.025em"
  headline:
    fontFamily: "Inter, Segoe UI Variable, system-ui, sans-serif"
    fontSize: "1.0625rem"
    fontWeight: 600
    lineHeight: 1.3
    letterSpacing: "-0.01em"
  body:
    fontFamily: "Inter, Segoe UI Variable, system-ui, sans-serif"
    fontSize: "0.875rem"
    fontWeight: 450
    lineHeight: 1.5
  label:
    fontFamily: "Inter, Segoe UI Variable, system-ui, sans-serif"
    fontSize: "0.8125rem"
    fontWeight: 500
    lineHeight: 1.4
  caption:
    fontFamily: "Inter, Segoe UI Variable, system-ui, sans-serif"
    fontSize: "0.75rem"
    fontWeight: 450
    lineHeight: 1.4
rounded:
  sm: "6px"
  md: "8px"
  lg: "12px"
  xl: "16px"
  pill: "999px"
spacing:
  s1: "4px"
  s2: "8px"
  s3: "12px"
  s4: "16px"
  s6: "24px"
  s8: "32px"
  s12: "48px"
components:
  group:
    backgroundColor: "{colors.slate-surface}"
    rounded: "{rounded.lg}"
  row:
    height: "44px"
    padding: "0 16px"
  button-primary:
    backgroundColor: "{colors.accent-default}"
    textColor: "#ffffff"
    rounded: "{rounded.md}"
    height: "32px"
    padding: "0 14px"
  button-secondary:
    backgroundColor: "{colors.slate-raised}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    height: "32px"
  nav-item-selected:
    backgroundColor: "{colors.slate-raised}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
---

# Monolith design

Every agent working on the UI follows this file. If a rule here blocks you, report it. Don't invent a local style.

## Overview

**North star: "The instrument."** Monolith is a tool someone opens to get their phone's desktop on screen, then mostly ignores. It should feel like a premium native utility from Apple or a top indie Mac/Windows developer: calm, exact and quiet. The one moment of spectacle is the phone itself, a real rendered 3D object lit like a product shot.

The mode is **Operate**. Ambition shows as precision and restraint: aligned edges, a real type scale, generous separation, one accent used sparingly, and depth from light rather than outlines.

**What is wrong today (fix it; never reproduce it):**
1. A narrow 630px column pinned to the left, with dead space to its right. Content should sit in a centred, comfortable measure (max ~720px for forms, wider for the Device hero) inside the content pane.
2. Bordered box after bordered box. Every group has a 1px line, so the page reads as a stack of forms.
3. UPPERCASE grey micro-labels above every group (an eyebrow pattern, which is banned).
4. A loud saturated-blue selected pill in the sidebar that competes with the content.
5. Navy everywhere (`#0f172a`): it reads as "Tailwind dashboard template".
6. The Device page is blank until a phone connects, and the phone is a flat CSS cut-out with a "SAMSUNG" wordmark (trademark: remove it).
7. The first screen opens with a "components missing" developer warning as a big card.

## Colors

- **Surfaces are neutral graphite**, very slightly cool, never navy. The default theme id stays `slate` (JS and localStorage depend on it), but its values become graphite (`#111317` bg, `#16181c` sidebar, `#1b1e23` group, `#272b32` raised).
- Three themes keep their ids: `slate` (graphite, default), `black` (OLED: true black bg, `#141416` groups with a faint inset ring) and `glass` (translucent over a soft ambient light; solid while streaming or under reduced transparency).
- **The accent is user-picked** (`--accent`, Appearance page). The default becomes `#3b82f6`. Use it only for: the primary button, switch-on track, focused ring, the selected nav icon, links, and progress. **Never** for large fills such as the selected nav background, headers or cards.
- Status colours are system-like (ok `#30d158`, warn `#ffd60a`, bad `#ff6961`, the lighter system red, so red text passes 4.5:1 on raised surfaces). Always pair one with words; never colour alone.
- Text: ink `#f5f5f7`, muted `#a1a1aa` (secondary text, values), faint `#9898a4`, `#9c9ca8` in glass (captions; must still pass 4.5:1 on its surface).
- Hairlines: `rgba(255,255,255,.06)` between rows inside a group; `.10` where a real edge is needed.

## Typography

Inter Variable (bundled), with features `cv11` `ss01` `ss03` and tabular numbers for any figure that changes (`font-variant-numeric: tabular-nums`).

| Role | Size / weight | Use |
|---|---|---|
| title | 28px / 650, -0.025em | Page title, one per page |
| headline | 17px / 600 | Group title, phone name in the hero, dialog title |
| body | 14px / 450 | Rows, paragraphs |
| label | 13px / 500 | Buttons, nav items, segmented controls |
| caption | 12px / 450, muted | Help text under a group, footnotes |

- **Group headings are sentence case**: 13px, weight 600, colour `--muted`, 0 letter-spacing, sitting 8px above the group and aligned with the row text. **No uppercase anywhere** except real acronyms (USB, FPS, HDR).
- Page header: the title, plus at most one muted sentence under it. No eyebrows or kickers.
- Monospace only for real code or commands (for example `winget install …`) and log lines.

## Layout

- Window: a sidebar of 232px, then a content pane. The content pane scrolls; the sidebar doesn't.
- Content column: one 880px frame on every page (`margin-inline: auto`, padding 40px top, 32px sides, 64px bottom), so the title never moves between tabs. Forms keep a 720px measure inside it; the Device hero and specs use the full width.
- Rhythm: 32px between groups, 8px from a heading to its group, 12px from a group to its caption. 48px under the page header.
- Rows: 44px minimum height, 16px side padding, label left and control/value right, with a hairline separator inset 16px from the left (iOS-style). The last row has no separator.
- Narrow windows (under 760px): the sidebar collapses to icons (56px) with tooltips. Nothing may overflow horizontally down to 600px width.

## Elevation & Depth

Depth comes from light, not outlines.
- **Group** (`--panel`): one step lighter than the page, radius 12px, **no border** in slate/black. Shadow: `0 1px 0 rgba(255,255,255,.04) inset, 0 1px 2px rgba(0,0,0,.3)`. Glass uses its translucent fill plus a top highlight hairline.
- **Raised** (`--raised`): buttons, the selected nav item and segmented-control thumbs.
- **Floating** (menus, toasts, the reveal, the update banner): `0 12px 32px -8px rgba(0,0,0,.6), 0 0 0 1px rgba(255,255,255,.08)`, radius 12px. Backdrop blur is allowed only on floating layers and the glass theme.
- Declare elevation once: either a border or a shadow, never a 1px border under a soft shadow.

## Shapes

Radii: 6 (small chips, inputs inside rows), 8 (buttons, nav items, segmented thumb), 12 (groups, menus, toasts), 16 (hero stage, big tiles), pill (switches, status dots, tags).

## Components

- **Sidebar:** the app icon and the name "Monolith" (15px/600) at the top. Nav items are 32px high, radius 8, with an icon of 16px and a label of 13px/500 in muted ink. The selected item has a `--raised` fill (not accent) with the same 1px inset ring as the segmented thumb, ink text and an **accent-coloured icon**. Hover is `rgba(255,255,255,.04)`. The phone status sits at the bottom as a dot plus words, with no box around it.
- **Group + rows:** see Layout. Values are muted, right-aligned and use tabular numbers. A disclosure chevron (12px, faint) shows on rows that open something.
- **Segmented control:** a `--sunken` track, radius 8, 2px inset; a `--raised` thumb with a 1px `rgba(255,255,255,.30)` inset ring (3:1 against the track) and a soft shadow that glides (keep the existing `glider()` JS); labels 13px/500.
- **Switch:** iOS proportions (38×22), an `--accent-fill` track when on and a `rgba(255,255,255,.34)` track when off (3:1 on the group), a white thumb with a shadow; the thumb turns `--on-accent` (black) on light accents such as White. It stays a real checkbox.
- **Buttons:** 32px high, radius 8, label 13px/500.
  - Primary: `--accent-fill` (the accent darkened 16%, so white text passes with any accent), white text, `inset 0 1px 0 rgba(255,255,255,.18)` on top.
  - Secondary: a `--raised` fill.
  - Ghost: text only, with a hover fill.
  - Danger: red text on a secondary fill.
  - Press scales to 0.97 in 60ms and releases over 160ms.
- **Empty state:** a centred 40px line icon (faint), a headline, one muted sentence, and at most one primary action. Steps, if needed, go in a numbered list in muted text. No card around it.
- **Notice / inline alert:** a tinted row (`color-mix(in srgb, var(--warn) 5%, var(--panel))`) with a leading icon, a title and one line. Never a big bordered card; never a side stripe.
- **Phone stage (3D):** see `phone3d.js`. The hero sits on the Device page as a 280–320px-tall stage with a soft elliptical floor shadow and no box. The phone is lit like a studio product shot.
- **Toast / update banner:** a floating layer at bottom centre with a 12px radius, message text plus up to two buttons. It enters with translate+fade over 220ms.
- **Focus:** `outline: 2px solid var(--accent); outline-offset: 2px` on `:focus-visible` for every interactive element, also inside rows (offset -2px there).

## Motion

The tokens live in `theme.css`; every `transition` and `animation` uses them, no raw durations.

| Token | Value | Use |
|---|---|---|
| `--dur-press` | 60ms | button press down |
| `--dur-fast` | 120ms | hover, colour, small state changes |
| `--dur-out` | 160ms | anything leaving (with `--ease-in`) |
| `--dur-in` | 220ms | anything entering (with `--ease-out`): page fade, toast, rows, Advanced |
| `--dur-slow` | 320ms | larger travel: bars sliding in, switch thumb, swatch/icon lift |
| `--ease-out` / `--ease-in` / `--ease` | `(.16,1,.3,1)` / `(.4,0,1,1)` / `(.2,0,0,1)` | enter / leave / colour |
| `--slide` | .5rem | how far a toast, bar or row travels |
| `--dur-spin` / `--dur-pulse` / `--dur-shimmer` | .8s / 2s / 1.4s | loops |

Enter is slower than exit; no overshoot. Animate transform, opacity, filter, clip-path and box-shadow; never animate layout. Shared keyframes `fade`, `rise`, `turn` are in `theme.css`. One authored moment per screen: the phone reveal on connect (JS springs, the only thing allowed past ~400ms). The gliders and the 3D phone are JS springs too. Everything else is a quiet 120–320ms transition. A page switch is a fade in place.

Under `prefers-reduced-motion: reduce` (one block at the end of `theme.css`): nothing travels, scales or loops (`--slide: 0px`, transform dropped from transitions, pulse and shimmer stop); colour and opacity still fade, in 120ms; spinners keep turning because they mean "busy". The reveal's springs shorten to a ~100ms fade, the gliders snap, and the 3D phone holds still (no idle float).

## Do's and Don'ts

**Do**
- Keep every element `id`, `data-*` hook, class that JS queries, and function name. Tests and JS depend on them; if one must change, update every caller.
- Use the theme tokens (`var(--panel)` etc.) and never hard-code a surface colour in a page.
- Test real copy, long device names ("Galaxy S25 Ultra (SM-S938B) on Wi-Fi") and narrow windows.
- Keep it fast: WebView2 on a school laptop. No heavy filters on scrolling content.

**Don't**
- No uppercase micro-labels, eyebrows, kickers, 01/02 numbering, gradient text, glow halos, neon, purple presets, card trios, nested cards or side-stripe borders.
- No emoji or Unicode glyphs as icons; use the existing inline SVG icon style (1.5px stroke, 16px).
- No brand logos or trademarks drawn on phones (no "SAMSUNG", no "G").
- No new dependencies apart from the vendored three.js for the phone.
- Don't run the taste-skill scripts (website-oriented, and its assets aren't in the repo). The rules above already include its useful anti-slop rules.
