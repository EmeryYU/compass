| Benchmark | Method | Solved | Accuracy | Input per item | vs COMPASS | Median input per run | Median wall clock per run |
|---|---|---|---|---|---|---|---|
| LOCA | COMPASS | 87/130 | 66.9% | 906K | 1.00× | 849K | 249 s |
|  | Codex | 68/130 | 52.3% | 287K | 0.32× | 254K | 65 s |
|  | Codex + anytime | 72/130 | 55.4% | 295K | 0.33× | 264K | 75 s |
|  | ADAPT | 71/130 | 54.6% | 455K | 0.50× | 388K | 126 s |
|  | Codex w/o code-only | 42/130 | 32.3% | 526K | 0.58× | 367K | 78 s |
|  | Codex + CLM | 44/130 | 33.8% | 2.30M | 2.54× | 970K | 215 s |
|  | Codex + Scroll | 62/130 | 47.7% | 342K | 0.38× | 310K | 77 s |
|  | Codex re-checking | 81/130 | 62.3% | 877K | 0.97× | 814K | 252 s |
| OfficeQA Pro | COMPASS | 41/110 | 37.3% | 400K | 1.00× | 330K | 75 s |
|  | Codex | 32/110 | 29.1% | 165K | 0.41× | 129K | 29 s |
|  | Codex + anytime | 26/110 | 23.6% | 140K | 0.35× | 119K | 27 s |
|  | ADAPT | 34/110 | 30.9% | 177K | 0.44× | 151K | 51 s |
|  | Codex w/o code-only | 28/110 | 25.5% | 182K | 0.45× | 162K | 31 s |
|  | Codex + CLM | 35/110 | 31.8% | 544K | 1.36× | 251K | 53 s |
|  | Codex + Scroll | 16/110 | 14.5% | 252K | 0.63× | 225K | 54 s |
|  | Codex, majority of 3 (3 runs per item) | 35/110 | 31.8% | 486K | 1.21× | 142K | 29 s |
| CompLit | COMPASS | 75/120 | 62.5% | 783K | 1.00× | 639K | 248 s |
|  | Codex | 62/120 | 51.7% | 81K | 0.10× | 66K | 41 s |
|  | Codex + anytime | 59/120 | 49.2% | 78K | 0.10× | 66K | 46 s |
|  | ADAPT | 64/120 | 53.3% | 100K | 0.13× | 83K | 55 s |
|  | Codex w/o code-only | 56/120 | 46.7% | 86K | 0.11× | 72K | 38 s |
|  | Codex + CLM | 56/120 | 46.7% | 379K | 0.48× | 233K | 108 s |
|  | Codex + Scroll | 63/120 | 52.5% | 170K | 0.22× | 146K | 39 s |
|  | Codex, vote of 10 (10 runs per item) | 57/120 | 47.5% | 806K | 1.03× | 67K | 42 s |
| DataSpace | COMPASS | 33/90 | 36.7% | 389K | 1.00× | 283K | 87 s |
|  | Codex | 24/90 | 26.7% | 138K | 0.35× | 102K | 39 s |
|  | Codex + anytime | 29/90 | 32.2% | 129K | 0.33× | 98K | 41 s |
|  | ADAPT | 27/90 | 30.0% | 133K | 0.34× | 92K | 56 s |
|  | Codex w/o code-only | 26/90 | 28.9% | 123K | 0.32× | 96K | 37 s |
|  | Codex + CLM | 29/90 | 32.2% | 379K | 0.97× | 118K | 51 s |
|  | Codex + Scroll | 25/90 | 27.8% | 162K | 0.42× | 126K | 41 s |
|  | Codex, majority of 3 (3 runs per item) | 28/90 | 31.1% | 404K | 1.04× | 110K | 40 s |
