/** Public calculator page: realised-projection estimates, never a promised yield. */
import { EarningsCalculator } from '../components/EarningsCalculator'
import { SectionHeading } from '../components/ui'

export function CalculatorPage() {
  return (
    <div className="space-y-6">
      <SectionHeading title="Earnings calculator">
        <span className="text-sm text-text-secondary">Estimates from realised epochs, not a guaranteed yield.</span>
      </SectionHeading>
      <EarningsCalculator />
    </div>
  )
}
