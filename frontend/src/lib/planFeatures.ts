/** Which screens a hosted hotel's plan leaves out. The server refuses the
 *  calls (kamra.subscription); this only keeps the menus honest. */
import { useEffect, useState } from "react"
import { planFlags } from "./api"

/** Feature ids are kamra.subscription.FEATURES; a path covers its sub-pages. */
const FEATURE_PATHS: Record<string, { name: string; paths: string[] }> = {
  pos: { name: "Restaurant POS",
    paths: ["/pos", "/pos-dashboard", "/kitchen", "/menu", "/menu-items", "/outlets", "/printers"] },
  kitchen_stock: { name: "Kitchen stock", paths: ["/ingredients", "/inventory"] },
  seasonal_pricing: { name: "Seasonal pricing", paths: ["/seasons", "/rate-restrictions"] },
  laundry: { name: "Laundry", paths: ["/laundry"] },
  tickets: { name: "Service tickets", paths: ["/tickets", "/ops-sla"] },
  ai: { name: "AI assistant", paths: ["/assistant", "/agents"] },
  banquets: { name: "Banquets and events",
    paths: ["/banquet", "/banquet-month", "/banquet-diary", "/banquet-registers", "/banquet-catalogue",
      "/events", "/venues", "/venue-calendar"] },
  finance: { name: "Advanced finance",
    paths: ["/payables", "/cash-forecast", "/profit-and-loss", "/balance-sheet"] },
  report_builder: { name: "Report builder", paths: ["/reports/custom"] },
}

/** The name of the locked feature this path belongs to, else null. */
export function lockedFeature(path?: string): string | null {
  if (!path) return null
  for (const id of planFlags.locked) {
    const f = FEATURE_PATHS[id]
    if (f?.paths.some((p) => path === p || path.startsWith(p + "/"))) return f.name
  }
  return null
}

/** Re-render when the plan is known or changes. */
export function usePlanFeatures(): void {
  const [, bump] = useState(0)
  useEffect(() => {
    const on = () => bump((n) => n + 1)
    window.addEventListener("nexus:plan", on)
    return () => window.removeEventListener("nexus:plan", on)
  }, [])
}
