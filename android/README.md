# Layer Studio — Android APK

A clean, self-contained Android app that runs a **local HTTP server on the device** (`127.0.0.1:8080`) and displays the decomposition UI in a fullscreen WebView.

- **No links or external banners in the app layout.**
- The APK bundles `assets/LICENSE` and `assets/ATTRIBUTION.md` to comply with the upstream Apache-2.0 license.
- The in-app **GPU backend** field stores a backend URL on the device; the local server proxies `/api/*` (including multipart uploads and SSE live logs) to that backend.

**Important:** Android devices have no CUDA GPU, so the actual SDXL/Marigold model inference cannot run on-phone at usable speed. The APK runs the local server + UI; real AI inference needs a reachable GPU backend (your own CUDA server or a Colab T4 notebook from `colab/start_gpu_backend.ipynb`).

## Build

The prebuilt signed APK is at `layer-studio.apk` (33 KB, minSdk 24 / Android 7.0+). To rebuild:

```bash
# requires JDK, aapt2, d8, zipalign, keytool, apksigner, and android.jar (API 36)
ANDROID_JAR=/path/to/android.jar bash android/build_apk.sh
```

The build script compiles resources with `aapt2`, Java with `javac`, dexes with `d8`, packages and `zipalign`s, then signs with `apksigner` (v2/v3). `debug.keystore` is generated once next to the script so later builds keep the same signature.

## Architecture

| File | Role |
| --- | --- |
| `MainActivity.java` | Fullscreen WebView loading `http://127.0.0.1:8080/`; blocks all external link navigation |
| `LocalServerService.java` | Foreground service hosting the local HTTP server |
| `LocalHttpServer.java` | Zero-dependency `ServerSocket` HTTP server: static UI, `/api/settings`, `/api/health`, and reverse proxy for `/api/*` |
| `BootReceiver.java` | Starts the service after device boot |
| `assets/` | UI (`index.html`, `app.js`, `style.css`) plus `LICENSE` and `ATTRIBUTION.md` |

The local server is bound to all interfaces on port 8080, so you can also open `http://<phone-ip>:8080/` from another device on the same Wi-Fi.
