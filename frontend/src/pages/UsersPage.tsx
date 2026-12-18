/** Users overview page for staff – lists all customers with basic details. */
import { useEffect, useState } from 'react'
import { Link, UseNav } from 'react-router-dom'
import { Table, Badge } from '../components/ui'

type UserRow = {
  id: string
  email: string
  displayName: string
  kycTier: string
  country: string
  joined: string
  status: string
}

/** Mock user data – in production this would be fetched from the Django
 *  /users/ endpoint or a dedicated API. */
const mockUsers: UserRow[] = [
  { id: '1', email: 'alice@example.com', displayName: 'Alice', kycTier: 'Verified', country: 'US', joined: '2024-03-01', status: 'Active' },
  { id: '2', email: 'bob@example.com', displayName: 'Bob', kycTier: 'Basic', country: 'CA', joined: '2024-04-15', status: 'Active' },
  { id: '3', email: 'carol@example.com', displayName: 'Carol', kycTier: 'Enhanced', country: 'IE', joined: '2024-05-20', status: 'Suspended' },
  { id: '4', email: 'dave@example.com', displayName: 'Dave', kycTier: 'Verified', country: 'GB', joined: '2024-06-10', status: 'Active' },
  { id: '5', email: 'eve@example.com', displayName: 'Eve', kycTier: 'Basic', country: 'AU', joined: '2024-07-01', status: 'Active' },
]

export function UsersPage() {
  const [users, setUsers] = useState<UserRow[]>(mockUsers)

  useEffect(() => {
    // placeholder – keep mock data; replace with fetch('/api/v1/users/') etc.
  }, [])

  return (
    <div className="space-y-6">
      <h1 className="text-xl font-semibold tracking-tight">
        Users Overview
      </h1>
      <p className="text-sm text-text-secondary">
        Staff can view and search the customer base.
      </p>

      <Table>
        <thead>
          <tr className="border-b border-border-strong text-xs tracking-wide text-text-muted uppercase">
            <th scope="col" className="py-3 pr-4 font-medium">Email</th>
            <th scope="col" className="py-3 pr-4 font-medium">Display Name</th>
            <th scope="col" className="py-3 pr-4 font-medium">KYC Tier</th>
            <th scope="col" className="py-3 pr-4 font-medium">Country</th>
            <th scope="col" className="py-3 pr-4 text-right font-medium">Joined</th>
            <th scope="col" className="py-3 text-right font-medium">Status</th>
          </tr>
        </thead>
        <tbody>
          {users.length === 0 ? (
            <tr>
              <td className="py-6 text-center text-text-secondary" colSpan={6}>
                No users found.
              </td>
            </tr>
          ) : (
            users.map((u) => (
              <tr key={u.id} className="border-b border-border-subtle hover:bg-surface-2/50">
                <td className="py-3 pr-4">{u.email}</td>
                <td className="py-3 pr-4">{u.displayName}</td>
                <td className="py-3 pr-4">
                  <Badge tone={
                    u.kycTier === 'Verified' ? 'success' : u.kycTier === 'Enhanced' ? 'warning' : 'neutral'
                  }>
                    {u.kycTier}
                  </Badge>
                </td>
                <td className="py-3 pr-4">{u.country}</td>
                <td className="py-3 pr-4">{u.joined}</td>
                <td className="py-3 text-right">
                  <Badge tone={u.status === 'Active' ? 'success' : 'danger'}>
                    {u.status}
                  </Badge>
                </td>
              </tr>
            ))}
          )}
        </tbody>
      </Table>

      <div className="mt-4 flex items-center justify-between">
        <Link to="/admin-dashboard" className="btn btn-secondary">
          Back to admin dashboard
        </Link>
      </div>
    </div>
  )
}