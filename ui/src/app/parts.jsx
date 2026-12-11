import { ArrowLeftRight, FileAudio2, RefreshCw, TriangleAlert, X } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Badge } from "@/components/ui/badge"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { cn } from "@/lib/utils"

export const KIND = {
  added: { label: "Added", color: "var(--k-added)" },
  moved: { label: "Moved", color: "var(--k-moved)" },
  trimmed: { label: "Trimmed", color: "var(--k-trimmed)" },
  level: { label: "Level", color: "var(--k-level)" },
  removed: { label: "Removed", color: "var(--k-removed)" },
  unchanged: { label: "Unchanged", color: "var(--k-unchanged)" },
}

/** Timecode, the signature: mono, tabular, separators dimmed. */
export function TC({ value, className }) {
  if (!value) return <span className={cn("tc text-muted-foreground", className)}>—</span>
  const parts = value.split(/([:;.])/)
  return (
    <span className={cn("tc", className)}>
      {parts.map((p, i) => (/[:;.]/.test(p) ? <span key={i} className="sep">{p}</span> : <span key={i}>{p}</span>))}
    </span>
  )
}

export function KindDot({ kind, className }) {
  return <span className={cn("inline-block size-2 shrink-0 rounded-full", className)} style={{ background: KIND[kind]?.color }} />
}

/** Two offset bars: the old cut over the new one. */
export function Mark({ className }) {
  return (
    <svg viewBox="0 0 20 20" className={className} aria-hidden="true">
      <rect x="2" y="5" width="11" height="3.5" rx="1.75" fill="currentColor" opacity="0.4" />
      <rect x="7" y="11.5" width="11" height="3.5" rx="1.75" fill="var(--amber)" />
    </svg>
  )
}

export function Header({ pt, onRefresh, checking }) {
  let dot = "bg-[#55555a]"
  let text = "Pro Tools isn't running"
  if (pt?.running && pt?.session && pt?.ready) {
    dot = "bg-k-added"
    text = null
  } else if (pt?.running) {
    dot = "bg-amber"
    text = pt.message || "Open a session in Pro Tools"
  }
  return (
    <header className="flex h-14 shrink-0 items-center justify-between border-b bg-deep px-6">
      <div className="flex items-center gap-2.5">
        <Mark className="size-5 text-foreground" />
        <span className="text-[16px] font-medium tracking-[-0.01em]">SpotDiff</span>
      </div>
      <div className="flex items-center gap-3 text-[13px] text-subtle">
        <span className={cn("size-2 rounded-full", dot)} />
        {text ? (
          <span>{text}</span>
        ) : (
          <span className="flex items-center gap-2">
            <span className="text-foreground">{pt.session}</span>
            <span className="text-muted-foreground">
              {pt.sample_rate / 1000} kHz · {pt.rate}
            </span>
          </span>
        )}
        <Tooltip>
          <TooltipTrigger asChild>
            <Button variant="ghost" size="icon-sm" onClick={onRefresh} aria-label="Check Pro Tools again">
              <RefreshCw className={cn(checking && "animate-spin")} />
            </Button>
          </TooltipTrigger>
          <TooltipContent>Check Pro Tools again</TooltipContent>
        </Tooltip>
      </div>
    </header>
  )
}

function Meta({ info }) {
  const linked = info.clips - info.embedded - info.missing_media
  const media = [
    info.embedded ? `${info.embedded} embedded` : null,
    linked > 0 ? `${linked} linked` : null,
    info.missing_media ? `${info.missing_media} missing` : null,
  ].filter(Boolean)
  return (
    <div className="flex flex-col gap-1">
      <div className="flex items-center gap-2 text-[13px] text-subtle">
        <span>{info.tracks} tracks</span>
        <span className="text-muted-foreground">·</span>
        <span>{info.clips} clips</span>
        <span className="text-muted-foreground">·</span>
        <span>{info.rate}</span>
        <span className="text-muted-foreground">·</span>
        <span>{info.sample_rate / 1000} kHz</span>
      </div>
      <div className="flex items-center gap-2 text-[13px]">
        <TC value={info.start} />
        <span className="text-muted-foreground">to</span>
        <TC value={info.end} />
        <span className="ml-auto text-[12px] text-muted-foreground">{media.join(" · ")}</span>
      </div>
    </div>
  )
}

export function FileSlot({ which, info, error, loading, dragging, onChoose, onClear, onDragEnter }) {
  const title = which === "old" ? "Old cut" : "New cut"
  const hint = which === "old" ? "The OMF or AAF you've been mixing to" : "The editor's new turnover"
  return (
    <div
      data-drop={which}
      onDragEnter={onDragEnter}
      className={cn(
        "relative flex min-h-[116px] flex-1 flex-col rounded-xl border bg-card transition-colors duration-150",
        dragging && "border-amber/70 bg-[#1d1b18]",
      )}
    >
      <div className="flex h-11 items-center justify-between pl-5 pr-3 pt-1">
        <span className="text-[13px] text-subtle">{title}</span>
        {info && (
          <div className="flex items-center gap-1">
            <Button variant="ghost" size="sm" onClick={onChoose}>
              Replace
            </Button>
            <Button variant="ghost" size="icon-sm" onClick={onClear} aria-label={`Remove ${title.toLowerCase()}`}>
              <X />
            </Button>
          </div>
        )}
      </div>
      {info ? (
        <div className="flex flex-col gap-2 px-5 pb-4">
          <div className="flex min-w-0 items-center gap-2">
            <span className="truncate text-[15px] font-medium" title={info.path}>
              {info.file}
            </span>
            <Badge>{info.format}</Badge>
          </div>
          <Meta info={info} />
          {info.clips === 0 && (
            <div className="flex items-center gap-1.5 text-[12px] text-k-removed">
              <TriangleAlert className="size-3.5" />
              <span>No audio clips found in this file</span>
            </div>
          )}
          {info.warnings?.length > 0 && (
            <Tooltip>
              <TooltipTrigger asChild>
                <div className="flex items-center gap-1.5 text-[12px] text-amber-ink">
                  <TriangleAlert className="size-3.5" />
                  <span className="truncate">{info.warnings[0]}</span>
                  {info.warnings.length > 1 && <span className="text-muted-foreground">+{info.warnings.length - 1}</span>}
                </div>
              </TooltipTrigger>
              <TooltipContent className="whitespace-pre-line">{info.warnings.join("\n")}</TooltipContent>
            </Tooltip>
          )}
        </div>
      ) : (
        <div className="flex flex-1 items-center gap-4 px-5 pb-4 pt-2">
          <div className="flex size-10 items-center justify-center rounded-lg border border-dashed border-input text-muted-foreground">
            <FileAudio2 className="size-[18px]" strokeWidth={1.5} />
          </div>
          <div className="flex flex-1 flex-col">
            <span className="text-[14px]">{loading ? "Reading…" : "Drop an OMF or AAF here"}</span>
            <span className="text-[13px] text-muted-foreground">{error || hint}</span>
          </div>
          <Button variant="secondary" size="sm" onClick={onChoose} disabled={loading}>
            Choose file
          </Button>
        </div>
      )}
      {error && info && <div className="px-5 pb-3 text-[12px] text-k-removed">{error}</div>}
    </div>
  )
}

export function SwapButton({ onClick, disabled }) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button variant="ghost" size="icon-sm" onClick={onClick} disabled={disabled} aria-label="Swap old and new" className="self-center">
          <ArrowLeftRight />
        </Button>
      </TooltipTrigger>
      <TooltipContent>Swap old and new</TooltipContent>
    </Tooltip>
  )
}
