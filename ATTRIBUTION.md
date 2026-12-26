# Attribution and License Notice

This repository is a derivative work of **[See-through: Single-image Layer Decomposition for Anime Characters](https://github.com/shitagaki-lab/see-through)** by Jian Lin, Chengze Li, Haoyun Qin, Kwun Wang Chan, Yanghua Jin, Hanyuan Liu, Stephen Chun Wang Choy, and Xueting Liu (Shitagaki Lab), published in ACM SIGGRAPH 2026 Conference Papers.

The upstream source code is licensed under the **Apache License, Version 2.0**. A copy of that license is retained in [`LICENSE`](LICENSE), and upstream copyright, license, and attribution notices are preserved unchanged throughout the original files.

## Changes made in this fork

- Added `webapp/`: a FastAPI backend and browser UI that runs the upstream inference scripts (`inference/scripts/inference_psd.py`, `inference_psd_quantized.py`, `inference_psd_blockswap.py`) as real GPU inference jobs, with upload, queueing, live logs, cancellation, and result downloads.
- Added `site/` (published to GitHub Pages via the `gh-pages` branch): a static website that connects to a user-hosted GPU backend.
- Added `android/`: an Android APK project with an embedded local HTTP server and clean WebView UI; `LICENSE` and this notice are bundled in `android/assets/`.
- Added `Dockerfile`, `docker-compose.yml`, `webapp/deploy_tunnel.sh`, `webapp/README.md`, `webapp/requirements.txt`, and `webapp/test_webapp.py`.
- Added this attribution notice and a fork notice at the top of `README.md`.

No upstream source files were modified. The upstream model weights belong to their respective authors on HuggingFace and are subject to the terms published on their model cards.

## Using this fork

You may use, modify, redistribute, and commercialize this project under the Apache-2.0 license, provided that you:

1. Give appropriate credit to the upstream See-through authors and include a copy of the Apache-2.0 license.
2. Retain all copyright, patent, trademark, and attribution notices from the original source.
3. State prominent notices on any files you change.

See Section 4 of `LICENSE` for the full redistribution terms.
