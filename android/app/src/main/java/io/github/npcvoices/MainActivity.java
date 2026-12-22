package io.github.npcvoices;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.res.ColorStateList;
import android.net.Uri;
import android.os.Bundle;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.inputmethod.EditorInfo;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;

/** Находит компьютер мастера в сети Wi-Fi и показывает его страницу. */
public class MainActivity extends Activity {
    private static final String LAST_SERVER = "server";
    private static final int PICK_FILES = 1;

    private SharedPreferences settings;
    private WebView web;
    private LinearLayout search;
    private TextView title;
    private TextView detail;
    private ProgressBar progress;
    private LinearLayout manual;
    private EditText address;
    private ValueCallback<Uri[]> pickedFiles;
    private String gameHost = "";
    private int attempt;
    private boolean newGame;

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        settings = getPreferences(MODE_PRIVATE);
        buildSearch();
        buildWeb();
        setContentView(search);
        findGame();
    }

    // --- поиск игры ---

    private void findGame() {
        int mine = ++attempt;
        setContentView(search);
        title.setText("Ищем игру…");
        detail.setText("Телефон должен быть в той же сети Wi-Fi, что и компьютер мастера.");
        progress.setVisibility(View.VISIBLE);
        manual.setVisibility(View.GONE);
        String last = settings.getString(LAST_SERVER, null);
        new Thread(() -> {
            String found = null;
            try {
                found = Finder.find(last);
            } catch (InterruptedException stopped) {
                Thread.currentThread().interrupt();
            }
            String result = found;
            runOnUiThread(() -> {
                if (mine != attempt || isDestroyed()) {
                    return;
                }
                if (result != null) {
                    openGame(result, result + "/");
                } else {
                    showNotFound("Игра не найдена",
                            "Проверьте, что мастер запустил приложение, телефон подключён к тому же Wi-Fi и на нём выключен VPN.");
                }
            });
        }).start();
    }

    private void showNotFound(String heading, String text) {
        attempt++;
        setContentView(search);
        title.setText(heading);
        detail.setText(text);
        progress.setVisibility(View.GONE);
        manual.setVisibility(View.VISIBLE);
    }

    private void openTyped() {
        String typed = address.getText().toString().trim();
        if (typed.isEmpty()) {
            address.setError("Введите адрес или вставьте ссылку от мастера");
            return;
        }
        if (!typed.matches("(?i)https?://.*")) {
            typed = "http://" + typed;
        }
        Uri uri = Uri.parse(typed);
        if (uri.getHost() == null || uri.getHost().isEmpty()) {
            address.setError("Адрес выглядит так: 192.168.1.5:8000");
            return;
        }
        openGame(uri.getScheme() + "://" + uri.getEncodedAuthority(), typed);
    }

    private void openGame(String base, String url) {
        attempt++;
        gameHost = Uri.parse(base).getHost();
        settings.edit().putString(LAST_SERVER, base).apply();
        setContentView(web);
        newGame = true;
        web.loadUrl(url);
    }

    // --- страница игры ---

    private void buildWeb() {
        web = new WebView(this);
        web.setBackgroundColor(getColor(R.color.background));
        WebSettings options = web.getSettings();
        options.setJavaScriptEnabled(true);
        options.setDomStorageEnabled(true); // здесь страница хранит вход игрока
        options.setAllowFileAccess(false);
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                if (gameHost.equals(request.getUrl().getHost())) {
                    return false;
                }
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, request.getUrl()));
                } catch (ActivityNotFoundException noBrowser) {
                    // открыть нечем, остаёмся в игре
                }
                return true;
            }

            @Override
            public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
                recreate(); // системе не хватило памяти: открываем игру заново, а не закрываемся
                return true;
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                if (newGame) { // кнопка «Назад» не должна вести в прошлую игру
                    newGame = false;
                    view.clearHistory();
                }
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request.isForMainFrame()) {
                    showNotFound("Нет связи с игрой",
                            "Компьютер мастера не отвечает. Проверьте Wi-Fi и что приложение у мастера запущено.");
                }
            }
        });
        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> result, FileChooserParams params) {
                if (pickedFiles != null) {
                    pickedFiles.onReceiveValue(null);
                }
                pickedFiles = result;
                Intent pick = new Intent(Intent.ACTION_GET_CONTENT)
                        .addCategory(Intent.CATEGORY_OPENABLE)
                        .setType("*/*")
                        .putExtra(Intent.EXTRA_ALLOW_MULTIPLE, params.getMode() == FileChooserParams.MODE_OPEN_MULTIPLE);
                try {
                    startActivityForResult(pick, PICK_FILES);
                    return true;
                } catch (ActivityNotFoundException noPicker) {
                    pickedFiles = null;
                    return false;
                }
            }
        });
    }

    @Override
    protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request != PICK_FILES || pickedFiles == null) {
            return;
        }
        Uri[] files = null;
        if (result == RESULT_OK && data != null) {
            ClipData several = data.getClipData();
            if (several != null) {
                files = new Uri[several.getItemCount()];
                for (int i = 0; i < files.length; i++) {
                    files[i] = several.getItemAt(i).getUri();
                }
            } else if (data.getData() != null) {
                files = new Uri[] {data.getData()};
            }
        }
        pickedFiles.onReceiveValue(files);
        pickedFiles = null;
    }

    @Override
    public void onBackPressed() {
        if (!web.isAttachedToWindow()) {
            super.onBackPressed();
        } else if (web.canGoBack()) {
            web.goBack();
        } else {
            new AlertDialog.Builder(this)
                    .setMessage("Выйти из приложения?")
                    .setPositiveButton("Выйти", (dialog, which) -> finish())
                    .setNeutralButton("Найти другую игру", (dialog, which) -> {
                        settings.edit().remove(LAST_SERVER).apply();
                        findGame();
                    })
                    .setNegativeButton("Остаться", null)
                    .show();
        }
    }

    @Override
    protected void onPause() {
        super.onPause();
        web.onPause(); // в кармане телефон не должен опрашивать компьютер мастера
    }

    @Override
    protected void onResume() {
        super.onResume();
        web.onResume();
    }

    @Override
    protected void onDestroy() {
        attempt++;
        web.destroy();
        super.onDestroy();
    }

    // --- экран поиска ---

    private void buildSearch() {
        search = new LinearLayout(this);
        search.setOrientation(LinearLayout.VERTICAL);
        search.setGravity(Gravity.CENTER_VERTICAL);
        search.setBackgroundColor(getColor(R.color.background));
        search.setPadding(dp(24), dp(24), dp(24), dp(24));

        title = text(24, R.color.text);
        title.setTypeface(android.graphics.Typeface.SERIF, android.graphics.Typeface.BOLD);
        detail = text(16, R.color.muted);
        progress = new ProgressBar(this);
        progress.setIndeterminateTintList(ColorStateList.valueOf(getColor(R.color.accent)));

        manual = new LinearLayout(this);
        manual.setOrientation(LinearLayout.VERTICAL);
        address = new EditText(this);
        address.setId(View.generateViewId());
        address.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        address.setImeOptions(EditorInfo.IME_ACTION_GO);
        address.setHint("192.168.1.5:8000");
        address.setTextColor(getColor(R.color.text));
        address.setHintTextColor(getColor(R.color.muted));
        address.setMinHeight(dp(48));
        address.setOnEditorActionListener((view, action, event) -> {
            openTyped();
            return true;
        });
        TextView label = text(16, R.color.text);
        label.setText("Адрес или ссылка от мастера");
        label.setLabelFor(address.getId());

        add(manual, button("Искать снова", true, view -> findGame()), 0);
        add(manual, label, 24);
        add(manual, address, 0);
        add(manual, button("Подключиться по адресу", false, view -> openTyped()), 8);

        add(search, title, 0);
        add(search, detail, 8);
        add(search, progress, 24);
        add(search, manual, 24);
    }

    private TextView text(int size, int color) {
        TextView view = new TextView(this);
        view.setTextSize(size);
        view.setTextColor(getColor(color));
        return view;
    }

    private Button button(String text, boolean primary, View.OnClickListener action) {
        Button button = new Button(this);
        button.setText(text);
        button.setAllCaps(false);
        button.setTextSize(16);
        button.setMinHeight(dp(48));
        button.setTextColor(getColor(primary ? R.color.on_accent : R.color.text));
        button.setBackgroundTintList(ColorStateList.valueOf(getColor(primary ? R.color.accent : R.color.surface)));
        button.setOnClickListener(action);
        return button;
    }

    private void add(LinearLayout parent, View child, int top) {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        params.topMargin = dp(top);
        parent.addView(child, params);
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }
}
