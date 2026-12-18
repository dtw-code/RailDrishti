/* GateTime — the page. Rendering only: every number shown here comes from the
 * API exactly as the API sent it. Nothing is rounded into a different verdict,
 * and nothing is computed client-side except layout. */
(function () {
  "use strict";

  var Q = window.GateTimeQuery;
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

  function say(message, kind) {
    statusEl.textContent = message || "";
    if (kind) statusEl.setAttribute("data-kind", kind);
    else statusEl.removeAttribute("data-kind");
  }

  function minutesBetween(a, b) {
    return (new Date(b) - new Date(a)) / 60000;
  }

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = text;
    return n;
  }

  function renderTrain(t, scale, first) {
    var li = el("li", "train");
    li.setAttribute("data-aspect", Q.aspect(t.verdict));

    li.appendChild(el("span", "lamp"));

    var name = el("p", "name");
    name.appendChild(el("span", "number", t.train_number + " "));
    name.appendChild(document.createTextNode(t.train_name || ""));
    li.appendChild(name);

    var call = el("p", "call", t.verdict);
    call.appendChild(el("span", "risk",
      t.verdict === "Not enough data"
        ? "only " + t.n_runs + " past runs"
        : "misses your deadline " + Q.riskText(t.p_miss) + " of the time"));
    li.appendChild(call);

    var detail = el("div", "detail");
    detail.appendChild(el("p", "reason", t.reason || ""));
    var facts = [];
    facts.push("arrives " + Q.clockText(t.sched_arrival));
    if (t.slack_min !== null && t.slack_min !== undefined) {
      facts.push(Q.bufferText(t.slack_min));
    }
    if (t.median_delay !== null && t.median_delay !== undefined) {
      facts.push("usually " + Math.round(t.median_delay) + " min late");
    }
    if (t.range_high !== null && t.range_high !== undefined) {
      facts.push("worst one run in ten, " + Math.round(t.range_high) + " min");
    }
    facts.push(t.n_runs + " recorded runs");
    detail.appendChild(el("p", "facts", facts.join(" · ")));
    li.appendChild(detail);

    if (scale) {
      var ruler = el("div", "ruler");
      var span = el("span", "span");
      var geom = scale.geomFor(t.slack_min);
      span.setAttribute("data-side", geom.side);
      if (geom.clamped) span.setAttribute("data-clamped", "");
      span.style[geom.side === "early" ? "right" : "left"] = "50%";
      span.style.width = "0%";
      ruler.appendChild(span);
      ruler.appendChild(el("span", "stamp"));
      li.appendChild(ruler);
      requestAnimationFrame(function () { span.style.width = geom.pct + "%"; });
      if (first) {
        li.appendChild(el("div", "ruler-key",
          "The red line is your deadline, less the " + scale.lastMile
          + " minutes from the station. A bar to its left is time to spare; "
          + "to its right, you are late. Full width means "
          + scale.capText + " or more."));
      }
    }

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
      var li = el("li", "warning");
      li.setAttribute("data-severity", w.severity || "info");
      li.appendChild(el("p", null, w.message || w.code));
      var src = [w.source, w.location].filter(Boolean).join(", ");
      if (src) li.appendChild(el("p", "src", src));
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
      trainsEl.appendChild(renderTrain(t, scale, i === 0));
    });
    resultsHead.textContent =
      data.trains.length + " trains, " + params.from + " to " + params.to
      + " on " + params.date + ", ranked by the chance of missing "
      + params.time + ".";
    results.hidden = false;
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
}());
