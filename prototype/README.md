# CryptoMine — Full-stack Reference Prototype (Node.js)

This directory contains the sandbox-built reference implementation of the
five-area coordinated upgrade (customer dashboard, hardware-backed
marketplace, /cpanel administration, miner detail telemetry, wallet &
earnings). It is kept as a specification/prototype reference; the canonical
product is the Django + React application at the repository root.

## Run the prototype

```bash
npm install
npm run seed   # creates data/cryptomine.db with the physical fleet
npm start      # http://localhost:3000
```

Demo logins (email only): `demo@cryptomine.io` (customer), `admin@cryptomine.io` (admin → /cpanel).
