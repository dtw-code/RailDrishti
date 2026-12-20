/* Query building and formatting for RailDrishti.
 *
 * Deliberately free of DOM access so the checkpoint can run it under node and
 * assert the things that actually break:
 *   - a deadline offset whose "+" is not percent-encoded becomes a SPACE in a
 *     query string, which pandas parses into a time hours earlier than the one
 *     the traveller typed. The API rejects that (422), but the client must not
 *     send it in the first place. This is the A2 finding, client side.
 *   - p_miss is null for insufficient_data. "0%" would be a lie and "NaN%" an
 *     embarrassment; it reads as "not enough data".
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.RailDrishtiQuery = factory();
}(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  // The corridor is fixed for this release; these mirror gatetime/config.py.
  var ORIGINS = {
    LKO: "Lucknow Charbagh",
    LJN: "Lucknow Junction",
    AMV: "Aishbagh"
  };
  var DESTS = {
    NDLS: "New Delhi",
    DLI: "Delhi Junction",
    NZM: "Hazrat Nizamuddin",
    ANVT: "Anand Vihar Terminal",
    DEE: "Delhi Sarai Rohilla"
  };

  var IST = "+05:30";

  function base(url) {
    return String(url || "").replace(/\/+$/, "");
  }

  /** "2026-12-20" + "09:00" -> "2026-12-20T09:00:00+05:30" (unencoded). */
  function deadlineIso(dateStr, timeStr) {
    var t = /^\d{2}:\d{2}$/.test(timeStr) ? timeStr + ":00" : timeStr;
    return dateStr + "T" + t + IST;
  }

  function clampLastMile(value) {
    var n = Math.round(Number(value));
    if (!isFinite(n) || n < 0) return 0;
    return n > 600 ? 600 : n;
  }

  /** Is this pair inside the history the Tier 1 engine was validated on?

     ORIGINS and DESTS stay exactly as they were: /search really does reject
     anything else, with a 422, so searchUrl's guard below is the truth and
     not a client-side opinion. This only lets the page ASK the question
     before it sends a request it knows will fail, and choose the endpoint
     that can answer for the pair it was given. */
  function inCorridor(from, to) {
    return Object.prototype.hasOwnProperty.call(ORIGINS, String(from || "").toUpperCase())
      && Object.prototype.hasOwnProperty.call(DESTS, String(to || "").toUpperCase());
  }

  function searchUrl(apiBase, p) {
    if (!(p.from in ORIGINS)) throw new Error("unknown origin: " + p.from);
    if (!(p.to in DESTS)) throw new Error("unknown destination: " + p.to);
    var q = new URLSearchParams();
    q.set("from", p.from);
    q.set("to", p.to);
    q.set("date", p.date);
    // URLSearchParams encodes "+" as %2B. Built by hand, it would not.
    // p.date is the day you BOARD; the deadline may fall on a later
    // one, so it carries its own date and falls back to the old
    // behaviour when none is given.
    q.set("deadline", deadlineIso(p.deadlineDate || p.date, p.time));
    q.set("last_mile_min", String(clampLastMile(p.lastMileMin)));
    return base(apiBase) + "/search?" + q.toString();
  }

  function healthUrl(apiBase) {
    return base(apiBase) + "/health";
  }

  /** Verdict -> signal aspect. Every verdict the engine can return is here. */
  function aspect(verdict) {
    switch (verdict) {
      case "Safe": return "go";
      case "Risky": return "caution";
      case "Don't take": return "stop";
      case "Not enough data": return "unlit";
      default: return "unlit";
    }
  }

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

  /** Signed minutes of buffer as "3h 20m early" / "6h 45m late". */
  function bufferText(slackMin) {
    if (slackMin === null || slackMin === undefined) return "";
    var late = slackMin < 0;
    var m = Math.abs(Math.round(slackMin));
    var h = Math.floor(m / 60);
    var rest = m % 60;
    var span = h ? h + "h " + rest + "m" : rest + "m";
    return span + (late ? " past your deadline" : " to spare");
  }

  function clockText(iso) {
    if (!iso) return "";
    var m = /T(\d{2}):(\d{2})/.exec(iso);
    return m ? m[1] + ":" + m[2] : "";
  }

  return {
    ORIGINS: ORIGINS, DESTS: DESTS, IST: IST,
    inCorridor: inCorridor,
    deadlineIso: deadlineIso, clampLastMile: clampLastMile,
    searchUrl: searchUrl, healthUrl: healthUrl,
    aspect: aspect, riskText: riskText, onTimeText: onTimeText,
    bufferText: bufferText,
    clockText: clockText
  };
}));
