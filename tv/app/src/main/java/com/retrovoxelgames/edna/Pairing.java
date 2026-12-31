package com.retrovoxelgames.edna;

import android.content.Context;
import android.content.SharedPreferences;
import android.os.SystemClock;
import android.util.Base64;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.DataInputStream;
import java.io.IOException;
import java.net.Socket;
import java.security.GeneralSecurityException;
import java.security.KeyFactory;
import java.security.KeyPair;
import java.security.KeyPairGenerator;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.security.spec.ECGenParameterSpec;
import java.security.spec.X509EncodedKeySpec;

import javax.crypto.KeyAgreement;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

/**
 * Decides whether a computer may use this TV. A computer that has been here before proves it knows the key the two
 * agreed then, and the TV proves the same back. A new one has to be told the code on the screen, once.
 *
 * The key comes from an ECDH exchange, so listening in on the pairing does not reveal it. The code is what shows that
 * the exchange was with the person in front of this TV. The same steps are in class Link of linux/edna.py.
 */
final class Pairing {
    interface Screen {
        void showCode(String computer, String code);
    }

    private static final int ANSWER_MS = 5000, TYPING_MS = 120_000, GUESSES = 3;
    private static final long FIRST_LOCK_MS = 30_000, LONGEST_LOCK_MS = 600_000;

    private final SharedPreferences store;
    private final Screen screen;
    private final SecureRandom random = new SecureRandom();
    final String tvId;

    // Counted across connections, so hanging up and calling again buys no extra guesses.
    private int wrong;
    private long lockMs = FIRST_LOCK_MS, lockedUntil;

    Pairing(Context context, Screen screen) {
        this.screen = screen;
        store = context.getSharedPreferences("pairing", Context.MODE_PRIVATE);
        String id = store.getString("tv", null);
        if (id == null) {
            id = randomHex(16);
            store.edit().putString("tv", id).apply();
        }
        tvId = id;
    }

    int known() { return store.getAll().size() - 1; }

    void forgetAll() { store.edit().clear().putString("tv", tvId).apply(); }

    String randomHex(int bytes) {
        byte[] b = new byte[bytes];
        random.nextBytes(b);
        return hex(b);
    }

    /** Runs the whole exchange. Returns the computer's name, or null if it was turned away. */
    String admit(Socket socket, DataInputStream in, Wire wire, String tvNonce)
            throws IOException, JSONException, GeneralSecurityException {
        socket.setSoTimeout(ANSWER_MS);
        JSONObject hi = read(in);
        String id = hi.getString("id"), nonce = hi.getString("nonce");
        if (!id.matches("[0-9a-f]{32}") || !nonce.matches("[0-9a-f]{32}")) throw new IOException("bad introduction");
        String computer = hi.optString("computer", "A computer").replaceAll("\\p{C}", "");
        if (computer.length() > 40) computer = computer.substring(0, 40);

        String key = store.getString("pc." + id, null);
        if (key != null && same(hi.optString("mac"), mac(unhex(key), "pc", tvId, tvNonce, id, nonce))) {
            wire.sendJson(new JSONObject().put("ok", true).put("mac", mac(unhex(key), "tv", tvId, tvNonce, id, nonce)));
            return computer;
        }

        long wait = lockedUntil - SystemClock.elapsedRealtime();
        if (wait > 0) {
            wire.sendJson(new JSONObject().put("locked", wait / 1000 + 1));
            return null;
        }
        KeyPairGenerator g = KeyPairGenerator.getInstance("EC");
        g.initialize(new ECGenParameterSpec("secp256r1"));
        KeyPair mine = g.generateKeyPair();
        String myPublic = Base64.encodeToString(mine.getPublic().getEncoded(), Base64.NO_WRAP);
        wire.sendJson(new JSONObject().put("pair", true).put("pub", myPublic));
        String theirPublic = read(in).getString("pub");

        KeyAgreement agree = KeyAgreement.getInstance("ECDH");
        agree.init(mine.getPrivate());
        agree.doPhase(KeyFactory.getInstance("EC").generatePublic(
            new X509EncodedKeySpec(Base64.decode(theirPublic, Base64.DEFAULT))), true);
        String talk = String.join("|", tvId, tvNonce, id, nonce, myPublic, theirPublic);
        MessageDigest sha = MessageDigest.getInstance("SHA-256");
        sha.update(agree.generateSecret());
        byte[] shared = sha.digest(talk.getBytes("UTF-8"));

        String code = String.format(java.util.Locale.ROOT, "%06d", random.nextInt(1_000_000));
        screen.showCode(computer, code);
        socket.setSoTimeout(TYPING_MS);
        while (true) {
            if (same(read(in).getString("proof"), mac(shared, "pc", code, talk))) {
                wrong = 0;
                lockMs = FIRST_LOCK_MS;
                store.edit().putString("pc." + id, mac(shared, "remember", talk)).apply();
                wire.sendJson(new JSONObject().put("ok", true).put("mac", mac(shared, "tv", code, talk)));
                return computer;
            }
            if (++wrong % GUESSES == 0) {
                lockedUntil = SystemClock.elapsedRealtime() + lockMs;
                wire.sendJson(new JSONObject().put("locked", lockMs / 1000));
                lockMs = Math.min(lockMs * 2, LONGEST_LOCK_MS);
                return null;
            }
            wire.sendJson(new JSONObject().put("wrong", true));
        }
    }

    /** One small JSON packet; the computer may not send anything else until it is let in. */
    private static JSONObject read(DataInputStream in) throws IOException, JSONException {
        int type = in.readUnsignedByte();
        in.readLong();
        int len = in.readInt();
        if (type != Wire.PAIR || len < 0 || len > 4096) throw new IOException("expected an introduction");
        byte[] b = new byte[len];
        in.readFully(b);
        return new JSONObject(new String(b, "UTF-8"));
    }

    private static String mac(byte[] key, String... parts) throws GeneralSecurityException, IOException {
        Mac m = Mac.getInstance("HmacSHA256");
        m.init(new SecretKeySpec(key, "HmacSHA256"));
        return hex(m.doFinal(String.join("|", parts).getBytes("UTF-8")));
    }

    private static boolean same(String a, String b) throws IOException {
        return MessageDigest.isEqual(a.getBytes("UTF-8"), b.getBytes("UTF-8"));
    }

    private static String hex(byte[] b) {
        StringBuilder s = new StringBuilder();
        for (byte x : b) s.append(String.format("%02x", x));
        return s.toString();
    }

    private static byte[] unhex(String s) {
        ByteArrayOutputStream b = new ByteArrayOutputStream();
        for (int i = 0; i < s.length(); i += 2) b.write(Integer.parseInt(s.substring(i, i + 2), 16));
        return b.toByteArray();
    }
}
