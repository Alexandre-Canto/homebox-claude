# Homebox → Claude UI fork — Project Plan

A fork of [sysadminsmedia/homebox](https://github.com/sysadminsmedia/homebox) that keeps
**all functionality identical** and only restyles the UI into a minimalistic, Claude-like
aesthetic. Hosted locally via Docker Compose.

## Goal

- Same backend, same data model, same features, same routes.
- New look: warm cream surfaces, clay/terracotta accent, soft hairline borders, flat cards,
  calm typography (clean sans body + serif display).
- Light **and** dark Claude variants.

## Architecture (as found)

| Layer | Tech |
|-------|------|
| Backend | Go API (unchanged) |
| Frontend | Nuxt 4 + Vue 3 + Tailwind + **shadcn-vue** |
| Theming | CSS variables (`--background`, `--primary`, …) applied via `data-theme` + `theme-*` class |
| Build/host | `Dockerfile` (multi-stage: pnpm build → go build) + `docker-compose.yml`, serves on container `:7745`, mapped to host `:3100` |

The whole color system flows through one variable block per theme in
`frontend/assets/css/main.css`. The default theme is `homebox` (defined in `:root,.homebox`).
This is why a reskin needs almost **no component changes**.

## Design tokens (Claude palette)

**Light** (`:root,.homebox`)
- background cream, sidebar/accents slightly darker cream
- foreground warm charcoal
- primary = clay/terracotta `~#C96442`
- borders/inputs: low-contrast warm gray
- `secondary` remapped to a light surface so the top header bar stops being dark

**Dark** (`.theme-dark`, exposed as the "Dark" picker option)
- background deep warm charcoal, foreground warm off-white
- primary = brighter clay `~#D97757`

Typography: **Inter** body (closest free match to Claude's Styrene) + **Source Serif 4**
display for headings. Loaded via Google Fonts in `nuxt.config.ts` head, wired into Tailwind
`fontFamily`.

## Work breakdown

1. **Theme palette** — rewrite `:root,.homebox` (light), add `.theme-dark` (dark),
   add `Dark` to the theme picker (`lib/data/themes.ts`) + `theme-dark` to the Tailwind safelist.
2. **Typography & meta** — fonts in `nuxt.config.ts`, Tailwind `fontFamily`, base heading
   styles, update `theme-color`/`mask-icon` meta in `app.vue` to clay.
3. **Git/fork** — fresh history as `homebox-claude`, push to the user's GitHub.
4. **Host** — `docker-compose build` + `up -d`, verify `http://localhost:3100`.

## Hosting notes

- Host port **3100** is free (existing netbox stack uses 10000/5432 — no conflict).
- Data persists in the `homebox-data` volume.

## Reverting / staying in sync with upstream

- Only theme + typography files changed; `git remote add upstream <homebox>` lets us pull
  upstream updates with minimal conflict surface.
