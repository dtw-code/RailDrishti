/* RailDrishti — the page. Rendering only: every number shown here comes from the
   API exactly as the API sent it. Nothing is rounded into a different verdict,
   and nothing is computed client-side except layout.

   R1 note. The Stitch results card labels its headline figure "Cleared 94%",
   which is the complement of the chance of missing. The API sends p_miss and
   nothing else, and this page is not permitted to derive a probability from
   it, so the tile keeps the design's weight and colour and states the
   quantity that actually arrived: how often the train misses the deadline.
   The colour still follows the verdict, so a good train still reads green. */
(function () {
  "use strict";

  var Q = window.RailDrishtiQuery;
  var V3 = window.RailDrishtiV3;   // /recommend lives on the v3 client
  var CFG = window.GATETIME_CONFIG;

  var form = document.getElementById("form");
  var submit = document.getElementById("submit");
  var statusEl = document.getElementById("status");
  var results = document.getElementById("results");
  var resultsHead = document.getElementById("results-head");
  var trainsEl = document.getElementById("trains");
  var provenance = document.getElementById("provenance");
  var shell = document.getElementById("shell");

  /* A verdict's colour lives in styles.css, keyed on [data-aspect]; this only
     picks the glyph. Nothing here hard-codes a hue, so the card, the badge and
     the bar cannot disagree about what a verdict looks like. */
  var GLYPH = {
    go: "check_circle",
    caution: "warning",
    stop: "do_not_disturb_on",
    unlit: "help"
  };

  /* ---- the station fields ---------------------------------------------
     Plain text inputs. There is no dropdown and no suggestion popup: the
     field takes a code or a name, and the line under it says which station
     that turned out to be. A picker was the wrong shape for 9,923 options
     anyway -- you cannot scan a list that long, so you type, and what you
     need back is confirmation, not choices.

     /search is still fixed to the corridor by the API, so an off-corridor
     pair goes to /recommend. See submit. */

  var HINT_DEFAULT = "Type a station code or a name. "
    + "We will confirm which station you mean.";

  /* What each field resolved to, so submit can send a code even when a name
     was typed -- stored WITH the text that produced it.

     Storing only the code was a bug, and a nasty one: type BBHL and submit
     inside the 220 ms debounce and the stale code from the previous value
     was still there, so the page searched the station it used to hold while
     the field showed the new one. A wrong answer with no sign it was wrong.
     `forQuery` is what makes the pair checkable at submit time. */
  var resolved = { from: null, to: null };

  function wireStationLookup(inputId, hintId) {
    var input = document.getElementById(inputId);
    var hint = document.getElementById(hintId);
    var timer = null;
    var lastQuery = "";

    function setHint(text, tone) {
      hint.textContent = text;
      hint.classList.toggle("is-unknown", tone === "unknown");
      hint.classList.toggle("is-found", tone === "found");
    }

    function look() {
      var q = input.value.trim().toUpperCase();
      if (!q) { resolved[inputId] = null; setHint(HINT_DEFAULT); return; }
      if (q === lastQuery) return;
      lastQuery = q;
      fetch(V3.stationsUrl(CFG.apiBase, q, 5),
            { headers: { accept: "application/json" } })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (d) {
          if (!d || input.value.trim().toUpperCase() !== q) return;
          var hits = d.matches || [];
          if (!hits.length) {
            resolved[inputId] = null;
            setHint("We do not know a station called " + q
                    + ". Check the spelling, or try a nearby bigger station.",
                    "unknown");
            return;
          }
          // An exact code match always wins over a name that merely contains
          // the text, so typing HWH never resolves to somewhere else.
          var exact = null;
          hits.forEach(function (m) {
            if (m.code.toUpperCase() === q) exact = m;
          });
          var pick = exact || hits[0];
          resolved[inputId] = { code: pick.code, forQuery: q };
          setHint(pick.name + " (" + pick.code + ")"
                  + (hits.length > 1 && !exact
                      ? " — closest match to what you typed." : ""),
                  "found");
        })
        .catch(function () {
          // Confirmation is a courtesy; losing it must not block the form.
          resolved[inputId] = null;
          setHint(HINT_DEFAULT);
        });
    }

    input.addEventListener("input", function () {
      input.value = input.value.toUpperCase();
      window.clearTimeout(timer);
      timer = window.setTimeout(look, 220);
    });
    input.addEventListener("blur", look);
    // The fields come prefilled, so confirm those too rather than leaving
    // the generic hint under a value the user never typed.
    if (input.value.trim()) look();
  }

  document.getElementById("from").value = "HWH";
  document.getElementById("to").value = "BBS";
  wireStationLookup("from", "from-hint");
  wireStationLookup("to", "to-hint");

  var dateEl = document.getElementById("date");
  if (!dateEl.value) {
    var d = new Date(Date.now() + 2 * 86400000);
    dateEl.value = d.toISOString().slice(0, 10);
  }

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = text;
    return n;
  }

  function icon(name) {
    var s = el("span", "material-symbols-outlined text-title-md", name);
    s.setAttribute("aria-hidden", "true");
    return s;
  }

  /* The status line. Three shapes -- working, failed, and silent -- because a
     spinner that cannot say what failed is worse than a sentence that can. */
  function say(message, kind) {
    statusEl.textContent = "";
    if (!message) {
      statusEl.removeAttribute("data-kind");
      statusEl.hidden = true;
      return;
    }
    statusEl.hidden = false;
    if (kind) statusEl.setAttribute("data-kind", kind);
    else statusEl.removeAttribute("data-kind");

    var failed = kind === "error";
    var box = el("div", "flex items-start gap-gutter-sm rounded-lg border p-gutter-md "
      + (failed
        ? "border-dark-error/40 bg-dark-error-container/30 text-dark-on-error-container"
        : "border-dark-outline-variant bg-dark-surface-container-low text-dark-on-surface-variant"));
    box.appendChild(icon(failed ? "error" : "sync"));
    box.appendChild(el("p", "font-body text-body-md", message));
    statusEl.appendChild(box);
  }

  /* ---- the loading state ------------------------------------------------

     The status line alone left the page empty while /search was in flight --
     one small box against the full height of the results that were coming,
     and then the whole list arriving at once. The skeleton fills that space
     with the shape of the answer.

     Every placeholder card is built from the SAME wrappers as a real one --
     same padding, same twelve-column grid, same gaps and breakpoints -- so
     it sizes itself at every width instead of carrying a height somebody
     measured once at one viewport and that drifts the moment a card gains a
     line. The blocks inside are then deliberately set a little SHORTER than
     the text they stand in for, so the skeleton always reserves slightly
     less room than the content that replaces it, never more.

     Decorative, and marked aria-hidden: #status is the live region that
     actually announces progress, and a screen reader should hear the
     sentence, not a count of grey rectangles. */

  var skeletonEl = document.getElementById("skeleton");
  var skeletonHead = document.getElementById("skeleton-head");

  // How many placeholders. Four is about one screen on a laptop and more
  // than one on a phone; a real answer is often 18 cards, and laying out 18
  // grey ones would claim a page-and-a-half of scroll that the result may
  // not fill.
  var SKELETON_CARDS = 4;

  function sk(width, height) {
    var b = el("div", "sk");
    b.style.width = width;
    b.style.height = height + "px";
    return b;
  }

  function skeletonCard() {
    var li = el("li", "");
    var card = el("article", "train-card bg-dark-surface-container-low border "
      + "border-dark-outline-variant rounded-lg p-gutter-lg flex flex-col "
      + "gap-gutter-md");
    li.appendChild(card);

    var row = el("div",
      "grid grid-cols-1 lg:grid-cols-12 gap-gutter-lg items-center");
    card.appendChild(row);

    // identity: the number chip, the name, both dated ends, the slack bar
    var head = el("div", "lg:col-span-5 flex flex-col gap-gutter-xs");
    var title = el("div", "flex flex-wrap items-center gap-gutter-sm");
    title.appendChild(sk("3.5rem", 24));
    title.appendChild(sk("10rem", 24));
    head.appendChild(title);

    var when = el("div", "flex flex-wrap items-center gap-gutter-sm pt-1");
    when.appendChild(sk("6.5rem", 18));
    when.appendChild(sk("9rem", 18));
    head.appendChild(when);

    var bar = el("div", "pt-2 flex flex-col gap-1");
    bar.appendChild(sk("5rem", 13));
    // The ruler's own track, empty. Its height is the card's, not a guess.
    bar.appendChild(el("div", "w-full h-1.5 "
      + "bg-dark-surface-container-highest rounded-full"));
    head.appendChild(bar);
    row.appendChild(head);

    // the three figures
    var figures = el("div", "lg:col-span-4 grid grid-cols-3 gap-gutter-md "
      + "border-t lg:border-t-0 lg:border-l border-dark-outline-variant "
      + "pt-gutter-md lg:pt-0 lg:pl-gutter-lg");
    for (var i = 0; i < 3; i++) {
      var cell = el("div", "flex flex-col gap-0.5");
      cell.appendChild(sk("85%", 15));
      var value = sk("60%", 28);
      value.style.marginTop = "4px";
      cell.appendChild(value);
      cell.appendChild(sk("95%", 13));
      figures.appendChild(cell);
    }
    row.appendChild(figures);

    // the verdict badge
    var call = el("div", "lg:col-span-3 flex items-center justify-between "
      + "lg:justify-end gap-gutter-md border-t lg:border-t-0 "
      + "border-dark-outline-variant pt-gutter-md lg:pt-0");
    call.appendChild(sk("7rem", 25));
    row.appendChild(call);

    return li;
  }

  function showSkeleton() {
    if (!skeletonEl) return;
    skeletonEl.textContent = "";
    for (var i = 0; i < SKELETON_CARDS; i++) {
      skeletonEl.appendChild(skeletonCard());
    }
    // The previous answer goes before the new one is drawn: leaving stale
    // cards under a loading state invites reading them as the new result.
    trainsEl.textContent = "";
    resultsHead.textContent = "";
    provenance.textContent = "";
    if (skeletonHead) skeletonHead.hidden = false;
    skeletonEl.hidden = false;
    results.hidden = false;
    results.setAttribute("aria-busy", "true");
  }

  function hideSkeleton() {
    if (skeletonEl) {
      skeletonEl.hidden = true;
      skeletonEl.textContent = "";
    }
    if (skeletonHead) skeletonHead.hidden = true;
    results.removeAttribute("aria-busy");
  }

  function metric(label, value, tone, note, aspect) {
    var cell = el("div", "flex flex-col gap-0.5");
    // A delay reads faster as a colour than as a number: green inside the
    // buffer, amber worth noticing, red a problem. The colour restates the
    // figure beside it and never replaces or adjusts it.
    if (aspect) cell.setAttribute("data-aspect", aspect);
    cell.appendChild(el("span",
      "font-label text-label-md text-dark-on-surface-variant", label));
    cell.appendChild(el("span",
      "font-display text-headline-md " + (tone || "text-dark-on-surface")
      + " tabular-nums pt-1", value));
    if (note) {
      cell.appendChild(el("span",
        "font-mono text-mono-sm text-dark-on-surface-variant tabular-nums", note));
    }
    return cell;
  }

  function tile(label, value) {
    var t = el("div",
      "bg-dark-surface-container rounded-md p-gutter-md flex flex-col gap-1");
    t.appendChild(el("span",
      "font-mono text-mono-sm text-dark-on-surface-variant uppercase", label));
    t.appendChild(el("span",
      "font-mono text-mono-sm text-dark-on-surface tabular-nums", value));
    return t;
  }

  /* ---- the recent record, fetched only if someone opens a run log -------

     /search carries the long record and nothing else. The individual recent
     trips, the observed success rate and the disagreement between the two
     kinds of evidence exist only on /recommend, which returns them for every
     train in one response. So one call serves every card on the page, it is
     made at most once per result set, and it is not made at all unless a run
     log is actually opened.

     Nothing here combines the two records. They are rendered as separate
     tiles, and where they point different ways the API's own sentence is
     shown. The page computes no rate and no probability: `observed_success_
     rate` arrives as the string "3 of 5". */

  var recent = {};   // boarding-day key -> promise of its record

  /* Keyed by the day you BOARD: that is what /recommend is asked for, and
     trains sharing a day share one request. */
  function recentKey(params, boardingDate) {
    return params.from + "|" + params.to + "|" + boardingDate + "|"
      + params.date + "|" + params.time + "|" + params.lastMileMin;
  }

  function byTrainOf(data) {
    var byTrain = {};
    (data.trains || []).forEach(function (t) { byTrain[t.train_number] = t; });
    return { byTrain: byTrain, note: data.evidence_note || null };
  }

  /* Off-corridor the page already HAS the /recommend response, so opening
     a run log must not ask for it a second time. */
  function primeRecent(params, boardingDate, data) {
    recent[recentKey(params, boardingDate)] = Promise.resolve(byTrainOf(data));
  }

  function recentFor(params, boardingDate) {
    var key = recentKey(params, boardingDate);
    if (recent[key]) return recent[key];
    recent[key] = Promise.resolve()
      .then(function () {
        return fetch(V3.recommendUrl(CFG.apiBase, {
          from: params.from, to: params.to, date: boardingDate,
          deadlineDate: params.date,
          time: params.time, lastMileMin: params.lastMileMin, trips: 5
        }), { headers: { accept: "application/json" } });
      })
      .then(function (r) {
        if (!r.ok) throw new Error("We could not load the recent record.");
        return r.json();
      })
      .then(byTrainOf);
    return recent[key];
  }

  function tripRow(trip) {
    var row = el("div", "flex items-baseline justify-between gap-gutter-sm "
      + "font-mono text-mono-sm tabular-nums");
    row.setAttribute("data-aspect", trip.met ? "go" : "stop");
    row.appendChild(el("span", "text-dark-on-surface-variant",
      trip.start_date));
    var right = el("span", "flex items-baseline gap-gutter-sm");
    right.appendChild(el("span", "text-dark-on-surface",
      trip.delay_min === null || trip.delay_min === undefined
        ? "not reported" : V3.delayText(trip.delay_min)));
    right.appendChild(el("span", "aspect-ink",
      trip.met ? "met" : "missed"));
    row.appendChild(right);
    return row;
  }

  /* The recent block as the API sent it: the rate it counted, the trips it
     counted it from, and — when the two records disagree — its own sentence
     saying so. Neither record is allowed to overrule the other. */
  function renderRecent(slot, entry) {
    slot.textContent = "";
    if (!entry) {
      slot.appendChild(tile("Recent journeys", "none reported for this train"));
      return;
    }
    var r = entry.recent || {};
    var trips = r.trips || [];

    var box = el("div", "md:col-span-3 flex flex-col gap-gutter-sm");

    var head = el("div", "flex flex-wrap items-baseline justify-between "
      + "gap-gutter-sm");
    head.appendChild(el("span", "font-mono text-mono-sm "
      + "text-dark-on-surface-variant uppercase",
      "Last " + (trips.length || r.trips_requested || 5) + " journeys"));
    if (r.observed_success_rate) {
      head.appendChild(el("span",
        "font-mono text-mono-sm text-dark-on-surface tabular-nums",
        r.observed_success_rate + " arrived in time"));
    }
    box.appendChild(head);

    if (!trips.length) {
      box.appendChild(el("p", "font-body text-body-sm "
        + "text-dark-on-surface-variant",
        "No recent journeys on record for this train."));
    } else {
      var list = el("div", "flex flex-col gap-1 bg-dark-surface-container "
        + "rounded-md p-gutter-md");
      trips.forEach(function (trip) { list.appendChild(tripRow(trip)); });
      box.appendChild(list);
    }

    if (r.window_note) {
      box.appendChild(el("p", "font-body text-body-sm "
        + "text-dark-on-surface-variant", r.window_note));
    }

    /* The case the brief names: a good long record and a bad recent one, or
       the reverse. Shown as the API worded it, never folded into a number. */
    var dg = entry.disagreement;
    if (dg && dg.message) {
      var warn = el("div", "flex items-start gap-gutter-sm rounded-md border "
        + "p-gutter-md aspect-wash aspect-edge");
      warn.setAttribute("data-aspect", "caution");
      warn.appendChild(icon("priority_high"));
      var body = el("div", "flex flex-col gap-1");
      body.appendChild(el("p",
        "font-body text-body-md text-dark-on-surface", dg.message));
      if (dg.note) {
        body.appendChild(el("p", "font-body text-body-sm "
          + "text-dark-on-surface-variant", dg.note));
      }
      warn.appendChild(body);
      box.appendChild(warn);
    }

    slot.appendChild(box);
  }

  /* The API explains itself in its own vocabulary -- Tier 1, the index
     window, the validated corridor. That is the right language for the
     contract and the wrong language for a traveller, so the page says the
     same thing from the same fields in words anyone can read. It changes
     no number and no verdict: only how the absence of one is described. */
  function plainNote(t) {
    var rc = t.recent;
    var known = t.p_miss !== null && t.p_miss !== undefined;
    if (rc && !rc.trips_considered) {
      return "No recent journeys on record for this train.";
    }
    if (rc && rc.recommendable === false && rc.trips_considered) {
      var n = rc.trips_considered;
      return "Only " + n + " recent journey" + (n === 1 ? "" : "s")
        + " on record, so the figures below are a small sample.";
    }
    if (!known && !rc) {
      return "Not enough past journeys on this route to work out a "
        + "percentage.";
    }
    // Whatever is left is the engine's own plain sentence, with its one
    // piece of jargon ("past runs at CODE") put into ordinary words.
    return String(t.reason || "").replace(
      /^only (\d+) past runs? at \w+$/i,
      function (_, k) {
        return "Only " + k + " past journey" + (k === "1" ? "" : "s")
          + " on record for this route.";
      });
  }

  /* No validated percentage does not mean no evidence. Where recent
     journeys exist the badge reports them, and says how many it is going
     on, rather than calling the train a blank. */
  function recentBadge(rc) {
    if (!rc || !rc.trips_considered) return null;
    var met = rc.met_deadline || 0;
    var n = rc.trips_considered;
    if (rc.recommendable === false) {
      return { text: "Based on " + n + " recent journey"
                 + (n === 1 ? "" : "s"), aspect: "caution" };
    }
    return {
      text: met + " of " + n + " arrived in time",
      aspect: met === n ? "go" : (met === 0 ? "stop" : "caution")
    };
  }

  function renderTrain(t, scale, first, params) {
    var rb = (t.p_miss === null || t.p_miss === undefined)
      ? recentBadge(t.recent) : null;
    var aspect = rb ? rb.aspect : Q.aspect(t.verdict);

    var li = el("li", "");
    var card = el("article", "train-card bg-dark-surface-container-low border "
      + "border-dark-outline-variant rounded-lg p-gutter-lg flex flex-col "
      + "gap-gutter-md transition-colors duration-state-change ease-state-change "
      + "hover:border-dark-primary/60");
    card.setAttribute("data-aspect", aspect);
    li.appendChild(card);

    var row = el("div",
      "grid grid-cols-1 lg:grid-cols-12 gap-gutter-lg items-center");
    card.appendChild(row);

    // ---- identity and the schedule ---------------------------------------
    var head = el("div", "lg:col-span-5 flex flex-col gap-gutter-xs");
    var title = el("div", "flex flex-wrap items-center gap-gutter-sm");
    title.appendChild(el("span", "font-mono text-mono-sm text-dark-primary "
      + "tabular-nums px-2 py-0.5 rounded bg-dark-surface-container "
      + "border border-dark-outline-variant", t.train_number));
    title.appendChild(el("h3",
      "font-headline text-headline-md text-dark-on-surface",
      t.train_name || ""));
    head.appendChild(title);

    var when = el("div", "mono-row-scroll flex flex-wrap items-center "
      + "gap-gutter-sm text-dark-on-surface-variant pt-1");
    /* Both ends, always dated. Hiding the arrival date when it matched
       the boarding day hid the more useful fact: that a train boarding
       Monday and arriving Monday afternoon is sixteen hours early for a
       Tuesday morning deadline. A bare clock time cannot say that. */
    var bDay = t.boarding_date || params.date;
    var aDay = String(t.sched_arrival || "").slice(0, 10);
    when.appendChild(el("span",
      "font-mono text-mono-md text-dark-primary tabular-nums",
      "board " + dayLabel(bDay)));
    when.appendChild(el("span",
      "font-mono text-mono-md text-dark-on-surface tabular-nums",
      "arrives " + (aDay ? dayLabel(aDay) + " " : "")
        + Q.clockText(t.sched_arrival) + " IST"));
    if (t.is_cancelled) {
      when.appendChild(el("span", "font-label text-label-md text-dark-error "
        + "px-2 py-0.5 rounded bg-dark-error-container/40", "cancelled"));
    }
    head.appendChild(when);

    head.appendChild(el("p",
      "font-body text-body-sm text-dark-on-surface-variant text-pretty",
      plainNote(t)));

    // The bar measures slack against the deadline, not the probability: the
    // page is not allowed to derive one, and slack is the quantity a traveller
    // is choosing between anyway.
    if (scale) {
      var geom = scale.geomFor(t.slack_min);
      var bar = el("div", "pt-2 flex flex-col gap-1");
      var legend = el("div", "flex items-center justify-between gap-gutter-sm");
      legend.appendChild(el("span",
        "font-mono text-mono-sm text-dark-on-surface-variant tabular-nums",
        Q.bufferText(t.slack_min)));
      if (geom.clamped) {
        legend.appendChild(el("span",
          "font-mono text-mono-sm text-dark-on-surface-variant tabular-nums",
          "beyond " + scale.capText));
      }
      bar.appendChild(legend);

      var track = el("div", "ruler relative w-full h-1.5 "
        + "bg-dark-surface-container-highest rounded-full overflow-hidden");
      var span = el("span",
        "ruler-span aspect-fill absolute top-0 h-full rounded-full");
      span.setAttribute("data-side", geom.side);
      if (geom.clamped) span.setAttribute("data-clamped", "");
      span.style[geom.side === "early" ? "right" : "left"] = "50%";
      span.style.width = "0%";
      track.appendChild(span);
      track.appendChild(el("span", "ruler-stamp absolute top-0 h-full w-px "
        + "bg-dark-error left-1/2"));
      bar.appendChild(track);
      head.appendChild(bar);

      requestAnimationFrame(function () { span.style.width = geom.pct + "%"; });

      if (first) {
        head.appendChild(el("p",
          "font-body text-body-sm text-dark-on-surface-variant text-pretty pt-1",
          "The red line is your deadline, less the " + scale.lastMile
          + " minutes from the station. A bar to its left is time to spare; "
          + "to its right, you are late. Full width means "
          + scale.capText + " or more."));
      }
    }
    row.appendChild(head);

    // ---- the figures the API sent ----------------------------------------
    var figures = el("div", "lg:col-span-4 grid grid-cols-3 gap-gutter-md "
      + "border-t lg:border-t-0 lg:border-l border-dark-outline-variant "
      + "pt-gutter-md lg:pt-0 lg:pl-gutter-lg");
    /* With no validated history there is still the recent record, and it
       is the only evidence there is -- so it fills the tiles rather than
       hiding behind the run log. Every label says which record it came
       from: a count of a few trips is never dressed up as a rate over
       many, and no figure is combined with another. */
    var rc = (t.p_miss === null || t.p_miss === undefined) && t.recent
      ? t.recent : null;
    var mins = function (v) {
      return v === null || v === undefined ? "—" : Math.round(v) + " min";
    };
    if (rc) {
      var n = rc.trips_considered || 0;
      figures.appendChild(metric("Arrived in time",
        rc.observed_success_rate || "—", "aspect-ink", "recent journeys"));
      figures.appendChild(metric("Usual delay", mins(rc.median_delay_min),
        "aspect-ink", n === 1 ? "the one journey" : "half are worse",
        V3.delayAspect(rc.median_delay_min)));
      figures.appendChild(metric("Worst recent", mins(rc.worst_delay_min),
        "aspect-ink", "last " + (rc.window_days || 10) + " days",
        V3.delayAspect(rc.worst_delay_min)));
    } else {
      figures.appendChild(metric("On time for you", Q.onTimeText(t.p_miss),
        "aspect-ink", t.n_runs + " journeys"));
      figures.appendChild(metric("Usual delay", mins(t.median_delay),
        "aspect-ink", "half are worse", V3.delayAspect(t.median_delay)));
      figures.appendChild(metric("Worst in ten", mins(t.range_high),
        "aspect-ink", "9 in 10 beat this",
        V3.delayAspect(t.range_high)));
    }
    row.appendChild(figures);

    // ---- verdict, and the run log ----------------------------------------
    var call = el("div", "lg:col-span-3 flex items-center justify-between "
      + "lg:justify-end gap-gutter-md border-t lg:border-t-0 "
      + "border-dark-outline-variant pt-gutter-md lg:pt-0");
    var badge = el("span", "inline-flex items-center gap-1.5 px-3 py-1 "
      + "rounded-md font-label text-label-md border "
      + "aspect-wash aspect-ink aspect-edge");
    if (rb) {
      badge.appendChild(icon(GLYPH[rb.aspect] || GLYPH.unlit));
      badge.appendChild(document.createTextNode(rb.text));
    } else {
      badge.appendChild(icon(GLYPH[aspect] || GLYPH.unlit));
      badge.appendChild(document.createTextNode(t.verdict));
    }
    call.appendChild(badge);

    var details = el("div", "details-panel pt-gutter-md border-t "
      + "border-dark-outline-variant grid grid-cols-1 md:grid-cols-3 "
      + "gap-gutter-md");
    details.hidden = true;
    details.appendChild(tile("Journeys on record", String(t.n_runs)));
    details.appendChild(tile("Arrival spread",
      (t.range_low === null || t.range_low === undefined
        ? "—" : Math.round(t.range_low) + " min")
      + " to "
      + (t.range_high === null || t.range_high === undefined
        ? "—" : Math.round(t.range_high) + " min")));
    details.appendChild(tile("Cancelled",
      t.cancel_rate === null || t.cancel_rate === undefined
        ? "not recorded" : Q.riskText(t.cancel_rate) + " of journeys"));

    /* Filled on first expand, from /recommend. The three tiles above are the
       long record from /search; this is the recent one, beside it. */
    var recentSlot = el("div", "md:col-span-3");
    details.appendChild(recentSlot);
    var recentLoaded = false;

    var toggle = el("button", "toggle-details-btn inline-flex items-center "
      + "gap-1 px-3 py-1.5 rounded-md bg-dark-surface-container border "
      + "border-dark-outline-variant text-dark-on-surface-variant "
      + "hover:text-dark-primary hover:border-dark-primary font-label "
      + "text-label-md transition-colors duration-state-change "
      + "ease-state-change focus-visible:outline focus-visible:outline-2 "
      + "focus-visible:outline-dark-primary");
    toggle.type = "button";
    toggle.setAttribute("aria-expanded", "false");
    toggle.appendChild(el("span", null, "Run log"));
    var chevron = icon("expand_more");
    toggle.appendChild(chevron);
    toggle.addEventListener("click", function () {
      var open = toggle.getAttribute("aria-expanded") === "true";
      toggle.setAttribute("aria-expanded", open ? "false" : "true");
      details.hidden = open;
      chevron.textContent = open ? "expand_more" : "expand_less";
      if (open || recentLoaded || !params) return;
      recentLoaded = true;
      recentSlot.appendChild(el("p", "font-body text-body-sm "
        + "text-dark-on-surface-variant", "Reading the recent record…"));
      recentFor(params, t.boarding_date || params.date).then(function (res) {
        renderRecent(recentSlot, res.byTrain[t.train_number]);
      }).catch(function (err) {
        delete recent[recentKey(params, t.boarding_date || params.date)];
        recentLoaded = false;
        recentSlot.textContent = "";
        recentSlot.appendChild(el("p", "font-body text-body-sm "
          + "text-dark-on-surface-variant",
          "Could not read the recent record (" + err.message
          + "). The figures above are unaffected."));
      });
    });
    call.appendChild(toggle);
    row.appendChild(call);

    card.appendChild(details);
    return li;
  }

  /* The ruler measures slack, not clock time. Scheduled arrivals on this
     corridor span two days, so a shared time axis crowds every train into a
     thumbnail at one end; slack against the deadline is the quantity the
     traveller is actually choosing between. One scale for all trains, so the
     bars stay comparable, capped at 12 hours with a notched end beyond it. */
  function buildScale(data) {
    var slacks = data.trains
      .map(function (t) { return t.slack_min; })
      .filter(function (v) { return v !== null && v !== undefined; });
    if (!slacks.length) return null;
    var CAP = 720;
    var widest = Math.max.apply(null, slacks.map(Math.abs));
    var cap = Math.max(60, Math.min(widest, CAP));
    var lastMile = Q.clampLastMile(document.getElementById("lastmile").value);
    return {
      lastMile: lastMile,
      capText: Q.bufferText(cap).replace(" to spare", ""),
      geomFor: function (slack) {
        if (slack === null || slack === undefined) {
          return { side: "late", pct: 0, clamped: false };
        }
        var mag = Math.abs(slack);
        return {
          side: slack < 0 ? "late" : "early",
          pct: Math.min(mag, cap) / cap * 50,
          clamped: mag > cap
        };
      }
    };
  }


  /* /recommend nests the two records; /search is flat. This only moves
     fields. Nothing is recomputed, and a null stays null -- landing in the
     "not enough data" state already built for a thin record. */
  function asSearchShape(data) {
    return {
      contract_version: data.contract_version,
      data_version: data.index_newest_day,
      as_of: data.generated_at,
      deadline: data.deadline,
      context: data.context || { warnings: [] },
      message: data.message,
      trains: (data.trains || []).map(function (t) {
        var h = t.historical || {};
        var r = t.recent || {};
        return {
          train_number: t.train_number,
          train_name: t.train_name,
          dest_code: t.dest_code,
          sched_arrival: t.sched_arrival,
          slack_min: t.slack_min,
          p_miss: h.p_miss,
          status: h.status,
          n_runs: h.n_runs,
          median_delay: h.median_delay,
          p90_delay: h.p90_delay,
          range_low: h.range_low,
          range_high: h.range_high,
          cancel_rate: h.cancel_rate,
          verdict: h.verdict,
          // Off-corridor the API's reason IS the coverage note.
          reason: h.coverage === "outside_validated_history"
            ? null : (h.reason || null),
          warnings: t.warnings || [],
          is_cancelled: t.is_cancelled || false,
          // The half that IS available off-corridor. Dropping it was a bug:
          // the card said "no probability" and threw away the only evidence
          // the response carried.
          recent: t.recent || null
        };
      })
    };
  }

  /* ---- which day do you board? -----------------------------------------
     The form's date is the day you must ARRIVE: that is the fact a
     traveller has. Which day to board is arithmetic, done here.

     The lookback is read, not guessed: /legs reports a scheduled duration
     per train, so the longest sets it. Lucknow to Delhi needs one day
     back; Tirunelveli to Jammu Tawi runs 2.6 days and needs three.
     Assuming D-1 would hide every multi-day train on the network. */

  var MAX_LOOKBACK_DAYS = 4;   // longer than any scheduled run in the index

  /* UTC on the Y-M-D parts alone: local-time Date maths can shift a day
     across a DST boundary, and these are calendar dates, not instants. */
  function addDays(iso, n) {
    var p = String(iso).split("-");
    var d = new Date(Date.UTC(+p[0], +p[1] - 1, +p[2]));
    d.setUTCDate(d.getUTCDate() + n);
    return d.toISOString().slice(0, 10);
  }

  function dayLabel(iso) {
    var p = String(iso).split("-");
    var d = new Date(Date.UTC(+p[0], +p[1] - 1, +p[2]));
    return d.toLocaleDateString("en-GB",
      { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" });
  }

  function lookbackDays(params) {
    return fetch(V3.legsUrl(CFG.apiBase, params.from, params.to, params.date),
                 { headers: { accept: "application/json" } })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        var longest = ((d && d.trains) || []).reduce(function (a, t) {
          return Math.max(a, Number(t.duration_min) || 0);
        }, 0);
        if (!longest) return 1;
        return Math.min(MAX_LOOKBACK_DAYS, Math.ceil(longest / 1440));
      })
      // One day back still covers every overnight train, which is the
      // common case; a failed lookup must not lose those.
      .catch(function () { return 1; });
  }

  /* How much is known about a train, as a rank.

     Sorting on the number alone put a train with nothing recorded above
     one with five clean arrivals, because an absent figure sorts wherever
     you decide to put it. Evidence comes first instead: a reader should
     not have to scan past the unknowns to reach the trains that are
     actually known to work. */
  function evidenceRank(t) {
    if (t.p_miss !== null && t.p_miss !== undefined) return 0;  // validated
    var rc = t.recent;
    if (!rc || !rc.trips_considered) return 3;                  // nothing
    return rc.recommendable === false ? 2 : 1;                  // thin : solid
  }

  /* Arriving in time comes before everything: a train that cannot get you
     there is no use however well documented. Then the strength of the
     evidence, then how good the news is within that, then the tightest
     margin -- the latest you could leave and still make it. */
  function byConfidence(a, b) {
    var am = a.slack_min >= 0 ? 0 : 1;
    var bm = b.slack_min >= 0 ? 0 : 1;
    if (am !== bm) return am - bm;

    var ae = evidenceRank(a);
    var be = evidenceRank(b);
    if (ae !== be) return ae - be;

    /* Compared, never computed. Ordering two records does not need a rate
       to exist: "4 of 5 beats 3 of 5" is a.met * b.trips against
       b.met * a.trips, which is integer arithmetic on counts the API
       sent and invents no figure the page could then be tempted to show.
       The same for p_miss -- it is compared, not subtracted. */
    if (ae === 0) {
      if (a.p_miss !== b.p_miss) return a.p_miss < b.p_miss ? -1 : 1;
    } else if (ae === 1 || ae === 2) {
      var an = a.recent.trips_considered;
      var bn = b.recent.trips_considered;
      var lhs = (a.recent.met_deadline || 0) * bn;
      var rhs = (b.recent.met_deadline || 0) * an;
      if (lhs !== rhs) return rhs - lhs;             // better record first
      if (an !== bn) return bn - an;                 // 5 of 5 before 3 of 3
    }
    return (a.slack_min || 0) - (b.slack_min || 0);
  }

  /* One card per train, not per boarding day. Where a train can be caught
     on more than one day, keep the latest departure that still arrives in
     time, else the one that misses by least. */
  function bestOption(a, b) {
    var am = a.slack_min >= 0;
    var bm = b.slack_min >= 0;
    if (am !== bm) return am ? a : b;
    if (am) return a.slack_min <= b.slack_min ? a : b;
    return a.slack_min >= b.slack_min ? a : b;
  }

  function mergeDays(results) {
    var best = {};
    var head = null;
    results.forEach(function (res) {
      if (!res || !res.data) return;
      if (!head) head = res.data;
      (res.data.trains || []).forEach(function (t) {
        t.boarding_date = res.date;
        var k = t.train_number;
        best[k] = best[k] ? bestOption(t, best[k]) : t;
      });
    });
    if (!head) return null;
    var trains = Object.keys(best).map(function (k) { return best[k]; });
    trains.sort(byConfidence);
    var out = {};
    Object.keys(head).forEach(function (k) { out[k] = head[k]; });
    out.trains = trains;
    return out;
  }

  /* An ISO timestamp with microseconds and an offset is a machine's way of
     writing a time. These say the same thing the way a person would. */
  function niceDay(iso) {
    var d = new Date(String(iso).slice(0, 10) + "T00:00:00");
    return isNaN(d) ? iso : d.toLocaleDateString("en-GB",
      { day: "numeric", month: "short", year: "numeric" });
  }

  function niceMoment(iso) {
    var d = new Date(iso);
    if (isNaN(d)) return iso;
    return d.toLocaleDateString("en-GB", { day: "numeric", month: "short" })
      + ", " + d.toLocaleTimeString("en-GB",
        { hour: "2-digit", minute: "2-digit" }) + " IST";
  }

  function render(data, params, offCorridor) {
    hideSkeleton();
    trainsEl.textContent = "";
    if (!data.trains || !data.trains.length) {
      results.hidden = true;
      say(data.message
        || "We have no record of a train running between those two stations.",
        "error");
      return;
    }
    var scale = buildScale(data);
    data.trains.forEach(function (t, i) {
      trainsEl.appendChild(renderTrain(t, scale, i === 0, params));
    });
    resultsHead.textContent =
      data.trains.length + (data.trains.length === 1 ? " train, " : " trains, ")
      + params.from + " to " + params.to
      + ", to arrive by " + params.time + " on " + dayLabel(params.date)
      + (offCorridor ? ", best recent record first." : ", best chance first.");
    results.hidden = false;
    if (shell) shell.classList.remove("is-home");
    provenance.textContent =
      "Based on arrivals recorded up to " + niceDay(data.data_version)
      + " · worked out " + niceMoment(data.as_of)
      + (CFG.usingOverride ? " · reading from " + CFG.apiBase : "");
    say("");
  }

  function codeFor(field, typed) {
    var text = String(typed || "").trim().toUpperCase();
    var r = resolved[field];
    return (r && r.forQuery === text) ? r.code : text;
  }

  function explain(response, body) {
    if (body && typeof body.detail === "string") return body.detail;
    if (body && Array.isArray(body.detail) && body.detail.length) {
      return body.detail.map(function (d) { return d.msg || ""; }).join("; ");
    }
    return response.status >= 500
      ? "Something went wrong at our end. Try again in a moment."
      : "We could not work that one out. Check the stations and the date, "
        + "then try again.";
  }

  form.addEventListener("submit", function (ev) {
    ev.preventDefault();
    var params = {
      from: document.getElementById("from").value,
      to: document.getElementById("to").value,
      date: document.getElementById("date").value,
      time: document.getElementById("time").value,
      lastMileMin: document.getElementById("lastmile").value
    };
    if (!params.date || !params.time) {
      say("Pick a date and the time you need to be there.", "error");
      return;
    }
    /* A name typed into the field resolves to a code; the API takes codes.
       But only use that code if it belongs to what the field says RIGHT NOW
       -- otherwise the typed text goes as-is and the API decides, which is
       the honest outcome. Never search a station the user cannot see. */
    params.from = codeFor("from", params.from);
    params.to = codeFor("to", params.to);
    if (!params.from || !params.to) {
      say("Enter a station to leave from and one to arrive at.", "error");
      return;
    }
    if (params.from === params.to) {
      say("Those are the same station.", "error");
      return;
    }

    /* Two endpoints, chosen by what can answer for this pair. In the
       corridor /search carries the validated historical risk. Outside it
       /search answers 422 -- the corridor is fixed in the API, not here --
       while /recommend covers every station. So an off-corridor pair still
       gets its trains, recent record and arrival times; what it does not
       get is a probability, because none has been validated for it. The
       API says so itself, per train, and that wording is what is shown. */
    var corridor = Q.inCorridor(params.from, params.to);
    submit.disabled = true;
    say("Working out when you would need to board…");
    showSkeleton();

    lookbackDays(params)
      .then(function (back) {
        var dates = [];
        for (var i = back; i >= 0; i--) dates.push(addDays(params.date, -i));
        say(dates.length === 1
          ? "Checking trains boarding " + dayLabel(dates[0]) + "…"
          : "Checking trains boarding " + dayLabel(dates[0]) + " to "
            + dayLabel(dates[dates.length - 1]) + "…");
        return Promise.all(dates.map(function (bd) {
          var q = {
            from: params.from, to: params.to, date: bd,
            deadlineDate: params.date, time: params.time,
            lastMileMin: params.lastMileMin, trips: 5
          };
          var url = corridor
            ? Q.searchUrl(CFG.apiBase, q)
            : V3.recommendUrl(CFG.apiBase, q);
          return fetch(url, { headers: { accept: "application/json" } })
            .then(function (r) {
              return r.json().catch(function () { return null; })
                .then(function (b) {
                  if (!r.ok) throw new Error(explain(r, b));
                  if (!corridor) primeRecent(params, bd, b);
                  return { date: bd, data: corridor ? b : asSearchShape(b) };
                });
            })
            // A boarding day with nothing on it must not sink the rest.
            .catch(function (e) { return { date: bd, data: null, error: e }; });
        }));
      })
      .then(function (results) {
        var ok = results.filter(function (r) { return r.data; });
        if (!ok.length) {
          var first = results[0] && results[0].error;
          throw new Error(first ? first.message
            : "We have no record of a train running between those two "
              + "stations.");
        }
        render(mergeDays(ok), params, !corridor);
      })
      .catch(function (err) {
        hideSkeleton();
        results.hidden = true;
        say(err.message === "Failed to fetch"
          ? "We could not reach RailDrishti just now. It may be busy — "
            + "wait a moment and try again."
          : err.message, "error");
      })
      .then(function () { submit.disabled = false; });
  });

  // ------------------------------------------------------- design behaviour
  /* Both of these are the Stitch homepage's own inline scripts, moved here
     because the bundle may carry only its seven declared files. */

  (function typedHeadline() {
    var phrases = [
      "for your 9 AM deadline",
      "before you book a ticket",
      "backed by real arrivals"
    ];
    var node = document.getElementById("dynamic-headline-phrase");
    if (!node) return;
    if (window.matchMedia
        && window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;

    var phraseIndex = 0;
    var charIndex = phrases[0].length;
    var deleting = true;

    function tick() {
      var current = phrases[phraseIndex];
      if (deleting) {
        charIndex--;
        node.textContent = current.slice(0, charIndex);
        if (charIndex === 0) {
          deleting = false;
          phraseIndex = (phraseIndex + 1) % phrases.length;
          setTimeout(tick, 320);
        } else {
          setTimeout(tick, 28);
        }
      } else {
        charIndex++;
        node.textContent = current.slice(0, charIndex);
        if (charIndex === current.length) {
          deleting = true;
          setTimeout(tick, 2400);
        } else {
          setTimeout(tick, 48);
        }
      }
    }

    setTimeout(tick, 2200);
  }());

  (function swapStations() {
    var swap = document.getElementById("swap-stations-btn");
    var origin = document.getElementById("from");
    var dest = document.getElementById("to");
    if (!swap || !origin || !dest) return;
    /* The corridor's origins and destinations are different sets, so the two
       selects cannot simply trade values: an origin code is not offered as a
       destination. The button selects the counterpart where one exists and
       otherwise says so rather than silently doing nothing. */
    swap.addEventListener("click", function () {
      var wantedOrigin = dest.value;
      var wantedDest = origin.value;
      var canOrigin = Object.prototype.hasOwnProperty.call(Q.ORIGINS, wantedOrigin);
      var canDest = Object.prototype.hasOwnProperty.call(Q.DESTS, wantedDest);
      if (canOrigin && canDest) {
        origin.value = wantedOrigin;
        dest.value = wantedDest;
        say("");
      } else {
        say("This corridor runs one way: " + origin.value + " is an origin and "
          + dest.value + " a destination, so they cannot be exchanged.",
          "error");
      }
    });
  }());

}());
