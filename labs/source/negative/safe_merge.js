'use strict';
// Negative sample: no user input reaches a merge, no __proto__ handling.
const express = require('express');

const app = express();
app.use(express.json());

const DEFAULTS = Object.freeze({ theme: 'dark', locale: 'en' });

function buildConfig(overrides) {
  const merged = Object.assign({}, DEFAULTS, overrides);
  return { ...merged };
}

app.post('/settings', (req, res) => {
  const config = buildConfig({ theme: 'light' });
  res.json({ ok: true, config });
});

app.listen(8099);
