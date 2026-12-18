/* Where the frontend looks for the API.
 *
 * The deployed gateway URL ships in the bundle. A5's named failure mode is a
 * built bundle that points at localhost, so localhost is not the default and
 * is not a fallback: it is only reachable by asking for it with ?api=, and
 * only when the page itself is being served from a local address. A public
 * page that will fetch any URL a link puts in its query string is a nuisance
 * nobody needs.
 */
window.GATETIME_CONFIG = (function () {
  "use strict";
  var DEPLOYED = "https://kh1qigfraj.execute-api.ap-southeast-2.amazonaws.com";
  var LOCAL_HOSTS = ["localhost", "127.0.0.1", "[::1]"];
  var here = window.location.hostname;
  var asked = new URLSearchParams(window.location.search).get("api");
  var local = LOCAL_HOSTS.indexOf(here) !== -1;
  var base = DEPLOYED;
  if (asked && local && /^https?:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/.test(asked)) {
    base = asked;
  }
  return {
    apiBase: base,
    deployedApiBase: DEPLOYED,
    usingOverride: base !== DEPLOYED
  };
}());
