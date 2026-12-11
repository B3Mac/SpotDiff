import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { TooltipProvider } from "@/components/ui/tooltip"
import { call, on } from "./app/api"
import { ChangeMap } from "./app/change-map"
import { FileSlot, Header, SwapButton } from "./app/parts"
import { ChangeTable, Stats } from "./app/results"
import { SpotBar } from "./app/spot-bar"

const DEFAULT_KINDS = new Set(["added", "moved", "trimmed"])

export default function App() {
  const [files, setFiles] = useState({ old: null, new: null })
  const [errors, setErrors] = useState({ old: null, new: null })
  const [loading, setLoading] = useState({ old: false, new: false })
  const [dragOver, setDragOver] = useState(null)
  const [data, setData] = useState(null)
  const [comparing, setComparing] = useState(false)
  const [compareError, setCompareError] = useState(null)
  const [selected, setSelected] = useState(new Set())
  const [filter, setFilter] = useState(null)
  const [showUnchanged, setShowUnchanged] = useState(false)
  const [hover, setHover] = useState(null)
  const [pick, setPick] = useState(null)
  const [pt, setPt] = useState(null)
  const [checking, setChecking] = useState(false)
  const [busy, setBusy] = useState(null)
  const [done, setDone] = useState(null)
  const [opts, setOpts] = useState({ prefix: "DIFF ", handles: "3", markers: true })
  const [place, setPlace] = useState({ mode: "cut", cut_tc: "", session_tc: "", marker: null })
  const dropTarget = useRef(null)

  // ---------------------------------------------------------------- Pro Tools
  const refreshPt = useCallback(async () => {
    setChecking(true)
    setPt(await call("status"))
    setChecking(false)
  }, [])
  useEffect(() => {
    refreshPt()
    const t = setInterval(() => !document.hidden && refreshPt(), 15000)
    return () => clearInterval(t)
  }, [refreshPt])

  // ---------------------------------------------------------------- compare
  const runCompare = useCallback(async () => {
    setComparing(true)
    setCompareError(null)
    setDone(null)
    const res = await call("compare", null)
    setComparing(false)
    if (!res || res.error) {
      setData(null)
      setCompareError(res?.error || "SpotDiff didn't get an answer from the comparison")
      return
    }
    setData(res)
    setFilter(null)
    setSelected(new Set(res.rows.filter((r) => r.spottable && DEFAULT_KINDS.has(r.kind)).map((r) => r.id)))
  }, [])

  const applyLoad = useCallback((which, res) => {
    if (!res || res.cancelled) return false
    if (res.error) {
      setErrors((e) => ({ ...e, [which]: res.error }))
      return false
    }
    setErrors((e) => ({ ...e, [which]: null }))
    setFiles((f) => ({ ...f, [which]: res.info }))
    return true
  }, [])

  const openPath = useCallback(
    async (which, path) => {
      setLoading((l) => ({ ...l, [which]: true }))
      applyLoad(which, await call("open_path", which, path))
      setLoading((l) => ({ ...l, [which]: false }))
    },
    [applyLoad],
  )

  const choose = async (which) => {
    setLoading((l) => ({ ...l, [which]: true }))
    applyLoad(which, await call("choose", which))
    setLoading((l) => ({ ...l, [which]: false }))
  }

  const clear = async (which) => {
    await call("clear", which)
    setFiles((f) => ({ ...f, [which]: null }))
    setData(null)
  }

  const swap = async () => {
    const res = await call("swap")
    if (res && !res.error) setFiles({ old: res.old, new: res.new })
  }

  // compare as soon as both cuts are in
  useEffect(() => {
    if (files.old && files.new) runCompare()
    else setData(null)
  }, [files.old, files.new, runCompare])

  // ---------------------------------------------------------------- drag and drop
  useEffect(() => {
    const over = (e) => {
      e.preventDefault()
      const zone = e.target.closest?.("[data-drop]")?.dataset.drop || null
      dropTarget.current = zone
      setDragOver(zone)
    }
    const leave = (e) => {
      if (!e.relatedTarget) setDragOver(null)
    }
    const drop = (e) => {
      e.preventDefault()
      setDragOver(null)
    }
    document.addEventListener("dragover", over)
    document.addEventListener("dragleave", leave)
    document.addEventListener("drop", drop)
    const off1 = on("drop", async (paths) => {
      if (paths.length >= 2) {
        setLoading({ old: true, new: true })
        const res = await call("open_pair", paths)
        if (res.error) setErrors((e) => ({ ...e, old: res.error }))
        else {
          applyLoad("old", res.old)
          applyLoad("new", res.new)
        }
        setLoading({ old: false, new: false })
        return
      }
      const which = dropTarget.current || (!files.old ? "old" : "new")
      openPath(which, paths[0])
    })
    const off2 = on("progress", (msg) => setBusy(msg))
    const off3 = on("__preload", (st) => setFiles({ old: st.old, new: st.new }))
    return () => {
      document.removeEventListener("dragover", over)
      document.removeEventListener("dragleave", leave)
      document.removeEventListener("drop", drop)
      off1()
      off2()
      off3()
    }
  }, [files.old, openPath, applyLoad])

  // ---------------------------------------------------------------- selection
  const visible = useMemo(() => {
    if (!data) return []
    return data.rows.filter((r) => (filter ? r.kind === filter : showUnchanged || r.kind !== "unchanged"))
  }, [data, filter, showUnchanged])

  const toggle = (id) =>
    setSelected((s) => {
      const n = new Set(s)
      n.has(id) ? n.delete(id) : n.add(id)
      return n
    })
  const toggleAll = (ids, onState) =>
    setSelected((s) => {
      const n = new Set(s)
      ids.forEach((id) => (onState ? n.add(id) : n.delete(id)))
      return n
    })

  const chosen = data ? data.rows.filter((r) => selected.has(r.id)) : []
  const trackCount = new Set(chosen.map((r) => r.track)).size
  const markerCount = data ? data.groups.filter((g) => g.kind === "removed" || g.ids.some((id) => selected.has(id) || data.rows[id - 1]?.kind === "level")).length : 0

  const anchor = data?.anchor || "01:00:00:00"
  const placeOpts = () =>
    place.mode === "marker" && place.marker
      ? { cut_tc: place.cut_tc || anchor, marker: String(place.marker.number) }
      : place.mode === "tc"
        ? { cut_tc: place.cut_tc || anchor, session_tc: place.session_tc }
        : {}
  const spotOpts = () => ({
    ids: [...selected],
    prefix: opts.prefix,
    handles: Number(opts.handles || 0),
    markers: opts.markers,
    place: placeOpts(),
  })

  const spot = async () => {
    setDone(null)
    setBusy("Connecting to Pro Tools")
    const res = await call("spot", spotOpts())
    setBusy(null)
    if (res.error) return setDone(null), setErrors((e) => ({ ...e, spot: res.error }))
    const r = res.report
    setErrors((e) => ({ ...e, spot: null }))
    const extra = r.skipped.length ? ` · ${r.skipped.length} skipped` : ""
    setDone(
      `Spotted ${r.clips} ${r.clips === 1 ? "clip" : "clips"} on ${r.tracks.length} ${r.tracks.length === 1 ? "track" : "tracks"}, ${r.markers} ${
        r.markers === 1 ? "marker" : "markers"
      } in ${r.session}${extra}`,
    )
  }
  const exportCsv = async () => {
    const res = await call("export_csv")
    if (res?.path) setDone(`Saved ${res.path.split("/").pop()}`)
    else if (res?.error) setErrors((e) => ({ ...e, spot: res.error }))
  }
  const exportWavs = async () => {
    setBusy("Writing WAVs")
    const res = await call("export_wavs", spotOpts())
    setBusy(null)
    if (res?.report) setDone(`Wrote ${res.report.clips} timestamped WAVs to ${res.folder.split("/").pop()}`)
    else if (res?.error) setErrors((e) => ({ ...e, spot: res.error }))
  }

  return (
    <TooltipProvider>
      <div className="flex h-full flex-col">
        <Header pt={pt} onRefresh={refreshPt} checking={checking} />

        <main className="scroll-quiet flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-6 pb-6 pt-5">
          <section className="flex items-stretch gap-2">
            <FileSlot
              which="old"
              info={files.old}
              error={errors.old}
              loading={loading.old}
              dragging={dragOver === "old"}
              onChoose={() => choose("old")}
              onClear={() => clear("old")}
            />
            <SwapButton onClick={swap} disabled={!files.old && !files.new} />
            <FileSlot
              which="new"
              info={files.new}
              error={errors.new}
              loading={loading.new}
              dragging={dragOver === "new"}
              onChoose={() => choose("new")}
              onClear={() => clear("new")}
            />
          </section>

          {data ? (
            <>
              <Stats
                counts={data.counts}
                filter={filter}
                onFilter={setFilter}
                showUnchanged={showUnchanged}
                onShowUnchanged={setShowUnchanged}
              />

              <section className="rounded-xl border bg-card px-5 pb-3 pt-4">
                <div className="mb-1 flex items-baseline justify-between">
                  <span className="text-[13px] text-subtle">Change map</span>
                  <span className="text-[12px] text-muted-foreground">
                    Moves under {data.tolerance_ms} ms count as the same position
                  </span>
                </div>
                <ChangeMap data={data} hover={hover} onHover={setHover} onPick={setPick} filter={filter} />
              </section>

              {data.changed === 0 && (
                <div className="rounded-xl border bg-card px-5 py-4 text-[13px]">
                  <span className="text-foreground">No differences found.</span>{" "}
                  <span className="text-subtle">
                    {data.counts.unchanged
                      ? `All ${data.counts.unchanged} clips sit at the same place and use the same audio in both cuts.`
                      : "Neither file has any audio clips SpotDiff could read."}
                  </span>
                </div>
              )}
              <section className="scroll-quiet min-h-[220px] flex-1 overflow-y-auto rounded-xl border bg-card">
                <ChangeTable
                  rows={visible}
                  selected={selected}
                  onToggle={toggle}
                  onToggleAll={toggleAll}
                  hover={hover}
                  onHover={setHover}
                  pick={pick}
                />
              </section>
            </>
          ) : (
            <section className="flex flex-1 items-center justify-center rounded-xl border border-dashed">
              <div className="max-w-md text-center">
                {compareError ? (
                  <>
                    <p className="text-[15px] text-[#f2a4a6]">Couldn't compare these two</p>
                    <p className="selectable mt-1 text-[13px] text-muted-foreground">{compareError}</p>
                    <button onClick={runCompare} className="mt-3 text-[13px] text-amber-ink underline-offset-4 hover:underline">
                      Try again
                    </button>
                  </>
                ) : (
                  <>
                    <p className="text-[15px]">{comparing ? "Comparing…" : "Load both cuts to see what changed"}</p>
                    <p className="mt-1 text-[13px] text-muted-foreground">
                      Drop one file on each side, or both at once and the older one becomes the old cut. SpotDiff lists every
                      clip that was added, moved, trimmed or removed, then spots them into your open session.
                    </p>
                  </>
                )}
              </div>
            </section>
          )}
        </main>

        {errors.spot && (
          <div className="shrink-0 border-t border-k-removed/30 bg-[#1f1415] px-6 py-2 text-[13px] text-[#f2a4a6]">{errors.spot}</div>
        )}
        <SpotBar
          count={chosen.length}
          tracks={trackCount}
          markers={markerCount}
          opts={opts}
          setOpts={setOpts}
          place={place}
          setPlace={setPlace}
          anchor={anchor}
          pt={pt}
          busy={busy}
          done={done}
          onSpot={spot}
          onCsv={exportCsv}
          onWavs={exportWavs}
          disabled={!data}
        />
      </div>
    </TooltipProvider>
  )
}
