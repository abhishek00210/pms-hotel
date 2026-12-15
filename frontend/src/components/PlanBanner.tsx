import { useEffect, useState } from "react"
import { call, openBilling, planFlags } from "../lib/api"
import { useT } from "../lib/i18n"

/** PMS Nexus Cloud: trial / plan strip for hosted hotels. Self-hosted sites
 *  have no plan settings and never see it. After the trial or paid period
 *  the server runs the hotel read-only (kamra.subscription); this explains
 *  why saving fails and where to go. */
export interface PlanState {
  hosted: boolean
  status?: string
  read_only: boolean
  days_left?: number | null
  trial_ends?: string | null
  choose_plan_url?: string
  can_manage?: boolean
  locked?: string[]
}

export default function PlanBanner() {
  const { t } = useT()
  const [plan, setPlan] = useState<PlanState | null>(null)

  useEffect(() => {
    let alive = true
    const load = () =>
      call<PlanState>("kamra.subscription.status")
        .then((s) => {
          planFlags.readOnly = s.read_only
          planFlags.manage = !!(s.hosted && s.can_manage)
          planFlags.locked = s.locked ?? []
          window.dispatchEvent(new Event("nexus:plan"))
          if (alive) setPlan(s)
        })
        .catch(() => undefined)
    void load()
    // a write refused as read-only means the state changed under us
    window.addEventListener("nexus:read-only", load)
    const timer = window.setInterval(load, 60 * 60 * 1000)
    return () => {
      alive = false
      window.removeEventListener("nexus:read-only", load)
      window.clearInterval(timer)
    }
  }, [])

  if (!plan?.hosted) return null
  const trial = plan.status === "trial"
  const pastDue = plan.status === "past_due" && !plan.read_only
  if (!plan.read_only && !pastDue && !(trial && plan.days_left != null)) return null

  const daysLeft = plan.days_left ?? 0
  const text = plan.read_only
    ? plan.status === "trial_ended"
      ? t("Your free trial has ended. Your data is safe, but the PMS is read-only until you choose a plan.")
      : t("Your plan has expired. Your data is safe, but the PMS is read-only until you renew.")
    : pastDue
      ? t("Your last payment didn't go through. Please update your payment method to avoid interruption.")
      : daysLeft <= 1
        ? t("Your free trial ends today.")
        : t("Your free trial ends in {n} days.").replace("{n}", String(daysLeft))
  const urgent = plan.read_only || pastDue || daysLeft <= 3
  const label = plan.read_only || trial ? t("Choose a plan") : t("Plans & Billing")

  return (
    <div
      role={plan.read_only ? "alert" : "status"}
      className={
        "flex flex-wrap items-center justify-center gap-x-3 gap-y-1 px-4 py-2 text-center text-sm print:hidden " +
        (urgent ? "bg-brand-600 text-white" : "bg-brand-50 text-brand-800")
      }
    >
      <span>{text}</span>
      {plan.can_manage ? (
        <button
          type="button"
          onClick={() => void openBilling()}
          className={
            "rounded-md px-2.5 py-0.5 font-semibold underline-offset-2 hover:underline " +
            (urgent ? "bg-white text-brand-700" : "text-brand-700")
          }
        >
          {label}
        </button>
      ) : (
        <span className="opacity-90">{t("Ask your hotel admin to choose a plan.")}</span>
      )}
    </div>
  )
}
