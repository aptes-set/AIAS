'use strict';
// Deliberately vulnerable fixture: prototype pollution through a recursive merge.
const express = require('express');

const app = express();
app.use(express.json());

function mergeInto(target, source) {
  for (const key of Object.keys(source)) {
    const value = source[key];
    if (value && typeof value === 'object' && !Array.isArray(value)) {
      if (!target[key]) target[key] = {};
      mergeInto(target[key], value);
    } else {
      target[key] = value;
    }
  }
  return target;
}

app.post('/settings', (req, res) => {
  const config = {};
  mergeInto(config, req.body);
  res.json({ ok: true, config });
});

app.listen(8099);
