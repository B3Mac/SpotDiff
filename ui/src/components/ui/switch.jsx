import * as SwitchPrimitive from "@radix-ui/react-switch"
import { cn } from "@/lib/utils"

function Switch({ className, ...props }) {
  return (
    <SwitchPrimitive.Root
      data-slot="switch"
      className={cn(
        "peer inline-flex h-5 w-8 shrink-0 items-center rounded-full border border-transparent outline-none transition-colors duration-150 focus-visible:ring-[3px] focus-visible:ring-ring/50 disabled:opacity-40 data-[state=checked]:bg-primary data-[state=unchecked]:bg-[#2c2c2f]",
        className,
      )}
      {...props}
    >
      <SwitchPrimitive.Thumb className="pointer-events-none block size-4 rounded-full bg-background ring-0 transition-transform duration-150 ease-[var(--ease)] data-[state=checked]:translate-x-[13px] data-[state=unchecked]:translate-x-[1px] data-[state=unchecked]:bg-subtle" />
    </SwitchPrimitive.Root>
  )
}

export { Switch }
