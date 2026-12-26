# Anime Layer Studio — Web App

A local web UI and REST API that runs the real See-through GPU inference pipelines (`inference/scripts/inference_psd*.py`) and serves the resulting layered PSDs, depth maps, and layer PNGs.

This is a fork of [shitagaki-lab/see-through](https://github.com/shitagaki-lab/see-through) (Apache-2.0). See [ATTRIBUTION.md](../ATTRIBUTION.md) for license terms and upstream credit.

## Requirements

- Linux with NVIDIA CUDA GPU and the upstream environment installed (`conda create -n see_through python=3.12`, `pip install -r requirements.txt`, optional annotator tiers from the root README).
- Web dependencies: `pip install -r webapp/requirements.txt`
- Model weights are downloaded automatically from HuggingFace on first inference.

VRAM guidance (from the upstream README):

| Pipeline | Approx. VRAM at 1280 | Script |
| --- | --- | --- |
| `standard` (bf16) | 12–16 GB | `inference/scripts/inference_psd.py` |
| `standard` + group offload | ~10 GB | same, with `--group_offload` |
| `quantized` (NF4) | ~8 GB | `inference/scripts/inference_psd_quantized.py` |
| `blockswap` (bf16) | ~8 GB | `inference/scripts/inference_psd_blockswap.py` |

## Run

From the repository root:

```bash
pip install -r webapp/requirements.txt
bash webapp/run.sh
```

Then open `http://localhost:8000`. To reach it from another machine on your LAN, use `--host 0.0.0.0` (the default) and open `http://<server-ip>:8000`.

Environment variables:

| Variable | Default | Meaning |
| --- | --- | --- |
| `SEETHROUGH_HOST` | `0.0.0.0` | Bind address |
| `SEETHROUGH_PORT` | `8000` | Bind port |
| `SEETHROUGH_DATA` | `workspace/webapp` | Uploads, outputs, and `jobs.json` |
| `SEETHROUGH_MAX_UPLOAD_MB` | `25` | Upload size limit |
| `SEETHROUGH_CORS_ORIGINS` | `*` | Comma-separated allowed browser origins |

## Free GPU backend (Google Colab)

No local GPU? Open [colab/start_gpu_backend.ipynb](../colab/start_gpu_backend.ipynb) in Colab
with a **T4 GPU** runtime and run all cells. It installs the dependencies, starts this
FastAPI backend, and prints a public `trycloudflare.com` HTTPS URL to paste into the website.

## Website deployment

The static website in [`site/`](../site/) is published to GitHub Pages from the
`gh-pages` branch (URL: `https://fazkxdofficial.github.io/Ai/`). To update it after
editing `site/`:

```bash
git subtree split --prefix=site main | xargs -I{} git push origin {}:refs/heads/gh-pages
```

Because GitHub Pages cannot run PyTorch/CUDA, the site connects to your GPU backend
through the **GPU backend** field (saved in the browser's localStorage).

To bring your GPU server online:

```bash
# Option A: Docker Compose on a CUDA host
docker compose up -d --build

# Option B: native environment + public HTTPS tunnel
bash webapp/run.sh &
bash webapp/deploy_tunnel.sh
```

Then paste the server's `https://...` URL into the website's GPU backend field and
click **Connect**. For production, set `SEETHROUGH_CORS_ORIGINS` to the Pages origin
instead of `*`.

## API

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/api/health` | GPU availability, script presence, active job count |
| `GET` | `/api/config` | Pipelines, defaults, upload limits |
| `GET` | `/api/jobs` | Job history (newest first) |
| `POST` | `/api/jobs` | Multipart upload + inference options; creates a queued job |
| `GET` | `/api/jobs/{id}` | Job status, logs, and output file list |
| `GET` | `/api/jobs/{id}/events` | Server-Sent Events stream of status/log updates |
| `POST` | `/api/jobs/{id}/cancel` | Terminate the active inference subprocess |
| `DELETE` | `/api/jobs/{id}` | Delete a finished job and its files |
| `GET` | `/api/jobs/{id}/files/{path}` | Download/inline-view a generated file |

Jobs execute one at a time in a FIFO worker so GPU memory is never oversubscribed. Job metadata and logs persist to `workspace/webapp/jobs.json`; any job active during a server restart is marked failed.

## Tests

```bash
python3 -m unittest discover -s webapp -p 'test_*.py'
```
