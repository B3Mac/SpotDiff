// Bridge to the Python side (window.pywebview.api). In a plain browser, for
// design work and screenshots, a mock with recorded data stands in.
const listeners = {}

window.__spotdiff = {
  emit(event, payload) {
    ;(listeners[event] || []).forEach((fn) => fn(payload))
  },
}

export function on(event, fn) {
  ;(listeners[event] ||= []).push(fn)
  return () => {
    listeners[event] = listeners[event].filter((f) => f !== fn)
  }
}

let ready
export function bridge() {
  if (window.pywebview?.api?.compare) return Promise.resolve(window.pywebview.api)
  if (!ready) {
    ready = new Promise((resolve) => {
      window.addEventListener("pywebviewready", () => resolve(window.pywebview.api), { once: true })
      // Sample data only when previewing the UI in a browser with ?mock in the URL.
      // Inside the app this never triggers, however slowly the window starts.
      if (new URLSearchParams(location.search).has("mock")) {
        import("./mock.js").then(({ mockApi }) => resolve(mockApi(window.__spotdiff.emit)))
      }
    })
  }
  return ready
}

export async function call(name, ...args) {
  const api = await bridge()
  try {
    return await api[name](...args)
  } catch (e) {
    return { error: String(e?.message || e) }
  }
}
