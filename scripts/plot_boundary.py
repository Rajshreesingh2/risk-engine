#!/usr/bin/env python3
"""Plot the exercise boundary. Usage: build/price boundary > docs/boundary.csv; scripts/plot_boundary.py docs/boundary.csv docs/boundary.png"""
import csv, sys
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

rows = list(csv.DictReader(open(sys.argv[1])))
t = [float(r["time"]) for r in rows]
fig, ax = plt.subplots(figsize=(7, 4.2), dpi=150)
for key, label, style in [("tree", "Binomial tree (reference)", "k-"),
                          ("mc_10_buckets", "Monte Carlo, 10 buckets", "C0--"),
                          ("mc_global_fit", "Monte Carlo, one global fit", "C3:")]:
    y = [float(r[key]) or None for r in rows]
    ax.plot(t[:-1], y[:-1], style, label=label, linewidth=1.6)      # the last date is just the strike
ax.set_xlabel("exercise date (years from today)")
ax.set_ylabel("exercise boundary (spot)")
ax.set_title("Bermudan put, strike 40, 50 dates: exercise if spot is below the line")
ax.legend(frameon=False)
ax.grid(alpha=0.25)
fig.tight_layout()
fig.savefig(sys.argv[2])
