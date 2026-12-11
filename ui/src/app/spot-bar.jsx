import { ChevronDown, FileSpreadsheet, FileAudio, Check, SlidersHorizontal } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Switch } from "@/components/ui/switch"
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { BorderBeam } from "@/components/magicui/border-beam"
import { PlacePicker, placeLabel, placeValid } from "./place-picker"
import { cn } from "@/lib/utils"

export function SpotBar({ count, tracks, markers, opts, setOpts, place, setPlace, anchor, pt, busy, done, onSpot, onCsv, onWavs, disabled }) {
  const ready = pt?.running && pt?.session && pt?.ready
  const why = !placeValid(place)
    ? "Finish setting where the cut should land"
    : !pt?.running
    ? "Open Pro Tools 2025.6 or later with your session"
    : !pt?.session
      ? "Open a session in Pro Tools"
      : !pt?.ready
        ? pt.message || "Spotting needs Pro Tools 2025.6 or later"
        : !count
          ? "Select at least one clip"
          : null

  return (
    <div className="relative shrink-0 border-t bg-deep">
      <div className="flex h-16 items-center gap-6 px-6">
        <div className="flex min-w-0 flex-1 items-center gap-2 text-[13px]">
          {busy ? (
            <span className="truncate text-subtle">{busy}</span>
          ) : done ? (
            <span className="flex min-w-0 items-center gap-2 text-subtle">
              <Check className="size-4 shrink-0 text-k-added" />
              <span className="truncate">{done}</span>
            </span>
          ) : (
            <span className="text-subtle">
              <span className="font-medium tabular-nums text-foreground">{count}</span> {count === 1 ? "clip" : "clips"} onto{" "}
              <span className="font-medium tabular-nums text-foreground">{tracks}</span> new {tracks === 1 ? "track" : "tracks"}
              {opts.markers && markers > 0 && (
                <>
                  , <span className="tabular-nums text-foreground">{markers}</span> {markers === 1 ? "marker" : "markers"}
                </>
              )}
              {place.mode !== "cut" && placeValid(place) && (
                <span className="text-muted-foreground"> · lined up {placeLabel(place)}</span>
              )}
            </span>
          )}
        </div>

        <div className="flex items-center gap-2">
          <PlacePicker place={place} setPlace={setPlace} anchor={anchor} ptReady={!!ready} disabled={disabled || !!busy} />
          <Popover>
            <Tooltip>
              <TooltipTrigger asChild>
                <PopoverTrigger asChild>
                  <Button variant="secondary" size="icon" disabled={disabled || !!busy} aria-label="Spot options">
                    <SlidersHorizontal className="text-muted-foreground" />
                  </Button>
                </PopoverTrigger>
              </TooltipTrigger>
              <TooltipContent side="top">Track names, handles, markers</TooltipContent>
            </Tooltip>
            <PopoverContent className="w-72">
              <div className="flex flex-col gap-4">
                <Label className="justify-between">
                  New track names start with
                  <Input
                    className="w-24 font-mono"
                    value={opts.prefix}
                    onChange={(e) => setOpts({ ...opts, prefix: e.target.value })}
                    spellCheck={false}
                  />
                </Label>
                <Label className="justify-between">
                  Handles kept in the files
                  <span className="flex items-center gap-2">
                    <Input
                      className="w-14 text-right font-mono tabular-nums"
                      value={opts.handles}
                      onChange={(e) => setOpts({ ...opts, handles: e.target.value.replace(/[^0-9.]/g, "") })}
                    />
                    <span className="text-muted-foreground">s</span>
                  </span>
                </Label>
                <Label className="justify-between">
                  A marker at each change
                  <Switch checked={opts.markers} onCheckedChange={(v) => setOpts({ ...opts, markers: v })} />
                </Label>
              </div>
            </PopoverContent>
          </Popover>
        </div>

        <div className="flex items-center gap-2">
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="secondary" disabled={disabled || !!busy}>
                Export
                <ChevronDown className="text-muted-foreground" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" side="top">
              <DropdownMenuItem onSelect={onCsv}>
                <FileSpreadsheet />
                <span className="flex flex-col">
                  <span>Change list</span>
                  <span className="text-[12px] text-muted-foreground">CSV with every change and its timecode</span>
                </span>
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={onWavs} disabled={!count}>
                <FileAudio />
                <span className="flex flex-col">
                  <span>Timestamped WAVs</span>
                  <span className="text-[12px] text-muted-foreground">One BWF per selected clip, for any Pro Tools</span>
                </span>
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
          <Tooltip open={why && !disabled && !busy ? undefined : false}>
            <TooltipTrigger asChild>
              <span tabIndex={why ? 0 : -1} className="relative rounded-md">
                <Button onClick={onSpot} disabled={disabled || !!busy || !!why} className="min-w-[148px]">
                  {busy ? "Working…" : "Spot to Pro Tools"}
                </Button>
                {busy && <BorderBeam size={36} duration={1.8} />}
              </span>
            </TooltipTrigger>
            {why && <TooltipContent side="top">{why}</TooltipContent>}
          </Tooltip>
        </div>
      </div>
    </div>
  )
}
