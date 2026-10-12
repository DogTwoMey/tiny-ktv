package com.biliktv.guest;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.view.View;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceError;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.net.URI;
import java.net.URISyntaxException;
import java.util.Collections;

public final class MainActivity extends Activity {
    private LinearLayout layout;
    private TextView status;
    private WebView browser;
    private URI origin;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        showGuest(null);
        receive(getIntent());
    }

    @Override public void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        receive(intent);
    }

    private void receive(Intent intent) {
        String value = intent.getStringExtra(Intent.EXTRA_TEXT);
        Uri uri = intent.getData();
        if (uri != null && "biliktv".equals(uri.getScheme()) && "guest".equals(uri.getHost())) {
            value = uri.getQueryParameter("url");
        }
        if (value != null) connect(value);
    }

    private void showGuest(URI joined) {
        if (browser != null) {
            browser.stopLoading();
            layout.removeView(browser);
            browser.destroy();
        }
        origin = joined;
        final URI page = joined == null ? URI.create("https://biliktv.local/") : joined;
        layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setBackgroundColor(Color.WHITE);
        layout.setOnApplyWindowInsetsListener((view, insets) -> {
            view.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(),
                    insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom());
            return insets;
        });
        status = new TextView(this);
        status.setTextColor(Color.BLACK);
        status.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        layout.addView(status);
        status.setVisibility(View.GONE);
        browser = new WebView(this);
        WebSettings settings = browser.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setSaveFormData(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        browser.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                if (request.isForMainFrame() && "biliktv".equals(uri.getScheme()) && "guest".equals(uri.getHost())) {
                    String value = uri.getQueryParameter("url");
                    if (value == null) showGuest(null); else connect(value);
                    return true;
                }
                return !GuestLink.sameOrigin(page, uri.toString());
            }
            @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                String url = request.getUrl().toString();
                String asset = GuestLink.assetPath(page, url);
                if (asset != null && "GET".equals(request.getMethod())) {
                    String mime = asset.endsWith(".js") ? "text/javascript" : asset.endsWith(".css") ? "text/css" : "text/html";
                    try {
                        return new WebResourceResponse(mime, "UTF-8", 200, "OK", Collections.singletonMap("Cache-Control", "no-store"), getAssets().open("guest/" + asset));
                    } catch (IOException error) {
                        return blocked(404, "Not Found");
                    }
                }
                if (joined != null && GuestLink.isGuestRequest(page, url, request.getMethod())) return null;
                return blocked(403, "Forbidden");
            }
            @Override public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request.isForMainFrame()) showError("页面加载失败，请重新打开应用。");
            }
            @Override public void onReceivedHttpError(WebView view, WebResourceRequest request, WebResourceResponse response) {
                if (request.isForMainFrame()) showError("页面加载失败，请重新打开应用。");
            }
        });
        layout.addView(browser, new LinearLayout.LayoutParams(-1, 0, 1));
        setContentView(layout);
        browser.loadUrl(page.toString());
    }

    private void connect(String value) {
        try { showGuest(GuestLink.parse(value)); }
        catch (URISyntaxException error) { showError("请粘贴主机生成的完整局域网来宾链接。"); }
    }

    private void showError(String message) {
        status.setText(message);
        status.setVisibility(View.VISIBLE);
    }

    private static WebResourceResponse blocked(int code, String reason) {
        return new WebResourceResponse("text/plain", "UTF-8", code, reason, Collections.emptyMap(), new ByteArrayInputStream(new byte[0]));
    }

    @Override public void onBackPressed() { if (origin != null) showGuest(null); else super.onBackPressed(); }

    @Override public void onDestroy() {
        if (browser != null) { layout.removeView(browser); browser.destroy(); }
        super.onDestroy();
    }
}
