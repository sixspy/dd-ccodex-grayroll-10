let TOKEN = localStorage.getItem("grayroll_token") || "";
export function getToken() { return TOKEN; }
export function setToken(t) { TOKEN = t || ""; localStorage.setItem("grayroll_token", TOKEN); }
export function clearToken() { TOKEN = ""; localStorage.removeItem("grayroll_token"); }
export async function api(path, opts = {}) {
  const headers = Object.assign({ "Content-Type": "application/json" }, opts.headers || {});
  if (TOKEN) headers.Authorization = `Bearer ${TOKEN}`;
  const res = await fetch(path, Object.assign({}, opts, { headers }));
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = { raw: text }; }
  if (!res.ok) {
    const detail = (data && (data.detail || data.message)) || res.statusText;
    let msg;
    if (typeof detail === "string") msg = detail;
    else if (detail && typeof detail === "object") msg = detail.message || detail.code || JSON.stringify(detail);
    else msg = res.statusText;
    if (data && data.code && msg !== data.code && !msg.includes(data.code)) {
      // 保留错误码线索，但主信息用可读 message
      const err = new Error(msg);
      err.code = data.code; err.payload = data; throw err;
    }
    const err = new Error(msg);
    if (data && typeof data === "object") err.payload = data;
    throw err;
  }
  return data;
}
