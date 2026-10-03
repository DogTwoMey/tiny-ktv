package com.biliktv.guest;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.text.InputType;
import android.view.View;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceError;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.net.URI;
import java.net.URISyntaxException;

public final class MainActivity extends Activity {
    private LinearLayout layout;
    private EditText link;
    private TextView status;
    private WebView browser;
    private URI origin;
    private boolean failed;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        showConnection();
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

    private void showConnection() {
        if (browser != null) {
            browser.stopLoading();
            browser.destroy();
            browser = null;
        }
        origin = null;
        layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setBackgroundColor(Color.WHITE);
        int padding = (int) (20 * getResources().getDisplayMetrics().density);
        layout.setPadding(padding, padding, padding, padding);
        layout.setOnApplyWindowInsetsListener((view, insets) -> {
            view.setPadding(padding + insets.getSystemWindowInsetLeft(), padding + insets.getSystemWindowInsetTop(),
                    padding + insets.getSystemWindowInsetRight(), padding + insets.getSystemWindowInsetBottom());
            return insets;
        });
        TextView help = new TextView(this);
        help.setText("BiliKTV 来宾\n\n手机与 Windows / Mac 主机连接同一局域网。请在主机欢唱页创建来宾会话，粘贴完整加入链接；也可用手机相机扫描二维码，在点歌页打开应用。\n");
        help.setTextSize(18);
        help.setTextColor(Color.BLACK);
        layout.addView(help);
        link = new EditText(this);
        link.setHint("来宾加入链接（包含 #guest=…）");
        link.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        link.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO);
        layout.addView(link);
        Button connect = new Button(this);
        connect.setText("加入点歌");
        connect.setOnClickListener(view -> connect(link.getText().toString()));
        layout.addView(connect);
        status = new TextView(this);
        status.setTextColor(Color.BLACK);
        status.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        layout.addView(status);
        setContentView(layout);
    }

    private void connect(String value) {
        URI joined;
        try { joined = GuestLink.parse(value); }
        catch (URISyntaxException error) {
            if (browser != null) showConnection();
            status.setText("请粘贴主机生成的完整局域网来宾链接。");
            return;
        }
        showConnection();
        origin = joined;
        layout.removeAllViews();
        Button disconnect = new Button(this);
        disconnect.setText("断开 / 切换主机");
        disconnect.setOnClickListener(view -> showConnection());
        layout.addView(disconnect);
        layout.addView(status);
        browser = new WebView(this);
        WebSettings settings = browser.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        browser.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                return origin == null || !GuestLink.sameOrigin(origin, request.getUrl().toString());
            }
            @Override public void onPageFinished(WebView view, String url) { if (!failed) status.setText(""); }
            @Override public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request.isForMainFrame()) { failed = true; status.setText("连接失败。请检查主机局域网模式、防火墙和 Wi-Fi，再重新加入。"); }
            }
        });
        layout.addView(browser, new LinearLayout.LayoutParams(-1, 0, 1));
        failed = false;
        browser.loadUrl(joined.toString());
    }

    @Override public void onBackPressed() { if (browser != null) showConnection(); else super.onBackPressed(); }

    @Override public void onDestroy() {
        if (browser != null) browser.destroy();
        super.onDestroy();
    }
}
