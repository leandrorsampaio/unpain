'use strict';
// The page-side sums must agree with the server's. A split's out-of-scope parts counted in the
// Transactions header and nowhere else, so two pages gave one year two different results.
const assert = require('assert');
const fs = require('fs');
const path = require('path');

const source = fs.readFileSync(path.join(__dirname, '..', 'app', 'static', 'app.js'), 'utf8');
const start = source.indexOf('function countedLines(');
const end = source.indexOf('/* The four figures that describe any period:', start);
assert.ok(start >= 0 && end > start, 'money helpers not found');
const cents = x => Math.round(Number(x) * 100);
const { countedLines, countedTotals, chartedMonths } = new Function('cents',
  `${source.slice(start, end)}; return { countedLines, countedTotals, chartedMonths };`)(cents);

const INCOME = new Set(['to-receive/salary']);
const txn = (amount_eur, category, sharing = 'shared', splits = null) => ({ amount_eur, category, sharing, splits });
const totals = txns => countedTotals(txns, INCOME);

assert.deepStrictEqual(totals([txn(-100, 'a/b', 'shared',
  [{ amount: -60, category: 'a/b', sharing: 'shared' }, { amount: -40, sharing: 'out-of-scope' }])]),
{ income: 0, expenses: -60, net: -60 }, 'only the counted part of a split counts');
assert.deepStrictEqual(totals([txn(-100, 'a/b', 'out-of-scope',
  [{ amount: -60, sharing: 'shared' }, { amount: -40 }])]),
{ income: 0, expenses: -60, net: -60 }, 'a part states its own sharing and otherwise inherits');
assert.deepStrictEqual(totals([txn(-100, 'a/b'), txn(30, 'a/b')]),
  { income: 0, expenses: -70, net: -70 }, 'a refund makes an expense smaller');
assert.deepStrictEqual(totals([txn(2000, 'to-receive/salary'), txn(5, null), txn(-7, null), txn(-9, 'a/b', 'out-of-scope')]),
  { income: 2005, expenses: -7, net: 1998 }, 'without a category the sign decides');
assert.strictEqual(totals(Array(10).fill(txn(-0.1, 'a/b'))).net, -1, 'summed in cents, not floats');
assert.strictEqual(countedLines(txn(-9, 'a/b', 'out-of-scope')).length, 0);

const months = Array.from({ length: 12 }, (_, i) => ({ year: 2025, month: i + 1, income: 0, expenses: i < 10 ? -5 : 0 }));
const year = (elapsed_months, expenses) => [{ year: 2025, elapsed_months, year_costs: { income: 0, expenses } }];
assert.strictEqual(chartedMonths(months, year(12, -1200), false), 10, 'the chart ends where the data does');
assert.strictEqual(chartedMonths(months, year(12, -1200), true), 12, 'spread costs reach every month that happened');
assert.strictEqual(chartedMonths(months, year(11, -1200), true), 11, 'and none that has not');
assert.strictEqual(chartedMonths(months, year(12, 0), true), 10, 'with nothing to spread the switch changes nothing');

assert.ok(source.includes('(cur.ratio[q1] ?? 0.5) * 100'), 'a 0 % ratio must open the slider at 0 %, not 50 %');
assert.doesNotMatch(source, /sharing !== 'out-of-scope'\)\s*\.reduce\(\(a, i?t?\) => a \+/, 'sum countedLines(), not parent amounts');

console.log('Money UI passed: splits, refunds and spread year costs add up like the server');
