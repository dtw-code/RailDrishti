---
name: "RailDrishti â€” Midnight Corridor Telemetry"
description: "A dark-themed railway punctuality and deadline-risk design system built on deep midnight-slate gradients, crisp cyan-blue train linework, and tabular timetable typography."
---

## Overview

RailDrishti is a railway deadline-risk and punctuality instrument for travelers who have somewhere to be on time. The default interface uses a **dark mode** midnight-slate atmospheric gradient (never pure `#000000`) paired with a crisp illuminated train outline on the left and a structured assessment form on the right.

- **Audience:** Intercity rail travelers in India with hard arrival deadlines (flights, meetings, exams, family commitments).
- **Design Style:** Dark Telemetry & Precision Rail â€” deep midnight-slate gradient surfaces (`#0A111A` to `#122030`), crisp 1px slate hairline borders, electric sky-cyan primary actions, and monospace tabular figures for station codes, timestamps, and percentages.

## Colors

The palette uses a deep midnight-slate gradient background (`#0A111A` â†’ `#122030`) with `#111B27` / `#162333` elevated form surfaces, high-contrast `#38BDF8` sky-cyan for primary CTAs and active train linework, and `#F59E0B` amber for moderate risk states.

- **Primary:** Sky Cyan (`#38BDF8`) on dark surfaces with deep navy ink (`#07131A`) for crisp WCAG AA+ contrast.
- **Secondary:** Signal Amber (`#F59E0B`) for tight-margin warnings and buffer indicators.
- **Surface Tiers:** Deep slate steps from `#0A111A` (base) to `#111B27` (form card) and `#182536` (inputs), never pure black.

```yaml
colors:
  accent: "#F59E0B"
  success: "#34D399"
  on-success: "#052E16"
  success-container: "#064E3B"
  on-success-container: "#A7F3D0"
  light:
    primary: "#0284C7"
    on-primary: "#131313"
    primary-container: "#0369A1"
    on-primary-container: "#E0F2FE"
    secondary: "#B45309"
    on-secondary: "#FFFFFF"
    secondary-container: "#FEF3C7"
    on-secondary-container: "#78350F"
    tertiary: "#0F766E"
    on-tertiary: "#FFFFFF"
    tertiary-container: "#CCFBF1"
    on-tertiary-container: "#134E4A"
    error: "#DC2626"
    on-error: "#FFFFFF"
    error-container: "#FEE2E2"
    on-error-container: "#991B1B"
    background: "#F8FAFC"
    on-background: "#0F172A"
    surface: "#F8FAFC"
    surface-dim: "#E2E8F0"
    surface-bright: "#FFFFFF"
    surface-container-lowest: "#FFFFFF"
    surface-container-low: "#F1F5F9"
    surface-container: "#E2E8F0"
    surface-container-high: "#CBD5E1"
    surface-container-highest: "#94A3B8"
    on-surface: "#0F172A"
    surface-variant: "#E2E8F0"
    on-surface-variant: "#475569"
    outline: "#64748B"
    outline-variant: "#CBD5E1"
    inverse-surface: "#0F172A"
    inverse-on-surface: "#F8FAFC"
    inverse-primary: "#38BDF8"
  dark:
    primary: "#38BDF8"
    on-primary: "#061826"
    primary-container: "#0EA5E9"
    on-primary-container: "#04121E"
    secondary: "#F59E0B"
    on-secondary: "#271400"
    secondary-container: "#78350F"
    on-secondary-container: "#FDE68A"
    tertiary: "#2DD4BF"
    on-tertiary: "#042F2E"
    tertiary-container: "#115E59"
    on-tertiary-container: "#99F6E4"
    error: "#F87171"
    on-error: "#450A0A"
    error-container: "#7F1D1D"
    on-error-container: "#FECACA"
    background: "#05080D"
    on-background: "#F1F5F9"
    surface: "#05080D"
    surface-dim: "#030508"
    surface-bright: "#162231"
    surface-container-lowest: "#04060A"
    surface-container-low: "#0B111A"
    surface-container: "#111A26"
    surface-container-high: "#182434"
    surface-container-highest: "#203044"
    on-surface: "#F1F5F9"
    surface-variant: "#1E2D3D"
    on-surface-variant: "#94A3B8"
    outline: "#64748B"
    outline-variant: "#26384F"
    inverse-surface: "#F1F5F9"
    inverse-on-surface: "#0F172A"
    inverse-primary: "#0284C7"
```

## Typography

**Space Grotesk** gives display headlines a crisp, modern architectural presence. **Instrument Sans** handles all form labels, body copy, and navigation. **Space Mono** is reserved for station codes (`LKO`, `NDLS`), train numbers, arrival timestamps, and historical punctuality percentages, always paired with `tabular-nums`.

```yaml
typography:
  display-lg:
    fontFamily: "Space Grotesk"
    fontSize: 52px
    fontWeight: 700
    lineHeight: 56px
    letterSpacing: -1.5px
  display-lg-mobile:
    fontFamily: "Space Grotesk"
    fontSize: 32px
    fontWeight: 700
    lineHeight: 36px
    letterSpacing: -0.75px
  display-md:
    fontFamily: "Space Grotesk"
    fontSize: 40px
    fontWeight: 600
    lineHeight: 44px
    letterSpacing: -1px
  display-md-mobile:
    fontFamily: "Space Grotesk"
    fontSize: 28px
    fontWeight: 600
    lineHeight: 32px
    letterSpacing: -0.5px
  headline-lg:
    fontFamily: "Space Grotesk"
    fontSize: 28px
    fontWeight: 600
    lineHeight: 34px
    letterSpacing: -0.5px
  headline-md:
    fontFamily: "Space Grotesk"
    fontSize: 20px
    fontWeight: 600
    lineHeight: 26px
    letterSpacing: -0.25px
  title-md:
    fontFamily: "Instrument Sans"
    fontSize: 16px
    fontWeight: 600
    lineHeight: 22px
    letterSpacing: 0px
  body-lg:
    fontFamily: "Instrument Sans"
    fontSize: 16px
    fontWeight: 400
    lineHeight: 24px
    letterSpacing: 0px
  body-md:
    fontFamily: "Instrument Sans"
    fontSize: 14px
    fontWeight: 400
    lineHeight: 21px
    letterSpacing: 0px
  body-sm:
    fontFamily: "Instrument Sans"
    fontSize: 13px
    fontWeight: 400
    lineHeight: 18px
    letterSpacing: 0px
  label-lg:
    fontFamily: "Instrument Sans"
    fontSize: 14px
    fontWeight: 600
    lineHeight: 20px
    letterSpacing: 0px
  label-md:
    fontFamily: "Instrument Sans"
    fontSize: 12px
    fontWeight: 600
    lineHeight: 16px
    letterSpacing: 0.2px
  label-sm:
    fontFamily: "Instrument Sans"
    fontSize: 12px
    fontWeight: 500
    lineHeight: 14px
    letterSpacing: 0.3px
  mono-md:
    fontFamily: "Space Mono"
    fontSize: 14px
    fontWeight: 400
    lineHeight: 20px
    letterSpacing: 0px
  mono-sm:
    fontFamily: "Space Mono"
    fontSize: 12px
    fontWeight: 400
    lineHeight: 16px
    letterSpacing: 0px
```

## Layout & Spacing

Desktop layouts use a centered **1200px max-width 12-column grid** with `24px` gutters and generous `48px` section breaks. Mobile collapses to a single column with `16px` page margins. A strict `4px` / `8px` spacing scale governs all padding and gaps.

```yaml
spacing:
  gutter-xs: 4px
  gutter-sm: 8px
  gutter-md: 16px
  gutter-lg: 24px
  gutter-xl: 32px
  section: 48px
  page-margin: 24px
```

## Elevation & Depth

Hierarchy is achieved through **deep midnight-slate tonal layers and 1px hairline borders**, with subtle atmospheric radial gradients behind the hero train outline. Form containers sit on `dark-surface-container-low` (`#111B27`) bounded by `1px` `dark-outline-variant` (`#26384F`) borders.

## Shapes

Clean, modern architectural corners: `6px` (`md`) on inputs and buttons, `8px` (`lg`) on the main assessment form panel.

```yaml
rounded:
  sm: 2px
  DEFAULT: 4px
  md: 6px
  lg: 8px
  full: 9999px
```

## Motion & Micro-interaction

Motion is crisp and responsive. Interactive hover and focus transitions land in `120ms`. Dynamic hero headline cycling and live cutoff updates animate smoothly while honoring `prefers-reduced-motion`.

```yaml
motion:
  state-change:
    duration: 120ms
    delay: 0ms
    timingFunction: ease-out
  surface-enter:
    duration: 220ms
    delay: 0ms
    timingFunction: cubic-bezier(0.2, 0, 0, 1)
```

## Voice & Content Strategy

- **Tone:** Direct, understated, factual. Never use marketing hype ("revolutionary", "seamless", "future of rail").
- **Capitalisation:** Sentence case for headings, tabs, labels, and buttons (`Assess the trains`, `Leaving from`, `Be there by (IST)`).
- **Terminology:** Use `corridor`, `verdict`, `recorded arrivals`, and `station to door` consistently.
- **Numbers:** Always use explicit `AM/PM (IST)` or 24-hour times, `tabular-nums`, and concrete station codes (`LKO`, `NDLS`).

## Components

- [Button](components/button.html) â€” `button-primary`, `button-primary-disabled`, `button-icon`, `button-with-icon`
- [Tabs](components/tabs.html) â€” `tabs-horizontal`, `tabs-with-icon`
- [Input Field](components/input-field.html) â€” `input-field-text`, `input-field-icon`
- [Card](components/card.html) â€” `card-elevated`, `card-action`, `card-interactive`, `card-interactive-2`
- [Typography](components/typography.html) â€” `typography-display`, `typography-body`, `typography-label`
