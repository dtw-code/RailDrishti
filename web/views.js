/* The two new views: recent-performance recommendations, and the per-train
 * retrospective report.
 *
 * Rendering only. Every number shown comes from the API exactly as the API
 * sent it; nothing here computes a risk, combines the two kinds of evidence,
 * or lets a weather reading touch a figure.
 */
(function () {
  "use strict";

  var V = window.RailDrishtiV3;
  var CFG = window.GATETIME_CONFIG;
  var SVGNS = "http://www.w3.org/2000/svg";

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = text;
    return n;
  }

  function svg(tag, attrs) {
    var n = document.createElementNS(SVGNS, tag);
    Object.keys(attrs || {}).forEach(function (k) {
      n.setAttribute(k, attrs[k]);
    });
    return n;
  }

  /* ---- skeletons -------------------------------------------------------

     The same idea as the assess tab's, applied to these two outputs: a
     placeholder built from the REAL wrappers, so it inherits the panel's
     border, radius, padding and gaps instead of restating them and drifting
     when they change. `.journey`, `.cx-head`, `.cx-risk` and `.cx-conn` are
     one shared panel rule in the stylesheet, which is why reusing the class
     names is enough to get the shape right.

     Both are sized well under what they stand in for -- these outputs are
     tall (a journey is ~887px, a whole feasibility answer ~2 400px) and a
     placeholder that guessed high would push the page down and then yank it
     back up. Reserving too little only ever settles downward by a little.

     `sk` is deliberately a local copy of app.js's: these two files already
     keep their own `el`, and a five-line helper is not worth a new global
     between them. */

  function sk(width, height) {
    var b = el("div", "sk");
    b.style.width = width;
    b.style.height = height + "px";
    return b;
  }

  function skRows(n, height, gap) {
    var box = el("div", null);
    box.style.display = "flex";
    box.style.flexDirection = "column";
    box.style.gap = (gap || 6) + "px";
    for (var i = 0; i < n; i++) box.appendChild(sk("100%", height));
    return box;
  }

  function showSkeleton(host, build) {
    if (!host) return;
    host.textContent = "";
    host.setAttribute("aria-busy", "true");
    host.setAttribute("aria-hidden", "true");
    build(host);
    host.hidden = false;
  }

  // Called however the request ends. The success paths empty the host
  // themselves; this exists so the ARIA state cannot outlive the wait.
  function endSkeleton(host) {
    if (!host) return;
    host.removeAttribute("aria-busy");
    host.removeAttribute("aria-hidden");
  }

  // One retrospective journey: its dated header, the four totals, the
  // where-time-went chart, and the first few rows of the stop table.
  function journeySkeleton() {
    var sec = el("section", "journey");
    var head = el("header", "journey-head");
    head.appendChild(sk("11rem", 20));
    head.appendChild(sk("5rem", 20));
    sec.appendChild(head);

    var totals = el("dl", "totals");
    for (var i = 0; i < 4; i++) {
      var dt = el("dt", null);
      dt.appendChild(sk("9rem", 13));
      var dd = el("dd", null);
      dd.appendChild(sk("4rem", 13));
      totals.appendChild(dt);
      totals.appendChild(dd);
    }
    sec.appendChild(totals);

    sec.appendChild(sk("100%", 140));   // the chart
    sec.appendChild(skRows(5, 13));     // the stop table
    return sec;
  }

  // Two journeys, where the form asks for three: fewer placeholders than
  // answers, never more.
  function perfSkeleton(host) {
    for (var i = 0; i < 2; i++) host.appendChild(journeySkeleton());
  }

  // The feasibility answer in outline: the verdict, the itinerary, the
  // riskiest connection, one connection panel.
  function cxSkeleton(host) {
    var head = el("div", "cx-head");
    head.appendChild(sk("14rem", 22));
    head.appendChild(sk("100%", 13));
    head.appendChild(sk("78%", 13));
    host.appendChild(head);

    var itin = el("ol", "cx-itin");
    for (var i = 0; i < 2; i++) {
      var li = el("li", null);
      li.appendChild(sk("70%", 15));
      itin.appendChild(li);
    }
    host.appendChild(itin);

    var risk = el("div", "cx-risk");
    risk.appendChild(sk("12rem", 18));
    risk.appendChild(sk("100%", 13));
    risk.appendChild(sk("58%", 13));
    host.appendChild(risk);

    var conn = el("section", "cx-conn");
    conn.appendChild(sk("10rem", 18));
    conn.appendChild(skRows(4, 13));
    host.appendChild(conn);
  }

  function get(url) {
    return fetch(url, { headers: { "accept": "application/json" } })
      .then(function (r) {
        return r.json().then(function (body) {
          if (!r.ok) {
            throw new Error(body && body.detail ? body.detail
              : (r.status >= 500
                  ? "Something went wrong at our end. Try again in a moment."
                  : "We could not work that one out. Check what you entered, "
                    + "then try again."));
          }
          return body;
        });
      });
  }

  // ---------------------------------------------------------------- tabs
  var panels = {};
  Array.prototype.forEach.call(document.querySelectorAll("[data-panel]"),
    function (p) { panels[p.getAttribute("data-panel")] = p; });

  /* The Recent-performance panel was removed from the page at R1, by the
     owner's decision that its job was covered elsewhere. Its renderer and
     form handler outlived it as unreachable code and are gone; the recent
     record now appears on the result cards themselves. Both are in the
     history if that screen ever returns. */

  function showPanel(name) {
    Object.keys(panels).forEach(function (k) {
      panels[k].hidden = (k !== name);
    });
    Array.prototype.forEach.call(document.querySelectorAll("[data-tab]"),
      function (b) {
        var on = b.getAttribute("data-tab") === name;
        b.setAttribute("aria-selected", on ? "true" : "false");
      });
  }

  Array.prototype.forEach.call(document.querySelectorAll("[data-tab]"),
    function (b) {
      b.addEventListener("click", function () {
        showPanel(b.getAttribute("data-tab"));
      });
    });

  // ------------------------------------------------- recent recommendations

  // ------------------------------------------------------- the train report
  var perfForm = document.getElementById("perf-form");
  var perfStatus = document.getElementById("perf-status");
  var perfOut = document.getElementById("perf-out");

  function renderChart(journey) {
    var width = 680, height = 220;
    var model = V.progressionPoints(journey.progression, width, height, 28);
    var fig = svg("svg", {
      viewBox: "0 0 " + width + " " + height,
      class: "progress-chart",
      role: "img",
      "aria-label": "Delay at each station, in minutes"
    });

    fig.appendChild(svg("line", {
      x1: 20, x2: width - 20, y1: model.zeroY, y2: model.zeroY,
      class: "axis-zero"
    }));
    var zlabel = svg("text", { x: 22, y: model.zeroY - 6, class: "axis-label" });
    zlabel.textContent = "on time";
    fig.appendChild(zlabel);

    var d = V.progressionPath(model.points);
    if (d) fig.appendChild(svg("path", { d: d, class: "progress-line" }));

    var every = Math.ceil(model.points.length / 14);
    model.points.forEach(function (p, idx) {
      p.i = idx;
      if (p.y === null) {
        var gap = svg("text", { x: p.x, y: model.zeroY + 16,
                                class: "gap-mark", "text-anchor": "middle" });
        gap.textContent = "?";
        fig.appendChild(gap);
      } else {
        // Colour only: the figure itself is printed unchanged beside it.
        fig.appendChild(svg("circle", { cx: p.x, cy: p.y, r: 4,
                                        class: "progress-dot",
                                        "data-aspect": V.delayAspect(p.minutes) }));
        var v = svg("text", { x: p.x, y: p.y - 9, class: "dot-label",
                              "data-aspect": V.delayAspect(p.minutes),
                              "text-anchor": "middle" });
        v.textContent = Math.round(p.minutes);
        fig.appendChild(v);
      }
      // A long-distance run has thirty-odd stops and every label would
      // overlap, so on a crowded route only every nth is written. The dots
      // and their values stay: thinning the labels must not thin the data.
      if (p.i % every === 0 || p.i === model.points.length - 1) {
        var s = svg("text", { x: p.x, y: height - 8, class: "station-label",
                              "text-anchor": "middle" });
        s.textContent = p.code;
        fig.appendChild(s);
      }
    });
    return fig;
  }

  function renderJourney(j) {
    var sec = el("section", "journey");
    sec.setAttribute("data-outcome", j.outcome);

    var h = el("header", "journey-head");
    h.appendChild(el("h3", null, "Started " + j.start_date));
    h.appendChild(el("span", "outcome", j.outcome.replace(/_/g, " ")));
    sec.appendChild(h);

    if (j.outcome !== "completed") {
      sec.appendChild(el("p", "thin", j.message || ""));
      return sec;
    }

    var t = j.totals || {};
    var sum = el("dl", "totals");
    [["Delay accumulated", V.delayText(t.delay_accumulated_min)],
     ["Time recovered", V.recoveredText(t.time_recovered_min)],
     ["Net change", V.delayText(t.net_change_min)],
     ["Arrived", V.delayText(t.final_arrival_delay_min)]
    ].forEach(function (pair) {
      sum.appendChild(el("dt", null, pair[0]));
      sum.appendChild(el("dd", null, pair[1]));
    });
    sec.appendChild(sum);

    if (t.identity_note) sec.appendChild(el("p", "basis", t.identity_note));
    sec.appendChild(renderChart(j));

    var tbl = el("table", "stops");
    var thead = el("thead");
    var hr = el("tr");
    ["#", "Station", "Arrived", "Departed", "Change", "Conditions"]
      .forEach(function (c) { hr.appendChild(el("th", null, c)); });
    thead.appendChild(hr);
    tbl.appendChild(thead);

    var tb = el("tbody");
    (j.stops || []).forEach(function (s) {
      var tr = el("tr");
      tr.appendChild(el("td", null, String(s.seq)));
      tr.appendChild(el("td", null,
        s.station_code + (s.station_name ? " · " + s.station_name : "")));
      var arr = el("td", null, V.delayText(s.arrival_delay_min));
      arr.setAttribute("data-aspect", V.delayAspect(s.arrival_delay_min));
      tr.appendChild(arr);
      var dep = el("td", null, V.delayText(s.departure_delay_min));
      dep.setAttribute("data-aspect", V.delayAspect(s.departure_delay_min));
      tr.appendChild(dep);
      var ch = (j.segments || []).filter(function (g) {
        return g.to === s.station_code && g.kind === "running";
      })[0];
      tr.appendChild(el("td", null, ch && ch.change_min !== null
        ? (ch.change_min > 0 ? "+" : "") + Math.round(ch.change_min) + " min"
        : "—"));
      var cond = el("td", "cond");
      cond.appendChild(el("span", null, V.visibilityText(s.weather) ||
        (s.weather_note || "")));
      if (s.weather_basis) {
        cond.appendChild(el("span", "basis",
          s.weather_basis === "actual"
            ? " at the hour it actually passed"
            : " at the scheduled hour"));
      }
      tr.appendChild(cond);
      tb.appendChild(tr);
    });
    tbl.appendChild(tb);
    /* The stop table scrolls on its own rather than widening the page.
       Its six mono columns need 342px of min-content (9 + 90 + 61 + 61 +
       46 + 75, measured at 375px); the journey panel offers 295px once its
       24px padding is taken off. A table-layout:auto table cannot shrink
       below min-content, so it used to spill 48px past the panel and 8px
       past the viewport, making the WHOLE page scroll sideways.

       Containing it here is the same answer the stylesheet already gives a
       wide mono row (.mono-row-scroll). Nothing is hidden: the columns stay
       and the table scrolls within the panel. At any width where 342px
       fits, overflow-x:auto shows no scrollbar and nothing changes. */
    var scroller = el("div", "stops-scroll");
    scroller.appendChild(tbl);
    sec.appendChild(scroller);

    var worst = (j.worst && j.worst.accumulated) || [];
    if (worst.length) {
      sec.appendChild(el("p", "worst", "Most delay was added on " +
        worst.map(function (w) {
          return w.label + " (+" + Math.round(w.change_min) + " min)";
        }).join(", ") + "."));
    }
    var saved = (j.worst && j.worst.recovered) || [];
    if (saved.length) {
      sec.appendChild(el("p", "worst", "Time was made up on " +
        saved.map(function (w) {
          return w.label + " (" + Math.round(w.change_min) + " min)";
        }).join(", ") + "."));
    }
    return sec;
  }

  function loadPerformance() {
    var train = document.getElementById("perf-train").value;
    var days = document.getElementById("perf-days").value;
    var url;
    try {
      url = V.performanceUrl(CFG.apiBase, train, days);
    } catch (err) {
      perfStatus.textContent = err.message;
      return;
    }
    perfStatus.textContent = "Reading journey records…";
    showSkeleton(perfOut, perfSkeleton);
    get(url).then(function (data) {
      endSkeleton(perfOut);
      perfOut.textContent = "";
      if (!data.found) {
        perfOut.hidden = true;
        perfStatus.textContent = data.message || "No journeys for this train.";
        return;
      }
      perfStatus.textContent = data.train_number + " · " + data.train_name +
        " — " + data.journeys_returned + " recent journeys.";
      (data.journeys || []).forEach(function (j) {
        perfOut.appendChild(renderJourney(j));
      });
      perfOut.appendChild(el("p", "basis", data.weather_note));
      perfOut.hidden = false;

      // The forecast is a second, clearly separate request: it is about a
      // future journey and must never be mistaken for what was recorded.
      var fdate = document.getElementById("perf-forecast-date").value;
      if (fdate) {
        get(V.forecastUrl(CFG.apiBase, data.train_number, fdate))
          .then(function (f) { perfOut.appendChild(renderForecast(f)); })
          .catch(function () { /* context only: its absence changes nothing */ });
      }
    }).catch(function (err) {
      endSkeleton(perfOut);
      perfOut.textContent = "";
      perfOut.hidden = true;
      perfStatus.textContent = err.message;
    });
  }

  function renderForecast(f) {
    var sec = el("section", "forecast");
    sec.appendChild(el("h3", null, "Forecast along this route on " +
      f.journey_date));
    if (!f.warnings.length) {
      sec.appendChild(el("p", "thin",
        "No fog or heavy precipitation forecast at the hours this train is " +
        "due at each station."));
    } else {
      var ul = el("ul", "warnings");
      f.warnings.forEach(function (w) {
        var li = el("li", "warning");
        li.setAttribute("data-severity", w.severity);
        li.appendChild(el("span", "warning-where", w.location));
        li.appendChild(el("span", "warning-text", w.message));
        var inside = w.detail && w.detail.train_inside_cell_from;
        if (inside) {
          li.appendChild(el("span", "basis", "this train is in that area " +
            inside.slice(11, 16) + "–" +
            w.detail.train_inside_cell_to.slice(11, 16)));
        }
        ul.appendChild(li);
      });
      sec.appendChild(ul);
    }
    sec.appendChild(el("p", "basis", f.effect_note));
    sec.appendChild(el("p", "basis", f.grid.note));
    return sec;
  }

  if (perfForm) {
    perfForm.addEventListener("submit", function (e) {
      e.preventDefault();
      loadPerformance();
    });
  }

  // ----------------------------------------------------------- coverage line
  var cov = document.getElementById("coverage-line");
  if (cov) {
    get(V.coverageUrl(CFG.apiBase)).then(function (c) {
      cov.textContent = c.stations.total.toLocaleString() +
        " stations · recent journeys from the last " +
        c.recent_index.days_present.length + " days, to " +
        c.index_newest_day + " · full percentages only for " +
        c.historical_engine.validated_origins.join("/") + " → " +
        c.historical_engine.validated_destinations.join("/") + ".";
    }).catch(function () {
      cov.textContent = "";
    });
  }

  // -------------------------------------------- feature 6: connecting journeys
  //
  // The leg builder and the feasibility report. Rendering only, like the rest
  // of this file: every count, every transfer minute and every verdict is
  // printed as the API sent it. There is no arithmetic here on a success rate
  // and nothing combines two connections into one figure -- the U5 checkpoint
  // greps this source for both.
  var cxLegs = document.getElementById("cx-legs");
  var cxStatus = document.getElementById("cx-status");
  var cxOut = document.getElementById("cx-out");
  var cxShape = document.getElementById("cx-shape");

  // Two legs to start with: the minimum a connecting journey can have. Station
  // and train codes are typed, and validated by the API against the station
  // master rather than by a list baked in here.
  var legState = [
    { from: "", to: "", train: "", buffer: 120 },
    { from: "", to: "", train: "", buffer: 60 }
  ];

  // The change-time field belongs to a named interchange, so it can only name
  // one once that station has been typed.
  function bufferLabel(to) {
    return to ? "Minimum change time at " + to + ", minutes"
              : "Minimum change time at the interchange, minutes";
  }

  function legField(label, value, cls, attrs) {
    var wrap = el("div", "field");
    var id = "cx-" + cls + "-" + Math.random().toString(36).slice(2, 8);
    var lab = el("label", null, label);
    lab.setAttribute("for", id);
    var input = el("input");
    input.id = id;
    input.value = value === null || value === undefined ? "" : value;
    input.className = cls;
    Object.keys(attrs || {}).forEach(function (k) {
      input.setAttribute(k, attrs[k]);
    });
    wrap.appendChild(lab);
    wrap.appendChild(input);
    return wrap;
  }

  function renderLegBuilder() {
    cxLegs.textContent = "";
    legState.forEach(function (leg, i) {
      var row = el("li", "leg-row");
      var head = el("p", "leg-label", "Leg " + (i + 1));
      row.appendChild(head);

      var from = legField("From", leg.from, "leg-from",
        { maxlength: "8", autocapitalize: "characters", spellcheck: "false",
          placeholder: "e.g. HWH" });
      // An interchange is one station, so a later leg's origin IS the previous
      // leg's destination. Letting it be typed twice is how an itinerary that
      // cannot exist gets built.
      if (i > 0) {
        from.querySelector("input").readOnly = true;
        from.querySelector("input").title =
          "this is where leg " + i + " ends, so it is not typed twice";
      }
      row.appendChild(from);
      row.appendChild(legField("To", leg.to, "leg-to",
        { maxlength: "8", autocapitalize: "characters", spellcheck: "false",
          placeholder: "e.g. BBS" }));
      row.appendChild(legField("Train", leg.train, "leg-train",
        { maxlength: "8", spellcheck: "false",
          placeholder: "e.g. 12419 — use \u201clist trains\u201d below" }));

      // The buffer belongs to the INTERCHANGE at the end of this leg, so the
      // last leg has none -- there is nothing to change onto after it.
      if (i < legState.length - 1) {
        row.appendChild(legField(
          bufferLabel(leg.to),
          leg.buffer, "leg-buffer",
          { type: "number", min: "0", max: "1440", step: "5" }));
      }

      var pick = el("button", "linkish", "list trains for this leg");
      pick.type = "button";
      pick.addEventListener("click", function () { listLegTrains(i); });
      row.appendChild(pick);
      var hint = el("p", "leg-hint");
      hint.className = "leg-hint";
      row.appendChild(hint);

      cxLegs.appendChild(row);
    });

    // An interchange is one station. readLegBuilder() already joins the chain
    // in state, but the form is not re-rendered while typing -- so without
    // this the next leg's origin and the change-time label went on naming a
    // station the traveller had already replaced.
    var rows = cxLegs.querySelectorAll(".leg-row");
    Array.prototype.forEach.call(rows, function (row, i) {
      var toInput = row.querySelector(".leg-to");
      if (!toInput) return;
      var buf = row.querySelector(".leg-buffer");
      var bufLabel = buf ? buf.parentNode.querySelector("label") : null;
      var next = rows[i + 1];
      toInput.addEventListener("input", function () {
        var v = toInput.value.trim().toUpperCase();
        if (next) {
          var nf = next.querySelector(".leg-from");
          if (nf) nf.value = v;
        }
        if (bufLabel) bufLabel.textContent = bufferLabel(v);
        readLegBuilder();
        describeShape();
      });
    });

    describeShape();
  }

  function readLegBuilder() {
    var rows = cxLegs.querySelectorAll(".leg-row");
    Array.prototype.forEach.call(rows, function (row, i) {
      var g = function (cls) {
        var n = row.querySelector("." + cls);
        return n ? n.value.trim() : "";
      };
      legState[i].from = g("leg-from").toUpperCase();
      legState[i].to = g("leg-to").toUpperCase();
      legState[i].train = g("leg-train").toUpperCase();
      if (i < legState.length - 1) legState[i].buffer = g("leg-buffer");
      // Keep the chain joined up as it is typed.
      if (i + 1 < legState.length) legState[i + 1].from = legState[i].to;
    });
  }

  function describeShape() {
    var stations = [legState[0].from || "—"];
    legState.forEach(function (l) { stations.push(l.to || "—"); });
    var n = legState.length - 1;
    cxShape.textContent = stations.join(" → ") + " — " + legState.length
      + " leg" + (legState.length === 1 ? "" : "s") + ", " + n
      + " interchange" + (n === 1 ? "" : "s") + ".";
  }

  function listLegTrains(i) {
    readLegBuilder();
    var row = cxLegs.querySelectorAll(".leg-row")[i];
    var hint = row.querySelector(".leg-hint");
    var date = document.getElementById("cx-date").value;
    hint.textContent = "looking…";
    get(V.legsUrl(CFG.apiBase, legState[i].from, legState[i].to, date))
      .then(function (d) {
        if (!d.trains_found) {
          hint.textContent = "We have no record of a train running "
            + d.from + " → " + d.to + " recently.";
          return;
        }
        hint.textContent = d.trains_found + " trains ran this leg: "
          + d.trains.slice(0, 6).map(function (t) {
              return t.train_number + " ("
                + (t.sched_departure ? t.sched_departure.slice(11, 16) : "?")
                + ", " + t.completed_runs_in_window + " completed)";
            }).join(", ")
          + (d.trains_found > 6 ? ", …" : "");
      })
      .catch(function (e) { hint.textContent = e.message; });
  }

  document.getElementById("cx-add").addEventListener("click", function () {
    readLegBuilder();
    if (legState.length >= 4) {
      cxStatus.textContent = "A connecting journey here has at most four legs, "
        + "which is three interchanges.";
      return;
    }
    cxStatus.textContent = "";
    var last = legState[legState.length - 1];
    last.buffer = last.buffer || 60;
    legState.push({ from: last.to, to: "", train: "", buffer: 60 });
    renderLegBuilder();
  });

  document.getElementById("cx-remove").addEventListener("click", function () {
    readLegBuilder();
    if (legState.length <= 2) {
      cxStatus.textContent = "A connecting journey needs at least two legs.";
      return;
    }
    cxStatus.textContent = "";
    legState.pop();
    renderLegBuilder();
  });

  document.getElementById("cx-go").addEventListener("click", function () {
    readLegBuilder();
    describeShape();
    var date = document.getElementById("cx-date").value;
    var journeys = document.getElementById("cx-journeys").value;
    var url;
    try {
      url = V.feasibilityUrl(CFG.apiBase, date,
        legState.map(function (l) {
          return { from: l.from, to: l.to, train: l.train };
        }),
        legState.slice(0, -1).map(function (l) { return l.buffer; }),
        journeys);
    } catch (e) {
      cxStatus.textContent = e.message;
      return;
    }
    cxStatus.textContent = "reconstructing the last " + journeys + " journeys…";
    showSkeleton(cxOut, cxSkeleton);
    get(url).then(function (d) {
      endSkeleton(cxOut);
      cxStatus.textContent = "";
      renderFeasibility(d);          // empties cxOut itself
      cxOut.hidden = false;
    }).catch(function (e) {
      endSkeleton(cxOut);
      cxOut.textContent = "";
      cxOut.hidden = true;
      cxStatus.textContent = e.message;
    });
  });

  function renderFeasibility(d) {
    cxOut.textContent = "";
    var ov = d.overall;

    // The headline is the WHOLE-JOURNEY count and says so, because the number
    // a traveller will remember must be the one about their journey and not
    // the one about their best connection.
    var head = el("div", "cx-head");
    head.setAttribute("data-aspect",
      ov.feasible === null ? "unknown" : (ov.feasible ? "good" : "bad"));
    head.appendChild(el("p", "cx-head-label", "Whole journey"));
    head.appendChild(el("p", "cx-head-rate", ov.overall_success_rate));
    head.appendChild(el("p", "cx-head-sub",
      "journeys reconstructed end to end that would have completed"));
    head.appendChild(el("p", "pick-reason", ov.verdict));
    if (ov.unreconstructable_note) {
      head.appendChild(el("p", "excluded", ov.unreconstructable_note));
    }
    if (ov.data_note) head.appendChild(el("p", "thin", ov.data_note));
    head.appendChild(el("p", "basis", ov.basis));
    cxOut.appendChild(head);

    // The itinerary as scheduled, with the derived dates visible.
    var itin = el("ol", "cx-itin");
    d.itinerary.legs.forEach(function (leg) {
      var li = el("li", "cx-leg");
      li.appendChild(el("span", "card-train",
        leg.train_number + " " + (leg.train_name || "")));
      li.appendChild(el("span", "card-time",
        leg.from + " " + (leg.sched_departure || "?").slice(11, 16)
        + " → " + leg.to + " " + (leg.sched_arrival || "?").slice(11, 16)
        + (leg.day_offset ? " (+" + leg.day_offset + "d)" : "")));
      li.appendChild(el("span", "cx-leg-date", leg.leg_date || ""));
      itin.appendChild(li);
    });
    cxOut.appendChild(itin);
    cxOut.appendChild(el("p", "basis", d.itinerary.derived_dates_note));

    if (d.riskiest_connection) {
      var risk = el("div", "cx-risk");
      risk.appendChild(el("p", "pick-label", "Riskiest connection"));
      risk.appendChild(el("p", "pick-train",
        d.riskiest_connection.at
        + (d.riskiest_connection.station_name
            ? " · " + d.riskiest_connection.station_name : "")));
      risk.appendChild(el("p", "pick-reason", d.riskiest_connection.why));
      risk.appendChild(el("p", "pick-rule", d.riskiest_connection.rule));
      cxOut.appendChild(risk);
    }

    d.connections.forEach(function (c) { cxOut.appendChild(renderConnection(c)); });
    cxOut.appendChild(renderJourneyStrip(d));
    cxOut.appendChild(renderJourneyWeather(d));
    cxOut.appendChild(el("p", "basis", d.evidence_note));
  }

  function renderConnection(c) {
    var box = el("section", "cx-conn");
    var h = el("header", "journey-head");
    h.appendChild(el("span", "card-train",
      "Change at " + c.at + (c.station_name ? " · " + c.station_name : "")));
    h.appendChild(el("span", "outcome", c.observed_success_rate));
    box.appendChild(h);

    var f = el("dl", "facts");
    function fact(k, v) {
      f.appendChild(el("dt", null, k));
      f.appendChild(el("dd", null, v));
    }
    fact("Scheduled change time", V.transferText(c.scheduled_transfer_min));
    fact("You asked for at least", c.required_buffer_min + " min");
    fact("Made", String(c.observed.made));
    fact("Missed", String(c.observed.missed));
    fact("Shortest observed", V.transferText(c.observed.min_transfer_min));
    fact("Median observed", V.transferText(c.observed.median_transfer_min));
    fact("Longest observed", V.transferText(c.observed.max_transfer_min));
    if (c.observed.insufficient) {
      fact("No record", String(c.observed.insufficient));
    }
    box.appendChild(f);
    if (c.data_note) box.appendChild(el("p", "thin", c.data_note));
    if (c.transfer_stats_note) {
      box.appendChild(el("p", "excluded", c.transfer_stats_note));
    }

    var t = el("table", "stops");
    var thead = el("thead");
    var hr = el("tr");
    ["Journey", "Arrived", "Connection left", "Change time", "Outcome"]
      .forEach(function (x) { hr.appendChild(el("th", null, x)); });
    thead.appendChild(hr);
    t.appendChild(thead);
    var tb = el("tbody");
    c.transfers.forEach(function (x) {
      var tr = el("tr");
      tr.appendChild(el("td", null, x.anchor_date));
      tr.appendChild(el("td", null,
        x.in_actual_arrival ? x.in_actual_arrival.slice(11, 16) : "—"));
      tr.appendChild(el("td", null,
        x.out_actual_departure ? x.out_actual_departure.slice(11, 16) : "—"));
      tr.appendChild(el("td", null, V.transferText(x.actual_transfer_min)));
      var out = el("td", null,
        x.made === null ? "no record" : (x.made ? "made" : "missed"));
      out.setAttribute("data-aspect",
        x.made === null ? "unknown" : (x.made ? "good" : "bad"));
      tr.appendChild(out);
      tb.appendChild(tr);
      if (x.reason || x.note) {
        var rr = el("tr", "reason");
        var td = el("td", null, x.reason || x.note);
        td.setAttribute("colspan", "5");
        rr.appendChild(td);
        tb.appendChild(rr);
      }
    });
    t.appendChild(tb);
    var scroller = el("div", "cx-scroll");
    scroller.appendChild(t);
    box.appendChild(scroller);
    return box;
  }

  function renderJourneyStrip(d) {
    var box = el("section", "cx-journeys");
    box.appendChild(el("p", "pick-label",
      "Each journey, walked end to end"));
    box.appendChild(el("p", "basis",
      "Each row is one real journey in chronological alignment. A journey "
      + "counts only if its own legs ran and its own transfers held."));
    var ol = el("ol", "cards");
    d.journeys.forEach(function (j) {
      var li = el("li", "card");
      li.setAttribute("data-aspect", V.outcomeAspect(j.outcome));
      var h = el("div", "card-head");
      h.appendChild(el("span", "card-train", j.anchor_date));
      h.appendChild(el("span", "outcome", V.outcomeText(j.outcome)));
      li.appendChild(h);
      li.appendChild(el("p", "card-time",
        j.connections_made + " of " + j.connections_total
        + " transfers made" + (j.first_failure_at
            ? ", broke at " + j.first_failure_at : "")));
      j.unusable_legs.forEach(function (u) {
        li.appendChild(el("p", "excluded",
          "leg " + u.seq + " (" + u.train_number + "): " + u.reason));
      });
      ol.appendChild(li);
    });
    box.appendChild(ol);
    return box;
  }

  function renderJourneyWeather(d) {
    var box = el("section", "conditions");
    box.appendChild(el("p", "pick-label", "Conditions along the journey"));
    var any = false;
    d.weather.legs.forEach(function (leg) {
      if (!leg.warnings.length) return;
      any = true;
      box.appendChild(el("p", "warning-where",
        "Leg " + leg.seq + " · " + leg.from + " → " + leg.to
        + " · train " + leg.train_number));
      var ul = el("ul", "warnings");
      leg.warnings.forEach(function (w) {
        var li = el("li", "warning");
        li.setAttribute("data-severity", w.severity);
        li.appendChild(el("span", "warning-where", w.location));
        li.appendChild(el("span", null, w.message));
        li.appendChild(el("span", "detail",
          w.kind + " · " + w.source
          + (w.observed_at ? " · for " + w.observed_at.slice(0, 16) : "")));
        ul.appendChild(li);
      });
      box.appendChild(ul);
    });
    if (!any) {
      box.appendChild(el("p", "conditions-note",
        "No adverse-weather warning on any leg of this journey at the hours "
        + "these trains are expected to pass."));
    }
    box.appendChild(el("p", "conditions-note", d.weather.effect_note));
    return box;
  }

  renderLegBuilder();

  // Sensible defaults, so the page is usable without typing dates.
  var soon = new Date(Date.now() + 86400000).toISOString().slice(0, 10);
  ["rec-date", "perf-forecast-date", "cx-date"].forEach(function (id) {
    var n = document.getElementById(id);
    if (n && !n.value) n.value = soon;
  });
}());
