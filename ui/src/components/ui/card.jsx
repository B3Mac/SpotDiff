import { cn } from "@/lib/utils"

function Card({ className, ...props }) {
  return <div data-slot="card" className={cn("rounded-xl border bg-card text-card-foreground", className)} {...props} />
}
function CardHeader({ className, ...props }) {
  return <div data-slot="card-header" className={cn("flex items-start justify-between gap-3 px-5 pt-4", className)} {...props} />
}
function CardTitle({ className, ...props }) {
  return <div data-slot="card-title" className={cn("text-[13px] font-medium text-subtle", className)} {...props} />
}
function CardContent({ className, ...props }) {
  return <div data-slot="card-content" className={cn("px-5 pb-5", className)} {...props} />
}

export { Card, CardHeader, CardTitle, CardContent }
