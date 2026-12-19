/* GateTime — the page. Rendering only: every number shown here comes from the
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

  var Q = window.GateTimeQuery;
  var V3 = window.GateTimeV3;   // /recommend lives on the v3 client
  var CFG = window.GATETIME_CONFIG;

  var form = document.getElementById("form");
  var submit = document.getElementById("submit");
  var statusEl = document.getElementById("status");
  var results = document.getElementById("results");
  var resultsHead = document.getElementById("results-head");
  var trainsEl = document.getElementById("trains");
  var conditions = document.getElementById("conditions");
  var warningsEl = document.getElementById("warnings");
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

  function fill(select, options) {
    Object.keys(options).forEach(function (code) {
      var o = document.createElement("option");
      o.value = code;
      o.textContent = options[code] + " (" + code + ")";
      select.appendChild(o);
    });
  }

  fill(document.getElementById("from"), Q.ORIGINS);
  fill(document.getElementById("to"), Q.DESTS);
  document.getElementById("to").value = "NDLS";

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

  function metric(label, value, tone, note) {
    var cell = el("div", "flex flex-col gap-0.5");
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

  var recent = { key: null, promise: null, waiting: [] };

  function recentFor(params) {
    var key = params.from + "|" + params.to + "|" + params.date + "|"
      + params.time + "|" + params.lastMileMin;
    if (recent.key === key && recent.promise) return recent.promise;
    recent.key = key;
    recent.promise = Promise.resolve()
      .then(function () {
        return fetch(V3.recommendUrl(CFG.apiBase, {
          from: params.from, to: params.to, date: params.date,
          time: params.time, lastMileMin: params.lastMileMin, trips: 5
        }), { headers: { accept: "application/json" } });
      })
      .then(function (r) {
        if (!r.ok) throw new Error("HTTP " + r.status);
        return r.json();
      })
      .then(function (data) {
        var byTrain = {};
        (data.trains || []).forEach(function (t) { byTrain[t.train_number] = t; });
        return { byTrain: byTrain, note: data.evidence_note || null };
      });
    return recent.promise;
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
      slot.appendChild(tile("Recent arrivals", "not returned for this train"));
      return;
    }
    var r = entry.recent || {};
    var trips = r.trips || [];

    var box = el("div", "md:col-span-3 flex flex-col gap-gutter-sm");

    var head = el("div", "flex flex-wrap items-baseline justify-between "
      + "gap-gutter-sm");
    head.appendChild(el("span", "font-mono text-mono-sm "
      + "text-dark-on-surface-variant uppercase",
      "Recent " + (trips.length || r.trips_requested || 5) + " arrivals"));
    if (r.observed_success_rate) {
      head.appendChild(el("span",
        "font-mono text-mono-sm text-dark-on-surface tabular-nums",
        r.observed_success_rate + " met this deadline"));
    }
    box.appendChild(head);

    if (!trips.length) {
      box.appendChild(el("p", "font-body text-body-sm "
        + "text-dark-on-surface-variant",
        r.data_note || r.window_note
        || "No completed trips in the recent window."));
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

  function renderTrain(t, scale, first, params) {
    var aspect = Q.aspect(t.verdict);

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
    when.appendChild(el("span",
      "font-mono text-mono-md text-dark-on-surface tabular-nums",
      "arrives " + Q.clockText(t.sched_arrival) + " IST"));
    if (t.is_cancelled) {
      when.appendChild(el("span", "font-label text-label-md text-dark-error "
        + "px-2 py-0.5 rounded bg-dark-error-container/40", "cancelled"));
    }
    head.appendChild(when);

    head.appendChild(el("p",
      "font-body text-body-sm text-dark-on-surface-variant text-pretty",
      t.reason || ""));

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
    figures.appendChild(metric("Misses deadline", Q.riskText(t.p_miss),
      "aspect-ink", t.n_runs + " recorded runs"));
    figures.appendChild(metric("Median delay",
      t.median_delay === null || t.median_delay === undefined
        ? "—" : Math.round(t.median_delay) + " min",
      null, "typical run"));
    figures.appendChild(metric("Worst in ten",
      t.range_high === null || t.range_high === undefined
        ? "—" : Math.round(t.range_high) + " min",
      null, "90th percentile"));
    row.appendChild(figures);

    // ---- verdict, and the run log ----------------------------------------
    var call = el("div", "lg:col-span-3 flex items-center justify-between "
      + "lg:justify-end gap-gutter-md border-t lg:border-t-0 "
      + "border-dark-outline-variant pt-gutter-md lg:pt-0");
    var badge = el("span", "inline-flex items-center gap-1.5 px-3 py-1 "
      + "rounded-md font-label text-label-md border "
      + "aspect-wash aspect-ink aspect-edge");
    badge.appendChild(icon(GLYPH[aspect] || GLYPH.unlit));
    badge.appendChild(document.createTextNode(t.verdict));
    call.appendChild(badge);

    var details = el("div", "details-panel pt-gutter-md border-t "
      + "border-dark-outline-variant grid grid-cols-1 md:grid-cols-3 "
      + "gap-gutter-md");
    details.hidden = true;
    details.appendChild(tile("Recorded runs", t.n_runs + " in the window"));
    details.appendChild(tile("Arrival spread",
      (t.range_low === null || t.range_low === undefined
        ? "—" : Math.round(t.range_low) + " min")
      + " to "
      + (t.range_high === null || t.range_high === undefined
        ? "—" : Math.round(t.range_high) + " min")));
    details.appendChild(tile("Cancelled",
      t.cancel_rate === null || t.cancel_rate === undefined
        ? "not recorded" : Q.riskText(t.cancel_rate) + " of runs"));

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
      recentFor(params).then(function (res) {
        renderRecent(recentSlot, res.byTrain[t.train_number]);
      }).catch(function (err) {
        recent.key = null;
        recent.promise = null;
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

  function renderWarnings(ctx) {
    warningsEl.textContent = "";
    var list = (ctx && ctx.warnings) || [];
    if (!list.length) {
      conditions.hidden = true;
      return;
    }
    list.forEach(function (w) {
      var sev = w.severity || "info";
      var li = el("li", "flex items-start gap-gutter-sm rounded-md "
        + "bg-dark-surface-container p-gutter-md");
      li.setAttribute("data-severity", sev);
      li.appendChild(icon(sev === "warning" ? "warning" : "info"));
      var body = el("div", "flex flex-col gap-0.5");
      body.appendChild(el("p",
        "font-body text-body-md text-dark-on-surface",
        w.message || w.code));
      var src = [w.source, w.location].filter(Boolean).join(", ");
      if (src) {
        body.appendChild(el("p",
          "font-mono text-mono-sm text-dark-on-surface-variant", src));
      }
      li.appendChild(body);
      warningsEl.appendChild(li);
    });
    conditions.hidden = false;
  }

  function render(data, params) {
    trainsEl.textContent = "";
    if (!data.trains || !data.trains.length) {
      results.hidden = true;
      say(data.message || "No trains for that pair are in the dataset.", "error");
      renderWarnings(data.context);
      return;
    }
    var scale = buildScale(data);
    data.trains.forEach(function (t, i) {
      trainsEl.appendChild(renderTrain(t, scale, i === 0, params));
    });
    resultsHead.textContent =
      data.trains.length + " trains, " + params.from + " to " + params.to
      + " on " + params.date + ", ranked by the chance of missing "
      + params.time + ".";
    results.hidden = false;
    if (shell) shell.classList.remove("is-home");
    renderWarnings(data.context);
    provenance.textContent =
      "Contract v" + data.contract_version + " · history to "
      + data.data_version + " · assessed as of " + data.as_of
      + (CFG.usingOverride ? " · API override: " + CFG.apiBase : "");
    say("");
  }

  function explain(response, body) {
    if (body && typeof body.detail === "string") return body.detail;
    if (body && Array.isArray(body.detail) && body.detail.length) {
      return body.detail.map(function (d) { return d.msg || ""; }).join("; ");
    }
    return "The API answered " + response.status + ".";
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
    var url;
    try {
      url = Q.searchUrl(CFG.apiBase, params);
    } catch (err) {
      say(err.message, "error");
      return;
    }
    submit.disabled = true;
    say("Checking recorded arrivals for " + params.date + "…");
    fetch(url, { headers: { "accept": "application/json" } })
      .then(function (r) {
        return r.json().catch(function () { return null; }).then(function (b) {
          if (!r.ok) throw new Error(explain(r, b));
          return b;
        });
      })
      .then(function (data) { render(data, params); })
      .catch(function (err) {
        results.hidden = true;
        say(err.message === "Failed to fetch"
          ? "Could not reach the API at " + CFG.apiBase
            + ". It may be throttled; wait a moment and assess again."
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
