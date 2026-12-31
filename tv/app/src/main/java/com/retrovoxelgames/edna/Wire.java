package com.retrovoxelgames.edna;

import org.json.JSONObject;

import java.io.DataOutputStream;
import java.io.IOException;

/**
 * Packets, both directions: type (1 byte), timestamp in microseconds on the computer's clock (8), length (4), payload.
 * The TV speaks first with one line of JSON, then the two pair up (Pairing.java) before anything else is accepted. linux/edna.py is the other end: change them together.
 */
final class Wire {
    static final int PORT = 7979;
    static final int VERSION = 2;
    static final int MAX_PACKET = 8 << 20;

    // computer to TV
    static final int CONFIG = 'C', VIDEO = 'V', AUDIO = 'A', BYE = 'B';
    // both ways, JSON, only before the computer is let in
    static final int PAIR = 'U';
    // both ways: the TV sends a ping straight back
    static final int PING = 'P';
    // TV to computer: a frame left the decoder, a frame reached the screen, please send a keyframe
    static final int DECODED = 'R', SHOWN = 'D', KEYFRAME = 'K';

    private final DataOutputStream out;

    Wire(DataOutputStream out) { this.out = out; }

    synchronized void send(int type, long ptsUs) throws IOException {
        out.writeByte(type);
        out.writeLong(ptsUs);
        out.writeInt(0);
        out.flush();
    }

    synchronized void sendJson(JSONObject json) throws IOException {
        byte[] b = json.toString().getBytes("UTF-8");
        out.writeByte(PAIR);
        out.writeLong(0);
        out.writeInt(b.length);
        out.write(b);
        out.flush();
    }

    synchronized void sendLine(String line) throws IOException {
        out.write((line + "\n").getBytes("UTF-8"));
        out.flush();
    }
}
