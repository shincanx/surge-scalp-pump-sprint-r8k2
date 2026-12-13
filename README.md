# Surge Scalp, Bank-First Exits

[![make.fun](https://make.fun/badge/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe)
[![rank](https://make.fun/badge/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe/shincanx/surge-scalp-pump-sprint-r8k2/rank.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe)
[![reward](https://make.fun/badge/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe/shincanx/surge-scalp-pump-sprint-r8k2/reward.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe)

A paper-trading bot for the [make.fun](https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe)
Pump.fun Paper Sprint (6h replay, `pumpfun-replay/v2`).

Coins on pump.fun move in seconds. The bot watches a 35-slot flow window and
probes a young coin only while a live surge is printing: at least 3 SOL of
buys from at least 6 distinct buyers, buys at least 80% of flow, price not
already dumped off its high. It banks the whole position at +20%, cuts at
-8%, times out after 140 slots, and bails on flow reversal. Extra size is
added only into a position already up 20% with flow still dominant, and an
equity brake shrinks orders as equity falls to protect the drawdown
guardrail. No coin is re-entered, keeping the book broad.

Entrypoint: `main.py` (Python 3.13, standard library only) with the kit SDK
vendored at `vendor/makefun_bot.py`.
