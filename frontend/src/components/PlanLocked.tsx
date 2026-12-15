import { LockKeyhole } from "lucide-react"
import { openBilling, planFlags } from "../lib/api"
import { useT } from "../lib/i18n"
import { Button } from "./ui/button"

/** Shown in place of a screen the hotel's plan leaves out. */
export default function PlanLocked({ feature }: { feature: string }) {
  const { t } = useT()
  return (
    <div className="mx-auto mt-16 max-w-md rounded-lg border border-zinc-200 bg-white p-8 text-center">
      <LockKeyhole className="mx-auto size-8 text-zinc-400" aria-hidden />
      <h1 className="mt-4 text-lg font-semibold text-zinc-900">
        {t("{feature} is not in your plan", { feature: t(feature) })}
      </h1>
      <p className="mt-2 text-sm text-zinc-600">
        {t("Upgrade to use it. Anything you saved here before is safe.")}
      </p>
      {planFlags.manage ? (
        <Button className="mt-5" onClick={() => void openBilling()}>{t("See plans")}</Button>
      ) : (
        <p className="mt-4 text-sm text-zinc-500">{t("Ask your hotel admin to choose a plan.")}</p>
      )}
    </div>
  )
}
