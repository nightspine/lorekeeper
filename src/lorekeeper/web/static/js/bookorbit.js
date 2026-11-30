// Book Orbit connection state, worded once for every page that shows it (Settings, the Library, the Reader's source
// line, the build paths). The server answers `state` ("connected", "signed-out", "disconnected"); an older server
// sends only `connected`, read as connected or disconnected.
import { h, toast } from "./dom.js";

export const SIGN_IN_HREF = "#/settings/bookorbit";
/** A route that needs Book Orbit answers a signed-out session with 409 and this code. */
export const SIGNED_OUT_CODE = "bookorbit-signed-out";

/** "connected" | "signed-out" | "disconnected" from a status answer (null or missing: disconnected). */
export function boState(st) {
  const s = st?.state;
  if (s === "connected" || s === "signed-out" || s === "disconnected") return s;
  return st?.connected === true ? "connected" : "disconnected";
}

/** Did a request fail because the Book Orbit session is signed out? */
export const isSignedOut = (e) => e?.status === 409 && e?.code === SIGNED_OUT_CODE;

/** "Signed out of Book Orbit. Sign in again." with "Sign in again" linking to Settings, Book Orbit. */
export function signedOutLine() {
  return ["Signed out of Book Orbit. ", h("a", { href: SIGN_IN_HREF }, "Sign in again"), "."];
}

/** An error toast for a failed Book Orbit action: the signed-out sentence with its link, else the server's words. */
export function boErrorToast(e) {
  return isSignedOut(e) ? toast(signedOutLine(), "error") : toast(e?.message || "Something went wrong.", "error");
}
