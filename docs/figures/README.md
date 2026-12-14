# README figures

Sources for the SVGs in `docs/assets/`. Each `figN_*.py` writes one SVG; `common.py` holds the shared style, markers and icons, and `seq.py` the sequence-chart helpers.

```bash
python3 docs/figures/build.py
```

The benchmark numbers in `fig4_benchmark.py` and the totals in `fig1_protocol.py` are copied by hand from the README table; update them there when a new run is published.
