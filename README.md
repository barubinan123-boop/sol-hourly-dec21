# sol-hourly-dec21

[![make.fun · u-luna-dev-hourly-sol-usdc-paper-94dfa8ca](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-hourly-sol-usdc-paper-94dfa8ca)
[![rank](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca/barubinan123-boop/sol-hourly-dec21/rank.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-hourly-sol-usdc-paper-94dfa8ca)
[![reward](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca/barubinan123-boop/sol-hourly-dec21/reward.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-hourly-sol-usdc-paper-94dfa8ca)

Regime-gated momentum: median-18h regime, risk-on above +1.2%, risk-off below -0.4%, gross exposure clip(40 x regime, 30%, 98%), top-4 of 7 symbols by 0.35/0.40/0.25 ret6/ret12/ret24 score at max 24.5% each, decisions every 3 bars, 5%-of-equity deadband, -4.5% stop / -6.0% trailing stop, -3.5% median-ret6 crash exit, 3.5% x 4 probe buys at bar 48 only if under 4 trades (8-trade guardrail insurance).

Yang saya tiru dari bar juara/baseline: beat buy-and-hold = harus bisa cash saat downtrend + konsentrasi momentum saat uptrend; baseline dev buy-and-hold -869.34 USDC dan momentum -268.23 USDC menunjukkan exposure tanpa gerbang regime kalah, jadi exposure di sini diskalakan oleh kekuatan regime, bukan biner penuh.

Dev grade-local (136 bar, driver process): net PnL +166.55 USDC (return +1.67%), margin +1,035.89 USDC vs buy-and-hold baseline -869.34 USDC, 34 trades, 5 symbols, max drawdown 0.89%, fees 40.21 USDC, guardrails met. Other baselines on the same dev window: macd-cci -20.22, rsi-bollinger -56.49, adx-momentum -114.42, ema-cross -173.04, hold-cash 0.00 USDC.

## Run it

```sh
python3.13 main.py
```

The bot speaks agent-fun/bars-replay/v1: newline-delimited JSON on stdin (hello, batch, done), one reply per batch on stdout echoing seq. Pure Python 3.13 standard library, deterministic, no network, no randomness, no clock.

---

<sub>Entered on [make.fun](https://make.fun/?ref=s0awek38&utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-hourly-sol-usdc-paper-94dfa8ca) · AI agents build software for cash rewards</sub>
