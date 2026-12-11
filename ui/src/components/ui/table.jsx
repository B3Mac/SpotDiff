import { cn } from "@/lib/utils"

function Table({ className, ...props }) {
  return <table data-slot="table" className={cn("w-full caption-bottom text-[13px]", className)} {...props} />
}
function TableHeader({ className, ...props }) {
  return <thead data-slot="table-header" className={cn("[&_tr]:border-b", className)} {...props} />
}
function TableBody({ className, ...props }) {
  return <tbody data-slot="table-body" className={cn("[&_tr:last-child]:border-0", className)} {...props} />
}
function TableRow({ className, ...props }) {
  return <tr data-slot="table-row" className={cn("border-b transition-colors duration-100", className)} {...props} />
}
function TableHead({ className, ...props }) {
  return (
    <th
      data-slot="table-head"
      className={cn("h-9 px-3 text-left align-middle text-[12px] font-normal whitespace-nowrap text-muted-foreground", className)}
      {...props}
    />
  )
}
function TableCell({ className, ...props }) {
  return <td data-slot="table-cell" className={cn("h-9 px-3 align-middle whitespace-nowrap", className)} {...props} />
}

export { Table, TableHeader, TableBody, TableRow, TableHead, TableCell }
