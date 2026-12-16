/**
 * Public landing page.
 *
 * The copy is deliberately specific about where the yield comes from. A
 * hardware-backed rental business can state its mechanism plainly; the vague
 * "earn daily returns" framing is what regulators and customers alike read as a
 * warning sign. The primary call to action is exploring the platform, not
 * depositing - no account and no identity data is needed for that.
 */
import { Link, useNavigate } from 'react-router-dom'

import {
  IconArrowRight,
  IconBolt,
  IconChart,
  IconCheck,
  IconClock,
  IconGlobe,
  IconInfo,
  IconServer,
  IconShield,
  IconWallet,
} from '../components/icons'
import { MarketingSection } from '../components/marketing/marketingShell'
import { Badge, Button, Card } from '../components/ui'
import { formatCrypto, formatHashrate } from '../lib/format'
import { FAQ_ITEMS, ILLUSTRATIVE_SKUS, usePublicSkus } from '../lib/marketing'
import { FALLBACK_META, usePlatformMeta } from '../lib/platformMeta'
import { useAuthStore } from '../stores/auth'

const STEPS = [
  {
    title: 'Explore without depositing',
    body: 'Create no account at all and run the dashboard on simulated data. See the miner catalogue, the upgrade tree and how an epoch settles before you commit anything.',
  },
  {
    title: 'Rent hashrate, not a promise',
    body: 'Each contract maps to capacity on hardware we own and operate. You buy a slice of measured hashrate for a term, and you can upgrade it with cooling, power and hashboard modules.',
  },
  {
    title: 'Earn a share of what we actually mine',
    body: 'Every epoch, pool payouts are netted against metered electricity and the platform fee, then distributed pro-rata by contracted hashrate. When the fleet underperforms, that is recorded and disclosed - not smoothed over.',
  },
]

const TRANSPARENCY = [
  { icon: IconServer, label: 'Fleet hashrate', value: 'Published live', note: 'Measured telemetry, not nameplate ratings.' },
  { icon: IconBolt, label: 'Uptime', value: 'Published live', note: 'Including maintenance windows and their cause.' },
  { icon: IconChart, label: 'Epoch settlement', value: 'Published live', note: 'Gross payout, costs deducted, amount distributed.' },
  { icon: IconGlobe, label: 'Pool payouts', value: 'On-chain', note: 'Every payout is a verifiable transaction.' },
]

const SECURITY = [
  {
    icon: IconShield,
    title: 'Session security',
    body: 'Sessions live in httpOnly cookies that JavaScript cannot read. State-changing requests carry a CSRF token, and optional one-time codes add a second factor at sign-in.',
  },
  {
    icon: IconWallet,
    title: 'Funds and custody',
    body: 'Deposits are credited to an account ledger and withdrawals require completed identity checks. We will never ask you to send funds to an address shared by chat or email.',
  },
  {
    icon: IconCheck,
    title: 'Data minimisation',
    body: 'Browsing collects nothing. Contact details are requested only when you need to transact, and identity documents only before a withdrawal.',
  },
]

/** An example of the shape of an epoch settlement - never a live figure. */
const SAMPLE_EPOCH = [
  { label: 'Fleet hashrate', value: '1,840 TH/s', note: 'measured average' },
  { label: 'Fleet uptime', value: '98.4%', note: 'maintenance included' },
  { label: 'Gross pool payout', value: '0.04128 BTC', note: 'on-chain' },
  { label: 'Electricity + fee', value: 'deducted', note: 'metered per epoch' },
  { label: 'Distributed', value: '0.03410 BTC', note: 'pro-rata by hashrate' },
]

export function LandingPage() {
  const navigate = useNavigate()
  const startExploring = useAuthStore((state) => state.startExploring)
  const { data } = usePlatformMeta()
  const meta = data ?? FALLBACK_META
  const { data: skus } = usePublicSkus()

  function explore() {
    startExploring()
    navigate('/dashboard')
  }
  function exploreCatalog() {
    startExploring()
    navigate('/marketplace')
  }

  const liveCatalog = Array.isArray(skus) && skus.length > 0
  const preview = (liveCatalog ? skus : ILLUSTRATIVE_SKUS).slice(0, 3)
  const tier1Cap = meta.onboarding.tier_limits.find((tier) => tier.tier === 1)?.deposit_cap_eur ?? 1000

  return (
    <div className="min-h-svh bg-surface-0">
      <header className="sticky top-0 z-30 border-b border-border-subtle bg-surface-0/85 backdrop-blur">
        <div className="mx-auto flex w-full max-w-6xl items-center justify-between gap-4 px-4 py-3.5 sm:px-6">
          <Link to="/" className="flex items-center gap-2.5" aria-label={`${meta.platform.name} home`}>
            <span className="flex size-9 items-center justify-center rounded-lg bg-accent-500 text-lg font-bold text-[#04120c]">
              C
            </span>
            <span className="text-base font-semibold tracking-tight">{meta.platform.name}</span>
          </Link>
          <nav aria-label="Main" className="hidden items-center gap-1 md:flex">
            {[
              { href: '#how-it-works', label: 'How it works' },
              { href: '#catalog', label: 'Catalogue' },
              { href: '#faq', label: 'FAQ' },
            ].map((item) => (
              <a key={item.href} href={item.href} className="btn btn-ghost !px-3 text-text-secondary">
                {item.label}
              </a>
            ))}
          </nav>
          <nav aria-label="Account" className="flex items-center gap-2">
            <Link to="/login" className="btn btn-ghost">
              Sign in
            </Link>
            <Button onClick={() => navigate('/register')}>Create account</Button>
          </nav>
        </div>
      </header>

      <section className="relative overflow-hidden border-b border-border-subtle">
        <div className="absolute inset-0 bg-grid opacity-40" aria-hidden="true" />
        <div className="absolute inset-0 bg-glow" aria-hidden="true" />
        <div className="relative mx-auto grid w-full max-w-6xl gap-12 px-4 py-16 sm:px-6 lg:grid-cols-[1.15fr_0.85fr] lg:items-center lg:py-24">
          <div className="max-w-3xl">
            <Badge tone="success" icon={<IconShield />}>
              Self-operated fleet · {meta.platform.jurisdiction}
            </Badge>
            <h1 className="mt-6 text-4xl leading-[1.08] font-semibold tracking-tight text-text-primary sm:text-5xl lg:text-6xl">
              Rent hashrate on hardware <span className="text-accent-400">that exists.</span>
            </h1>
            <p className="mt-6 max-w-2xl text-lg leading-relaxed text-text-secondary">
              We own and operate the mining fleet. You rent a measured slice of it, upgrade it as you go, and receive a
              pro-rata share of the coins it actually mines each epoch. Every input to that calculation is published.
            </p>

            <div className="mt-9 flex flex-wrap items-center gap-3">
              <Button
                className="!px-6 !py-3 !text-base"
                onClick={explore}
                icon={<IconArrowRight />}
              >
                Explore the platform
              </Button>
              <Button variant="secondary" className="!px-6 !py-3 !text-base" onClick={() => navigate('/register')}>
                Create an account
              </Button>
            </div>

            <ul className="mt-7 flex flex-wrap gap-x-5 gap-y-2 text-sm text-text-secondary">
              {['No deposit to explore', 'Fleet-backed capacity', 'Evidence every epoch'].map((item) => (
                <li key={item} className="flex items-center gap-1.5">
                  <IconCheck className="text-base text-accent-400" /> {item}
                </li>
              ))}
            </ul>

            <div className="mt-7 flex max-w-xl items-start gap-3 rounded-xl border border-warn-500/25 bg-warn-500/8 p-4">
              <IconInfo className="mt-0.5 shrink-0 text-base text-warn-400" />
              <p className="text-sm leading-relaxed text-text-secondary">
                <strong className="font-semibold text-text-primary">Rewards are variable.</strong> They depend on
                network difficulty, fleet uptime and coin price. We do not advertise a fixed yield or guarantee a return.
              </p>
            </div>
          </div>

          <div className="relative lg:pl-4">
            <div className="absolute -inset-4 rounded-[2rem] bg-accent-500/5 blur-2xl" aria-hidden="true" />
            <Card className="relative overflow-hidden border-border-strong/60 p-5 shadow-2xl shadow-black/30 sm:p-6">
              <div className="flex items-center justify-between gap-3 border-b border-border-subtle pb-4">
                <div>
                  <p className="text-xs font-semibold tracking-wide text-text-muted uppercase">Settlement, epoch by epoch</p>
                  <p className="mt-1 text-sm font-semibold text-text-primary">What an epoch statement shows</p>
                </div>
                <Badge tone="neutral" icon={<IconClock />}>
                  Illustrative
                </Badge>
              </div>
              <dl className="mt-2 divide-y divide-border-subtle">
                {SAMPLE_EPOCH.map((row) => (
                  <div key={row.label} className="flex items-center justify-between gap-4 py-3">
                    <dt className="text-sm text-text-secondary">
                      {row.label}
                      <span className="ml-2 text-xs text-text-muted">{row.note}</span>
                    </dt>
                    <dd className="tabular shrink-0 text-sm font-semibold text-text-primary">{row.value}</dd>
                  </div>
                ))}
              </dl>
              <p className="mt-4 flex items-start gap-2 border-t border-border-subtle pt-4 text-xs leading-relaxed text-text-muted">
                <IconInfo className="mt-0.5 shrink-0 text-sm" />
                Example layout only - not a live figure, a projection or a promise of income.
              </p>
            </Card>
          </div>
        </div>
      </section>

      <MarketingSection
        eyebrow="Transparency"
        title="What we publish, and why"
        description="A rental platform backed by real hardware can be audited. These figures come from fleet telemetry and pool settlements, not from a marketing spreadsheet."
        className="bg-surface-1"
      >
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {TRANSPARENCY.map(({ icon: Icon, label, value, note }) => (
            <Card key={label} className="flex flex-col gap-2 p-5">
              <span className="flex size-9 items-center justify-center rounded-lg bg-surface-2 text-lg text-info-400">
                <Icon />
              </span>
              <span className="mt-2 text-xs font-medium tracking-wide text-text-muted uppercase">{label}</span>
              <span className="text-lg font-semibold text-text-primary">{value}</span>
              <span className="text-xs leading-relaxed text-text-secondary">{note}</span>
            </Card>
          ))}
        </div>
      </MarketingSection>

      <MarketingSection
        id="evidence"
        eyebrow="Fleet-backed, pro-rata"
        title="The calculation is not a black box"
        description="Your share is derived from measured output, not from an advertised rate. The same three inputs are used for every contract, every epoch."
      >
        <div className="grid gap-5 lg:grid-cols-3">
          <Card className="p-6 lg:col-span-2">
            <ol className="grid gap-5 sm:grid-cols-3">
              {[
                {
                  icon: IconGlobe,
                  title: '1 · Pool payout',
                  body: 'Coins actually received by the fleet in the epoch, verifiable on-chain.',
                },
                {
                  icon: IconBolt,
                  title: '2 · Costs out',
                  body: 'Metered electricity and the published platform fee are deducted.',
                },
                {
                  icon: IconChart,
                  title: '3 · Pro-rata split',
                  body: 'What remains is distributed by contracted hashrate, not by seniority.',
                },
              ].map(({ icon: Icon, title, body }) => (
                <li key={title} className="flex flex-col gap-3">
                  <span className="flex size-10 items-center justify-center rounded-lg border border-accent-500/25 bg-accent-500/10 text-lg text-accent-400">
                    <Icon />
                  </span>
                  <h3 className="text-sm font-semibold text-text-primary">{title}</h3>
                  <p className="text-sm leading-relaxed text-text-secondary">{body}</p>
                </li>
              ))}
            </ol>
          </Card>
          <Card className="flex flex-col gap-3 border-warn-500/25 bg-warn-500/5 p-6">
            <span className="flex size-10 items-center justify-center rounded-lg bg-warn-500/12 text-lg text-warn-400">
              <IconShield />
            </span>
            <h3 className="text-base font-semibold text-text-primary">Shortfalls are visible</h3>
            <p className="text-sm leading-relaxed text-text-secondary">
              If rigs go offline or an epoch underperforms, the shortfall is recorded with its cause and passed through
              to customers. It is never smoothed into a flattering average.
            </p>
          </Card>
        </div>
      </MarketingSection>

      <MarketingSection
        eyebrow="Security & custody"
        title="Built so you can verify, not just trust"
        description="The same care applied to settlement applies to sessions, funds and personal data."
        className="bg-surface-1"
      >
        <div className="grid gap-4 lg:grid-cols-3">
          {SECURITY.map(({ icon: Icon, title, body }) => (
            <Card key={title} className="flex flex-col gap-3 p-6">
              <span className="flex size-10 items-center justify-center rounded-lg bg-surface-2 text-lg text-accent-400">
                <Icon />
              </span>
              <h3 className="text-base font-semibold text-text-primary">{title}</h3>
              <p className="text-sm leading-relaxed text-text-secondary">{body}</p>
            </Card>
          ))}
        </div>
      </MarketingSection>

      <MarketingSection
        id="compliance"
        eyebrow="Compliance status"
        title="Authorisation is pending, and we say so"
        description="Regulatory status is part of the product, not a footnote. We state what applies today and update this page when it changes."
      >
        <div className="grid gap-5 lg:grid-cols-[1.15fr_0.85fr]">
          <Card className="p-6">
            <Badge tone="warning" icon={<IconShield />}>
              MiCA / CASP: authorisation pending
            </Badge>
            <p className="mt-4 text-sm leading-relaxed text-text-secondary">
              We are not yet authorised as a crypto asset service provider under MiCA and do not claim a CASP licence.
              Until authorisation is granted, we operate within the limits published here and collect identity data only
              where the applicable rules require it. CryptoMine accepts customers in most countries worldwide (contracts
              are priced and settled in EUR); residents of comprehensively sanctioned jurisdictions are restricted, and
              local law may limit availability in some places.
            </p>
            <dl className="mt-6 grid gap-x-8 gap-y-4 border-t border-border-subtle pt-5 sm:grid-cols-2">
              {[
                { label: 'Jurisdiction of operation', value: meta.platform.jurisdiction },
                { label: 'Service availability', value: 'Most countries worldwide (sanctioned jurisdictions restricted)' },
                { label: 'CASP authorisation', value: 'Pending - not yet authorised' },
                { label: 'Regulator (operator-declared)', value: meta.platform.casp_regulator || 'Not yet designated' },
                { label: 'Licence reference', value: 'Not yet issued' },
                { label: 'CDD record retention', value: `${meta.compliance.kyc_retention_years} years (AMLR)` },
                {
                  label: 'Travel rule threshold',
                  value: `€${meta.compliance.travel_rule_threshold_eur.toLocaleString('en-GB')}`,
                },
              ].map((item) => (
                <div key={item.label}>
                  <dt className="text-xs text-text-muted">{item.label}</dt>
                  <dd className="mt-0.5 text-sm font-medium text-text-primary">{item.value}</dd>
                </div>
              ))}
            </dl>
          </Card>
          <Card className="p-6">
            <h3 className="text-base font-semibold text-text-primary">Verification tiers</h3>
            <p className="mt-2 text-sm leading-relaxed text-text-secondary">
              Browse at tier 0. Contact details unlock small deposits and renting; identity verification is required
              before withdrawals. Residence, not nationality, determines which limits apply.
            </p>
            <div className="mt-5 overflow-x-auto">
              <table className="w-full min-w-[26rem] text-left text-sm">
                <thead>
                  <tr className="border-b border-border-strong text-xs tracking-wide text-text-muted uppercase">
                    <th scope="col" className="py-2 pr-3 font-medium">Tier</th>
                    <th scope="col" className="py-2 pr-3 font-medium">Deposit cap</th>
                    <th scope="col" className="py-2 font-medium">Withdraw</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border-subtle">
                  {meta.onboarding.tier_limits.map((tier) => (
                    <tr key={tier.tier} className="text-text-secondary">
                      <th scope="row" className="py-2.5 pr-3 font-medium text-text-primary">
                        {tier.tier} · {tier.label}
                      </th>
                      <td className="tabular py-2.5 pr-3">
                        {tier.deposit_cap_eur === null
                          ? 'Unlimited'
                          : tier.deposit_cap_eur === 0
                            ? '—'
                            : `€${tier.deposit_cap_eur.toLocaleString('en-GB')}`}
                      </td>
                      <td className="py-2.5">{tier.withdraw_enabled ? 'Yes' : 'No'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="mt-4 text-xs leading-relaxed text-text-muted">
              Tier 1 deposits are capped at €{tier1Cap.toLocaleString('en-GB')} and require a verified email and phone
              number.
            </p>
          </Card>
        </div>
      </MarketingSection>

      <MarketingSection
        id="how-it-works"
        eyebrow="How it works"
        title="Three steps, each one optional until you need it"
        description="You can stop after step one and still see the entire product. Nothing is collected before there is a reason to collect it."
      >
        <ol className="grid gap-4 lg:grid-cols-3">
          {STEPS.map((step, index) => (
            <Card as="li" key={step.title} className="flex flex-col gap-3 p-6">
              <span className="tabular flex size-9 items-center justify-center rounded-full border border-accent-500/40 bg-accent-500/10 text-sm font-semibold text-accent-400">
                {index + 1}
              </span>
              <h3 className="text-base font-semibold text-text-primary">{step.title}</h3>
              <p className="text-sm leading-relaxed text-text-secondary">{step.body}</p>
            </Card>
          ))}
        </ol>
      </MarketingSection>

      <MarketingSection
        id="catalog"
        eyebrow="Catalogue preview"
        title="Contracts tied to real capacity"
        description="A snapshot of what a rental looks like. Availability and the rental asset are confirmed in the marketplace before you commit."
        className="bg-surface-1"
      >
        <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
          <Badge tone={liveCatalog ? 'success' : 'neutral'}>
            {liveCatalog ? 'Live catalogue' : 'Illustrative example'}
          </Badge>
          <Button variant="secondary" onClick={exploreCatalog} icon={<IconArrowRight />}>
            Browse the full catalogue
          </Button>
        </div>
        <div className="grid gap-4 md:grid-cols-3">
          {preview.map((sku) => (
            <Card key={sku.id} as="article" className="flex flex-col p-5">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <h3 className="text-base font-semibold text-text-primary">{sku.name}</h3>
                  <p className="mt-0.5 text-xs text-text-muted">
                    {sku.algorithm} · {sku.tier_name}
                  </p>
                </div>
                <Badge tone="neutral">Tier {sku.requires_kyc_tier}+</Badge>
              </div>
              <p className="mt-3 min-h-10 text-sm leading-relaxed text-text-secondary">{sku.description}</p>
              <dl className="mt-4 grid grid-cols-2 gap-3 border-y border-border-subtle py-4 text-sm">
                <div>
                  <dt className="text-xs text-text-muted">Hashrate</dt>
                  <dd className="tabular mt-0.5 font-semibold text-text-primary">
                    {formatHashrate(sku.base_hashrate_ths)}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs text-text-muted">Rental price</dt>
                  <dd className="tabular mt-0.5 font-semibold text-text-primary">
                    {formatCrypto(sku.rental_price)} / {sku.billing_period}
                  </dd>
                </div>
              </dl>
              <p className="mt-3 text-xs leading-relaxed text-text-muted">
                Minimum term {sku.min_term_periods} {sku.min_term_periods === 1 ? 'month' : 'months'}. Prices and
                capacity change with the fleet. No return is projected or promised.
              </p>
            </Card>
          ))}
        </div>
      </MarketingSection>

      <MarketingSection
        id="faq"
        eyebrow="Questions"
        title="The awkward questions, answered"
        description="If an answer sounds too good to be true, it is not on this page."
      >
        <div className="grid gap-3 lg:grid-cols-2">
          {FAQ_ITEMS.map((item) => (
            <details
              key={item.question}
              className="group rounded-xl border border-border-subtle bg-surface-1 p-5 open:border-border-strong"
            >
              <summary className="flex cursor-pointer list-none items-center justify-between gap-4 text-sm font-medium text-text-primary [&::-webkit-details-marker]:hidden">
                {item.question}
                <span className="text-xl leading-none text-accent-400 transition-transform group-open:rotate-45" aria-hidden="true">
                  +
                </span>
              </summary>
              <p className="mt-3 text-sm leading-relaxed text-text-secondary">{item.answer}</p>
            </details>
          ))}
        </div>
      </MarketingSection>

      <MarketingSection
        id="risk"
        eyebrow="Risk disclosure"
        title="What you are committing to"
        className="bg-surface-1"
      >
        <Card className="border-warn-500/25 bg-warn-500/5 p-6">
          <div className="flex items-start gap-3">
            <IconInfo className="mt-0.5 shrink-0 text-xl text-warn-400" />
            <div className="space-y-3 text-sm leading-relaxed text-text-secondary">
              <p>
                Mining returns depend on network difficulty, coin price, pool luck and hardware availability - none of
                which the platform controls. Rewards are variable and no fixed yield or guaranteed return is offered.
              </p>
              <p>
                Capital committed to a rental term is not repayable on demand. Nothing on this page is investment
                advice, an offer of a guaranteed return, or a claim that CASP authorisation has been granted.
              </p>
            </div>
          </div>
        </Card>
      </MarketingSection>

      <footer className="bg-surface-0">
        <div className="mx-auto w-full max-w-6xl px-4 py-12 sm:px-6">
          <div className="grid gap-8 sm:grid-cols-2 lg:grid-cols-4">
            <div className="sm:col-span-2 lg:col-span-1">
              <Link to="/" className="flex items-center gap-2.5" aria-label={`${meta.platform.name} home`}>
                <span className="flex size-8 items-center justify-center rounded-lg bg-accent-500 text-base font-bold text-[#04120c]">
                  C
                </span>
                <span className="text-sm font-semibold">{meta.platform.name}</span>
              </Link>
              <p className="mt-3 text-sm leading-relaxed text-text-secondary">
                Virtual miner rental backed by a self-operated fleet. Rewards are a share of actual mined output and
                vary accordingly.
              </p>
            </div>
            <div>
              <p className="text-sm font-semibold text-text-primary">Legal &amp; policies</p>
              <ul className="mt-3 space-y-2 text-sm text-text-secondary">
                <li>
                  <Link to="/register#legal" className="hover:text-accent-400 hover:underline">
                    Terms of service
                  </Link>
                </li>
                <li>
                  <Link to="/register#legal" className="hover:text-accent-400 hover:underline">
                    Privacy notice
                  </Link>
                </li>
                <li>
                  <Link to="/#risk" className="hover:text-accent-400 hover:underline">
                    Risk disclosure
                  </Link>
                </li>
              </ul>
            </div>
            <div>
              <p className="text-sm font-semibold text-text-primary">Platform</p>
              <ul className="mt-3 space-y-2 text-sm text-text-secondary">
                <li>
                  <Link to="/#how-it-works" className="hover:text-accent-400 hover:underline">
                    How it works
                  </Link>
                </li>
                <li>
                  <Link to="/#catalog" className="hover:text-accent-400 hover:underline">
                    Catalogue
                  </Link>
                </li>
                <li>
                  <Link to="/#faq" className="hover:text-accent-400 hover:underline">
                    FAQ
                  </Link>
                </li>
                <li>
                  <Link to="/#compliance" className="hover:text-accent-400 hover:underline">
                    Compliance status
                  </Link>
                </li>
              </ul>
            </div>
            <div>
              <p className="text-sm font-semibold text-text-primary">Account</p>
              <ul className="mt-3 space-y-2 text-sm text-text-secondary">
                <li>
                  <Link to="/login" className="hover:text-accent-400 hover:underline">
                    Sign in
                  </Link>
                </li>
                <li>
                  <Link to="/register" className="hover:text-accent-400 hover:underline">
                    Create account
                  </Link>
                </li>
              </ul>
            </div>
          </div>
          <p className="mt-10 border-t border-border-subtle pt-6 text-xs leading-relaxed text-text-muted">
            {meta.platform.version} · {meta.platform.jurisdiction} · CASP authorisation pending (EU). Transfers at or above €
            {meta.compliance.travel_rule_threshold_eur.toLocaleString('en-GB')} are subject to travel-rule data
            collection. Available in most countries; comprehensively sanctioned jurisdictions are restricted.
          </p>
        </div>
      </footer>
    </div>
  )
}
