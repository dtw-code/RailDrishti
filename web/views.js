/* The two new views: recent-performance recommendations, and the per-train
 * retrospective report.
 *
 * Rendering only. Every number shown comes from the API exactly as the API
 * sent it; nothing here computes a risk, combines the two kinds of evidence,
 * or lets a weather reading touch a figure.
 */
(function () {
  "use strict";

  var V = window.GateTimeV3;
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

  function get(url) {
    return fetch(url, { headers: { "accept": "application/json" } })
      .then(function (r) {
        return r.json().then(function (body) {
          if (!r.ok) {
            throw new Error(body && body.detail ? body.detail :
                            "the API answered " + r.status);
          }
          return body;
        });
      });
  }

  // ---------------------------------------------------------------- tabs
  var panels = {};
  Array.prototype.forEach.call(document.querySelectorAll("[data-panel]"),
    function (p) { panels[p.getAttribute("data-panel")] = p; });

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
  var recForm = document.getElementById("rec-form");
  var recStatus = document.getElementById("rec-status");
  var recOut = document.getElementById("rec-out");

  function renderRecommendation(data) {
    recOut.textContent = "";
    var r = data.recommendation || {};

    var head = el("div", "pick");
    if (r.train_number) {
      head.appendChild(el("p", "pick-label", "Strongest recent performer"));
      head.appendChild(el("p", "pick-train",
        r.train_number + " · " + (r.train_name || "")));
      head.appendChild(el("p", "pick-reason", r.reason || ""));
      if (r.close_alternatives && r.close_alternatives.length) {
        head.appendChild(el("p", "pick-alt",
          "Also arriving within half an hour: " +
          r.close_alternatives.join(", ")));
      }
    } else {
      head.appendChild(el("p", "pick-label", "No train recommended"));
      head.appendChild(el("p", "pick-reason", r.reason || ""));
    }
    head.appendChild(el("p", "pick-rule", r.rule || ""));
    recOut.appendChild(head);

    var list = el("ol", "cards");
    (data.trains || []).forEach(function (t) {
      var rec = t.recent || {};
      var hist = t.historical || {};
      var li = el("li", "card");
      li.setAttribute("data-recommendable", rec.recommendable ? "yes" : "no");

      var top = el("div", "card-head");
      top.appendChild(el("span", "card-train",
        t.train_number + " · " + t.train_name));
      top.appendChild(el("span", "card-time",
        "due " + (t.sched_arrival || "").slice(11, 16) +
        " on " + (t.sched_arrival || "").slice(0, 10)));
      li.appendChild(top);

      /* The two kinds of evidence sit in two separate boxes and are never
       * shown as one figure. That is the brief's own rule, and the reason no
       * blended number exists anywhere in this file to render. */
      var recentBox = el("div", "evidence");
      recentBox.appendChild(el("h4", null, "Recent trips"));
      recentBox.appendChild(el("p", "evidence-lead", V.successText(rec)));
      var bits = el("dl", "facts");
      [["Median delay", V.delayText(rec.median_delay_min)],
       ["Worst recent", V.delayText(rec.worst_delay_min)],
       ["Buffer on the median", rec.buffer_min === null ||
         rec.buffer_min === undefined ? "—" :
         Math.round(rec.buffer_min) + " min"],
       ["Trips counted", rec.trips_considered + " of " + rec.trips_requested]
      ].forEach(function (pair) {
        bits.appendChild(el("dt", null, pair[0]));
        bits.appendChild(el("dd", null, pair[1]));
      });
      recentBox.appendChild(bits);
      var note = V.statusText(rec);
      if (note) recentBox.appendChild(el("p", "thin", note));
      if (rec.excluded_total) {
        var ex = Object.keys(rec.excluded || {}).filter(function (k) {
          return rec.excluded[k];
        }).map(function (k) {
          return rec.excluded[k] + " " + k.replace(/_/g, " ");
        });
        if (ex.length) {
          recentBox.appendChild(el("p", "excluded",
            "Not counted: " + ex.join(", ") + "."));
        }
      }
      recentBox.appendChild(el("p", "basis", rec.basis || ""));
      li.appendChild(recentBox);

      var histBox = el("div", "evidence");
      histBox.appendChild(el("h4", null, "Longer history"));
      if (hist.available) {
        histBox.appendChild(el("p", "evidence-lead",
          "Misses this deadline about " + V.riskText(hist.p_miss) +
          " of the time"));
        var hb = el("dl", "facts");
        [["Verdict", hist.verdict],
         ["Journeys analysed", String(hist.n_runs)],
         ["Median delay", V.delayText(hist.median_delay)],
         ["Expected arrival range", (hist.range_low === null ||
            hist.range_low === undefined) ? "—" :
            V.delayText(hist.range_low) + " to " + V.delayText(hist.range_high)]
        ].forEach(function (pair) {
          hb.appendChild(el("dt", null, pair[0]));
          hb.appendChild(el("dd", null, pair[1]));
        });
        histBox.appendChild(hb);
      } else {
        histBox.appendChild(el("p", "thin", hist.note ||
          "no validated history for this train and destination"));
      }
      li.appendChild(histBox);

      if (t.disagreement) {
        var dis = el("div", "disagree");
        dis.appendChild(el("p", null, t.disagreement.message));
        dis.appendChild(el("p", "basis", t.disagreement.note));
        li.appendChild(dis);
      }

      var actions = el("div", "card-actions");
      var btn = el("button", "linkish", "See its last journeys");
      btn.type = "button";
      btn.addEventListener("click", function () {
        document.getElementById("perf-train").value = t.train_number;
        showPanel("report");
        loadPerformance();
      });
      actions.appendChild(btn);
      li.appendChild(actions);

      list.appendChild(li);
    });
    recOut.appendChild(list);

    recOut.appendChild(el("p", "basis", data.evidence_note || ""));
    recOut.appendChild(el("p", "basis",
      "Index days " + (data.index_days || []).join(", ") +
      ". " + ((data.trains[0] && data.trains[0].recent.window_note) || "")));
    recOut.hidden = false;
  }

  if (recForm) {
    recForm.addEventListener("submit", function (e) {
      e.preventDefault();
      var url;
      try {
        url = V.recommendUrl(CFG.apiBase, {
          from: document.getElementById("rec-from").value,
          to: document.getElementById("rec-to").value,
          date: document.getElementById("rec-date").value,
          time: document.getElementById("rec-time").value,
          lastMileMin: document.getElementById("rec-lastmile").value
        });
      } catch (err) {
        recStatus.textContent = err.message;
        return;
      }
      recStatus.textContent = "Reading the recent journeys…";
      recOut.hidden = true;
      get(url).then(function (data) {
        recStatus.textContent = data.trains_found
          ? data.trains_found + " direct trains in the recent index."
          : (data.message || "No direct trains found.");
        if (data.trains_found) renderRecommendation(data);
      }).catch(function (err) {
        recStatus.textContent = err.message;
      });
    });
  }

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
        fig.appendChild(svg("circle", { cx: p.x, cy: p.y, r: 4,
                                        class: "progress-dot" }));
        var v = svg("text", { x: p.x, y: p.y - 9, class: "dot-label",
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
      tr.appendChild(el("td", null, V.delayText(s.arrival_delay_min)));
      tr.appendChild(el("td", null, V.delayText(s.departure_delay_min)));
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
    sec.appendChild(tbl);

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
    perfOut.hidden = true;
    get(url).then(function (data) {
      perfOut.textContent = "";
      if (!data.found) {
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
        " stations searchable · recent index " +
        c.recent_index.days_present.length + " days to " +
        c.index_newest_day + " · validated history only for " +
        c.historical_engine.validated_origins.join("/") + " → " +
        c.historical_engine.validated_destinations.join("/") + ".";
    }).catch(function () {
      cov.textContent = "";
    });
  }

  // Sensible defaults, so the page is usable without typing dates.
  var soon = new Date(Date.now() + 86400000).toISOString().slice(0, 10);
  ["rec-date", "perf-forecast-date"].forEach(function (id) {
    var n = document.getElementById(id);
    if (n && !n.value) n.value = soon;
  });
}());
