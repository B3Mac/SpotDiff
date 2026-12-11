import { useEffect, useRef } from "react"
import { Checkbox } from "@/components/ui/checkbox"
import { Switch } from "@/components/ui/switch"
import { Label } from "@/components/ui/label"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { NumberTicker } from "@/components/magicui/number-ticker"
import { cn } from "@/lib/utils"
import { KIND, KindDot, TC } from "./parts"

const STAT_KINDS = ["added", "moved", "trimmed", "level", "removed"]

export function Stats({ counts, filter, onFilter, showUnchanged, onShowUnchanged }) {
  return (
    <div className="flex items-stretch gap-3">
      <div className="grid flex-1 grid-cols-5 overflow-hidden rounded-xl border bg-card">
        {STAT_KINDS.map((k, i) => {
          const active = filter === k
          const n = counts[k] || 0
          return (
            <button
              key={k}
              onClick={() => onFilter(active ? null : k)}
              disabled={!n}
              className={cn(
                "flex flex-col gap-2 px-5 py-3 text-left outline-none transition-colors duration-150 focus-visible:bg-accent enabled:hover:bg-[#1d1d1f] disabled:cursor-default",
                i > 0 && "border-l",
                active && "bg-secondary shadow-[inset_0_1px_0_rgba(255,255,255,0.06)]",
              )}
            >
              <span className="flex items-center gap-2 text-[13px] text-subtle">
                <KindDot kind={k} className={cn(!n && "opacity-30")} />
                {KIND[k].label}
              </span>
              <span className={cn("text-[24px] font-medium leading-7", !n && "text-muted-foreground")}>
                <NumberTicker value={n} />
              </span>
            </button>
          )
        })}
      </div>
      <div className="flex w-[188px] flex-col justify-between gap-2 rounded-xl border bg-card px-5 py-3">
        <span className="text-[13px] text-subtle">Unchanged</span>
        <div className="flex items-center justify-between">
          <span className="text-[24px] font-medium leading-7 text-muted-foreground">
            <NumberTicker value={counts.unchanged || 0} />
          </span>
          <Label className="gap-2 text-[12px] text-muted-foreground">
            Show
            <Switch checked={showUnchanged} onCheckedChange={onShowUnchanged} aria-label="Show unchanged clips" />
          </Label>
        </div>
      </div>
    </div>
  )
}

export function ChangeTable({ rows, selected, onToggle, onToggleAll, hover, onHover, pick }) {
  const pickRef = useRef(null)
  useEffect(() => {
    if (pick && pickRef.current) pickRef.current.scrollIntoView({ block: "nearest", behavior: "smooth" })
  }, [pick])
  const spottable = rows.filter((r) => r.spottable)
  const on = spottable.filter((r) => selected.has(r.id)).length
  const all = spottable.length > 0 && on === spottable.length ? true : on > 0 ? "indeterminate" : false

  if (!rows.length) {
    return <div className="px-5 py-10 text-center text-[13px] text-muted-foreground">Nothing in this view</div>
  }
  return (
    <Table className="table-fixed">
      <TableHeader className="[&_th]:sticky [&_th]:top-0 [&_th]:z-10 [&_th]:bg-card [&_th]:shadow-[inset_0_-1px_0_var(--border)]">
        <TableRow className="hover:bg-transparent">
          <TableHead className="w-10 pl-5 pr-0">
            <Checkbox checked={all} onCheckedChange={() => onToggleAll(spottable.map((r) => r.id), all !== true)} aria-label="Select all" disabled={!spottable.length} />
          </TableHead>
          <TableHead className="w-12 text-right">#</TableHead>
          <TableHead className="w-28">Change</TableHead>
          <TableHead className="w-28">Track</TableHead>
          <TableHead className="w-[26%]">Clip</TableHead>
          <TableHead className="w-32">New</TableHead>
          <TableHead className="w-32">Old</TableHead>
          <TableHead>What changed</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((r) => {
          const isOn = selected.has(r.id)
          const active = hover === r.id || pick === r.id
          return (
            <TableRow
              key={r.id}
              ref={pick === r.id ? pickRef : null}
              onMouseEnter={() => onHover(r.id)}
              onMouseLeave={() => onHover(null)}
              onClick={() => r.spottable && onToggle(r.id)}
              className={cn(active ? "bg-[#1f1f22]" : "hover:bg-[#1c1c1e]", r.kind === "unchanged" && "text-muted-foreground")}
            >
              <TableCell className="pl-5 pr-0" onClick={(e) => e.stopPropagation()}>
                <Checkbox
                  checked={isOn}
                  disabled={!r.spottable}
                  onCheckedChange={() => onToggle(r.id)}
                  aria-label={`Spot ${r.clip}`}
                />
              </TableCell>
              <TableCell className="text-right font-mono text-[12px] tabular-nums text-muted-foreground">{r.id}</TableCell>
              <TableCell>
                <span className="flex items-center gap-2">
                  <KindDot kind={r.kind} />
                  {KIND[r.kind].label}
                </span>
              </TableCell>
              <TableCell className="truncate text-subtle">
                {r.old_track && r.old_track !== r.track ? (
                  <span title={`${r.old_track} → ${r.track}`}>{r.track}</span>
                ) : (
                  r.track
                )}
              </TableCell>
              <TableCell className="truncate" title={r.source && r.source !== r.clip ? `${r.clip}\nsource ${r.source}` : r.clip}>
                {r.clip}
                {r.media === "missing" && <span className="ml-2 text-[12px] text-k-removed">media missing</span>}
              </TableCell>
              <TableCell>
                <TC value={r.new_in} />
              </TableCell>
              <TableCell className="text-subtle">
                <TC value={r.old_in} />
              </TableCell>
              <TableCell className="truncate text-subtle">{r.kind === "unchanged" ? "" : r.detail}</TableCell>
            </TableRow>
          )
        })}
      </TableBody>
    </Table>
  )
}
