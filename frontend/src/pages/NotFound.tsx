/** 404. */
import { Link, useNavigate } from 'react-router-dom'

import { IconArrowLeft } from '../components/icons'
import { Button } from '../components/ui'

export function NotFoundPage() {
  const navigate = useNavigate()
  return (
    <div className="flex min-h-svh flex-col items-center justify-center gap-4 bg-surface-0 px-4 text-center">
      <p className="tabular text-6xl font-semibold text-border-strong">404</p>
      <h1 className="text-xl font-semibold text-text-primary">That page does not exist</h1>
      <p className="max-w-md text-sm text-text-secondary">
        The link may be out of date, or the resource may belong to another account.
      </p>
      <div className="mt-2 flex flex-wrap justify-center gap-3">
        <Button variant="secondary" onClick={() => navigate(-1)} icon={<IconArrowLeft />}>
          Go back
        </Button>
        <Link to="/dashboard" className="btn btn-primary">
          Dashboard
        </Link>
      </div>
    </div>
  )
}
