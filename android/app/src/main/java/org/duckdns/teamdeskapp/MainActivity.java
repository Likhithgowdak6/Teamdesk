package org.duckdns.teamdeskapp;

import android.Manifest;
import android.app.Activity;
import android.app.DownloadManager;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.net.http.SslError;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.util.Base64;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.CookieManager;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.SslErrorHandler;
import android.webkit.URLUtil;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.security.SecureRandom;
import java.util.List;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Shows the Teamdesk site in the phone's own web engine, so the app needs no particular browser. */
public final class MainActivity extends Activity {
    private static final Uri SITE = Uri.parse(BuildConfig.SITE);
    private static final int OLDEST_ENGINE = 92;
    private static final int CHOOSE_FILE = 1;
    private static final int SAVE_FILE = 2;

    private FrameLayout root;
    private WebView web;
    private View problem;
    private boolean failed;
    private boolean forgetHistory;
    private ValueCallback<Uri[]> chosenFile;
    private DownloadManager.Request waitingDownload;
    private String waitingName;

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        root = new FrameLayout(this);
        setContentView(root);
        try {
            web = new WebView(this);
        } catch (RuntimeException missing) {
            // The engine is absent, disabled, or being updated at this moment.
            showUpdate();
            return;
        }
        if (engineVersion() < OLDEST_ENGINE) {
            showUpdate();
            return;
        }
        prepare();
        if (openedFromSignIn(getIntent())) return;
        String page = saved == null ? null : saved.getString("page");
        web.loadUrl(page == null ? BuildConfig.SITE : page);
    }

    private int engineVersion() {
        Matcher version = Pattern.compile("Chrome/(\\d+)").matcher(web.getSettings().getUserAgentString());
        return version.find() ? Integer.parseInt(version.group(1)) : OLDEST_ENGINE;
    }

    private void prepare() {
        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setUserAgentString(settings.getUserAgentString() + " TeamdeskApp/" + BuildConfig.VERSION_NAME);
        web.setBackgroundColor(0); // Keep the launch screen until the page paints.
        web.setWebViewClient(new Pages());
        web.setWebChromeClient(new FileChooser());
        web.setDownloadListener((url, agent, disposition, type, length) -> download(url, disposition, type));
        root.addView(web, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
    }

    private static boolean onSite(Uri link) {
        return SITE.getScheme().equals(link.getScheme()) && SITE.getAuthority().equals(link.getAuthority());
    }

    private final class Pages extends WebViewClient {
        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            if (!request.isForMainFrame()) return false;
            Uri link = request.getUrl();
            if (!onSite(link)) {
                String scheme = String.valueOf(link.getScheme());
                if (scheme.matches("https?|tel|mailto")) openOutside(new Intent(Intent.ACTION_VIEW, link));
                return true;
            }
            if (!"/connect/google".equals(link.getPath())) return false;
            signIn();
            return true;
        }

        @Override
        public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
            if (request.isForMainFrame()) {
                failed = true;
                showProblem(R.string.offline_title, R.string.offline_text, R.string.retry, MainActivity.this::retry);
            }
        }

        @Override
        public void onReceivedSslError(WebView view, SslErrorHandler handler, SslError error) {
            handler.cancel();
            failed = true;
            showProblem(R.string.secure_title, R.string.secure_text, R.string.retry, MainActivity.this::retry);
        }

        @Override
        public void onPageFinished(WebView view, String url) {
            if (failed) return;
            hideProblem();
            if (forgetHistory) {
                forgetHistory = false;
                view.clearHistory();
            }
            CookieManager.getInstance().flush();
        }

        @Override
        public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
            // Android may stop the engine to free memory. Start again instead of closing the app.
            root.removeView(view);
            view.destroy();
            web = null;
            recreate();
            return true;
        }
    }

    private void retry() {
        failed = false;
        String page = web.getUrl();
        web.loadUrl(page != null && onSite(Uri.parse(page)) ? page : BuildConfig.SITE);
    }

    // Google blocks sign-in inside apps, so it happens in the browser. The browser hands back a one-time code
    // that only works together with the secret kept here.

    private void signIn() {
        byte[] secret = new byte[32];
        new SecureRandom().nextBytes(secret);
        String verifier = encode(secret);
        preferences().edit().putString("verifier", verifier).apply();
        Uri link = SITE.buildUpon().path("connect/google").appendQueryParameter("app", encode(sha256(verifier))).build();
        Intent browser = new Intent(Intent.ACTION_VIEW, link);
        Bundle tab = new Bundle();
        tab.putBinder("android.support.customtabs.extra.SESSION", null);
        openOutside(browser.putExtras(tab));
    }

    private boolean openedFromSignIn(Intent intent) {
        Uri link = intent.getData();
        if (link == null || !getString(R.string.sign_in_scheme).equals(link.getScheme())) return false;
        setIntent(new Intent(Intent.ACTION_MAIN));
        String code = link.getQueryParameter("code");
        String verifier = preferences().getString("verifier", null);
        preferences().edit().remove("verifier").apply();
        if (code == null || verifier == null) openPage("/#google-error");
        else new Thread(() -> finishSignIn(code, verifier)).start();
        return true;
    }

    private void finishSignIn(String code, String verifier) {
        String page = "/#google-error";
        HttpURLConnection connection = null;
        try {
            connection = (HttpURLConnection) new URL(BuildConfig.SITE + "api/google-app").openConnection();
            connection.setConnectTimeout(15000);
            connection.setReadTimeout(15000);
            connection.setDoOutput(true);
            connection.setRequestProperty("Content-Type", "application/json");
            byte[] body = new JSONObject().put("code", code).put("verifier", verifier).toString().getBytes(StandardCharsets.UTF_8);
            connection.getOutputStream().write(body);
            if (connection.getResponseCode() == 200) {
                String next = new JSONObject(read(connection.getInputStream())).getString("next");
                for (Map.Entry<String, List<String>> header : connection.getHeaderFields().entrySet()) {
                    if (!"Set-Cookie".equalsIgnoreCase(header.getKey())) continue;
                    for (String cookie : header.getValue()) CookieManager.getInstance().setCookie(BuildConfig.SITE, cookie);
                }
                CookieManager.getInstance().flush();
                page = next;
            }
        } catch (IOException | JSONException unfinished) {
            // The sign-in page explains what to do next.
        } finally {
            if (connection != null) connection.disconnect();
        }
        String result = page;
        runOnUiThread(() -> openPage(result));
    }

    /** Opens a page with a fresh load even when only the part after # differs from the current one. */
    private void openPage(String page) {
        if (web == null || isDestroyed()) return;
        failed = false;
        forgetHistory = true;
        String fragment = page.contains("#") ? page.substring(page.indexOf('#')) : "";
        web.loadUrl(BuildConfig.SITE + "?opened=" + System.currentTimeMillis() + fragment);
    }

    private static String read(InputStream stream) throws IOException {
        ByteArrayOutputStream output = new ByteArrayOutputStream();
        byte[] buffer = new byte[4096];
        for (int size; (size = stream.read(buffer)) > 0; ) output.write(buffer, 0, size);
        return output.toString("UTF-8");
    }

    private static String encode(byte[] value) {
        return Base64.encodeToString(value, Base64.URL_SAFE | Base64.NO_WRAP | Base64.NO_PADDING);
    }

    private static byte[] sha256(String value) {
        try {
            return MessageDigest.getInstance("SHA-256").digest(value.getBytes(StandardCharsets.US_ASCII));
        } catch (NoSuchAlgorithmException impossible) {
            throw new IllegalStateException(impossible);
        }
    }

    private SharedPreferences preferences() {
        return getSharedPreferences("sign-in", MODE_PRIVATE);
    }

    private void openOutside(Intent intent) {
        try {
            startActivity(intent);
        } catch (ActivityNotFoundException none) {
            toast(R.string.no_browser);
        }
    }

    private final class FileChooser extends WebChromeClient {
        @Override
        public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams parameters) {
            if (chosenFile != null) chosenFile.onReceiveValue(null);
            chosenFile = callback;
            try {
                startActivityForResult(parameters.createIntent(), CHOOSE_FILE);
            } catch (ActivityNotFoundException none) {
                chosenFile = null;
                toast(R.string.no_files);
                return false;
            }
            return true;
        }
    }

    @Override
    protected void onActivityResult(int request, int result, Intent data) {
        if (request != CHOOSE_FILE || chosenFile == null) return;
        chosenFile.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(result, data));
        chosenFile = null;
    }

    private void download(String url, String disposition, String type) {
        if (!onSite(Uri.parse(url))) return;
        String name = URLUtil.guessFileName(url, disposition, type);
        DownloadManager.Request file = new DownloadManager.Request(Uri.parse(url))
                .addRequestHeader("Cookie", String.valueOf(CookieManager.getInstance().getCookie(url)))
                .setTitle(name)
                .setMimeType(type)
                .setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
        if (Build.VERSION.SDK_INT <= 28
                && checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE) != PackageManager.PERMISSION_GRANTED) {
            waitingDownload = file;
            waitingName = name;
            requestPermissions(new String[]{Manifest.permission.WRITE_EXTERNAL_STORAGE}, SAVE_FILE);
        } else save(file, name);
    }

    @Override
    public void onRequestPermissionsResult(int request, String[] permissions, int[] results) {
        if (request != SAVE_FILE || waitingDownload == null) return;
        if (results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED) save(waitingDownload, waitingName);
        else toast(R.string.storage_needed);
        waitingDownload = null;
    }

    private void save(DownloadManager.Request file, String name) {
        try {
            file.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, name);
            ((DownloadManager) getSystemService(DOWNLOAD_SERVICE)).enqueue(file);
            toast(R.string.downloading);
        } catch (RuntimeException unavailable) {
            toast(R.string.download_failed);
        }
    }

    private void toast(int text) {
        Toast.makeText(this, text, Toast.LENGTH_LONG).show();
    }

    private void showUpdate() {
        showProblem(R.string.engine_title, R.string.engine_text, R.string.update, () -> openOutside(new Intent(
                Intent.ACTION_VIEW, Uri.parse("https://play.google.com/store/apps/details?id=com.google.android.webview"))));
    }

    private void showProblem(int title, int text, int label, Runnable action) {
        hideProblem();
        int space = Math.round(24 * getResources().getDisplayMetrics().density);
        LinearLayout panel = new LinearLayout(this);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setGravity(Gravity.CENTER);
        panel.setPadding(space, space, space, space);
        panel.setBackgroundColor(getColor(R.color.sky));
        panel.setClickable(true);
        panel.addView(label(title, 22, R.color.ink));
        TextView detail = label(text, 16, R.color.muted);
        detail.setPadding(0, space / 2, 0, space);
        panel.addView(detail);
        Button button = new Button(this);
        button.setText(label);
        button.setAllCaps(false);
        button.setOnClickListener(view -> action.run());
        panel.addView(button, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        root.addView(panel, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        problem = panel;
    }

    private TextView label(int text, int size, int color) {
        TextView view = new TextView(this);
        view.setText(text);
        view.setTextSize(size);
        view.setTextColor(getColor(color));
        view.setGravity(Gravity.CENTER);
        return view;
    }

    private void hideProblem() {
        if (problem != null) root.removeView(problem);
        problem = null;
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        if (web != null) openedFromSignIn(intent);
    }

    @Override
    @SuppressWarnings("deprecation")
    public void onBackPressed() {
        if (web != null && problem == null && web.canGoBack()) web.goBack();
        else moveTaskToBack(true);
    }

    @Override
    protected void onSaveInstanceState(Bundle state) {
        super.onSaveInstanceState(state);
        String page = web == null ? null : web.getUrl();
        if (page != null && onSite(Uri.parse(page))) state.putString("page", page);
    }

    @Override
    protected void onPause() {
        super.onPause();
        if (web != null) web.onPause();
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (web != null) web.onResume();
    }

    @Override
    protected void onDestroy() {
        if (web != null) {
            root.removeView(web);
            web.destroy();
            web = null;
        }
        super.onDestroy();
    }
}
