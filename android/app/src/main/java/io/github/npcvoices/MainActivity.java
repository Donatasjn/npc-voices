package io.github.npcvoices;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.res.ColorStateList;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Bundle;
import android.text.Editable;
import android.text.InputFilter;
import android.text.InputType;
import android.text.TextWatcher;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.animation.DecelerateInterpolator;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputMethodManager;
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
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;
import com.google.zxing.client.android.Intents;
import com.journeyapps.barcodescanner.CaptureActivity;
import java.util.Locale;
import java.util.concurrent.Callable;

/** Первый экран с кодом партии и QR-сканером, а за ним страница игры. */
public class MainActivity extends Activity {
    private static final String BASE = "base";
    private static final String CODE = "code";
    private static final String NAME = "name";
    private static final int PICK_FILES = 1;
    private static final int SCAN = 2;

    private SharedPreferences settings;
    private WebView web;
    private ScrollView start;
    private EditText code;
    private Button connect;
    private Button scan;
    private Button again;
    private Button byLink;
    private ProgressBar progress;
    private TextView message;
    private ValueCallback<Uri[]> pickedFiles;
    private String gameHost = "";
    private int attempt;
    private boolean newGame;

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        settings = getPreferences(MODE_PRIVATE);
        buildStart();
        buildWeb();
        showStart("");
    }

    // --- первый экран ---

    private void showStart(String problem) {
        attempt++;
        setContentView(start);
        setBusy(false);
        message.setText(problem);
        message.setTextColor(getColor(R.color.bad));
        String party = settings.getString(NAME, "");
        again.setVisibility(settings.contains(CODE) ? View.VISIBLE : View.GONE);
        again.setText(party.isEmpty() ? "Вернуться в игру" : "Вернуться: " + party);
        start.getChildAt(0).setAlpha(0);
        start.getChildAt(0).setTranslationY(dp(12));
        start.getChildAt(0).animate().alpha(1).translationY(0).setDuration(300)
                .setInterpolator(new DecelerateInterpolator(2)).start();
    }

    private void setBusy(boolean busy) {
        progress.setVisibility(busy ? View.VISIBLE : View.GONE);
        for (View view : new View[] {connect, scan, again, byLink, code}) {
            view.setEnabled(!busy);
        }
    }

    /** Ищет партию в фоне и открывает её. */
    private void search(String text, String notFound, Callable<Finder.Party> work) {
        int mine = ++attempt;
        getSystemService(InputMethodManager.class).hideSoftInputFromWindow(code.getWindowToken(), 0);
        setBusy(true);
        message.setText(text);
        message.setTextColor(getColor(R.color.muted));
        new Thread(() -> {
            Finder.Party found = null;
            try {
                found = work.call();
            } catch (InterruptedException stopped) {
                Thread.currentThread().interrupt();
            } catch (Exception error) {
                found = null; // не нашли, об этом и скажем
            }
            Finder.Party party = found;
            runOnUiThread(() -> {
                if (mine != attempt || isDestroyed()) {
                    return;
                }
                if (party == null) {
                    showStart(notFound);
                } else {
                    openParty(party);
                }
            });
        }).start();
    }

    private void searchCode() {
        String typed = code.getText().toString();
        if (!typed.matches(Finder.CODE)) {
            message.setText("В коде шесть букв и цифр. Его показывает программа у мастера.");
            message.setTextColor(getColor(R.color.bad));
            return;
        }
        search("Ищем партию рядом и в интернете…",
                "Партия не нашлась. Проверьте код и что программа у мастера открыта. "
                        + "Если вы не в одной сети Wi-Fi, мастер должен включить доступ через интернет.",
                () -> Finder.find(typed));
    }

    private void returnToGame() {
        String base = settings.getString(BASE, "");
        String last = settings.getString(CODE, "");
        search("Возвращаемся в игру…", "Игра не отвечает. Попросите мастера открыть программу.", () -> {
            Finder.Party same = Finder.ask(base, last);
            return same != null ? same : Finder.find(last); // адрес мог смениться, а код партии прежний
        });
    }

    /** Ссылка из QR-кода или вставленная вручную. */
    private void openLink(String text) {
        Uri link = Uri.parse(text.trim().matches("(?i)https?://.*") ? text.trim() : "http://" + text.trim());
        String host = link.getHost();
        if (host == null || host.isEmpty()) {
            showStart("Это не приглашение в игру.");
            return;
        }
        String base = link.getScheme() + "://" + link.getEncodedAuthority();
        String raw = link.isHierarchical() ? link.getQueryParameter("code") : null;
        String party = raw == null ? "" : raw.toUpperCase(Locale.ROOT);
        if (party.matches(Finder.CODE)) {
            search("Открываем приглашение…",
                    "Игра не отвечает. Проверьте, что программа у мастера открыта. "
                            + "Если приглашение для Wi-Fi, подключитесь к той же сети и выключите VPN.",
                    () -> {
                        Finder.Party direct = Finder.ask(base, party);
                        return direct != null ? direct : Finder.find(party);
                    });
            return;
        }
        int mine = ++attempt;
        setBusy(true);
        new Thread(() -> { // ссылка без кода: в мастерскую или для возврата игрока
            boolean game = Finder.isGame(base);
            runOnUiThread(() -> {
                if (mine != attempt || isDestroyed()) {
                    return;
                }
                if (game) {
                    openPage(base, link.toString());
                } else {
                    showStart("Это не приглашение в игру, или программа у мастера закрыта.");
                }
            });
        }).start();
    }

    private void scanCode() {
        startActivityForResult(new Intent(this, CaptureActivity.class)
                .setAction(Intents.Scan.ACTION)
                .putExtra(Intents.Scan.FORMATS, "QR_CODE")
                .putExtra(Intents.Scan.PROMPT_MESSAGE, "Наведите камеру на QR-код мастера")
                .putExtra(Intents.Scan.BEEP_ENABLED, false)
                .putExtra(Intents.Scan.ORIENTATION_LOCKED, false), SCAN);
    }

    private void askLink() {
        EditText field = new EditText(this);
        field.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        field.setHint("https://…");
        LinearLayout frame = new LinearLayout(this);
        frame.setPadding(dp(24), dp(8), dp(24), 0);
        frame.addView(field, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        new AlertDialog.Builder(this)
                .setTitle("Ссылка от мастера")
                .setView(frame)
                .setPositiveButton("Открыть", (dialog, which) -> openLink(field.getText().toString()))
                .setNegativeButton("Отмена", null)
                .show();
    }

    private void openParty(Finder.Party party) {
        settings.edit().putString(BASE, party.base).putString(CODE, party.code).putString(NAME, party.name).apply();
        openPage(party.base, party.base + "/?code=" + party.code);
    }

    private void openPage(String base, String url) {
        attempt++;
        gameHost = Uri.parse(base).getHost();
        newGame = true;
        web.setAlpha(0);
        setContentView(web);
        web.animate().alpha(1).setDuration(200).start();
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
                recreate(); // системе не хватило памяти: начинаем заново, а не закрываемся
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
                    showStart("Связь с игрой прервалась. Проверьте интернет и что программа у мастера открыта.");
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
        if (request == PICK_FILES) {
            givePickedFiles(result, data);
        } else if (request == SCAN && result == RESULT_OK && data != null) {
            String scanned = data.getStringExtra(Intents.Scan.RESULT);
            if (scanned != null) {
                openLink(scanned);
            }
        }
    }

    private void givePickedFiles(int result, Intent data) {
        if (pickedFiles == null) {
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
            showStart("");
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

    // --- вид первого экрана ---

    private void buildStart() {
        LinearLayout page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setGravity(Gravity.CENTER);
        page.setPadding(dp(24), dp(24), dp(24), dp(24));

        ImageView sign = new ImageView(this);
        sign.setImageResource(R.drawable.ic_foreground);
        sign.setScaleX(1.5f); // у иконки широкие поля
        sign.setScaleY(1.5f);
        TextView title = text(34, R.color.text);
        title.setText(R.string.app_name);
        title.setTypeface(getResources().getFont(R.font.alegreya_bold));
        title.setGravity(Gravity.CENTER);
        TextView hint = text(17, R.color.muted);
        hint.setText("Введите код партии. Его скажет мастер.");
        hint.setGravity(Gravity.CENTER);

        code = new EditText(this);
        code.setId(View.generateViewId());
        code.setContentDescription("Код партии");
        code.setHint("······");
        code.setTypeface(getResources().getFont(R.font.alegreya_bold));
        code.setTextSize(34);
        code.setLetterSpacing(0.3f);
        code.setGravity(Gravity.CENTER);
        code.setSingleLine();
        code.setTextColor(getColor(R.color.accent));
        code.setHintTextColor(getColor(R.color.muted));
        code.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_CAP_CHARACTERS | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        code.setFilters(new InputFilter[] {
            (added, from, to, old, oldFrom, oldTo) ->
                    added.subSequence(from, to).toString().toUpperCase(Locale.ROOT).replaceAll("[^2-9A-HJ-NP-Z]", ""),
            new InputFilter.LengthFilter(6),
        });
        code.setImeOptions(EditorInfo.IME_ACTION_GO);
        code.setBackground(rounded(R.color.surface, R.color.line));
        code.setPadding(dp(12), dp(10), dp(12), dp(10));
        code.setOnEditorActionListener((view, action, event) -> {
            searchCode();
            return true;
        });
        code.addTextChangedListener(new TextWatcher() {
            @Override
            public void beforeTextChanged(CharSequence text, int from, int count, int after) {}

            @Override
            public void onTextChanged(CharSequence text, int from, int before, int count) {}

            @Override
            public void afterTextChanged(Editable text) {
                if (text.length() == 6) {
                    searchCode();
                }
            }
        });

        connect = button("Подключиться", true, view -> searchCode());
        scan = button("Сканировать QR-код", false, view -> scanCode());
        again = button("Вернуться в игру", false, view -> returnToGame());
        byLink = button("Вставить ссылку", false, view -> askLink());
        byLink.setBackground(null);
        byLink.setTextColor(getColor(R.color.muted));
        progress = new ProgressBar(this);
        progress.setIndeterminateTintList(ColorStateList.valueOf(getColor(R.color.accent)));
        message = text(17, R.color.muted);
        message.setGravity(Gravity.CENTER);

        page.addView(sign, new LinearLayout.LayoutParams(dp(132), dp(132)));
        add(page, title, 0);
        add(page, hint, 4);
        add(page, code, 24);
        add(page, connect, 12);
        add(page, scan, 8);
        add(page, again, 8);
        add(page, byLink, 0);
        add(page, progress, 8);
        add(page, message, 8);

        start = new ScrollView(this);
        start.setFillViewport(true);
        start.setBackgroundColor(getColor(R.color.background));
        start.addView(page);
    }

    private TextView text(int size, int color) {
        TextView view = new TextView(this);
        view.setTextSize(size);
        view.setTextColor(getColor(color));
        view.setTypeface(getResources().getFont(R.font.alegreya_sans));
        return view;
    }

    private Button button(String text, boolean primary, View.OnClickListener action) {
        Button button = new Button(this);
        button.setText(text);
        button.setAllCaps(false);
        button.setTextSize(18);
        button.setMinHeight(dp(52));
        button.setStateListAnimator(null);
        button.setTypeface(getResources().getFont(R.font.alegreya_sans), Typeface.BOLD);
        button.setTextColor(getColor(primary ? R.color.on_accent : R.color.text));
        button.setBackground(rounded(primary ? R.color.accent : R.color.background, primary ? R.color.accent : R.color.control_line));
        button.setOnClickListener(action);
        return button;
    }

    private GradientDrawable rounded(int fill, int border) {
        GradientDrawable shape = new GradientDrawable();
        shape.setColor(getColor(fill));
        shape.setCornerRadius(dp(12));
        shape.setStroke(dp(1), getColor(border));
        return shape;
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
