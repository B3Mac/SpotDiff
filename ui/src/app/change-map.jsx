import { useEffect, useMemo, useRef, useState } from "react"
import { secondsToTc } from "@/lib/tc"
import { KIND } from "./parts"

const LEFT = 64
const RIGHT = 16
const LANE_MAX = 100  // px per lane; rows thin out when a cut has many tracks
const RULER = 24
const BETWEEN = 40

function niceStep(span) {
  const steps = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600]
  return steps.find((s) => span / s <= 9) || 3600
}

/**
 * The old cut above the new one, one thin row per track. Clips in the new cut
 * carry the colour of what happened to them; a line ties each moved clip back
 * to where it used to be.
 */
export function ChangeMap({ data, hover, onHover, onPick, filter }) {
  const box = useRef(null)
  const [width, setWidth] = useState(900)
  const [tip, setTip] = useState(null)

  useEffect(() => {
    if (!box.current) return
    const ro = new ResizeObserver(([e]) => setWidth(Math.max(400, Math.floor(e.contentRect.width))))
    ro.observe(box.current)
    return () => ro.disconnect()
  }, [])

  const rate = useMemo(
    () => ({ actual: data.new.rate_actual, nominal: data.new.rate_nominal, drop: data.new.rate_drop }),
    [data],
  )
  const oldTracks = data.old.track_names?.length || 1
  const newTracks = data.new.track_names?.length || 1
  const most = Math.max(oldTracks, newTracks)
  const GAP = most > 12 ? 1 : most > 8 ? 2 : 3
  const ROW = Math.max(2, Math.min(6, Math.floor((LANE_MAX + GAP) / most) - GAP))
  const t0 = Math.min(data.old.start_s, data.new.start_s)
  const t1 = Math.max(data.old.end_s, data.new.end_s, t0 + 1)
  const span = t1 - t0
  const inner = width - LEFT - RIGHT
  const x = (t) => LEFT + ((t - t0) / span) * inner
  const oldY = RULER + 8
  const oldH = oldTracks * (ROW + GAP) - GAP
  const newY = oldY + oldH + BETWEEN
  const newH = newTracks * (ROW + GAP) - GAP
  const height = newY + newH + 12

  // ticks fall on whole timecode seconds, counted in frames so 23.976 reads cleanly
  const step = niceStep(span) * rate.nominal
  const ticks = []
  const f0 = Math.ceil((t0 * rate.actual) / step) * step
  for (let f = f0; f / rate.actual <= t1; f += step) ticks.push(f / rate.actual)

  const rows = data.rows
  const dim = (r) => (filter ? r.kind !== filter : false)
  const rowY = (base, idx) => base + ((idx || 1) - 1) * (ROW + GAP)

  const show = (e, r) => {
    const rect = box.current.getBoundingClientRect()
    setTip({ x: e.clientX - rect.left, y: e.clientY - rect.top, r })
    onHover(r.id)
  }
  const hide = () => {
    setTip(null)
    onHover(null)
  }

  return (
    <div ref={box} className="relative w-full">
      <svg width={width} height={height} className="block">
        {/* ruler */}
        {ticks.map((t) => (
          <g key={t}>
            <line x1={x(t)} x2={x(t)} y1={RULER - 4} y2={height - 8} stroke="rgb(237 237 237 / 0.05)" />
            {x(t) + 96 < width && (
              <text x={x(t) + 4} y={RULER - 8} fill="var(--muted-foreground)" fontSize="11" fontFamily="var(--font-mono)">
                {secondsToTc(t, rate)}
              </text>
            )}
          </g>
        ))}
        <text x={0} y={oldY + 7} fill="var(--subtle)" fontSize="12">Old</text>
        <text x={0} y={newY + 7} fill="var(--subtle)" fontSize="12">New</text>

        {/* lane backgrounds, one hairline row per track */}
        {Array.from({ length: oldTracks }).map((_, i) => (
          <rect key={"o" + i} x={LEFT} y={rowY(oldY, i + 1)} width={inner} height={ROW} rx="2" fill="rgb(237 237 237 / 0.03)" />
        ))}
        {Array.from({ length: newTracks }).map((_, i) => (
          <rect key={"n" + i} x={LEFT} y={rowY(newY, i + 1)} width={inner} height={ROW} rx="2" fill="rgb(237 237 237 / 0.03)" />
        ))}

        {/* links from old position to new for material that moved */}
        {rows.map((r) => {
          if (r.old_at == null || r.new_at == null || !r.shift_s) return null
          const active = hover === r.id
          const ox = x(r.old_at + (r.old_len || 0) / 2)
          const nx = x(r.new_at + (r.new_len || 0) / 2)
          const oy = rowY(oldY, r.old_track_index) + ROW
          const ny = rowY(newY, r.new_track_index)
          const my = (oy + ny) / 2
          return (
            <path
              key={"l" + r.id}
              d={`M${ox},${oy} C${ox},${my} ${nx},${my} ${nx},${ny}`}
              fill="none"
              stroke={KIND[r.kind].color}
              strokeWidth={active ? 1.5 : 1}
              opacity={dim(r) ? 0.08 : active ? 1 : 0.4}
            />
          )
        })}

        {/* old cut */}
        {rows.map((r) => {
          if (r.old_at == null) return null
          const removed = r.kind === "removed"
          const active = hover === r.id
          return (
            <rect
              key={"oc" + r.id}
              x={x(r.old_at)}
              y={rowY(oldY, r.old_track_index)}
              width={Math.max(2, x(r.old_at + r.old_len) - x(r.old_at))}
              height={ROW}
              rx="1.5"
              fill={removed ? "var(--k-removed)" : "#4a4a4f"}
              opacity={dim(r) ? 0.25 : 1}
              stroke={active ? "#ededed" : "none"}
              strokeWidth="1"
              onMouseMove={(e) => show(e, r)}
              onMouseLeave={hide}
              onClick={() => onPick(r.id)}
            />
          )
        })}

        {/* new cut */}
        {rows.map((r) => {
          if (r.new_at == null) return null
          const active = hover === r.id
          return (
            <rect
              key={"nc" + r.id}
              x={x(r.new_at)}
              y={rowY(newY, r.new_track_index)}
              width={Math.max(2, x(r.new_at + r.new_len) - x(r.new_at))}
              height={ROW}
              rx="1.5"
              fill={r.kind === "unchanged" ? "#4a4a4f" : KIND[r.kind].color}
              opacity={dim(r) ? 0.2 : 1}
              stroke={active ? "#ededed" : "none"}
              strokeWidth="1"
              onMouseMove={(e) => show(e, r)}
              onMouseLeave={hide}
              onClick={() => onPick(r.id)}
            />
          )
        })}
      </svg>
      {tip && (
        <div
          className="pointer-events-none absolute z-10 max-w-80 rounded-md border bg-popover px-2.5 py-1.5 text-[12px] leading-4 shadow-[0_8px_24px_rgba(0,0,0,0.35)]"
          style={{ left: Math.min(tip.x + 12, width - 260), top: tip.y + 14 }}
        >
          <div className="text-foreground">
            {tip.r.clip} <span className="text-muted-foreground">· {tip.r.track}</span>
          </div>
          <div className="text-subtle">{tip.r.detail}</div>
        </div>
      )}
    </div>
  )
}
