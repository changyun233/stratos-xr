package com.winlator.cmod;

import android.content.Context;
import android.os.Handler;
import android.text.InputType;
import android.util.Log;
import android.view.KeyCharacterMap;
import android.view.KeyEvent;
import android.view.View;
import android.view.inputmethod.BaseInputConnection;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputConnection;
import android.view.inputmethod.InputMethodManager;

import com.winlator.cmod.widget.TouchpadView;
import com.winlator.cmod.xserver.XServer;

/** Let the focused XR touchpad accept the system IME without a second text field. */
final class StratosTouchpad extends TouchpadView {
    static final int FALLBACK_MENU_ID = View.generateViewId();
    private final XServer server;
    private boolean editing;

    StratosTouchpad(Context context, XServer server, Handler handler, Runnable hideControls) {
        super(context, server, handler, hideControls);
        this.server = server;
    }

    void showKeyboard() {
        // Let the XR navigation dialog return focus to the virtual screen first.
        postDelayed(() -> {
            if (!isShown() || !hasWindowFocus() || !requestFocus()) {
                Log.i("StratosIME", "Virtual screen lacks focus");
                return;
            }
            editing = true;
            InputMethodManager ime = getContext().getSystemService(InputMethodManager.class);
            ime.restartInput(this);
            post(() -> {
                if (isAttachedToWindow() && isFocused()) {
                    boolean requested = ime.showSoftInput(this, 0);
                    Log.i("StratosIME", requested ? "Keyboard requested" : "Request declined");
                }
            });
        }, 300);
    }

    @Override public boolean onCheckIsTextEditor() {
        return editing;
    }

    @Override public InputConnection onCreateInputConnection(EditorInfo info) {
        if (!editing) return null;
        // The guest field type is unknown. Treat all input as sensitive.
        info.inputType = InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD
                | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS;
        info.imeOptions = EditorInfo.IME_ACTION_DONE | EditorInfo.IME_FLAG_NO_EXTRACT_UI
                | EditorInfo.IME_FLAG_NO_FULLSCREEN | EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING;
        info.initialSelStart = info.initialSelEnd = 0;
        // Android's fallback connection converts committed text to keyboard events.
        // Keep the guest as the sole owner of the field and its editing history.
        return new BaseInputConnection(this, false) {
            private boolean closed;

            @Override public void closeConnection() {
                closed = true;
                super.closeConnection();
            }

            @Override public boolean sendKeyEvent(KeyEvent event) {
                if (closed || !isAttachedToWindow() || !isFocused()) return false;
                if (event.getAction() == KeyEvent.ACTION_MULTIPLE) {
                    String chars = event.getCharacters();
                    if (chars == null) return false;
                    KeyEvent[] keys = KeyCharacterMap.load(KeyCharacterMap.VIRTUAL_KEYBOARD)
                            .getEvents(chars.toCharArray());
                    if (keys == null) return false;
                    for (KeyEvent key : keys) {
                        if (!sendKeyEvent(key)) return false;
                    }
                    return true;
                }
                int code = event.getKeyCode();
                return code > 0 && code <= KeyEvent.getMaxKeyCode()
                        && server.keyboard.onKeyEvent(event, true);
            }

            private boolean tap(int code) {
                return sendKeyEvent(new KeyEvent(KeyEvent.ACTION_DOWN, code))
                        && sendKeyEvent(new KeyEvent(KeyEvent.ACTION_UP, code));
            }

            @Override public boolean deleteSurroundingText(int before, int after) {
                if (before < 0 || after < 0 || before > 256 || after > 256) return false;
                for (int i = 0; i < before; ++i) if (!tap(KeyEvent.KEYCODE_DEL)) return false;
                for (int i = 0; i < after; ++i) if (!tap(KeyEvent.KEYCODE_FORWARD_DEL)) return false;
                return true;
            }

            @Override public boolean deleteSurroundingTextInCodePoints(int before, int after) {
                return deleteSurroundingText(before, after);
            }

            @Override public boolean performEditorAction(int action) {
                return tap(KeyEvent.KEYCODE_ENTER);
            }
        };
    }
}
