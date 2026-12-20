"""Checkpoint R — the Stitch redesign of the frontend.

What A5, U3 and U5 already assert is not repeated here. This checks the things
that only became possible to get wrong once the page was rebuilt on a compiled
utility framework:

  R.1  the compile actually happened, and the CDN did not come with it
  R.2  every design token the page uses resolves to a rule in the stylesheet
  R.3  the three panels are present and carry the design's own containers
  R.4  the honesty copy and the contextual framing survived the port
  R.5  no probability is derived in the page, in any of the four JS files
  R.6  the bundle still has room to grow

Run:  .venv\\Scripts\\python.exe scripts\\39_checkpoint_R.py
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
DESIGN = ROOT / "design"
APP = json.loads((ROOT / "aws" / "amplify" / "app.json").read_text("utf-8"))

HTML = (WEB / "index.html").read_text("utf-8")
CSS = (WEB / "styles.css").read_text("utf-8")
JS = {f: (WEB / f).read_text("utf-8") for f in APP["files"] if f.endswith(".js")}

failures: list[str] = []
notes: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))
    if not ok:
        failures.append(label)


def note(text: str) -> None:
    print(f"  [NOTE] {text}")
    notes.append(text)


def section(title: str) -> None:
    print(f"\n{title}")


# --------------------------------------------------------------------------
section("R.1 — the stylesheet is compiled, and the CDN did not come with it")
# --------------------------------------------------------------------------

check("the Tailwind CDN is not loaded anywhere in the bundle",
      "cdn.tailwindcss.com" not in HTML
      and not any("cdn.tailwindcss.com" in v for v in JS.values()),
      "a CDN build would also fail A5's every-script-is-declared check")

check("no script is loaded from outside the bundle",
      all(not re.match(r"https?:|//", src)
          for src in re.findall(r'<script src="([^"]+)"', HTML)),
      ", ".join(re.findall(r'<script src="([^"]+)"', HTML)))

check("the author-time toolchain is in the repository, outside web/",
      (DESIGN / "tailwind.config.js").exists() and (DESIGN / "src.css").exists()
      and (DESIGN / "package.json").exists(),
      "design/ holds the config, the source CSS and the pinned compiler")

check("the Stitch source is committed so the port can be diffed against it",
      (DESIGN / "stitch" / "tailwind.config.js").exists()
      and len(list((DESIGN / "stitch" / "screens").glob("*.html"))) == 4,
      "design/stitch/screens holds all four screens as fetched")

# The compiled stylesheet must actually be a Tailwind build, not a stale file.
check("the stylesheet is the compiled output, not the old hand-written one",
      "--tw-" in CSS and "tailwindcss" in CSS.lower(),
      f"{len(CSS) // 1024} KB")

# --------------------------------------------------------------------------
section("R.2 — every design token the page uses actually resolves")
# --------------------------------------------------------------------------

# A utility class that Tailwind did not generate is silently nothing: the
# element just renders unstyled. That is the characteristic failure of a
# compiled build whose content globs missed a file, so it is checked by
# looking for each used class in the output rather than by trusting the build.
TOKEN_RE = re.compile(
    r"\b((?:bg|text|border|from|to|via|ring|decoration|fill|stroke)-"
    r"(?:dark|light)-[a-z-]+|"
    r"(?:px|py|p|gap|gap-x|gap-y|m|mx|my|pt|pb|pl|pr)-(?:gutter-[a-z]+|section|page-margin)|"
    r"(?:text|font)-(?:display|headline|title|body|label|mono)[a-z-]*|"
    r"duration-(?:state-change|surface-enter)|ease-(?:state-change|surface-enter))\b")

used = set()
for text in [HTML] + list(JS.values()):
    used.update(TOKEN_RE.findall(text))

# A class used only behind a variant -- hover:, md:, focus: -- is emitted as
# ".md\:py-section", never as ".py-section", so the selector is matched at its
# leading "." or ":" rather than as a bare class.
def compiled(tok: str) -> bool:
    return re.search(r"[.:]" + re.escape(tok) + r"(?![\w-])", CSS) is not None


missing = sorted(t for t in used if not compiled(t))
check("every design-token class used by the page or its renderers is compiled",
      not missing,
      f"{len(used)} tokens used, all present" if not missing
      else f"missing: {', '.join(missing[:8])}")

# The renderers emit class names too; if the content globs did not include
# them, the results would render unstyled while the shell looked perfect.
globs = (DESIGN / "tailwind.config.js").read_text("utf-8")
check("the renderers are scanned by the compiler, not only index.html",
      all(f"../web/{f}" in globs for f in ("app.js", "views.js")),
      "app.js and views.js are in the content globs")

# views.js builds its DOM with semantic class names, which are styled in
# src.css rather than rewritten into utilities. Each one must exist.
semantic = set()
for m in re.finditer(r'el\(\s*"[a-z0-9]+"\s*,\s*"([a-z][a-z0-9 -]*)"', JS["views.js"]):
    semantic.update(m.group(1).split())
absent = sorted(c for c in semantic if f".{c}" not in CSS)
check("every semantic class views.js renders has a rule",
      not absent,
      f"{len(semantic)} classes" if not absent else f"unstyled: {', '.join(absent[:8])}")

# --------------------------------------------------------------------------
section("R.3 — the panels, and the design's own shell")
# --------------------------------------------------------------------------

tabs = re.findall(r'data-tab="([a-z]+)"', HTML)
panels = re.findall(r'data-panel="([a-z]+)"', HTML)
check("each tab has a panel and each panel a tab",
      set(tabs) == set(panels) and len(tabs) == len(set(tabs)),
      f"{len(tabs)} views: {', '.join(sorted(set(tabs)))}")

check("the tablist is reachable at every width",
      'role="tablist"' in HTML and "flex-wrap" in HTML
      and "hidden md:flex" not in HTML,
      "the Stitch screens hide their nav below md, which strands a phone")

for panel in sorted(set(panels)):
    block = HTML.split(f'data-panel="{panel}"', 1)[1]
    check(f"the {panel} panel uses the design's page container",
          "max-w-[75rem]" in block[:4000] and "px-gutter-md" in block[:4000])

check("the container cap is expressed in rem, not px",
      "max-w-[1200px]" not in HTML and "max-w-[75rem]" in HTML,
      "75rem is 1200px; written in px it trips A5's fixed-width check")

check("the page is in the dark theme the design is drawn for",
      'class="dark' in HTML and '<html lang="en">' in HTML,
      "class on body, so the lang attribute stays exactly as asserted")

# --------------------------------------------------------------------------
section("R.4 — what the port was not allowed to drop")
# --------------------------------------------------------------------------

prose = re.sub(r"\s+", " ", HTML.lower())

# The "Conditions on the route" panel was removed on 20 Dec at the owner's
# request: its three messages named the API key, the corridor and the
# project by its old name, and said nothing a traveller could act on. The
# rule it was framed to satisfy -- a warning never changes a number -- now
# holds by construction rather than by wording, so that is what is checked.
check("the results screen shows no route conditions",
      'id="conditions"' not in HTML
      and 'id="warnings"' not in HTML
      and "renderWarnings" not in JS["app.js"],
      "removed; the rule below no longer depends on how a caption is worded")

# Class names like "warning-where" live in string literals, and their
# hyphen reads as a minus. Arithmetic never sits inside a string, so the
# literals come out before the search.
def _unstrung(src: str) -> str:
    return re.sub(r"'[^'\n]*'|\"[^\"\n]*\"", '""', src)

# Either side of the operator: the realistic violation is `p * fogFactor`,
# with the warning term on the right, which a left-anchored pattern misses.
_WARNY = r"\w*(?:warning|severity|fog|congestion)\w*"
_ADJUST = r"(?:" + _WARNY + r"\s*[*+/-]\s*\w)|(?:\w\s*[*+/-]\s*" + _WARNY + r")"
check("no warning is ever turned into a number",
      not re.search(_ADJUST, _unstrung("\n".join(JS.values())), re.I),
      "nothing in the bundle does arithmetic on a warning")

check("the verdict is still a frequency, not a promise",
      "not a promise" in prose)

check("provenance and coverage both still have somewhere to render",
      'id="provenance"' in HTML and 'id="coverage-line"' in HTML)

check("the train report still frames conditions as context",
      "not offered as the cause" in prose)

check("the feasibility panel still refuses to multiply the legs together",
      "never by multiplying" in prose)

# The design's results card labels its headline figure "Cleared 94%", the
# complement of what the API sends. R1 shipped the API's own quantity,
# "Misses deadline", rather than derive it. The owner has since asked for
# the complement -- which is what the design had -- so the page now shows
# it, and this check guards HOW rather than WHETHER.
#
# A complement is safe where the original is: it is the same evidence read
# the other way round, not a second opinion. What would not be safe is two
# roundings drifting apart, so onTimeText subtracts the ROUNDED miss figure
# and never rounds (1 - p) on its own. riskText survives for the
# cancellation rate, which is a risk and reads as one.
def code_of(name: str) -> str:
    """The file with its comments removed.

    Every assertion below is about what the file does. A comment that
    explains why a word is absent must not be what makes the check fail.
    """
    text = re.sub(r"/\*.*?\*/", "", JS[name], flags=re.S)
    return re.sub(r"^\s*//.*$", "", text, flags=re.M)


app_code = code_of("app.js").lower()
query_code = code_of("query.js")
v3_code = code_of("v3.js")
check("the headline figure is the complement, and says so",
      "on time for you" in app_code and "misses deadline" not in app_code,
      "the tile reads 'On time for you', as the design had it")
check("the complement subtracts the rounded figure, never its own",
      all("(100 - Math.round(pMiss * 100))" in c
          for c in (query_code, v3_code)),
      "so the miss and on-time figures can never disagree by a point")
check("the miss wording survives where the quantity is a risk",
      "function riskText" in query_code
      and "riskText(t.cancel_rate)" in code_of("app.js"),
      "a cancellation rate is not inverted")

# --------------------------------------------------------------------------
section("R.4b — the recent record, folded into the run log")
# --------------------------------------------------------------------------

# The Recent-performance tab was dropped at R1. Its evidence was not: the
# individual trips, the observed success rate and the disagreement between
# the two records exist only on /recommend, and they now load into the run
# log of each result card. These assertions are what stops that becoming a
# quiet deletion in some later edit.

app = code_of("app.js")

check("the recent record is read from /recommend, not reconstructed",
      "recommendUrl" in app and "V3.recommendUrl" in app,
      "/search cannot supply per-train recent trips")

check("it is fetched lazily, not on every search",
      "recentFor" in app and "recentLoaded" in app
      and "toggle.addEventListener" in app,
      "nothing is requested unless a run log is opened")

# Was "fetched at most once", asserted through recent.key/recent.promise.
# A search now covers several boarding days, so there is one response per
# day rather than one in total, and the cache is keyed by day. The claim
# worth holding is unchanged: no card fetches for itself.
check("one request serves every card that boards the same day",
      "function recentKey" in app and "recent[key]" in app
      and "boardingDate" in app,
      "the day's response carries all its trains, so it is fetched once")

check("the individual recent trips are rendered, not just a rate",
      "tripRow" in app and "start_date" in app and "trip.met" in app)

check("the observed success rate is shown as the API worded it",
      "observed_success_rate" in app
      and not re.search(r"met_deadline\s*/", app),
      "a rate computed here would be a number the page invented")

check("the disagreement between the two records is surfaced",
      "disagreement" in app and "dg.message" in app and "dg.note" in app,
      "a good long record with a bad recent one is the case to show")

check("the two records stay in separate tiles",
      not re.search(r"(recent|hist)\w*\s*[*+]\s*(hist|recent)", app),
      "they are shown side by side and never blended")

check("a failed recent fetch leaves the search figures standing",
      "The figures above are unaffected" in app
      and "delete recent[" in app,
      "and the failure is not cached, so reopening retries")

# --------------------------------------------------------------------------
section("R.5 — no number is invented by the page")
# --------------------------------------------------------------------------

for name in sorted(JS):
    code = code_of(name)
    check(f"{name} derives no probability",
          not re.search(r"p_miss\s*[*+/-]", code)
          and not re.search(r"[0-9.]+\s*-\s*\w*\.?p_miss", code))

check("no blended or composite figure is constructed anywhere",
      not re.search(r"\b(weighted|composite|blended)\b",
                    "\n".join(code_of(n) for n in JS), re.I))

# --------------------------------------------------------------------------
section("R.6 — the bundle, and the room left in it")
# --------------------------------------------------------------------------

sizes = {f: (WEB / f).stat().st_size for f in APP["files"]}
total = sum(sizes.values())
for f, n in sorted(sizes.items(), key=lambda kv: -kv[1]):
    print(f"         {f:<12} {n:>7,} B")
check("the bundle is inside the 200 000 byte limit", total < 200_000,
      f"{total:,} B, {200_000 - total:,} B to spare")

if total > 170_000:
    note(f"the bundle is at {total * 100 // 200_000}% of the limit; the next "
         f"sizeable addition needs the limit revisited, not nudged")

# R1 first drew the hero as generated vectors, because the design's source
# image is 886 KB against a 200 000-byte budget for the entire site. The
# drawing never came close to the real thing, and the project owner asked
# for the actual image instead. So the rule is no longer "vectors"; it is
# that the source JPEG must not ship, and whatever does ship must be
# re-encoded small enough that the budget is not quietly eaten by artwork.
hero = next((f for f in APP["files"]
             if f.endswith((".avif", ".webp", ".png", ".jpg", ".jpeg"))), None)

check("the design's raw JPEG is not in the bundle",
      not any(f.endswith((".jpg", ".jpeg")) for f in APP["files"]),
      "886 KB would be 4.4x the whole budget")

check("the hero image is re-encoded to a modern format and kept small",
      hero is not None and hero.endswith((".avif", ".webp"))
      and (WEB / hero).stat().st_size <= 40_000,
      f"{hero}: {(WEB / hero).stat().st_size:,} B" if hero else "no image")

check("it is declared, so the deploy cannot miss it",
      hero in set(APP["files"]) and (WEB / hero).exists())

# The image is a glowing drawing on black. Screen blending drops the black
# into the page background and the radial mask feathers the edges -- the
# design's own technique, and the whole reason it reads as drawn rather
# than as a photograph sitting in a box.
check("the hero is blended into the page, not pasted on top of it",
      "mix-blend-screen" in HTML and "mask-image:radial-gradient" in HTML)

check("it reserves its space, so the hero does not jump on load",
      re.search(r'<img[^>]*hero-train[^>]*width="\d+"[^>]*height="\d+"', HTML)
      is not None or re.search(
          r'<img[^>]*width="\d+"\s+height="\d+"[^>]*hero-train', HTML) is not None,
      "width and height are set on the img")

note("rendering at 375, 768 and 1280 px, and every workflow against the live "
     "API, are checked in a browser and recorded in REDESIGN.md — a static "
     "page cannot assert its own layout here.")

# --------------------------------------------------------------------------
print()
if failures:
    print(f"R FAILED — {len(failures)} check(s): " + "; ".join(failures[:4]))
    sys.exit(1)
print(f"R PASSED — {len(notes)} stated limitation(s).")
for n in notes:
    print(f"  - {n}")
