/**
 * Wallet: balances, deposit addresses and withdrawal requests.
 *
 * Two compliance controls are surfaced here rather than hidden, because both
 * change what the user can do:
 *
 * - Withdrawals need tier 2 CDD. Below that the form is replaced with an
 *   explanation and a link to verification, not a disabled button with no
 *   reason.
 * - Transfers at or above the AMLR travel-rule threshold collect beneficiary
 *   details before broadcast. The threshold is shown up front so it is not a
 *   surprise at submit time.
 *
 * Newly added withdrawal addresses carry a cooldown. It is the single most
 * effective control against a stolen session draining a balance.
 */
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Fragment, useState } from 'react'
import { Link } from 'react-router-dom'

import { IconAlert, IconCopy, IconDownload, IconShield, IconWallet } from '../components/icons'
import { Alert, Badge, Button, Card, CardHeader, EmptyState, KeyValue, SectionHeading } from '../components/ui'
import { api, newRequestId } from '../lib/api'
import { cn } from '../lib/cn'
import { formatCrypto, formatFiat, shortenAddress, shortenTx, timeAgo } from '../lib/format'
import { FALLBACK_META, usePlatformMeta } from '../lib/platformMeta'
import { SANDBOX_BALANCES, SANDBOX_DEPOSITS } from '../lib/sandbox'
import { selectKycTier, useAuthStore } from '../stores/auth'
import type { Balance, Deposit, DepositAddress } from '../lib/types'

type Tab = 'deposit' | 'withdraw'

interface WithdrawalRow {
  id: string
  asset: Balance['asset']
  destination_address: string
  amount: string
  network_fee: string
  platform_fee: string
  total_debited: string
  status: string
  requested_at: string
  approved_at: string | null
  broadcast_at: string | null
  confirmed_at: string | null
  rejection_reason: string
  tx_hash: string
}

const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? '/api/v1'

/** Cookie-authenticated file download; `api.request` assumes JSON responses. */
async function downloadCsv(path: string, filename: string) {
  const response = await fetch(`${API_BASE}${path}`, { credentials: 'include', headers: { Accept: 'text/csv' } })
  if (!response.ok) throw new Error(`Download failed (${response.status})`)
  const blob = await response.blob()
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  anchor.click()
  URL.revokeObjectURL(url)
}

/** Ordered lifecycle stages rendered from the timestamps already present on
 * the withdrawal row — no extra request needed to draw the pipeline. */
const WITHDRAWAL_STAGES: ReadonlyArray<{ key: keyof WithdrawalRow; label: string }> = [
  { key: 'requested_at', label: 'Requested' },
  { key: 'approved_at', label: 'Approved by compliance' },
  { key: 'broadcast_at', label: 'Broadcast to network' },
  { key: 'confirmed_at', label: 'Confirmed on chain' },
]

const TERMINAL_WITHDRAWAL_STATUSES: Record<string, string> = {
  rejected: 'Rejected',
  failed: 'Failed at provider',
  reversed: 'Funds returned to balance',
}

function withdrawalStageState(row: WithdrawalRow, index: number): 'done' | 'current' | 'upcoming' {
  const reached = WITHDRAWAL_STAGES.slice(0, index + 1).filter((stage) => row[stage.key]).length
  if (reached <= index) return 'upcoming'
  const allReached = WITHDRAWAL_STAGES.every((stage) => row[stage.key])
  return allReached || index === reached - 1 ? 'current' : 'done'
}

export function WalletPage() {
  const [tab, setTab] = useState<Tab>('deposit')
  const sandboxActive = useAuthStore((state) => state.sandboxActive)
  const tier = useAuthStore(selectKycTier)
  const { data } = usePlatformMeta()
  const meta = data ?? FALLBACK_META

  const realBalancesQuery = useQuery({
    queryKey: ['ledger-balances'],
    queryFn: () => api.get<Balance[]>('/ledger/balances/'),
    enabled: !sandboxActive,
  })
  const realDepositsQuery = useQuery({
    queryKey: ['wallet-deposits'],
    queryFn: () => api.get<Deposit[] | { results: Deposit[] }>('/wallets/deposits/'),
    enabled: !sandboxActive,
  })
  const withdrawalsQuery = useQuery({
    queryKey: ['wallet-withdrawals'],
    queryFn: () => api.get<{ results: WithdrawalRow[] }>('/wallets/withdrawals/'),
    enabled: !sandboxActive,
  })

  const balances = sandboxActive ? SANDBOX_BALANCES : (realBalancesQuery.data ?? [])
  const totalEur = balances.reduce((sum, balance) => sum + Number.parseFloat(balance.eur_value), 0)
  const canWithdraw = !sandboxActive && tier >= 2
  const realDeposits = Array.isArray(realDepositsQuery.data)
    ? realDepositsQuery.data
    : (realDepositsQuery.data?.results ?? [])
  const history = sandboxActive ? SANDBOX_DEPOSITS : realDeposits
  const withdrawals = withdrawalsQuery.data?.results ?? []

  return (
    <div className="space-y-6">
      <SectionHeading title="Wallet">
        <div className="flex gap-1 rounded-lg border border-border-subtle bg-surface-2 p-1">
          {(['deposit', 'withdraw'] as const).map((value) => (
            <button
              key={value}
              type="button"
              onClick={() => setTab(value)}
              aria-pressed={tab === value}
              className={`rounded-md px-4 py-1.5 text-sm font-medium capitalize transition-colors ${
                tab === value ? 'bg-accent-500 text-[#04120c]' : 'text-text-secondary hover:text-text-primary'
              }`}
            >
              {value}
            </button>
          ))}
        </div>
      </SectionHeading>

      <div className="grid gap-4 sm:grid-cols-3">
        <Card className="sm:col-span-1">
          <p className="text-xs font-medium tracking-wide text-text-muted uppercase">Total value</p>
          <p className="tabular mt-2 text-3xl font-semibold text-text-primary">{formatFiat(totalEur)}</p>
          <p className="mt-1 text-xs text-text-secondary">
            {balances.length} asset{balances.length === 1 ? '' : 's'}
          </p>
        </Card>
        <Card className="sm:col-span-2">
          <CardHeader title="Balances" icon={<IconWallet />} />
          <ul className="divide-y divide-border-subtle">
            {balances.map((balance) => (
              <BalanceRow key={balance.asset.id} balance={balance} />
            ))}
          </ul>
        </Card>
      </div>

      {tab === 'deposit' ? (
        <DepositPanel balances={balances} sandbox={sandboxActive} meta={meta} />
      ) : (
        <WithdrawPanel balances={balances} canWithdraw={canWithdraw} tier={tier} sandbox={sandboxActive} thresholdEur={meta.compliance.travel_rule_threshold_eur} />
      )}

      <Card>
        <CardHeader title="Deposit history" subtitle="Credited only after the required confirmations" />
        {history.length === 0 ? (
          <EmptyState title="No deposits yet" icon={<IconWallet />}>
            Send crypto to one of your deposit addresses above. It appears here the moment it is seen on chain, and is
            credited once confirmations are met.
          </EmptyState>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[40rem] text-left text-sm">
              <thead>
                <tr className="border-b border-border-strong text-xs tracking-wide text-text-muted uppercase">
                  <th scope="col" className="py-2.5 pr-4 font-medium">Asset</th>
                  <th scope="col" className="py-2.5 pr-4 font-medium">Transaction</th>
                  <th scope="col" className="py-2.5 pr-4 text-right font-medium">Amount</th>
                  <th scope="col" className="py-2.5 pr-4 font-medium">Confirmations</th>
                  <th scope="col" className="py-2.5 pr-4 font-medium">Status</th>
                  <th scope="col" className="py-2.5 text-right font-medium">When</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border-subtle">
                {history.map((deposit) => (
                  <tr key={deposit.id}>
                    <td className="py-3 pr-4 font-medium text-text-primary">{deposit.asset.symbol}</td>
                    <td className="py-3 pr-4 font-mono text-xs text-text-secondary">{shortenTx(deposit.tx_hash)}</td>
                    <td className="tabular py-3 pr-4 text-right font-mono text-xs text-accent-400">
                      {formatCrypto(deposit.amount, deposit.asset)}
                    </td>
                    <td className="tabular py-3 pr-4 text-text-secondary">
                      {deposit.confirmations}/{deposit.confirmations_required}
                    </td>
                    <td className="py-3 pr-4">
                      <Badge tone={deposit.status === 'credited' ? 'success' : deposit.status === 'failed' ? 'danger' : 'warning'}>
                        {deposit.status}
                      </Badge>
                    </td>
                    <td className="py-3 text-right text-xs whitespace-nowrap text-text-muted">
                      {timeAgo(deposit.first_seen_at)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {!sandboxActive ? (
        <Card>
          <CardHeader
            title="Withdrawal history"
            subtitle="Every request is held until a compliance reviewer approves it"
            action={
              <Button
                variant="secondary"
                icon={<IconDownload />}
                onClick={() => void downloadCsv('/ledger/statement.csv', 'cryptomine-statement.csv')}
              >
                Statement (CSV)
              </Button>
            }
          />
          {withdrawals.length === 0 ? (
            <EmptyState title="No withdrawals yet" icon={<IconAlert />}>
              Requested withdrawals appear here with their approval and settlement status.
            </EmptyState>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[40rem] text-left text-sm">
                <thead>
                  <tr className="border-b border-border-strong text-xs tracking-wide text-text-muted uppercase">
                    <th scope="col" className="py-2.5 pr-4 font-medium">Asset</th>
                    <th scope="col" className="py-2.5 pr-4 font-medium">Destination</th>
                    <th scope="col" className="py-2.5 pr-4 text-right font-medium">Amount</th>
                    <th scope="col" className="py-2.5 pr-4 text-right font-medium">Total debited</th>
                    <th scope="col" className="py-2.5 pr-4 font-medium">Status</th>
                    <th scope="col" className="py-2.5 text-right font-medium">Requested</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border-subtle">
                  {withdrawals.map((row) => (
                    <Fragment key={row.id}>
                    <tr>
                      <td className="py-3 pr-4 align-top font-medium text-text-primary">{row.asset.symbol}</td>
                      <td className="max-w-xs truncate py-3 pr-4 align-top font-mono text-xs text-text-secondary">
                        {shortenAddress(row.destination_address)}
                      </td>
                      <td className="tabular py-3 pr-4 text-right font-mono text-xs">{formatCrypto(row.amount, row.asset)}</td>
                      <td className="tabular py-3 pr-4 text-right font-mono text-xs">{formatCrypto(row.total_debited, row.asset)}</td>
                      <td className="py-3 pr-4">
                        <Badge
                          tone={
                            row.status === 'confirmed'
                              ? 'success'
                              : row.status === 'rejected' || row.status === 'failed'
                                ? 'danger'
                                : 'warning'
                          }
                        >
                          {row.status}
                        </Badge>
                      </td>
                      <td className="py-3 text-right text-xs whitespace-nowrap text-text-muted">
                        {timeAgo(row.requested_at)}
                      </td>
                    </tr>
                    <tr className="border-b border-border-subtle last:border-0">
                      <td colSpan={6} className="pb-3 pl-1">
                        <WithdrawalPipeline row={row} />
                      </td>
                    </tr>
                    </Fragment>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      ) : null}
    </div>
  )
}

/** Inline pipeline for one withdrawal: requested → approved → broadcast →
 * confirmed, or the terminal event (rejected / failed / reversed) with the
 * reason when the backend recorded one. */
function WithdrawalPipeline({ row }: { row: WithdrawalRow }) {
  const terminal = TERMINAL_WITHDRAWAL_STATUSES[row.status]
  return (
    <ol className="flex flex-wrap items-center gap-x-4 gap-y-2" aria-label="Withdrawal status timeline">
      {WITHDRAWAL_STAGES.map((stage, index) => {
        const state = withdrawalStageState(row, index)
        const when = row[stage.key]
        return (
          <li key={stage.key} className="flex items-center gap-1.5 text-xs">
            <span
              aria-hidden
              className={cn(
                'size-2 rounded-full',
                state === 'upcoming' ? 'border border-border-strong bg-transparent' : state === 'current' ? 'bg-accent-400' : 'bg-accent-500',
              )}
            />
            <span className={state === 'upcoming' ? 'text-text-muted' : 'text-text-secondary'}>
              {stage.label}
              {typeof when === 'string' && when ? (
                <span className="ml-1 font-mono text-[0.6875rem] text-text-muted">{new Date(when).toLocaleString()}</span>
              ) : null}
            </span>
          </li>
        )
      })}
      {terminal ? (
        <li className="flex items-center gap-1.5 text-xs">
          <span aria-hidden className="size-2 rounded-full bg-danger-500" />
          <span className="font-medium text-danger-400">{terminal}</span>
          {row.rejection_reason ? <span className="text-text-muted">— {row.rejection_reason}</span> : null}
        </li>
      ) : null}
    </ol>
  )
}

function BalanceRow({ balance }: { balance: Balance }) {
  const pending = Number.parseFloat(balance.pending)
  return (
    <li className="flex items-center justify-between gap-4 py-3">
      <div className="flex min-w-0 items-center gap-3">
        <span className="flex size-9 shrink-0 items-center justify-center rounded-full bg-surface-3 text-xs font-semibold text-text-primary">
          {balance.asset.symbol.slice(0, 4)}
        </span>
        <div className="min-w-0">
          <p className="truncate text-sm font-medium text-text-primary">{balance.asset.name}</p>
          <p className="text-xs text-text-muted">
            {balance.asset.symbol} · {balance.asset.chain}
          </p>
        </div>
      </div>
      <div className="text-right">
        <p className="tabular font-mono text-sm text-text-primary">{formatCrypto(balance.available, balance.asset)}</p>
        <p className="tabular text-xs text-text-muted">
          {formatFiat(balance.eur_value)}
          {pending > 0 ? <span className="ml-2 text-warn-400">+{formatCrypto(balance.pending)} pending</span> : null}
        </p>
      </div>
    </li>
  )
}

function DepositPanel({
  balances,
  sandbox,
  meta,
}: {
  balances: Balance[]
  sandbox: boolean
  meta: ReturnType<typeof usePlatformMeta>['data']
}) {
  const depositAssets = balances.filter((balance) => balance.asset.deposit_enabled)
  const [selected, setSelected] = useState(depositAssets[0]?.asset.id ?? '')
  const [copied, setCopied] = useState(false)
  const [creatingAddress, setCreatingAddress] = useState(false)
  const [addressError, setAddressError] = useState<string | null>(null)
  const queryClient = useQueryClient()
  const active = depositAssets.find((balance) => balance.asset.id === selected) ?? depositAssets[0]

  const addressesQuery = useQuery({
    queryKey: ['wallet-deposit-addresses'],
    queryFn: () => api.get<DepositAddress[]>('/wallets/deposit-addresses/'),
    enabled: !sandbox,
  })
  const addresses = addressesQuery.data ?? []
  const activeAddress = addresses.find((entry) => entry.asset.id === active?.asset.id)

  // Explore mode has no custody wallet, so it uses an obvious non-address
  // rather than anything that could receive funds.
  const address = sandbox ? 'SANDBOX-ADDRESS-NOT-A-REAL-DEPOSIT' : (activeAddress?.address ?? '')
  const threshold = meta?.compliance.travel_rule_threshold_eur ?? 1000

  async function createAddress() {
    if (!active || sandbox) return
    setCreatingAddress(true)
    setAddressError(null)
    try {
      await api.post<DepositAddress>('/wallets/deposit-addresses/', { asset: active.asset.slug })
      await queryClient.invalidateQueries({ queryKey: ['wallet-deposit-addresses'] })
    } catch (error) {
      setAddressError(error instanceof Error ? error.message : 'Could not create a deposit address.')
    } finally {
      setCreatingAddress(false)
    }
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(address)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 2000)
    } catch {
      // Clipboard access can be denied; the address is visible on screen anyway.
    }
  }

  return (
    <div className="grid gap-6 lg:grid-cols-3">
      <Card className="lg:col-span-2">
        <CardHeader title="Deposit address" subtitle="One dedicated address per asset, generated for your account" />

        {sandbox ? (
          <Alert tone="warning" title="Explore mode">
            No custody wallet is provisioned in explore mode, and nothing can be sent here. Register to get a real
            deposit address.
          </Alert>
        ) : null}

        <div className="mt-5">
          <label htmlFor="asset" className="mb-1.5 block text-sm font-medium text-text-secondary">
            Asset
          </label>
          <select
            id="asset"
            className="input"
            value={active?.asset.id ?? ''}
            onChange={(event) => setSelected(event.target.value)}
            disabled={sandbox}
          >
            {depositAssets.map((balance) => (
              <option key={balance.asset.id} value={balance.asset.id}>
                {balance.asset.symbol} — {balance.asset.name} ({balance.asset.chain.toUpperCase()})
              </option>
            ))}
          </select>
        </div>

        {!sandbox && !activeAddress ? (
          <div className="mt-5"><Button variant="secondary" onClick={() => void createAddress()} loading={creatingAddress} disabled={!active}>Create deposit address</Button></div>
        ) : null}
        {addressError ? <div className="mt-3"><Alert tone="danger" title="Could not create address">{addressError}</Alert></div> : null}

        <div className="mt-5 rounded-lg border border-border-subtle bg-surface-2/60 p-4">
          <p className="text-xs font-medium tracking-wide text-text-muted uppercase">Send only {active?.asset.symbol} on {active?.asset.chain.toUpperCase()}</p>
          <div className="mt-2 flex items-start gap-3">
            <code className="min-w-0 flex-1 break-all font-mono text-sm text-text-primary">{address || 'No deposit address generated yet.'}</code>
            <Button variant="secondary" onClick={copy} disabled={sandbox || !address} icon={<IconCopy />} className="shrink-0">
              {copied ? 'Copied' : 'Copy'}
            </Button>
          </div>
          <p className="mt-3 text-xs leading-relaxed text-danger-400">
            Sending any other asset to this address will result in permanent loss. We cannot recover funds sent on the
            wrong chain.
          </p>
        </div>

        {active ? (
          <dl className="mt-5">
            <KeyValue label="Confirmations required">{active.asset.confirmations_required}</KeyValue>
            <KeyValue label="Minimum credited">{formatCrypto(active.asset.min_deposit_credit, active.asset)}</KeyValue>
            <KeyValue label="Chain">{active.asset.chain.toUpperCase()}</KeyValue>
          </dl>
        ) : null}
      </Card>

      <Card>
        <CardHeader title="Before you deposit" icon={<IconShield />} />
        <ul className="space-y-3 text-sm text-text-secondary">
          <li className="flex gap-2.5">
            <span className="mt-0.5 text-accent-400">•</span>
            Deposits are credited automatically once confirmations are met. No action is needed from you.
          </li>
          <li className="flex gap-2.5">
            <span className="mt-0.5 text-accent-400">•</span>
            Funds are swept to platform treasury and credited to your internal balance. Custody is held by an
            MPC-wallet provider.
          </li>
          <li className="flex gap-2.5">
            <span className="mt-0.5 text-warn-400">•</span>
            Transfers of €{threshold.toLocaleString('en-GB')} or more are subject to EU travel-rule data collection on
            withdrawal.
          </li>
          <li className="flex gap-2.5">
            <span className="mt-0.5 text-warn-400">•</span>
            Deposits that trip sanctions or mixer screening are held for review before crediting.
          </li>
        </ul>
        <Link to="/verify" className="btn btn-ghost mt-5 w-full">
          Verification status
        </Link>
      </Card>
    </div>
  )
}

interface WithdrawalAddressBookEntry {
  id: string
  asset: Balance['asset']
  address: string
  label: string
  cooldown_until: string | null
  is_usable: boolean
  is_whitelisted: boolean
}

interface WithdrawalReceipt {
  network_fee: string
  platform_fee: string
  total_debited: string
  status: string
}

function WithdrawPanel({
  balances,
  canWithdraw,
  tier,
  sandbox,
  thresholdEur,
}: {
  balances: Balance[]
  canWithdraw: boolean
  tier: number
  sandbox: boolean
  thresholdEur: number
}) {
  const assets = balances.filter((balance) => balance.asset.withdraw_enabled)
  const queryClient = useQueryClient()
  const [assetSlug, setAssetSlug] = useState(assets[0]?.asset.slug ?? '')
  const activeAsset = assets.find((balance) => balance.asset.slug === assetSlug)?.asset ?? assets[0]?.asset
  const [address, setAddress] = useState('')
  const [amount, setAmount] = useState('')
  const [isSelfHosted, setIsSelfHosted] = useState(false)
  const [beneficiary, setBeneficiary] = useState('')
  const [beneficiaryCountry, setBeneficiaryCountry] = useState('')
  const [beneficiaryAddress, setBeneficiaryAddress] = useState('')
  const [formError, setFormError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [receipt, setReceipt] = useState<WithdrawalReceipt | null>(null)

  const addressesQuery = useQuery({
    queryKey: ['wallet-withdrawal-addresses'],
    queryFn: () => api.get<WithdrawalAddressBookEntry[]>('/wallets/withdrawal-addresses/'),
    enabled: !sandbox && canWithdraw,
  })
  const savedAddresses = (addressesQuery.data ?? []).filter((entry) => entry.asset.slug === activeAsset?.slug)
  const matchingAddress = savedAddresses.find((entry) => entry.address === address.trim())

  const parsedAmount = Number(amount)
  const assetRate = Number(activeAsset?.last_known_rate ?? 0)
  const rateKnown = Number.isFinite(assetRate) && assetRate > 0
  const eurValue = Number.isFinite(parsedAmount) && rateKnown ? parsedAmount * assetRate : 0

  // Fail safe when the asset has no known rate: the server decides whether the
  // travel rule applies from its own EUR valuation, so collecting the data
  // when we cannot show the threshold is better than silently hiding it.
  const travelRuleApplies = !rateKnown || eurValue >= thresholdEur

  async function saveAddress() {
    if (!activeAsset || !address.trim()) return
    setBusy(true)
    setFormError(null)
    try {
      await api.post<WithdrawalAddressBookEntry>('/wallets/withdrawal-addresses/', {
        asset: activeAsset.slug,
        address: address.trim(),
        label: `${activeAsset.symbol} withdrawal`,
      })
      await queryClient.invalidateQueries({ queryKey: ['wallet-withdrawal-addresses'] })
    } catch (error) {
      setFormError(error instanceof Error ? error.message : 'Could not save address.')
    } finally {
      setBusy(false)
    }
  }

  async function revokeAddress(id: string) {
    setBusy(true)
    setFormError(null)
    try {
      await api.delete(`/wallets/withdrawal-addresses/${id}/`)
      await queryClient.invalidateQueries({ queryKey: ['wallet-withdrawal-addresses'] })
    } catch (error) {
      setFormError(error instanceof Error ? error.message : 'Could not revoke address.')
    } finally {
      setBusy(false)
    }
  }

  async function submitWithdrawal(event: React.FormEvent) {
    event.preventDefault()
    if (!activeAsset || !address.trim() || !amount) return
    setBusy(true)
    setFormError(null)
    setReceipt(null)
    try {
      const created = await api.post<WithdrawalReceipt>(
        '/wallets/withdrawals/',
        {
          asset: activeAsset.slug,
          amount,
          address: address.trim(),
          beneficiary_name: beneficiary,
          beneficiary_country: beneficiaryCountry,
          beneficiary_is_self_hosted: isSelfHosted,
          // The beneficiary's own address, not the crypto destination: the
          // travel-rule record must carry what was actually disclosed.
          beneficiary_address: beneficiaryAddress.trim(),
          transfer_purpose: 'customer_request',
        },
        { idempotencyKey: newRequestId() },
      )
      setReceipt(created)
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['wallet-withdrawals'] }),
        queryClient.invalidateQueries({ queryKey: ['ledger-balances'] }),
        queryClient.invalidateQueries({ queryKey: ['ledger-statement'] }),
      ])
    } catch (error) {
      setFormError(error instanceof Error ? error.message : 'Could not request withdrawal.')
    } finally {
      setBusy(false)
    }
  }

  if (sandbox) {
    return (
      <Card><EmptyState title="Withdrawals are not available in explore mode" icon={<IconAlert />} action={<Link to="/register" className="btn btn-primary">Create a real account</Link>}>Explore mode has no real balance, so there is nothing to withdraw. No simulated withdrawal is shown.</EmptyState></Card>
    )
  }

  if (!canWithdraw) {
    return (
      <Card><EmptyState title={`Identity verification required (you are at tier ${tier})`} icon={<IconShield />} action={<Link to="/verify" className="btn btn-primary">Start verification</Link>}>Withdrawals unlock at tier 2. Under EU anti-money-laundering rules we must verify your identity before funds can leave. Depositing, renting and upgrading work at your current tier.</EmptyState></Card>
    )
  }

  return (
    <div className="grid gap-6 lg:grid-cols-3">
      <Card className="lg:col-span-2">
        <CardHeader title="Request a withdrawal" subtitle="Funds are held on request and released only after the transfer is signed" />
        {formError ? <div className="mb-4"><Alert tone="danger" title="Withdrawal request failed">{formError}</Alert></div> : null}
        {receipt ? <div className="mb-4"><Alert tone="success" title={`Withdrawal ${receipt.status}`}>Hold posted. Network fee {receipt.network_fee}; platform fee {receipt.platform_fee}; total debited {receipt.total_debited}.</Alert></div> : null}

        <form className="space-y-4" onSubmit={submitWithdrawal}>
          <div>
            <label htmlFor="withdrawal-asset" className="mb-1.5 block text-sm font-medium text-text-secondary">Asset</label>
            <select id="withdrawal-asset" className="input" value={activeAsset?.slug ?? ''} onChange={(event) => { setAssetSlug(event.target.value); setAddress(''); setReceipt(null); setFormError(null) }}>
              {assets.map((balance) => <option key={balance.asset.id} value={balance.asset.slug}>{balance.asset.symbol} — {balance.asset.name}</option>)}
            </select>
            {assets.length === 0 ? <p className="mt-2 text-sm text-text-secondary">No withdrawable funded assets are available.</p> : null}
          </div>

          <div>
            <label htmlFor="amount" className="mb-1.5 block text-sm font-medium text-text-secondary">Amount ({activeAsset?.symbol ?? 'asset'})</label>
            <input id="amount" className="input tabular font-mono" value={amount} onChange={(event) => setAmount(event.target.value)} placeholder="0.00000000" inputMode="decimal" required />
            <p className="tabular mt-1.5 text-xs text-text-muted">{rateKnown ? `≈ ${formatFiat(eurValue)}` : 'EUR value is not available for this asset; travel-rule details may still be required'}</p>
          </div>

          <div>
            <label htmlFor="address" className="mb-1.5 block text-sm font-medium text-text-secondary">Destination address</label>
            <input id="address" className="input font-mono" value={address} onChange={(event) => setAddress(event.target.value)} placeholder="Destination address" autoComplete="off" spellCheck={false} required />
            <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
              <p className="text-xs text-text-muted">New addresses carry a cooldown. {matchingAddress?.is_usable ? 'This address is usable.' : matchingAddress?.cooldown_until ? `Available ${new Date(matchingAddress.cooldown_until).toLocaleString()}.` : 'Save this address to your book first.'}</p>
              <Button type="button" variant="secondary" className="!px-3 !py-1.5 !text-xs" onClick={() => void saveAddress()} disabled={!address.trim() || !activeAsset || Boolean(matchingAddress) || busy}>Save address</Button>
            </div>
          </div>

          {savedAddresses.length ? (
            <div className="rounded-lg border border-border-subtle p-3">
              <p className="text-xs font-medium tracking-wide text-text-muted uppercase">Address book · {activeAsset?.symbol}</p>
              <ul className="mt-2 space-y-2">
                {savedAddresses.map((entry) => (
                  <li key={entry.id} className="flex items-center justify-between gap-2 text-xs">
                    <span className="min-w-0 truncate font-mono">{entry.address}</span>
                    <span className="flex shrink-0 items-center gap-2">
                      <Badge tone={entry.is_usable ? 'success' : 'warning'}>{entry.is_usable ? 'usable' : 'cooldown'}</Badge>
                      <Button type="button" variant="danger" className="!px-2 !py-1 !text-xs" onClick={() => void revokeAddress(entry.id)} disabled={busy}>Revoke</Button>
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}

          <label className="flex cursor-pointer items-start gap-3 rounded-lg border border-border-subtle bg-surface-2/50 p-4 text-sm">
            <input type="checkbox" className="mt-1 size-4 accent-accent-500" checked={isSelfHosted} onChange={(event) => setIsSelfHosted(event.target.checked)} />
            <span className="text-text-secondary"><span className="font-medium text-text-primary">This is a self-hosted wallet</span><span className="mt-1 block text-xs leading-relaxed">Not held by an exchange or another provider. Self-hosted destinations require proof of ownership under AMLR.</span></span>
          </label>

          {travelRuleApplies ? (
            <div className="rounded-lg border border-warn-500/30 bg-warn-500/8 p-4">
              <p className="flex items-center gap-2 text-sm font-semibold text-warn-400"><IconAlert /> Travel-rule information required</p>
              <p className="mt-1.5 text-xs leading-relaxed text-text-secondary">{rateKnown ? 'This transfer reaches the EU travel-rule threshold.' : 'The EUR value of this transfer cannot be shown for this asset, so it may reach the EU travel-rule threshold.'} Beneficiary details are collected before broadcast and retained independently of the transfer.</p>
              <div className="mt-4 grid gap-4 sm:grid-cols-2">
                <div><label htmlFor="beneficiary" className="mb-1.5 block text-xs font-medium text-text-secondary">Beneficiary full name</label><input id="beneficiary" className="input" value={beneficiary} onChange={(event) => setBeneficiary(event.target.value)} required /></div>
                <div><label htmlFor="beneficiary-country" className="mb-1.5 block text-xs font-medium text-text-secondary">Beneficiary country</label><input id="beneficiary-country" className="input font-mono uppercase" maxLength={2} value={beneficiaryCountry} onChange={(event) => setBeneficiaryCountry(event.target.value.toUpperCase())} placeholder="DE" /></div>
                <div className="sm:col-span-2"><label htmlFor="beneficiary-address" className="mb-1.5 block text-xs font-medium text-text-secondary">Beneficiary address (optional)</label><input id="beneficiary-address" className="input" value={beneficiaryAddress} onChange={(event) => setBeneficiaryAddress(event.target.value)} placeholder="Street, city, country" /></div>
              </div>
            </div>
          ) : <p className="text-xs text-text-muted">Travel-rule details will be requested if the transfer reaches €{thresholdEur.toLocaleString('en-GB')}.</p>}

          <Button type="submit" className="w-full" loading={busy} disabled={!address.trim() || !amount || !activeAsset || (travelRuleApplies && !beneficiary)}>Request withdrawal</Button>
        </form>
      </Card>

      <Card>
        <CardHeader title="Summary" />
        <dl><KeyValue label="Amount">{formatCrypto(amount || '0', activeAsset)}</KeyValue><KeyValue label="Network fee">Calculated at request</KeyValue><KeyValue label="Platform fee">Calculated at request</KeyValue><KeyValue label="Total debited">{receipt ? formatCrypto(receipt.total_debited, activeAsset) : 'Calculated at request'}</KeyValue><KeyValue label="Destination" mono>{address ? shortenAddress(address) : '—'}</KeyValue><KeyValue label="Travel rule">{travelRuleApplies ? (rateKnown ? 'Required' : 'May be required') : 'Not required'}</KeyValue></dl>
        <Alert tone="info">Withdrawals are two-phase. Your balance is held when you request and released to chain once the transfer is signed; failures are reversed automatically.</Alert>
        <p className="mt-4 text-xs leading-relaxed text-text-muted">A temporary withdrawal lock applies for 24 hours after any password or 2FA change.</p>
      </Card>
    </div>
  )
}
