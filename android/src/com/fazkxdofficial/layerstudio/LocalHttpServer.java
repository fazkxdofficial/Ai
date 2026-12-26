package com.fazkxdofficial.layerstudio;

import android.content.Context;
import android.content.SharedPreferences;
import android.util.Log;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;

/**
 * Local HTTP server serving the embedded web UI and proxying /api requests
 * to the configured GPU inference backend.
 */
public class LocalHttpServer extends Thread {
    private static final String TAG = "LayerStudio";
    private static final String PREFS = "layer_studio_prefs";
    private static final String KEY_BACKEND = "backend_url";
    private static final int MAX_BODY = 30 * 1024 * 1024;

    private final ServerSocket serverSocket;
    private final Context context;
    private volatile boolean running = true;

    public LocalHttpServer(int port, Context context) throws IOException {
        this.context = context.getApplicationContext();
        this.serverSocket = new ServerSocket(port);
        this.serverSocket.setReuseAddress(true);
    }

    public void shutdown() {
        running = false;
        try {
            serverSocket.close();
        } catch (IOException ignored) {
        }
    }

    @Override
    public void run() {
        while (running) {
            try {
                final Socket socket = serverSocket.accept();
                socket.setSoTimeout(120000);
                new Thread(new Runnable() {
                    @Override
                    public void run() {
                        handle(socket);
                    }
                }, "http-client").start();
            } catch (IOException e) {
                if (running) Log.w(TAG, "accept failed", e);
            }
        }
    }

    private String getBackend() {
        SharedPreferences prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        return prefs.getString(KEY_BACKEND, "").trim();
    }

    private void setBackend(String value) {
        String clean = value == null ? "" : value.trim().replaceAll("/+$", "");
        if (!clean.isEmpty() && !clean.startsWith("http://") && !clean.startsWith("https://")) {
            throw new IllegalArgumentException("Backend URL must start with http:// or https://");
        }
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                .edit().putString(KEY_BACKEND, clean).apply();
    }

    private static class Request {
        String method;
        String path;
        String query = "";
        String contentType;
        byte[] body = new byte[0];
    }

    private void handle(Socket socket) {
        try {
            socket.setSoTimeout(120000);
            InputStream in = socket.getInputStream();
            OutputStream out = socket.getOutputStream();
            String line = readLine(in);
            if (line == null || line.isEmpty()) {
                socket.close();
                return;
            }
            String[] parts = line.split(" ");
            if (parts.length < 2) {
                socket.close();
                return;
            }
            Request req = new Request();
            req.method = parts[0].toUpperCase(Locale.ROOT);
            String target = parts[1];
            int q = target.indexOf('?');
            if (q >= 0) {
                req.path = target.substring(0, q);
                req.query = target.substring(q + 1);
            } else {
                req.path = target;
            }

            Map<String, String> headers = new HashMap<>();
            String header;
            while ((header = readLine(in)) != null && !header.isEmpty()) {
                int colon = header.indexOf(':');
                if (colon > 0) {
                    headers.put(header.substring(0, colon).trim().toLowerCase(Locale.ROOT),
                            header.substring(colon + 1).trim());
                }
            }
            req.contentType = headers.get("content-type");

            String transfer = headers.get("transfer-encoding");
            String length = headers.get("content-length");
            if (transfer != null && transfer.toLowerCase(Locale.ROOT).contains("chunked")) {
                req.body = readChunked(in);
            } else if (length != null) {
                int len = Integer.parseInt(length);
                if (len < 0 || len > MAX_BODY) throw new IOException("Invalid content length");
                req.body = readExact(in, len);
            }

            if ("OPTIONS".equals(req.method)) {
                writeResponse(out, 204, "No Content", "text/plain", new byte[0]);
            } else if (req.path.equals("/") || req.path.equals("/index.html")) {
                serveAsset(out, "index.html", "text/html; charset=utf-8");
            } else if (req.path.equals("/app.js")) {
                serveAsset(out, "app.js", "application/javascript; charset=utf-8");
            } else if (req.path.equals("/style.css")) {
                serveAsset(out, "style.css", "text/css; charset=utf-8");
            } else if (req.path.equals("/api/settings")) {
                handleSettings(out, req);
            } else if (req.path.equals("/api/health")) {
                handleHealth(out);
            } else if (req.path.equals("/api/config")) {
                writeJson(out, 200, "{\"pipelines\":{\"standard\":\"bf16\",\"quantized\":\"NF4\",\"blockswap\":\"block swap\"},\"defaults\":{\"pipeline\":\"quantized\",\"resolution\":1280,\"resolution_depth\":768,\"seed\":42,\"inference_steps\":30},\"max_upload_mb\":25,\"allowed_extensions\":[\".png\",\".jpg\",\".jpeg\",\".webp\",\".bmp\"],\"local_server\":true}");
            } else if ("GET".equals(req.method) && req.path.equals("/api/jobs")) {
                String backend = getBackend();
                if (backend.isEmpty()) writeJson(out, 200, "[]");
                else proxy(out, socket, req, backend);
            } else if (req.path.startsWith("/api/")) {
                String backend = getBackend();
                if (backend.isEmpty()) {
                    writeJson(out, 503, "{\"detail\":\"No GPU backend configured. Set its URL in the GPU backend field.\"}");
                } else {
                    proxy(out, socket, req, backend);
                }
            } else {
                writeResponse(out, 404, "Not Found", "text/plain", "Not Found".getBytes(StandardCharsets.UTF_8));
            }
        } catch (Exception e) {
            Log.w(TAG, "request failed", e);
            try {
                writeJson(socket.getOutputStream(), 500,
                        "{\"detail\":\"" + escape(e.getMessage() == null ? "error" : e.getMessage()) + "\"}");
            } catch (IOException ignored) {
            }
        } finally {
            try {
                socket.close();
            } catch (IOException ignored) {
            }
        }
    }

    private void serveAsset(OutputStream out, String asset, String contentType) throws IOException {
        InputStream in = context.getAssets().open(asset);
        ByteArrayOutputStream buf = new ByteArrayOutputStream();
        byte[] tmp = new byte[8192];
        int n;
        while ((n = in.read(tmp)) != -1) buf.write(tmp, 0, n);
        in.close();
        writeResponse(out, 200, "OK", contentType, buf.toByteArray());
    }

    private void handleSettings(OutputStream out, Request req) throws IOException {
        if ("GET".equals(req.method)) {
            writeJson(out, 200, "{\"backend\":\"" + escape(getBackend()) + "\"}");
            return;
        }
        if ("POST".equals(req.method)) {
            String body = new String(req.body, StandardCharsets.UTF_8);
            String value = "";
            int key = body.indexOf("\"backend\"");
            if (key >= 0) {
                int colon = body.indexOf(':', key + 9);
                int start = colon < 0 ? -1 : body.indexOf('"', colon);
                int end = start < 0 ? -1 : body.indexOf('"', start + 1);
                if (end > start) value = unescape(body.substring(start + 1, end));
            }
            try {
                setBackend(value);
                writeJson(out, 200, "{\"backend\":\"" + escape(getBackend()) + "\"}");
            } catch (IllegalArgumentException e) {
                writeJson(out, 400, "{\"detail\":\"" + escape(e.getMessage()) + "\"}");
            }
            return;
        }
        writeResponse(out, 405, "Method Not Allowed", "text/plain", new byte[0]);
    }

    private void handleHealth(OutputStream out) throws IOException {
        String backend = getBackend();
        if (backend.isEmpty()) {
            writeJson(out, 200, "{\"status\":\"ok\",\"local_server\":true,\"backend\":null,\"gpu\":{\"available\":false,\"devices\":[]},\"active_jobs\":0}");
            return;
        }
        try {
            HttpURLConnection conn = (HttpURLConnection) new URL(backend + "/api/health").openConnection();
            conn.setConnectTimeout(4000);
            conn.setReadTimeout(4000);
            InputStream in = conn.getResponseCode() < 400 ? conn.getInputStream() : conn.getErrorStream();
            ByteArrayOutputStream buf = new ByteArrayOutputStream();
            if (in != null) {
                byte[] tmp = new byte[4096];
                int n;
                while ((n = in.read(tmp)) != -1) buf.write(tmp, 0, n);
                in.close();
            }
            conn.disconnect();
            writeResponse(out, 200, "OK", "application/json; charset=utf-8", buf.toByteArray());
        } catch (IOException e) {
            writeJson(out, 200, "{\"status\":\"ok\",\"local_server\":true,\"backend\":\"" + escape(backend) + "\",\"gpu\":{\"available\":false,\"devices\":[]},\"error\":\"" + escape(e.getMessage() == null ? "unreachable" : e.getMessage()) + "\"}");
        }
    }

    private void proxy(OutputStream clientOut, Socket clientSocket, Request req, String backend) throws IOException {
        String url = backend.replaceAll("/+$", "") + req.path + (req.query.isEmpty() ? "" : "?" + req.query);
        HttpURLConnection conn = (HttpURLConnection) new URL(url).openConnection();
        conn.setInstanceFollowRedirects(false);
        conn.setConnectTimeout(10000);
        conn.setReadTimeout(req.path.endsWith("/events") ? 0 : 60000);
        conn.setRequestMethod(req.method);
        if (req.contentType != null) conn.setRequestProperty("Content-Type", req.contentType);
        if (req.body.length > 0) {
            conn.setDoOutput(true);
            conn.setFixedLengthStreamingMode(req.body.length);
            OutputStream reqOut = conn.getOutputStream();
            reqOut.write(req.body);
            reqOut.flush();
            reqOut.close();
        }
        int code = conn.getResponseCode();
        InputStream in = code >= 400 ? conn.getErrorStream() : conn.getInputStream();
        String ctype = conn.getContentType();
        if (ctype == null) ctype = "application/octet-stream";
        String disp = conn.getHeaderField("Content-Disposition");
        String msg = conn.getResponseMessage();
        StringBuilder head = new StringBuilder();
        head.append("HTTP/1.1 ").append(code).append(' ').append(msg == null ? "OK" : msg).append("\r\n");
        head.append("Content-Type: ").append(sanitize(ctype)).append("\r\n");
        if (disp != null) head.append("Content-Disposition: ").append(sanitize(disp)).append("\r\n");
        head.append("Access-Control-Allow-Origin: *\r\n");
        head.append("Cache-Control: no-cache\r\n");
        head.append("Connection: close\r\n\r\n");
        clientOut.write(head.toString().getBytes(StandardCharsets.ISO_8859_1));
        clientOut.flush();
        if (in != null) {
            byte[] buf = new byte[8192];
            int n;
            long count = 0;
            while ((n = in.read(buf)) != -1) {
                clientOut.write(buf, 0, n);
                if (++count % 8 == 0) clientOut.flush();
            }
            clientOut.flush();
            in.close();
        }
        conn.disconnect();
    }

    private static byte[] readExact(InputStream in, int length) throws IOException {
        byte[] data = new byte[length];
        int offset = 0;
        while (offset < length) {
            int n = in.read(data, offset, length - offset);
            if (n < 0) throw new IOException("Unexpected end of body");
            offset += n;
        }
        return data;
    }

    private static String readLine(InputStream in) throws IOException {
        ByteArrayOutputStream buf = new ByteArrayOutputStream();
        int b;
        while ((b = in.read()) != -1) {
            if (b == '\n') break;
            buf.write(b);
        }
        if (b == -1 && buf.size() == 0) return null;
        byte[] arr = buf.toByteArray();
        int len = arr.length;
        if (len > 0 && arr[len - 1] == '\r') len--;
        return new String(arr, 0, len, StandardCharsets.ISO_8859_1);
    }

    private static byte[] readChunked(InputStream in) throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        while (true) {
            String sizeLine = readLine(in);
            if (sizeLine == null) throw new IOException("Unexpected end of chunks");
            int size = Integer.parseInt(sizeLine.trim().split(";")[0], 16);
            if (size == 0) {
                readLine(in);
                break;
            }
            out.write(readExact(in, size));
            readLine(in);
        }
        return out.toByteArray();
    }

    private static void writeResponse(OutputStream out, int code, String reason,
                                      String contentType, byte[] body) throws IOException {
        String head = "HTTP/1.1 " + code + " " + reason + "\r\n"
                + "Content-Type: " + contentType + "\r\n"
                + "Content-Length: " + body.length + "\r\n"
                + "Access-Control-Allow-Origin: *\r\n"
                + "Connection: close\r\n\r\n";
        out.write(head.getBytes(StandardCharsets.ISO_8859_1));
        out.write(body);
        out.flush();
    }

    private static void writeJson(OutputStream out, int code, String json) throws IOException {
        writeResponse(out, code, code == 200 ? "OK" : "Error",
                "application/json; charset=utf-8", json.getBytes(StandardCharsets.UTF_8));
    }

    private static String sanitize(String s) {
        return s.replace("\r", "").replace("\n", "");
    }

    private static String escape(String s) {
        return s.replace("\\", "\\\\").replace("\"", "\\\"")
                .replace("\r", "").replace("\n", " ");
    }

    private static String unescape(String s) {
        return s.replace("\\\"", "\"").replace("\\\\", "\\");
    }
}
