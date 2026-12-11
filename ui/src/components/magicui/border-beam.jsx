// Magic UI BorderBeam (adapted): a short light travelling along the border.
// Shown only while SpotDiff is working, so the motion means "busy".
import { motion } from "motion/react"
import { cn } from "@/lib/utils"

export function BorderBeam({ className, size = 80, duration = 3, colorFrom = "#e8a33d", colorTo = "rgba(232,163,61,0)" }) {
  return (
    <div className="pointer-events-none absolute inset-0 rounded-[inherit] border border-transparent [mask-clip:padding-box,border-box] [mask-composite:intersect] [mask-image:linear-gradient(transparent,transparent),linear-gradient(#000,#000)]">
      <motion.div
        className={cn("absolute aspect-square", className)}
        style={{
          width: size,
          offsetPath: `rect(0 auto auto 0 round ${size}px)`,
          background: `linear-gradient(to left, ${colorFrom}, ${colorTo}, transparent)`,
        }}
        initial={{ offsetDistance: "0%" }}
        animate={{ offsetDistance: ["0%", "100%"] }}
        transition={{ repeat: Infinity, ease: "linear", duration }}
      />
    </div>
  )
}
