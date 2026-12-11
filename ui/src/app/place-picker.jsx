import { useEffect, useState } from "react"
import { Crosshair, Flag, Clock, Loader2 } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { cn } from "@/lib/utils"
import { call } from "./api"
import { TC } from "./parts"

const TC_RE = /^\d{2}[:;]\d{2}[:;]\d{2}[:;]\d{2}$/

/** Short words for where the cut will land, used in the bar and on the button. */
export function placeLabel(place) {
  if (place.mode === "marker" && place.marker) return `${place.cut_tc} → ${place.marker.name || "marker " + place.marker.number}`
  if (place.mode === "tc" && TC_RE.test(place.session_tc)) return `${place.cut_tc} → ${place.session_tc}`
  return "Cut timecode"
}

export function placeValid(place) {
  if (place.mode === "cut") return true
  if (!TC_RE.test(place.cut_tc)) return false
  if (place.mode === "marker") return !!place.marker
  return TC_RE.test(place.session_tc)
}

function Choice({ active, onClick, icon: Icon, title, children }) {
  return (
    <div
      role="radio"
      aria-checked={active}
      tabIndex={0}
      onClick={onClick}
      onKeyDown={(e) => (e.key === " " || e.key === "Enter") && onClick()}
      className={cn(
        "flex cursor-default gap-3 rounded-lg border px-3 py-2.5 outline-none transition-colors duration-150 focus-visible:ring-[3px] focus-visible:ring-ring/40",
        active ? "border-amber/50 bg-[#1f1d19]" : "border-transparent hover:bg-accent",
      )}
    >
      <Icon className={cn("mt-0.5 size-4 shrink-0", active ? "text-amber-ink" : "text-muted-foreground")} />
      <div className="flex min-w-0 flex-1 flex-col gap-2">
        <span className="text-[13px]">{title}</span>
        {children}
      </div>
    </div>
  )
}

export function PlacePicker({ place, setPlace, anchor, ptReady, disabled }) {
  const [open, setOpen] = useState(false)
  const [markers, setMarkers] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)

  useEffect(() => {
    if (!open || !ptReady) return
    setLoading(true)
    call("markers").then((res) => {
      setLoading(false)
      if (res?.error) setError(res.error)
      else {
        setError(null)
        setMarkers(res.markers || [])
      }
    })
  }, [open, ptReady])

  const set = (patch) => setPlace({ ...place, cut_tc: place.cut_tc || anchor, ...patch })
  const cutLine = (mode) => (
    <>
      lined up with the cut's
      <Input
        className="h-7 w-[116px] font-mono text-[12px] tabular-nums"
        value={place.cut_tc || anchor}
        onFocus={() => place.mode !== mode && set({ mode })}
        onChange={(e) => set({ mode, cut_tc: e.target.value })}
        spellCheck={false}
      />
    </>
  )

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button variant="secondary" disabled={disabled} className="max-w-[260px]">
          <Crosshair className="text-muted-foreground" />
          <span className="truncate">{placeLabel(place)}</span>
        </Button>
      </PopoverTrigger>
      <PopoverContent className="w-[420px]">
        <div className="mb-3 text-[13px] text-subtle">Where should the new cut land?</div>
        <div role="radiogroup" className="flex flex-col gap-1">
          <Choice active={place.mode === "cut"} onClick={() => set({ mode: "cut" })} icon={Clock} title="At the cut's own timecode">
            <span className="text-[12px] text-muted-foreground">A clip at {anchor} goes to {anchor} in the session.</span>
          </Choice>

          <Choice active={place.mode === "tc"} onClick={() => place.mode !== "tc" && set({ mode: "tc" })} icon={Crosshair} title="Manual position">
            <span className="flex items-center gap-2 whitespace-nowrap text-[12px] text-muted-foreground">
              This spot starts at
              <Input
                autoFocus={place.mode === "tc"}
                placeholder="03:00:00:00"
                className="h-7 w-[116px] font-mono text-[12px] tabular-nums"
                value={place.session_tc}
                onFocus={() => place.mode !== "tc" && set({ mode: "tc" })}
                onChange={(e) => set({ mode: "tc", session_tc: e.target.value })}
                spellCheck={false}
              />
              in my session
            </span>
            {place.mode === "tc" && <span className="flex items-center gap-2 whitespace-nowrap text-[12px] text-muted-foreground">{cutLine("tc")}</span>}
          </Choice>

          <Choice active={place.mode === "marker"} onClick={() => place.mode !== "marker" && set({ mode: "marker" })} icon={Flag} title="On a session marker">
            {place.mode === "marker" && (
              <div className="scroll-quiet -mx-1 max-h-40 overflow-y-auto">
                {!ptReady ? (
                  <span className="px-1 text-[12px] text-muted-foreground">Open the session in Pro Tools to list its markers.</span>
                ) : loading && !markers ? (
                  <span className="flex items-center gap-2 px-1 text-[12px] text-muted-foreground">
                    <Loader2 className="size-3.5 animate-spin" /> Reading markers
                  </span>
                ) : error ? (
                  <span className="px-1 text-[12px] text-k-removed">{error}</span>
                ) : markers && markers.length ? (
                  markers.map((m) => {
                    const on = place.marker?.number === m.number
                    return (
                      <button
                        key={m.number}
                        onClick={(e) => {
                          e.stopPropagation()
                          set({ mode: "marker", marker: m })
                        }}
                        className={cn(
                          "flex w-full items-center justify-between gap-3 rounded-md px-2 py-1.5 text-left text-[12px] outline-none transition-colors duration-100 focus-visible:bg-accent",
                          on ? "bg-secondary text-foreground" : "text-subtle hover:bg-accent",
                        )}
                      >
                        <span className="truncate">{m.name || `Marker ${m.number}`}</span>
                        <TC value={m.tc} className="shrink-0 text-[12px]" />
                      </button>
                    )
                  })
                ) : (
                  <span className="px-1 text-[12px] text-muted-foreground">This session has no markers. Use a manual position.</span>
                )}
              </div>
            )}
            {place.mode === "marker" && <span className="flex items-center gap-2 whitespace-nowrap text-[12px] text-muted-foreground">{cutLine("marker")}</span>}
          </Choice>

        </div>
        {!placeValid(place) && (
          <div className="mt-3 text-[12px] text-amber-ink">
            {place.mode === "marker" && !place.marker ? "Pick a marker." : "Timecode is HH:MM:SS:FF."}
          </div>
        )}
      </PopoverContent>
    </Popover>
  )
}
