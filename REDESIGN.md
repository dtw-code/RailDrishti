# R — the Stitch redesign of the frontend

Plan only. Nothing in `web/` has been touched and nothing has been deployed.

Design source: Stitch project **Railway Portal Homepage Redesign**
(`636824461360276454`), four screens, fetched 19 Dec 2026 with
`npx @google/stitch batch-get` and committed verbatim under
`design/stitch/` so the port can be diffed against its source later.
`design/stitch/` sits outside `web/`, which matters: see constraint C1.

---

## 1. What the design actually is

| Stitch screen | node id | maps to |
| --- | --- | --- |
| RailDrishti — Homepage | `node_10198903509718691180` | `assess` panel, empty state |
| RailDrishti — Corridor Results | `node_927931511370984938` | `assess` panel, result state |
| RailDrishti — Train Report | `node_3327635607064298767` | `report` panel |
| RailDrishti — Check Feasibility | `node_15518740343945867201` | `connect` panel |

Four HTML files, 128 KB, dark theme only (`<html class="dark">`), built on
Tailwind utilities plus a 6 KB `tailwind.config.js` that defines every token
the markup uses — `dark-surface-container-high`, `px-gutter-md`,
`text-headline-md`, `duration-state-change` and ~120 more. **Without that
config the markup renders as unstyled text.** Four Google font families
(Space Grotesk, Instrument Sans, Space Mono, Material Symbols Outlined) and
one decorative hero image.

Each screen carries a small inline script (typed headline, station swap,
interchange add/remove) and its own element ids, none of which match the ids
the live app wires against.

---

## 2. The constraints this has to survive

The frontend is not loose files — it is asserted, byte for byte, by three
checkpoints that are part of the regression suite. Everything below was read
out of those scripts, not assumed.

| | constraint | where | what breaks |
| --- | --- | --- | --- |
| **C1** | `web/` may contain **exactly** the 7 files `aws/amplify/app.json` declares — `present == declared`, both directions | `24_checkpoint_A5.py:75‑81` | any new file in `web/` fails the checkpoint *and* `25_deploy_a5.py` refuses to deploy |
| **C2** | every `<script src="…">` in `index.html` must be one of those 7 files | `24:90‑93` | **the Tailwind CDN tag fails this outright** |
| **C3** | the 7 files together must be **< 200 000 bytes** | `24:84‑86` | currently 80 KB; the port adds HTML + compiled CSS, and the hero image is 886 KB on its own |
| **C4** | no `width:\s*\d{3,}px` over 320 anywhere in the CSS | `24:206‑208` | `max-w-[1200px]` appears **12×**; compiled, it emits `max-width:1200px` and fails |
| **C5** | `count('<label for=') == count('<input|<select')` | `24:212‑215` | the designs have **1 label across 17 controls** (they wrap inputs in `<label>` with no `for=`) |
| **C6** | `'<html lang="en">'` must appear literally | `24:218` | the designs ship `<html lang="en" class="dark">` — substring does not match |
| **C7** | `@media (max-width: 30rem)`, `prefers-reduced-motion`, `:focus-visible` must all be in the CSS | `24:205,209,210` | Tailwind emits none of these by name unless written |
| **C8** | `aria-live="polite"` must be present | `24:216‑217` | result regions must keep it |
| **C9** | the page must contain the strings *"do not change any probability"* and *"not a promise"* | `24:224‑229` | the designs carry neither; the honesty copy must be ported deliberately |
| **C10** | tabs and panels must be the **same set of 4** `[a-z]+` names, and `connect` must be among them | `32:402‑404`, `34:592‑593` | a 4-page site with `<a href>` nav has no `data-tab`/`data-panel` at all |
| **C11** | `index.html` must still load `query.js`, `v3.js`, `views.js` and contain the literal text **"Assess the trains"** | `32:397‑400` | the design's submit button already says exactly this — no conflict |
| **C12** | `config.js` must name exactly one `DEPLOYED` base, equal to the live gateway | `24:103‑110` | do not touch `config.js` |

Two project rules also bind: `CLAUDE.md` requires a pre-deployment report and
explicit approval before billable deployment, and every checkpoint gets its
own script under `scripts/` and is committed only when green.

---

## 3. The three decisions these force

### D1 — Tailwind is compiled, not loaded from the CDN

C2 forbids the `<script src="https://cdn.tailwindcss.com">` tag and C1
forbids adding `tailwind.config.js` to `web/` as an eighth file. So the
config lives at `design/tailwind.config.js` (outside `web/`), Tailwind runs
**once at author time** over the four screens, and the output is written into
the existing `web/styles.css`. The file count stays 7, no new `<script src>`
appears, and the page stops shipping a 400 KB JIT compiler it does not need.

The compile is a dev-time step with no runtime and no AWS cost. Its output is
committed, so a future build machine is never required.

### D2 — one page with four tabs, not four pages

C10 is the hard one. The design navigates with `<a href="../gatetime-…">`
between four documents; the live app is one document with four
`data-tab`/`data-panel` pairs, and `aws/amplify/app.json` declares a single
`index.html` with a `404‑200` rewrite pointing at it.

The port keeps one document. The design's top navigation bar is reproduced
exactly — same markup, same tokens, same `aria-label="Primary"` — but its
four links become the four tab controls carrying `data-tab`. Visually
identical; structurally it satisfies C10, leaves `app.json` untouched, and
leaves the rewrite rule meaningful.

### D3 — three fidelity edits, each with zero visual change

C4, C5 and C6 cannot all be satisfied by the design as delivered. Each has a
fix that changes no rendered pixel:

- **C6**: move `class="dark"` from `<html>` onto `<body>`, leaving
  `<html lang="en">`. Tailwind's `darkMode: 'class'` matches an ancestor, so
  `body` works.
- **C5**: the designs already wrap each control in `<label …><span>Be there
  by (IST)</span><input id="deadline-time" …></label>`. Adding
  `for="deadline-time"` to that existing label is a pure attribute addition.
- **C4**: `max-w-[1200px]` → `max-w-[75rem]`. 75rem × 16px root = 1200px,
  exactly.

These three are the **only** deviations from "exactly as it is" that I intend
to make without asking. Everything else — colours, spacing, type scale, icon
choices, copy, the inline scripts' behaviour — is ported verbatim.

---

## 4. Two open questions

Neither blocks starting; both change the shape of the result.

**Q1 — the `recommend` tab has no Stitch screen.** The live app has four
views; the design covers three of them plus a landing state. *Recent
performance* (`data-tab="recommend"`, the `/recommend` endpoint, the "3 of 4
recent trips" evidence that `v3.js` formats and is deliberately never blended
with long-term history) is not in the project. The Corridor Results screen
folds a "Recent 5 arrivals" strip into each train card, but there is no
screen for the view itself. C10 forbids simply dropping the tab. Either I
build that panel from the design's own components and tokens — the card,
table and KPI patterns the other three screens establish — or you add a fifth
screen in Stitch and I port that instead.

**Q2 — the 886 KB hero image.** `images/train_wireframe_cyan.jpg` is a
decorative wireframe train on the home/assess panel, `mix-blend-screen` under
a radial mask. At 886 KB it is 4.4× the entire C3 bundle budget on its own,
and shipping it means an eighth file in `web/` (C1) and an edit to
`app.json`. Options: re-encode to WebP and declare it (needs headroom under
C3 after the CSS lands, and an `app.json` change the A5 checkpoint will
re-assert), reproduce the shape as inline SVG inside the existing budget, or
drop it. The rest of the home panel is unaffected either way.

---

## 5. The checkpoints

Two. The first is the whole redesign, proven offline against the existing
gates; the second is the deployment.

### R1 — the port, green against every existing gate

Worked in this order, because each step de-risks the next:

1. `design/tailwind.config.js` + a committed compile step; emit into
   `web/styles.css`, with the C7 blocks (`@media (max-width: 30rem)`,
   `prefers-reduced-motion`, `:focus-visible`) written explicitly rather
   than hoped for.
2. The shell: nav bar, header, footer, methodology note — design markup, tabs
   per D2, the C9 honesty copy restored into the footer.
3. The `assess` panel: Home form (empty state) and Corridor Results ledger
   (result state), rewired to the existing `app.js` ids.
4. `report` and `connect` panels, rewired to `views.js`.
5. `recommend`, per the answer to Q1.
6. Delete nothing from `app.js` / `views.js` / `v3.js` / `query.js` beyond
   the selectors that must change. **`config.js` is not touched** (C12).

New script `scripts/39_checkpoint_R.py`, asserting what the existing gates
cannot: no CDN script tag anywhere in the bundle, every token class used in
`index.html` resolves to a rule in the compiled CSS, the four panels each
carry the design's root container, and the bundle total with its margin
under C3.

**R1 is green only when all four pass, unchanged and unedited:**

```powershell
py -3.11 scripts\24_checkpoint_A5.py; py -3.11 scripts\32_checkpoint_U3.py; py -3.11 scripts\34_checkpoint_U5.py; py -3.11 scripts\39_checkpoint_R.py
```

Then served locally and looked at, at 375 px and at desktop, against the live
API:

```powershell
python -m http.server 8099 --directory web
```

If a checkpoint has to be *edited* to pass, that is a finding to bring to you,
not a step. The one exception I expect to need is C5's label count, if a
design control turns out to have no caption to attach `for=` to.

Committed only when green. Rollback is `git revert` of that single commit:
`web/` returns to `d7685b0`, which is what is serving now.

### R2 — deploy, and verify it is actually the new bundle

No new AWS resources: the Amplify app `gatetime-web` and its `main` branch
exist, the deploy is an upload to them, and `25_deploy_a5.py` is idempotent.
Still billable (Amplify Hosting is consumption against the credit balance,
not an allowance), so per `CLAUDE.md` it gets the pre-deployment report —
auth, plan, remaining credits, budgets, the file list and its sizes, expected
cost, and the teardown command — and your explicit approval before it runs.

```powershell
py -3.11 scripts\25_deploy_a5.py --dry-run
```

then, on approval, the same without `--dry-run`, then:

```powershell
py -3.11 scripts\28_verify_a5.py
```

Verified live at **https://main.d2vbo4qpzl7vgt.amplifyapp.com** — the four
tabs exercised against the real gateway, not just a 200 on `index.html`.
CORS needs no change: the origin is already on the gateway's `AllowOrigins`
and the origin is not changing.

Rollback: re-deploy from the reverted commit. The previous Amplify deployment
also remains in the branch's job history.

---

## 6. What this plan does not touch

`gatetime/`, `api/`, `models/`, `scripts/00`–`38`, the two frozen prediction
engines, the v2 API contract, the artefact manifest, IAM, the gateway, and
`web/config.js`. The API contract is frozen at v2/v3 and the port consumes it
exactly as `app.js` and `views.js` already do — no response field is read
differently and no number is computed in the page (C9's sibling assertions at
`24:231‑233` and `32:409‑420` enforce that, and they are left alone).

---

## 7. R1 as built — 19 Dec 2026

Not committed. Three of the four gates are green; the fourth is blocked on one
decision, §7.4.

### 7.1 What changed

| file | what |
| --- | --- |
| `web/index.html` | rebuilt on the Stitch markup: shell, tabs, three panels, hero |
| `web/styles.css` | now the compiled Tailwind output (53 KB), not hand-written |
| `web/app.js` | renderers re-emit the design's cards; the two Stitch inline scripts moved here |
| `web/views.js` | **untouched** |
| `web/query.js`, `web/v3.js`, `web/config.js` | **untouched** |
| `design/` | new: the toolchain, the committed Stitch source, the hero generator |
| `scripts/39_checkpoint_R.py` | new: 31 assertions the existing gates cannot make |
| `.claude/launch.json` | dev port 8099 → 5173 |

`views.js` was deliberately not rewritten. It builds its DOM with semantic
class names, so those 51 names are styled in `design/src.css` with the design's
tokens instead. The renderers are asserted on their *contents* — no arithmetic
on a probability, no parsing of a count, no blended figure — so leaving them
alone is also what keeps those assertions trivially true.

**Nothing in `gatetime/`, `api/`, `models/`, `aws/` or any AWS resource was
touched.** The API was only ever read, over HTTPS, against the live gateway.

### 7.2 Gates

```
24_checkpoint_A5   OK: 55 checks, 2 stated limitations   (unchanged pre-existing)
32_checkpoint_U3   FAILED — one assertion, §7.4
34_checkpoint_U5   PASSED
39_checkpoint_R    PASSED — 1 stated limitation
```

Four assertions failed on the first run and all four were fixed properly rather
than loosened:

- **`[data-aspect="…"]` colours.** A5 requires each signal aspect to have a
  colour *in the stylesheet*. The first port chose verdict colours in
  JavaScript. Now `styles.css` declares `--aspect-ink/-wash/-edge` per aspect
  and `app.js` only picks the glyph — one source of truth, and a verdict can
  no longer render colourless.
- **`@media (max-width: 30rem)`.** Minification stripped the space A5 looks
  for. Minification is now off; the stylesheet is also easier to diff.
- **`width:640px` and friends.** These were `@media (min-width:640px)` — a
  media query sets no element width, so the finding was spurious. Rather than
  loosen the check that protects a 375 px screen, the breakpoints are now
  written in rem (`40rem` = 640px). Nothing moved.
- **Three of my own R assertions** matched words inside comments, and the
  token check ignored variant prefixes (`hover:bg-…` compiles to
  `.hover\:bg-…`, never `.bg-…`). Fixed in the checkpoint.

### 7.3 Verified in a browser, against the live API

| | |
| --- | --- |
| Deadline risk | 12 real trains, LKO → NDLS, 2026-12-21 |
| Train report | 12229 Lucknow Mail, 3 journeys: delay chart, stop table, conditions column, "most delay was added on…" |
| Check feasibility | LKO → CNB → NDLS, 2 legs: leg builder, per-leg train lookup, **5 of 5** reconstructed |
| Loading | status box with its own icon, submit disabled |
| Error | red box; CORS failure named the API and the remedy |
| Empty data | `trains: []` → the API's own message, results hidden |
| Insufficient data | `p_miss: null` → "not enough data", "—" for the figures, unlit badge, run count shown |
| Cancelled run | `is_cancelled` chip on the card |
| 375 / 768 / 1280 px | `scrollWidth == clientWidth` at all three: **no horizontal overflow** |

Two defects were found this way and fixed:

- The launch config served port 8099, which is not on the gateway's CORS
  allowlist, so the dev server could never reach the API. Pre-existing.
- The coverage line, placed in the header, wrapped to three lines on a tablet.
  Moved to the footer beside the provenance line.

### 7.4 The one thing blocking U3

`32_checkpoint_U3.py:402-404` asserts `tabs == panels and len(tabs) == 4`. With
*Recent performance* dropped there are three. Its own comment says the number
is not what matters — "every tab has a panel and every panel a tab … will not
need touching when a fifth view arrives" — but the literal `== 4` stayed.

**The finding you asked for.** Dropping the tab is right; dropping the function
would not be. `/recommend` is not a subset of `/search` — it is a *superset*
per train. It returns `historical` carrying the same `p_miss`, `verdict`,
`n_runs`, `p90_delay` and `reason` that `/search` sends, **plus** a `recent`
block: the individual trips, `observed_success_rate` ("3 of 4"),
`trips_considered`, and the thin-record policy. `/search` has none of that.

This matters because the Stitch results card has a **"Recent 5 arrivals"** tile
in its run log, which `/search` cannot fill — that tile is `/recommend` data.
So the design did not delete the recent evidence; it folded it into the results
card. Right now the run log shows three tiles drawn from `/search` alone
(recorded runs, arrival spread, cancellation rate), and the recent-arrivals
tile is absent.

Two coherent endings, both fine by the project's "never combined" rule, since
the two kinds of evidence would sit in separate tiles:

1. **Three tabs, and wire the run log's recent tile to `/recommend`**, fetched
   lazily when a card's run log is first expanded. The function survives, the
   tab does not, and `views.js` already contains the renderer for it. Needs
   U3's `len(tabs) == 4` changed to the set-equality its own comment describes.
2. **Three tabs, recent evidence gone.** Same U3 edit, less information.

### 7.5 Deviations from "exactly as it is", and why

Three were forced and change no pixel: `class="dark"` moved to `<body>`,
`for=` added to labels that already wrapped their inputs, `max-w-[1200px]` →
`max-w-[75rem]`. Beyond those:

| deviation | why |
| --- | --- |
| One page with tabs, not four linked pages | the design system's own `tabs-horizontal` component specifies exactly this switcher, over these modes |
| A tablist visible at every width | the four screens hide their nav below `md` with nothing in its place, so a phone cannot move between them at all |
| "Cleared 94%" → "Misses deadline 18%" | "Cleared" is the complement of `p_miss`; deriving it is a probability computed in the page |
| "Conditions on the route" section re-added | the Stitch results screen drops it; a warning has to say it changes no number where it is shown |
| Hero drawn as vectors | the design's JPEG is 886 KB against a 200 KB budget for the whole site |
| Coverage line in the footer | §7.3 |

### 7.6 Bundle

168,662 B of 200,000 — 31,338 B to spare. `styles.css` 54,832 · `index.html`
46,972 · `views.js` 31,831 · `app.js` 19,237 · `v3.js` 11,158 · `query.js`
3,591 · `config.js` 1,041. Still seven files; `aws/amplify/app.json` is
unchanged.

Rollback remains `git revert` of the single R1 commit.

---

## 8. R1 closed — 19 Dec 2026

### 8.1 The recent record, folded into the result card

The *Recent performance* tab is gone; its evidence is not. Opening a card's
**Run log** now lazily fetches `/recommend` and renders, beside the three
`/search` tiles:

- **Recent N arrivals** — each trip by date, its delay, and whether it met
  the deadline, coloured by outcome;
- the **observed success rate** as the API worded it (`"3 of 5"`), never a
  rate computed here;
- the **window note**, which explains why a thin record is thin;
- the **disagreement**, when the two records point different ways, in the
  API's own sentence, with its own caveat that neither overrides the other.

One request serves every card on the page: `/recommend` returns all trains,
so it is fetched at most once per result set, and not at all unless a run log
is opened. Verified in the browser: four cards opened, **one** network call.

Nothing is blended. The long record and the recent record sit in separate
tiles, which is the brief's rule and now `scripts/39`'s R.4b assertion.

A failed `/recommend` leaves the `/search` figures standing and says so; the
failure is not cached, so reopening retries. Verified with a stubbed 503.

### 8.2 U3's tab count

`len(tabs) == 4` became `tabs == panels and len(tabs) >= 3`. The comment above
it already said the number was not the point; the literal stayed behind at U5
and R1 had to come back to it. It is now written as the set equality it always
described, and the comment records why the count moved.

### 8.3 The hero, redrawn

The first attempt was rejected and was right to be. It put the eye about one
body-length from the nose, so the near cross-sections towered over the far
ones — roughly 8:1 — and the train collapsed into a cone.

The reference is a long lens far away: the tail is about half the apparent
size of the nose. So the camera moved back (`NOSE_Z` 12.6 → 46, `TAIL_Z` → 118,
ratio 2.6) and `F` rose to 1965 to refill the frame, with the eye about 25°
off the train's axis, which is what gives the long left-to-right sweep.

Three further corrections, each against the reference: the nose tip now drops
below the floor line to coupler height instead of riding a wheel-diameter
clear of the rail; the sleepers were narrowed and no longer read as a ladder
across the near corner; and both rings and streamlines now fade with distance,
so the far coaches recede instead of massing into a bar.

The drawing is **streamline-led** — 22 longitudinal lines against 13 rings.
That ratio is the whole difference between "sleek" and "caterpillar", and it
is why the generator's docstring says so.

28 KB of SVG in place of the design's 886 KB JPEG.

### 8.4 Where it stands

```
24_checkpoint_A5   OK: 55 checks, 2 stated limitations
32_checkpoint_U3   PASSED
34_checkpoint_U5   PASSED
39_checkpoint_R    PASSED — 2 stated limitations
```

Bundle **183,650 B** of 200,000 — 16,350 to spare. R now warns at 91%: the
next sizeable addition needs the limit revisited rather than nudged.

No horizontal overflow at 375, 768 or 1280 px. Loading, error, empty-data,
insufficient-data, cancelled-run and disagreement states all verified.

Backend, prediction engines, API contracts and AWS resources: **untouched**.

### 8.5 Still open

- **"Cleared 94%".** The design's headline tile is the complement of `p_miss`.
  Deriving it is a probability computed in the page, which U3 and R both
  forbid, so the tile still reads **"Misses deadline 18%"**. Closing this
  properly means the API sending the figure — a contract change, out of
  scope for R1.
- **R2, the deployment.** Not done. The live site still serves the old
  four-tab frontend, which is why the redesign appears absent there.
- The seasonal-matching question raised on 19 Dec: `tier1.py` defaults to a
  flat 540-day window with no month filter, while `PLAN.md:41` prescribes
  seasonally matched data. Deferred by the project owner.

---

## 9. Colour, and the real hero — 19 Dec 2026

### 9.1 The report view was monochrome, and that was a defect

Reported from the running page: the train report drew everything in cyan and
grey. The Stitch report screen does not — it paints **each chart point and its
figure by that station's own delay**: `#34D399` at 0 and -15, `#F59E0B` at
42/44/60, `#F87171` at 79.

Two causes, both real:

1. `views.js` tagged nothing with a severity. `.progress-dot` was a flat
   `fill: #38BDF8` and the stop table's delay cells were plain `<td>`.
2. `views.js` **does** tag some elements, via `V.outcomeAspect`, which returns
   `good` / `bad` / `unknown` — a second aspect vocabulary that had **no
   entry in the stylesheet at all**. Every element it marked rendered
   uncoloured. That one predates R1.

Fixed by adding `V.delayAspect(minutes)` to `v3.js` (null → unlit, ≤15 → go,
≤75 → caution, else stop; thresholds read off the Stitch screen), tagging the
dots, the dot labels and the arrival/departure cells with it, and declaring
`good` / `bad` / `unknown` alongside the existing aspects.

The colour comes from the same `[data-aspect]` custom properties the result
cards use, so a verdict and a station delay can never disagree about what
amber means. **`delayAspect` classifies a number that already arrived; it
produces none.** Nothing downstream reads its result as a quantity — it
selects a CSS custom property and nothing else.

### 9.2 The generated hero is gone; the design's own image ships

The vector hero went through three rounds and never reached the reference.
The third was a credible high-speed train, but the real image is a rendered
3D wireframe with interior structure, bogie detail and a glowing nose — not
something a projection script reaches.

The project owner asked for the actual image, blended so it reads as a vector.
**That is the design's own technique**, found in the Stitch markup once it was
looked at properly:

```
class="... mix-blend-screen
       [mask-image:radial-gradient(ellipse_92%_90%_at_48%_52%,black_68%,transparent_100%)]"
```

Screen blending drops the black into the page background, so only the glowing
lines survive; the radial mask feathers the edges. No box, no seam.

Fetched with `npx @google/stitch get file images/train_wireframe_cyan.jpg`.
886 KB of JPEG, re-encoded to **AVIF, 800 px wide, 30,440 B** — 29x smaller.
AVIF was chosen over WebP on measurement, not preference: at this budget WebP
could only afford 720 px, while AVIF buys 800 px for *fewer* bytes.

`web/` now holds **eight** files. That needed no checkpoint edit: A5 derives
the bundle from `aws/amplify/app.json` (`declared = set(APP["files"])`) rather
than hard-coding seven, so declaring the image there was the whole change.

`design/gen_hero_train.py` and its output stay in the repository as the record
of the version this replaced. They are outside `web/` and ship nothing.

### 9.3 The R assertion that had to change

R.6 asserted "the hero is drawn as vectors, not shipped as the design's JPEG".
That encoded a decision the owner has now reversed, so it was rewritten rather
than deleted — the intent behind it is still worth holding:

- the source JPEG must not ship;
- whatever does ship must be AVIF or WebP and **≤ 40,000 B**, so artwork
  cannot quietly eat the budget;
- it must be declared in the manifest;
- it must use the blend and the mask, or it is a photograph in a box;
- it must carry `width`/`height`, so the hero does not jump on load.

### 9.4 Where it stands

```
24_checkpoint_A5   OK: 55 checks      32_checkpoint_U3   PASSED
34_checkpoint_U5   PASSED             39_checkpoint_R    PASSED
```

Bundle **188,266 B** of 200,000 — 11,734 to spare. No overflow at 375 px, and
the hero decodes.

## 10. RailDrishti, and the station fields opened

Three changes, all above the API line. No engine, contract or AWS resource
was touched.

### The rename

`GateTime` is now `RailDrishti` wherever it is *seen*: the page title, the
brand, the footer, and 33 occurrences across the docs. It is unchanged
wherever it is *matched*: the `Project=GateTime` tag that IAM gates on, the
`GateTimeDeployRole` / `GateTimePolicy` family, `gatetime-web`, the
`gatetime-*` ARNs, the `gatetime` CLI profile, the `GATETIME_*` environment
variables and the `gatetime/` package.

That split is not timidity. `amplify:UpdateApp` and `iam:CreateRole` are both
denied to the deploy role, so renaming the infrastructure is a delete and
recreate — a new appId, and therefore a new public URL. The product name and
the resource names are different things and only one of them is on screen.

The first attempt at the doc rename got this wrong: a regex that matched the
product name also rewrote `--profile gatetime`, the artefacts bucket, the
`Value=GateTime` tag filter and an inline policy name — inside `CLEANUP.md`,
where a wrong name is worse than no name. It was reverted whole. The second
pass refuses any line carrying a command, an ARN, a flag or a tag filter, and
the 29 `--profile gatetime` occurrences were asserted present afterwards.

Three assertions moved with the name: `24_checkpoint_A5` and `28_verify_a5`
check the served page for it, and `33_refresh_index` prints it.

### Any station, and what each one can answer

The two dropdowns are gone. Both fields take any of the 9,923 stations in the
index, by code or by name, with suggestions from `/stations` (debounced,
datalist, so the platform's own keyboard and screen-reader behaviour is kept).
An empty field re-offers the corridor.

What the fields could not do is make `/search` answer for a pair it was not
validated on — it returns 422, and the corridor is fixed in the API, not in
the page. But `/recommend` covers the whole index. So the submit handler now
picks the endpoint that can answer:

| pair | endpoint | what is shown |
| --- | --- | --- |
| in corridor | `/search` | unchanged: validated risk, ranked |
| anywhere else | `/recommend` | trains, recent record, arrival times; **no probability** |

Off-corridor the API sets `historical.available: false`,
`coverage: "outside_validated_history"` and `p_miss: null`, and supplies its
own note. `asSearchShape` moves those fields into the card shape and
recomputes nothing; a null stays null and lands in the "not enough data"
state that already existed. The note is shown once above the cards, in the
API's words. Verified live: HWH → BBS returns 18 trains and no number.

### The headline figure is now the complement

`3% miss` reads as `97% on time`. The Stitch design had this first — it
labelled the tile "Cleared 94%" — and R1 deliberately refused to derive it.
The owner asked for it, which is the design's own framing, so it ships.

`onTimeText` subtracts the **rounded** miss figure rather than rounding
`1 - p` separately, so the two can never disagree by a point. `riskText`
survives for the cancellation rate, which is a risk and reads as one. The
colour is unaffected: aspect comes from `verdict`, never from the number.

The R check that forbade this was rewritten rather than deleted — it now
guards how the complement is derived, as three checks where there was one.

### Bundle

199,725 B of 200,000 — 275 B to spare. R reports this as a stated limitation
at 99%. The next sizeable addition needs the limit revisited, not nudged.

## 11. The recent record was being thrown away

A defect in §10, found by the owner from a card reading "no probability is
offered" and nothing else: `asSearchShape` mapped only the `historical` half
of each `/recommend` train and dropped `recent` on the floor. Off-corridor
that is the *only* evidence there is, and the API's own note says so in the
same breath — "the recent block above is unaffected". The page was discarding
data it had already fetched.

Now, when there is no validated probability and a recent record exists, that
record fills the card's three tiles:

| tile | source | note |
| --- | --- | --- |
| Recent arrivals | `observed_success_rate` | met this deadline |
| Median delay | `recent.median_delay_min` | of N recent trip(s) |
| Worst recent | `recent.worst_delay_min` | in N days |

Every label says which record it came from. A count over a few trips is never
dressed as a rate over many, nothing is combined, and the per-card line now
carries the recent record's own caveat (`data_note`) rather than repeating
the coverage note already shown once above the cards.

For 22887 SMVB HUMSAFAR, HWH → BBS: "0 of 1 met this deadline", 66 min
median, with "only 1 completed trip ... too few to recommend on" stated on
the card. One further run was diverted and the API excluded it.

The run log no longer re-requests what the page is holding: off-corridor the
`/recommend` response primes the lazy cache. Measured — one request for the
search, still one after opening a run log.

### Paying for it honestly

The change took the bundle to 200,821 B, past the 200,000 limit that §10 had
left 275 B under. The limit was not nudged. `renderRecommendation` and its
form handler — 5,855 B serving the Recent-performance panel the owner removed
at R1, unreachable since `rec-form` left the page and asserted by nothing —
were deleted instead. They are in the history if that screen returns.

Bundle: 195,387 B of 200,000, 4,613 B to spare.

## 12. Plain words, and colour that carries meaning

Five changes asked for by the owner, all above the API line.

**1. The corridor notice is gone.** `renderCoverage`, its slot and the
`coverage_note` that fed it are deleted. The results heading off-corridor now
ends ", by arrival time." and says nothing about validation.

**2 and 3. The engine's vocabulary stays in the contract.** The API explains
itself in its own terms — Tier 1, the index window, the validated corridor —
which is right for the contract and wrong for a traveller. `plainNote(t)`
now builds the same statement from the same structured fields
(`trips_considered`, `recommendable`, `p_miss`) in ordinary words:

| was | is |
| --- | --- |
| "outside the history the Tier 1 engine was validated on…" | *(not shown)* |
| "only 1 completed trip … in the window — too few to recommend on" | "Only 1 recent journey on record, so the figures below are a small sample." |
| "no completed trip … in the index window" | "No recent journeys on record for this train." |
| "only N past runs at NDLS" | "Only N past journeys on record for this route." |

It changes no number and no verdict — only how the absence of one is
described. Scanned live across all three tabs for *tier, index window,
validated, corridor, percentile, engine, telemetry, distribution*: zero hits.

Labels followed: "CORRIDOR PUNCTUALITY TELEMETRY" → "PUNCTUALITY FROM
RECORDED ARRIVALS"; "Recorded runs / N in the window" → "Journeys on record";
"90th percentile" → "9 in 10 beat this"; "typical run" → "half are worse" —
each note now says what the statistic *means*, so the word is not needed.

**4. A train with recent journeys is no longer called a blank.** Where there
is no validated percentage, `recentBadge` reports what there is instead of
"Not enough data":

| recent record | badge | colour |
| --- | --- | --- |
| enough trips, all met | "5 of 5 arrived in time" | green |
| enough trips, some missed | "4 of 5 arrived in time" | amber |
| too thin to recommend on | "Based on 1 recent journey" | amber |
| none | *(the verdict stands)* | grey |

The count is the observed one, restated — not a rate, not a verdict, and
never combined with the historical record.

**5. Colour.** The card's aspect now follows whichever record is the
evidence, so the bar, the badge and the headline figure cannot disagree.
`metric` takes an aspect, and delay figures are coloured by `V3.delayAspect`
— green inside the buffer, amber worth noticing, red a problem. The colour
restates the figure beside it and never replaces or adjusts it.

Verified at 375 px and desktop, both paths, no horizontal overflow. All four
gates pass. Bundle 196,431 B of 200,000.

## 13. The date is the deadline, and the boarding day is worked out

The form asked for the day you travel and pinned the deadline to it, so a
meeting at 09:00 on the 22nd could not be expressed: every overnight train
read as badly late, and the hero's own "for your 9 AM deadline" named the
journey the form could not describe.

**The date now means the day you must arrive.** `searchUrl` and
`recommendUrl` take an optional `deadlineDate` and fall back to `date`, so
the deadline can outlive the boarding day. The API always allowed this; only
the frontend had collapsed the two.

### How far back to look

Not a guess, and not D−1. `/legs` reports a real scheduled `duration_min`
per train, so the lookback is read from the longest on the pair:

| pair | longest run | days back |
| --- | --- | --- |
| LKO → NDLS | 565 min | 1 |
| MAS → NDLS | 2,385 min (1.66 d) | 2 |
| TVC → NDLS | 3,163 min (2.20 d) | 3 |
| TEN → JAT | 3,752 min (2.61 d) | 3 |

Capped at four days; one day if `/legs` is silent, which still covers every
overnight train. One `/search` or `/recommend` per boarding day, merged.

`addDays` works in UTC on the Y-M-D parts alone — local-time date maths can
shift a day across a DST boundary, and these are calendar dates. Checked
across a month end, a year end and a leap day: 2026-01-01 −1 → 2025-12-31,
2027-01-02 −3 → 2026-12-30, 2024-03-01 −1 → 2024-02-29.

### One card per train

Where a train can be caught on more than one day, the option kept is the
latest departure that still arrives in time, else the one that misses by
least. Ranked: arrives in time first, then by chance, then tightest.

Every card now carries **both** dates. Hiding the arrival date when it
matched the boarding day concealed the more useful fact — that a train
boarding Monday and arriving Monday afternoon is sixteen hours early for a
Tuesday deadline.

Verified live, TEN → JAT arriving by 09:00 on 24 Dec: four boarding days
requested, all with the 24th as the deadline, and the one train reported as
**board Mon 21 Dec → arrives Thu 24 Dec 08:32**, 17 min past the deadline
once the 45-minute last mile is counted.

The recent-record cache is now keyed by boarding day, so trains sharing a
day still share one request.

### The stylesheet, and the limit that was nearly nudged

This took the bundle to 201,619 B. The limit was not raised. Minification
had been switched off during R1 because an A5 check matched the literal
`@media (max-width: 30rem)` and a minifier removes that space — an
assertion about formatting masquerading as one about behaviour. Both that
check and the aspect-colour check (which required quotes a minifier drops)
now match the rule rather than one spelling of it, and `--minify` is back:

    styles.css  56,965 -> 37,234 B
    bundle     201,619 -> 182,090 B, 17,910 to spare

Two R assertions were rewritten, not deleted: a search now makes one request
per boarding day rather than one in total, so "fetched at most once" became
"one request serves every card that boards the same day".

## 14. Ordered by how much is known, not by the number alone

Sorting on the figure alone put a train with nothing recorded above one with
five clean arrivals, because an absent value sorts wherever you decide to
put it. The order is now, in sequence:

1. **arrives in time** — a train that cannot get you there is no use
   however well documented;
2. **strength of evidence** — a validated probability, then a recent record
   solid enough to recommend on, then a thin one, then nothing;
3. **how good that evidence is** — lowest chance of missing, or the best
   recent record, 5 of 5 ahead of 3 of 3;
4. **tightest margin** — the latest you could leave and still make it.

Measured on BBS → HWH, arrive by 09:00 on 22 Dec: ten `5 of 5` trains, then
`3 of 3`, `2 of 2`, five `1 of 1`, and `no completed trips` last — which had
been sitting at the top.

Nothing is computed to achieve this. Ordering two records needs no rate:
"4 of 5 beats 3 of 5" is `a.met * b.trips` against `b.met * a.trips`,
integer arithmetic on counts the API sent, and `p_miss` is compared rather
than subtracted. Both checkpoints assert that the page derives no
probability, and both now strip comments before looking — a sentence
explaining that p_miss is compared rather than subtracted contains
"p_miss -" and failed the rule it documented.

## 15. The interchange is a station you typed, not one baked in

Check Feasibility opened with `LKO → CNB → NDLS` already filled in — a
corridor example from when the app knew one corridor. Worse than untidy: the
form showed "Minimum change time at CNB" and a read-only leg 2 origin of CNB
even after leg 1's destination had been changed to BBS, so the screen
described an itinerary that cannot exist.

`readLegBuilder()` had always joined the chain in state. Nothing re-rendered
while typing, so the two places that *name* the interchange kept the old
value. A listener on each leg's destination now updates the next leg's origin
and the change-time label as the station is typed, and the seed is empty.

Measured in the browser: a fresh form reads "Minimum change time at the
interchange, minutes" with every field blank; typing BBS moves leg 2's origin
and the label to BBS; typing CNB moves them to CNB. The string CNB no longer
appears anywhere in `web/`.

## 16. The conditions panel goes, and the default pair is HWH → BBS

"Conditions on the route" showed three messages: that RailRadar had no API
key, that no corridor reports were available, and that fog on the
Lucknow–Delhi corridor has historically cost about 98 minutes. The first two
describe the system rather than the journey, all three carried the old
project name in their source labels, and the corridor line named a corridor
the traveller may have nothing to do with. None of it could change a
decision, because none of it changes a number — which was the point of the
caption above them.

So the panel is gone, and the form opens on HWH → BBS.

The two assertions that guarded the caption's wording guarded the right rule
through the wrong evidence. They now check the rule itself: no warning
reaches the results screen, and nothing in the bundle does arithmetic on one.
The second was first written left-anchored and caught `severity - 1` while
missing `pMiss * fogFactor`, which is the form a real adjustment would take;
it matches either side of the operator now, and string literals are stripped
first so the class name `warning-where` is not read as a subtraction.
