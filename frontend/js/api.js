// API client. The token is a revocable session token; no production data is kept in browser storage.
const KEY = "cl_token", UKEY = "cl_user";
// Retire the previous origin-wide credentials without copying them to other tabs.
try { localStorage.removeItem(KEY); localStorage.removeItem(UKEY); } catch {}
export const updates = typeof BroadcastChannel === "function" ? new BroadcastChannel("cl_updates") : null;
export const session = {
  get token() { try { return sessionStorage.getItem(KEY); } catch { return null; } },
  get user() { try { return JSON.parse(sessionStorage.getItem(UKEY) || "null"); } catch { return null; } },
  set(token, user) { try { sessionStorage.setItem(KEY, token); sessionStorage.setItem(UKEY, JSON.stringify(user)); } catch {} },
  setUser(user) { try { sessionStorage.setItem(UKEY, JSON.stringify(user)); } catch {} },
  clear() { try { sessionStorage.removeItem(KEY); sessionStorage.removeItem(UKEY); } catch {} },
};

export class ApiError extends Error { constructor(message, status, data) { super(message); this.status = status; this.data = data; } }

let onUnauthorized = () => {};
export const setUnauthorizedHandler = (fn) => { onUnauthorized = fn; };

export async function api(path, { method = "GET", body, form, signal } = {}) {
  const headers = {};
  const token = session.token;
  if (token) headers.Authorization = "Bearer " + token;
  let payload;
  if (form) payload = form;
  else if (body !== undefined) { headers["Content-Type"] = "application/json"; payload = JSON.stringify(body); }
  let res;
  try { res = await fetch("/api" + path, { cache:"no-store", method, headers, body: payload, signal }); }
  catch (error) {
    if (signal?.aborted) throw error;
    throw new ApiError("Can't reach CommuteLoop. Check your connection and try again.", 0);
  }
  let data = null;
  try { data = await res.json(); } catch {}
  if (token !== session.token) throw new ApiError("Account changed. Please retry.", 409);
  if ([502,503,504].includes(res.status) || (res.ok && data === null && res.status !== 204 && res.headers.get("content-type")?.includes("text/html"))) {
    throw new ApiError("CommuteLoop is temporarily unavailable. Please wait a moment and check the current status before retrying.",503);
  }
  if (!res.ok) {
    if (res.status === 401 && session.token) { session.clear(); onUnauthorized(); }
    let msg = (data && data.detail) || "Something went wrong. Try again.";
    if (Array.isArray(msg)) msg = msg.map((e) => `${(e.loc || []).slice(1).join(" ")}: ${e.msg}`).join("; ");
    throw new ApiError(msg, res.status, data);
  }
  if (method !== "GET" && !path.startsWith("/notifications/") && !path.startsWith("/auth/") && !path.startsWith("/maps/") && !path.endsWith("/search"))
    updates?.postMessage("changed");
  return data;
}
