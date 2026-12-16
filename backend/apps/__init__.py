"""Local Django applications.

Dependency order (a lower layer must never import models from a higher one):

    common -> pricing -> accounts -> ledger -> kyc -> wallets
                                              -> fleet -> miners -> orders -> accrual

`backoffice` sits on top and may read from all of them.

Cross-app foreign keys are declared as string references ("ledger.Account")
rather than direct model imports, so import order never matters at module load.
"""
