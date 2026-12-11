// Timecode in the page, matching spotdiff/timecode.py.
export function framesToTc(frames, nominal, drop) {
  const neg = frames < 0
  let f = Math.abs(Math.trunc(frames))
  const n = nominal
  if (drop) {
    const d = n === 30 ? 2 : 4
    const per10 = n * 600 - d * 9
    const per1 = n * 60 - d
    const tens = Math.floor(f / per10)
    const rem = f % per10
    f += rem > d ? d * 9 * tens + d * Math.floor((rem - d) / per1) : d * 9 * tens
  }
  const ff = f % n
  const ss = Math.floor(f / n) % 60
  const mm = Math.floor(f / (n * 60)) % 60
  const hh = Math.floor(f / (n * 3600))
  const p = (x) => String(x).padStart(2, "0")
  return `${neg ? "-" : ""}${p(hh)}:${p(mm)}:${p(ss)}${drop ? ";" : ":"}${p(ff)}`
}

export function secondsToTc(s, rate) {
  if (s == null || !rate) return ""
  return framesToTc(Math.floor(s * rate.actual + 1e-6), rate.nominal, rate.drop)
}

export function rateOf(info) {
  if (!info) return { actual: 24000 / 1001, nominal: 24, drop: false }
  return { actual: info.rate_actual, nominal: info.rate_nominal, drop: info.rate_drop }
}
