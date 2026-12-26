package com.fazkxdofficial.layerstudio;

import android.Manifest;
import android.app.Activity;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.os.Build;
import android.os.Bundle;
import android.util.Log;
import android.view.Gravity;
import android.webkit.WebChromeClient;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.TextView;

public class MainActivity extends Activity {
    private static final String TAG = "LayerStudio";
    private WebView web;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().setStatusBarColor(Color.parseColor("#101218"));
        getWindow().setNavigationBarColor(Color.parseColor("#101218"));

        try {
            web = new WebView(this);
            WebSettings settings = web.getSettings();
            settings.setJavaScriptEnabled(true);
            settings.setDomStorageEnabled(true);
            settings.setAllowFileAccess(false);
            settings.setAllowContentAccess(false);
            settings.setCacheMode(WebSettings.LOAD_NO_CACHE);
            web.setBackgroundColor(Color.parseColor("#101218"));
            web.setWebViewClient(new WebViewClient() {
                @Override
                public boolean shouldOverrideUrlLoading(WebView view, String url) {
                    return !url.startsWith("http://127.0.0.1:" + LocalServerService.PORT + "/")
                            && !url.startsWith("http://localhost:" + LocalServerService.PORT + "/");
                }
            });
            web.setWebChromeClient(new WebChromeClient());
            setContentView(web);

            LocalServerService.start(this);
            web.loadUrl("http://127.0.0.1:" + LocalServerService.PORT + "/");

            if (Build.VERSION.SDK_INT >= 33
                    && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
                requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, 1);
            }
        } catch (Throwable t) {
            Log.e(TAG, "Startup failed", t);
            TextView error = new TextView(this);
            error.setTextColor(Color.parseColor("#FF6B6B"));
            error.setTextSize(15);
            error.setPadding(32, 64, 32, 32);
            error.setGravity(Gravity.TOP | Gravity.START);
            error.setText("Server could not start:\n" + t.getMessage());
            setContentView(error);
        }
    }

    @Override
    public void onBackPressed() {
        if (web != null && web.canGoBack()) web.goBack();
        else super.onBackPressed();
    }

    @Override
    protected void onDestroy() {
        if (web != null) web.destroy();
        super.onDestroy();
    }
}
