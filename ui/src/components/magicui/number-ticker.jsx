// Magic UI NumberTicker (adapted): the figure springs from 0 to its value when it
// first appears and tweens when it changes. Used only for the change counts.
import { useEffect, useRef } from "react"
import { useInView, useMotionValue, useSpring } from "motion/react"
import { cn } from "@/lib/utils"

export function NumberTicker({ value, className }) {
  const ref = useRef(null)
  const motionValue = useMotionValue(0)
  const spring = useSpring(motionValue, { damping: 40, stiffness: 220 })
  const inView = useInView(ref, { once: true, margin: "0px" })

  useEffect(() => {
    if (inView) motionValue.set(value)
  }, [motionValue, inView, value])

  useEffect(
    () =>
      spring.on("change", (latest) => {
        if (ref.current) ref.current.textContent = Intl.NumberFormat("en-US").format(Math.round(latest))
      }),
    [spring],
  )

  return (
    <span ref={ref} className={cn("inline-block tabular-nums", className)}>
      0
    </span>
  )
}
