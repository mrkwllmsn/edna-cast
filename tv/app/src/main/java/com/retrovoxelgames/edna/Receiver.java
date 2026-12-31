package com.retrovoxelgames.edna;

import android.util.Log;
import android.view.Surface;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.BufferedInputStream;
import java.io.BufferedOutputStream;
import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.SocketTimeoutException;
import java.security.GeneralSecurityException;

/** Waits for a computer to call, then feeds what it sends to the screen and speakers. One computer at a time. */
final class Receiver {
    interface Screen {
        /** Blocks until there is a surface to draw on; null when the app is going away. */
        Surface surface() throws InterruptedException;
        void connected(String computer);
        void showing();
        void ended(String computer, String why);
    }

    private static final int SILENCE_MS = 5000;

    private final Screen screen;
    private final String tvName;
    private final Pairing pairing;
    private final ServerSocket server;
    private volatile Socket current;
    private volatile boolean open = true;

    Receiver(Screen screen, Pairing pairing, String tvName) throws IOException {
        this.screen = screen;
        this.pairing = pairing;
        this.tvName = tvName;
        server = new ServerSocket();
        server.setReuseAddress(true);
        server.setReceiveBufferSize(1 << 20);
        server.bind(new InetSocketAddress(Wire.PORT));
        new Thread(this::accept, "accept").start();
    }

    private void accept() {
        while (open) {
            try {
                Socket s = server.accept();
                boolean busy;
                synchronized (this) {
                    busy = current != null;
                    if (!busy) current = s;
                }
                if (busy) {
                    try (Socket turnedAway = s) {
                        new Wire(new DataOutputStream(turnedAway.getOutputStream())).sendLine(hello(true, ""));
                    }
                } else {
                    new Thread(() -> session(s), "session").start();
                }
            } catch (IOException e) {
                if (open) Log.w("Edna", "accept", e);
            }
        }
    }

    private String hello(boolean busy, String nonce) {
        try {
            return new JSONObject().put("app", "edna").put("v", Wire.VERSION)
                .put("name", tvName).put("busy", busy)
                .put("id", pairing.tvId).put("nonce", nonce).toString();
        } catch (JSONException e) {
            throw new IllegalStateException(e);
        }
    }

    private void session(Socket s) {
        VideoOut video = null;
        AudioOut audio = null;
        String computer = null;
        String why = null;
        try {
            s.setTcpNoDelay(true);
            Wire wire = new Wire(new DataOutputStream(new BufferedOutputStream(s.getOutputStream(), 256)));
            String nonce = pairing.randomHex(16);
            wire.sendLine(hello(false, nonce));
            DataInputStream in = new DataInputStream(new BufferedInputStream(s.getInputStream(), 1 << 18));
            String admitted = pairing.admit(s, in, wire, nonce);
            if (admitted == null) return;
            computer = admitted;
            screen.connected(computer);
            s.setSoTimeout(SILENCE_MS);
            byte[] frame = new byte[1 << 20];
            while (true) {
                int type = in.readUnsignedByte();
                long pts = in.readLong();
                int len = in.readInt();
                if (len < 0 || len > Wire.MAX_PACKET) throw new IOException("bad packet length " + len);
                if (type == Wire.AUDIO) {
                    byte[] pcm = new byte[len];
                    in.readFully(pcm);
                    if (audio != null) audio.samples(pcm);
                    continue;
                }
                if (len > frame.length) frame = new byte[len];
                in.readFully(frame, 0, len);
                if (type == Wire.VIDEO) {
                    if (video != null) video.frame(frame, len, pts);
                } else if (type == Wire.PING) {
                    wire.send(Wire.PING, pts);
                } else if (type == Wire.CONFIG) {
                    JSONObject c = new JSONObject(new String(frame, 0, len, "UTF-8"));
                    if (video != null) video.close();
                    if (audio != null) audio.close();
                    video = null;
                    audio = null;
                    Surface surface = screen.surface();
                    if (surface == null) break;
                    video = new VideoOut(surface, c.getString("codec"), c.getInt("w"), c.getInt("h"), c.getInt("fps"), wire);
                    if (c.optInt("rate") > 0) audio = new AudioOut(c.getInt("rate"));
                    screen.showing();
                } else if (type == Wire.BYE) {
                    why = "stopped sharing";
                    break;
                }
            }
        } catch (SocketTimeoutException e) {
            why = "went quiet";
        } catch (IOException e) {
            why = "disconnected";
            if (open) Log.i("Edna", "session: " + e);
        } catch (JSONException | GeneralSecurityException | RuntimeException e) {
            why = "sent something this TV can't play";
            Log.e("Edna", "session", e);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        } finally {
            if (video != null) video.close();
            if (audio != null) audio.close();
            try { s.close(); } catch (IOException ignored) { }
            synchronized (this) { current = null; }
            if (open) screen.ended(computer, why);
        }
    }

    void close() {
        open = false;
        try { server.close(); } catch (IOException ignored) { }
        Socket s = current;
        if (s != null) try { s.close(); } catch (IOException ignored) { }
    }
}
