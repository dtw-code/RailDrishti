/* Query building and formatting for the contract v3 routes.
 *
 * Separate from query.js on purpose: query.js is the frozen v2 client and its
 * behaviour is asserted by checkpoint A5. This file is the new surface, and it
 * is equally free of DOM access so the U3 checkpoint can run it under node and
 * assert the things that actually break:
 *   - the deadline's "+05:30" must be percent-encoded, or it arrives as a
 *     space and the deadline silently moves hours earlier (the A2 finding);
 *   - an observed success rate is a STRING from the API and must be printed,
 *     never parsed into a number and never turned into a percentage;
 *   - a null delay is a gap in the record, drawn as a gap, never as zero.
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.RailDrishtiV3 = factory();
}(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  var IST = "+05:30";

  function base(url) {
    return String(url || "").replace(/\/+$/, "");
  }

  function deadlineIso(dateStr, timeStr) {
    var t = /^\d{2}:\d{2}$/.test(timeStr) ? timeStr + ":00" : timeStr;
    return dateStr + "T" + t + IST;
  }

  function code(value, field) {
    var c = String(value || "").trim().toUpperCase();
    if (!/^[A-Z0-9]{1,8}$/.test(c)) throw new Error("bad " + field + ": " + value);
    return c;
  }

  function recommendUrl(apiBase, p) {
    var q = new URLSearchParams();
    q.set("from", code(p.from, "from"));
    q.set("to", code(p.to, "to"));
    q.set("date", p.date);
    // URLSearchParams percent-encodes the "+". Built by hand, it would not.
    // p.date is the day you BOARD; the deadline may fall on a later
    // one, so it carries its own date and falls back to the old
    // behaviour when none is given.
    q.set("deadline", deadlineIso(p.deadlineDate || p.date, p.time));
    q.set("last_mile_min", String(Math.max(0, Math.min(600,
      Math.round(Number(p.lastMileMin) || 0)))));
    if (p.trips) q.set("trips", String(p.trips));
    return base(apiBase) + "/recommend?" + q.toString();
  }

  function performanceUrl(apiBase, trainNumber, days) {
    var q = new URLSearchParams();
    q.set("days", String(Math.max(1, Math.min(7, Math.round(Number(days) || 3)))));
    return base(apiBase) + "/trains/" + encodeURIComponent(
      code(trainNumber, "train")) + "/performance?" + q.toString();
  }

  function forecastUrl(apiBase, trainNumber, date) {
    var q = new URLSearchParams();
    q.set("train", code(trainNumber, "train"));
    q.set("date", date);
    return base(apiBase) + "/forecast?" + q.toString();
  }

  function stationsUrl(apiBase, q, limit) {
    var p = new URLSearchParams();
    p.set("q", String(q || ""));
    p.set("limit", String(limit || 20));
    return base(apiBase) + "/stations?" + p.toString();
  }

  function legsUrl(apiBase, from, to, date) {
    return base(apiBase) + "/legs"
      + "?from=" + encodeURIComponent(code(from, "from"))
      + "&to=" + encodeURIComponent(code(to, "to"))
      + "&date=" + encodeURIComponent(String(date || ""));
  }

  /* Feature 6. `legs` is [{from, to, train}]; `buffers` is one number per
   * interchange, so legs.length - 1 of them. Every component is encoded, which
   * is the A5 rule applied to a repeated parameter rather than to a timestamp:
   * the station and train codes are alphanumeric, but encoding them here means
   * a malformed entry is rejected by the API with a message naming the leg
   * instead of silently changing the query's shape.
   */
  function feasibilityUrl(apiBase, date, legs, buffers, journeys) {
    if (!legs || legs.length < 2) {
      throw new Error("a connecting journey needs at least two legs");
    }
    if (legs.length > 4) {
      throw new Error("a connecting journey has at most four legs");
    }
    if (!buffers || buffers.length !== legs.length - 1) {
      throw new Error("one transfer buffer is needed for each interchange");
    }
    var q = ["date=" + encodeURIComponent(String(date || ""))];
    legs.forEach(function (leg, i) {
      var spec = code(leg.from, "leg " + (i + 1) + " from") + "-"
               + code(leg.to, "leg " + (i + 1) + " to") + "-"
               + code(leg.train, "leg " + (i + 1) + " train");
      q.push("leg=" + encodeURIComponent(spec));
    });
    buffers.forEach(function (b) {
      q.push("buffer=" + encodeURIComponent(String(parseInt(b, 10) || 0)));
    });
    if (journeys) q.push("journeys=" + encodeURIComponent(String(journeys)));
    return base(apiBase) + "/feasibility?" + q.join("&");
  }

  /* The transfer time the API measured, printed as it sent it. A negative
   * value is not a short transfer: the connecting train had already gone, and
   * saying "-185 min" to a traveller is arithmetic nobody can act on.
   */
  function transferText(minutes) {
    if (minutes === null || minutes === undefined) return "not measurable";
    if (minutes < 0) return "already gone (" + Math.abs(minutes) + " min before)";
    return minutes + " min";
  }

  /* The journey outcome, in words. A three-way distinction, never two: "did
   * not complete" and "cannot be reconstructed" are different answers.
   */
  function outcomeText(outcome) {
    if (outcome === "all_connections_made") return "all transfers made";
    if (outcome === "connection_missed") return "a transfer was missed";
    if (outcome === "incomplete_record") return "record incomplete";
    return String(outcome || "");
  }

  /** The signal aspect of a delay, for colour only.

     This classifies a number the API already sent; it does not produce one.
     Nothing downstream reads the result as a quantity -- it selects a CSS
     custom property and nothing else -- so a station's figure is never
     altered by the colour it is drawn in.

     The thresholds are read off the Stitch report screen, which paints 0 and
     -15 green, 42/44/60 amber and 79 red. */
  function delayAspect(minutes) {
    if (minutes === null || minutes === undefined) return "unlit";
    if (minutes <= 15) return "go";
    if (minutes <= 75) return "caution";
    return "stop";
  }

  function outcomeAspect(outcome) {
    if (outcome === "all_connections_made") return "good";
    if (outcome === "connection_missed") return "bad";
    return "unknown";
  }

  function coverageUrl(apiBase) {
    return base(apiBase) + "/coverage";
  }

  /** Minutes as "1h 24m late" / "6m early" / "on time". A null is a gap. */
  function delayText(minutes) {
    if (minutes === null || minutes === undefined) return "not reported";
    var m = Math.round(minutes);
    if (m === 0) return "on time";
    var late = m > 0;
    var a = Math.abs(m);
    var h = Math.floor(a / 60);
    var rest = a % 60;
    var span = h ? h + "h " + (rest ? rest + "m" : "") : rest + "m";
    return span.trim() + (late ? " late" : " early");
  }

  /* The historical engine's p_miss, as a percentage for display. It lives
   * here, beside the other formatters, so the renderer holds no arithmetic on
   * a probability at all -- the same separation query.js keeps for v2. A null
   * is "not enough data", never 0%. */
  /** p_miss, read as the traveller asks it. 100 minus the ROUNDED miss
     figure, so the two always agree wherever both appear. riskText stays:
     a cancellation rate is a risk and reads as one. */
  function onTimeText(pMiss) {
    if (pMiss === null || pMiss === undefined) return "not enough data";
    return (100 - Math.round(pMiss * 100)) + "%";
  }

  function riskText(pMiss) {
    if (pMiss === null || pMiss === undefined) return "not enough data";
    return Math.round(pMiss * 100) + "%";
  }

  /* Recovered time is a magnitude, not a lateness: "2h 43m made up" rather
   * than delayText's "2h 43m early", which would read as an early arrival. */
  function recoveredText(minutes) {
    if (minutes === null || minutes === undefined) return "\u2014";
    var m = Math.round(Math.abs(minutes));
    if (!m) return "none";
    var h = Math.floor(m / 60);
    var rest = m % 60;
    return (h ? h + "h " + (rest ? rest + "m" : "") : rest + "m").trim()
      + " made up";
  }

  /* The API sends "3 of 4" as a string, by contract. This prints it and does
   * not parse it: four journeys are a count, and a percentage here would
   * invite a reader to treat an observation as a validated probability. */
  function successText(recent) {
    if (!recent) return "";
    if (!recent.trips_considered) return "no completed trips in the window";
    return recent.observed_success_rate + " recent trips met your deadline";
  }

  /** Data status -> a phrase a traveller can act on. */
  function statusText(recent) {
    if (!recent) return "";
    switch (recent.data_status) {
      case "complete_recent_record": return "";
      case "partial_recent_record":
        return "only " + recent.trips_considered + " completed trips available";
      case "thin_recent_record":
      case "no_recent_record":
        return recent.data_note || "too few completed trips to recommend on";
      default: return "";
    }
  }

  function visibilityText(weather) {
    if (!weather || weather.visibility_m === null ||
        weather.visibility_m === undefined) return "";
    var m = weather.visibility_m;
    if (m < 200) return "dense fog, about " + Math.round(m) + " m";
    if (m < 1000) return "fog, about " + Math.round(m) + " m";
    if (m < 2000) return "mist, about " + Math.round(m) + " m";
    return "clear, " + (m >= 1000 ? (m / 1000).toFixed(1) + " km" : m + " m");
  }

  /* Points for the station-wise progression chart.
   *
   * A stop with no reported arrival produces a point with y === null, and the
   * renderer breaks the line there. Interpolating across it would draw a delay
   * that was never recorded -- the same rule the API keeps when it refuses to
   * claim the accumulation identity across a gap. */
  function progressionPoints(progression, width, height, pad) {
    var p = pad === undefined ? 24 : pad;
    var pts = (progression || []).map(function (s, i) {
      var y = s.arrival_delay_min;
      if (y === null || y === undefined) y = s.departure_delay_min;
      return {
        i: i,
        code: s.station_code,
        minutes: (y === null || y === undefined) ? null : y
      };
    });
    var values = pts.filter(function (q) { return q.minutes !== null; })
                    .map(function (q) { return q.minutes; });
    var max = values.length ? Math.max.apply(null, values) : 0;
    var min = values.length ? Math.min.apply(null, values) : 0;
    var lo = Math.min(0, min);
    var hi = Math.max(max, lo + 10);
    var n = Math.max(1, pts.length - 1);
    return {
      lo: lo, hi: hi,
      zeroY: height - p - ((0 - lo) / (hi - lo)) * (height - 2 * p),
      points: pts.map(function (q) {
        return {
          code: q.code,
          minutes: q.minutes,
          x: p + (q.i / n) * (width - 2 * p),
          y: q.minutes === null ? null
            : height - p - ((q.minutes - lo) / (hi - lo)) * (height - 2 * p)
        };
      })
    };
  }

  /** SVG path with gaps: a null starts a new subpath rather than a straight lie. */
  function progressionPath(points) {
    var d = "";
    var pen = false;
    (points || []).forEach(function (q) {
      if (q.y === null) { pen = false; return; }
      d += (pen ? " L " : " M ") + q.x.toFixed(1) + " " + q.y.toFixed(1);
      pen = true;
    });
    return d.trim();
  }

  return {
    IST: IST,
    deadlineIso: deadlineIso,
    recommendUrl: recommendUrl,
    performanceUrl: performanceUrl,
    forecastUrl: forecastUrl,
    stationsUrl: stationsUrl,
    legsUrl: legsUrl,
    feasibilityUrl: feasibilityUrl,
    transferText: transferText,
    outcomeText: outcomeText,
    outcomeAspect: outcomeAspect,
    delayAspect: delayAspect,
    coverageUrl: coverageUrl,
    delayText: delayText,
    recoveredText: recoveredText,
    riskText: riskText,
    onTimeText: onTimeText,
    successText: successText,
    statusText: statusText,
    visibilityText: visibilityText,
    progressionPoints: progressionPoints,
    progressionPath: progressionPath
  };
}));
