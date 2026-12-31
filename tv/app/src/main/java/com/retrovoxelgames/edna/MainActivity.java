package com.retrovoxelgames.edna;

import android.app.Activity;
import android.graphics.Color;
import android.net.nsd.NsdManager;
import android.net.nsd.NsdServiceInfo;
import android.os.Build;
import android.os.Bundle;
import android.provider.Settings;
import android.util.Log;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.Surface;
import android.view.SurfaceHolder;
import android.view.SurfaceView;
import android.view.View;
import android.view.WindowManager;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;

import java.io.IOException;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.NetworkInterface;
import java.util.Collections;

public class MainActivity extends Activity implements Receiver.Screen, Pairing.Screen, SurfaceHolder.Callback {
    private static final int HEADLINE_SP = 40, CODE_SP = 80;

    private final Object surfaceLock = new Object();
    private Surface surface;
    private boolean visible;
    private boolean waitingForAnyone;

    private View waiting;
    private WaitingVideo robot;
    private TextView headline, detail, address;
    private Pairing pairing;
    private Receiver receiver;
    private NsdManager.RegistrationListener advert;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        pairing = new Pairing(this, this);
        FrameLayout root = new FrameLayout(this);
        SurfaceView video = new SurfaceView(this);
        video.getHolder().addCallback(this);
        root.addView(video);
        waiting = buildWaiting();
        root.addView(waiting);
        setContentView(root);
        root.setSystemUiVisibility(View.SYSTEM_UI_FLAG_FULLSCREEN | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
            | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY);
    }

    private View buildWaiting() {
        FrameLayout box = new FrameLayout(this);
        box.setBackgroundResource(R.color.night);

        int h = getResources().getDisplayMetrics().heightPixels;
        ImageView still = new ImageView(this);
        still.setImageResource(R.drawable.waiting);
        still.setScaleType(ImageView.ScaleType.FIT_XY);
        box.addView(still);
        robot = new WaitingVideo(this);
        box.addView(robot);

        LinearLayout words = new LinearLayout(this);
        words.setOrientation(LinearLayout.VERTICAL);
        words.setGravity(Gravity.CENTER_VERTICAL);
        headline = text(HEADLINE_SP, Color.WHITE);
        detail = text(20, 0xFFD9CFE0);
        address = text(16, 0xFFAFEAE3);
        words.addView(headline);
        words.addView(detail, spaced(14));
        words.addView(address, spaced(36));
        int w = getResources().getDisplayMetrics().widthPixels;
        FrameLayout.LayoutParams p = new FrameLayout.LayoutParams(w - h - dp(48), h);
        p.leftMargin = dp(56);
        box.addView(words, p);
        return box;
    }

    private TextView text(int sp, int colour) {
        TextView t = new TextView(this);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, sp);
        t.setTextColor(colour);
        return t;
    }

    private LinearLayout.LayoutParams spaced(int top) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(-1, -2);
        p.topMargin = dp(top);
        return p;
    }

    private int dp(int v) { return Math.round(v * getResources().getDisplayMetrics().density); }

    private void ready(String news) {
        waitingForAnyone = true;
        headline.setTextSize(TypedValue.COMPLEX_UNIT_SP, HEADLINE_SP);
        headline.setText("Waiting for your computer");
        detail.setText((news == null ? "" : news + "\n") + "Open Edna there and pick a window or a screen.");
        String ip = ip();
        address.setText((ip == null ? "This TV is not on the network" : "This TV is at " + ip)
            + (pairing.known() > 0 ? "\nMenu button: forget the computers it knows" : ""));
        waiting.setVisibility(View.VISIBLE);
        robot.start();
        getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
    }

    // Listening only while the app is on screen: nobody can put a picture up when it isn't open.

    @Override
    protected void onStart() {
        super.onStart();
        synchronized (surfaceLock) { visible = true; }
        ready(null);
        listen();
    }

    private void listen() {
        if (!visible) return;
        try {
            receiver = new Receiver(this, pairing, tvName());
            advertise();
            ready(null);
        } catch (IOException e) {
            // Something still has the port, most likely an app that is just closing.
            Log.w("Edna", "listen", e);
            headline.setText("Can't listen for your computer yet");
            detail.setText("Trying again. If this stays, restart the TV. (" + e.getMessage() + ")");
            headline.postDelayed(() -> {
                if (receiver == null) listen();
            }, 1000);
        }
    }

    @Override
    protected void onStop() {
        synchronized (surfaceLock) {
            visible = false;
            surfaceLock.notifyAll();
        }
        if (advert != null) {
            try { getSystemService(NsdManager.class).unregisterService(advert); } catch (IllegalArgumentException ignored) { }
            advert = null;
        }
        if (receiver != null) receiver.close();
        receiver = null;
        robot.stop();
        super.onStop();
    }

    private String tvName() {
        String n = Settings.Global.getString(getContentResolver(), "device_name");
        return n == null || n.isEmpty() ? Build.MODEL : n;
    }

    private void advertise() {
        NsdServiceInfo info = new NsdServiceInfo();
        info.setServiceName(tvName());
        info.setServiceType("_edna-cast._tcp");
        info.setPort(Wire.PORT);
        advert = new NsdManager.RegistrationListener() {
            @Override public void onServiceRegistered(NsdServiceInfo i) { }
            @Override public void onServiceUnregistered(NsdServiceInfo i) { }
            @Override public void onUnregistrationFailed(NsdServiceInfo i, int e) { }
            @Override public void onRegistrationFailed(NsdServiceInfo i, int e) { Log.w("Edna", "advertise failed " + e); }
        };
        getSystemService(NsdManager.class).registerService(info, NsdManager.PROTOCOL_DNS_SD, advert);
    }

    private static String ip() {
        try {
            for (NetworkInterface n : Collections.list(NetworkInterface.getNetworkInterfaces())) {
                if (!n.isUp() || n.isLoopback()) continue;
                for (InetAddress a : Collections.list(n.getInetAddresses())) {
                    if (a instanceof Inet4Address && a.isSiteLocalAddress()) return a.getHostAddress();
                }
            }
        } catch (IOException e) {
            Log.w("Edna", "ip", e);
        }
        return null;
    }

    @Override
    public boolean onKeyDown(int key, KeyEvent event) {
        if (key == KeyEvent.KEYCODE_MENU && waitingForAnyone && pairing.known() > 0) {
            pairing.forgetAll();
            ready("Forgotten. Every computer will need a new code.");
            return true;
        }
        return super.onKeyDown(key, event);
    }

    // Pairing.Screen and Receiver.Screen, called from its threads

    @Override
    public Surface surface() throws InterruptedException {
        robot.stop();
        synchronized (surfaceLock) {
            while (visible && surface == null) surfaceLock.wait();
            return visible ? surface : null;
        }
    }

    @Override
    public void showCode(String computer, String code) {
        runOnUiThread(() -> {
            waitingForAnyone = false;
            headline.setTextSize(TypedValue.COMPLEX_UNIT_SP, CODE_SP);
            headline.setText(code.substring(0, 3) + " " + code.substring(3));
            detail.setText("Type this code on " + computer + " to let it use this TV. You only do this once.");
            address.setText("Not you? Ignore it, and nothing will be shown.");
            getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        });
    }

    @Override
    public void connected(String computer) {
        runOnUiThread(() -> {
            waitingForAnyone = false;
            headline.setTextSize(TypedValue.COMPLEX_UNIT_SP, HEADLINE_SP);
            headline.setText(computer + " is here");
            detail.setText("Pick a window or a screen on it to put it up here.");
            getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        });
    }

    @Override
    public void showing() {
        runOnUiThread(() -> {
            getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
            waiting.setVisibility(View.GONE);
        });
    }

    @Override
    public void ended(String computer, String why) {
        runOnUiThread(() -> ready(computer == null || why == null ? null : computer + " " + why + "."));
    }

    // SurfaceHolder.Callback

    @Override
    public void surfaceCreated(SurfaceHolder holder) {
        synchronized (surfaceLock) {
            surface = holder.getSurface();
            surfaceLock.notifyAll();
        }
    }

    @Override public void surfaceChanged(SurfaceHolder holder, int format, int w, int h) { }

    @Override
    public void surfaceDestroyed(SurfaceHolder holder) {
        synchronized (surfaceLock) { surface = null; }
    }
}
