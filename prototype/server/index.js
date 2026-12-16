// CryptoMine server entrypoint.
import express from 'express';
import path from 'path';
import { fileURLToPath } from 'url';
import { migrate, db } from './db.js';
import { api } from './routes/api.js';
import { admin } from './routes/admin.js';
import { tickTelemetry, tickDeposits } from './seed.js';

migrate();

const app = express();
app.disable('x-powered-by');
app.use(express.json());

// trust proxy for demo env
app.set('trust proxy', 1);

app.use('/api', api);
app.use('/api/admin', admin);

// error handler (bulk ops throw plain objects)
app.use((err, req, res, next) => {
  if (err && err.status) return res.status(err.status).json({ error: err.message });
  console.error(err);
  res.status(500).json({ error: 'Internal error' });
});

const __dirname = path.dirname(fileURLToPath(import.meta.url));
app.use(express.static(path.join(__dirname, '..', 'public'), { extensions: ['html'] }));

// SPA-ish fallbacks
app.get('/cpanel*', (req, res) => res.sendFile(path.join(__dirname, '..', 'public', 'cpanel.html')));
app.get('/', (req, res) => res.sendFile(path.join(__dirname, '..', 'public', 'index.html')));

// background scheduler — keeps "real-time" panels moving and deposits confirming
setInterval(() => { try { tickTelemetry(); } catch (e) { console.error('telemetry tick', e); } }, 60_000);
setInterval(() => { try { tickDeposits(); } catch (e) { console.error('deposit tick', e); } }, 30_000);

const PORT = process.env.PORT || 3000;
app.listen(PORT, () => {
  console.log(`CryptoMine listening on http://localhost:${PORT}`);
  console.log(`  customer portal: /  |  admin: /cpanel  (DB: ${db.name})`);
});
