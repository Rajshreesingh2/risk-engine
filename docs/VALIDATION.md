# Numerical validation of price and Greeks

Everything here is reproducible: the engine is deterministic and does not depend on the thread count, so the same command gives the same numbers on the same build. Results may differ in the last digits on other CPU architectures or compilers (floating-point contraction); only x86-64 has been run. The raw output is in `docs/greeks-validation.json`.

```
build/price greeks [spot= vol= rate= strike= maturity= dates= train_paths= price_paths= buckets= threads= seed= tree_steps= repeats=]
```

## What is measured
For bump sizes 0.25%, 0.5%, 1%, 2% and 5% of spot: delta and gamma; their **sampling standard errors** (per-path common-random-number estimates, so they describe the Greek, not just the price); the **spread across independent seeds** (`repeats`); the error against the binomial tree (2,000 steps); and, for a one-date contract (a European put), the analytic **Black-Scholes** price, delta and gamma. `european_check` always runs the one-date case against Black-Scholes, whatever the contract.

## Tests that run in CI (`tests/tests.cpp`)
- One exercise date reproduces Black-Scholes price, delta and gamma within four standard errors for five regimes (vol 10 to 40%, maturity 0.25 to 5 years, in and out of the money, 100,000 paths).
- The reported delta standard error agrees with the observed spread over 14 independent seeds (between 0.5x and 2x).
- Edge cases stay finite and never price below intrinsic value: maturity 0.05, strike 5 and 400, volatility 150%, maturity 10 years.

## Findings (100,000 training and pricing paths, 10 seeds; errors are MC minus tree)

| Regime | Bump | Delta (se) | Delta error | Gamma (se) | Gamma error |
|---|---|---|---|---|---|
| Base: vol 20%, T 1, 50 dates | 0.25% | -0.7084 (0.0175) | -0.0126 | -0.2698 (0.5085) | -0.356 |
| | 1% | -0.6886 (0.0064) | +0.0072 | 0.0972 (0.0463) | +0.011 |
| | 5% | -0.6959 (0.0023) | -0.0001 | 0.0876 (0.0031) | +0.001 |
| Low vol: vol 10%, T 0.25, 12 dates | 1% | -0.2064 (0.0015) | -0.0014 | 0.1572 (0.0071) | -0.013 |
| | 2% | -0.2128 (0.0011) | -0.0077 | 0.1657 (0.0028) | -0.005 |
| | 5% | -0.2533 (0.0006) | **-0.0482** | 0.1721 (0.0008) | +0.002 |
| High vol: vol 40%, T 2, 50 dates | 1% | -0.4461 (0.0083) | -0.0033 | 0.0061 (0.0559) | -0.019 |
| | 5% | -0.4443 (0.0030) | -0.0016 | 0.0272 (0.0038) | +0.003 |

Full tables for five regimes are in the JSON file.

1. **The error bars are honest.** The pathwise standard error matches the seed-to-seed spread in every row (within about 2x; the largest ratio, 1.8x, is at the smallest bump where the estimate is itself noisy), and the European check agrees with Black-Scholes within sampling error.
2. **Small bumps are unusable for gamma.** At 0.25% the Bermudan gamma standard error is several times the gamma itself and the sign is wrong. Noise falls roughly as 1/h^2 for gamma; this is why the default is 5%.
3. **Large bumps are biased when volatility times root-maturity is small.** In the low-vol regime (sigma x sqrt(T) = 0.05) a 5% bump moves delta by -0.048, which is 80 times its standard error. A bump equal to one standard deviation of the move is too large there. In the base regime (sigma x sqrt(T) = 0.2) and the high-vol regime a 5% bump is fine.
4. **Practical rule from these runs (an empirical heuristic, not a theorem):** use a bump of roughly 0.2 to 0.5 x sigma x sqrt(T), never below about 1%, and check the output's `bump_in_sigma_sqrt_t` column. The engine's default of 5% is appropriate for the default contract only. Change it with `--bump` or the Configuration page when volatility or maturity are very different, and report the standard error with the Greek.
5. **Bermudan versus European.** With 12 or 50 dates the exercise policy adds approximation error that the tree comparison includes; with one date it is absent, which is why the Black-Scholes check isolates the simulator, discounting and finite-difference code.

## Not yet done
- No independent Bermudan reference beyond the CRR tree (for example a different method such as a PDE or a published benchmark table). The tree gives 4.478 for the default contract.
- Gamma and delta standard errors for a multi-position book are an upper bound (sum of absolute quantities times each position's error), because positions share paths.
- No dividends, volatility surface or stochastic volatility.
