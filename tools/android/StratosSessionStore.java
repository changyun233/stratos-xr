package com.winlator.cmod;

import android.content.Context;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.AtomicFile;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import java.util.Arrays;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/** One Steam Guard grant and one optional Xbox Live OAuth grant per PICO container. */
final class StratosSessionStore {
    private static final String PROVIDER = "AndroidKeyStore";
    private static final String CIPHER = "AES/GCM/NoPadding";
    private static final int IV = 12, TAG = 16;
    private static final int MIN_GRANT = 26, MAX_GRANT = 24 + 64 + 8192;
    private final AtomicFile file;
    private final String alias;
    private final AtomicFile xboxFile;
    private final String xboxAlias;

    StratosSessionStore(Context context, int container) {
        if (container < 1) throw new IllegalArgumentException();
        alias = "stratos.steam.2537590.v1." + container;
        file = new AtomicFile(new File(context.getNoBackupFilesDir(), alias));
        xboxAlias = "stratos.xbox.2537590.v1." + container;
        xboxFile = new AtomicFile(new File(context.getNoBackupFilesDir(), xboxAlias));
    }

    private KeyStore store() throws Exception {
        KeyStore ks = KeyStore.getInstance(PROVIDER);
        ks.load(null);
        return ks;
    }

    private SecretKey key(String slotAlias, boolean create) throws Exception {
        SecretKey existing = (SecretKey) store().getKey(slotAlias, null);
        if (existing != null || !create) return existing;
        KeyGenerator generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, PROVIDER);
        generator.init(new KeyGenParameterSpec.Builder(slotAlias,
                KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256).build());
        return generator.generateKey();
    }

    private void saveSlot(AtomicFile slotFile, String slotAlias, byte[] grant, long expirySeconds) throws Exception {
        if (expirySeconds <= System.currentTimeMillis() / 1000L + 60) throw new IOException();
        Cipher cipher = Cipher.getInstance(CIPHER);
        cipher.init(Cipher.ENCRYPT_MODE, key(slotAlias, true));
        cipher.updateAAD(slotAlias.getBytes(StandardCharsets.US_ASCII));
        byte[] iv = cipher.getIV();
        if (iv.length != IV) throw new IOException();
        byte[] plain = ByteBuffer.allocate(8 + grant.length).putLong(expirySeconds).put(grant).array();
        byte[] sealed;
        try {
            sealed = cipher.doFinal(plain);
        } finally {
            Arrays.fill(plain, (byte) 0);
        }
        FileOutputStream out = slotFile.startWrite();
        try {
            out.write(iv);
            out.write(sealed);
            slotFile.finishWrite(out);
        } catch (IOException e) {
            slotFile.failWrite(out);
            throw e;
        }
    }

    private byte[] loadSlot(AtomicFile slotFile, String slotAlias, int minGrant, int maxGrant) throws Exception {
        if (!slotFile.getBaseFile().exists()) return null;
        long size = slotFile.getBaseFile().length();
        if (size < IV + TAG + 8 + minGrant || size > IV + TAG + 8 + maxGrant) throw new IOException();
        byte[] sealed = slotFile.readFully();
        Cipher cipher = Cipher.getInstance(CIPHER);
        cipher.init(Cipher.DECRYPT_MODE, key(slotAlias, false), new GCMParameterSpec(TAG * 8, sealed, 0, IV));
        cipher.updateAAD(slotAlias.getBytes(StandardCharsets.US_ASCII));
        byte[] plain = cipher.doFinal(sealed, IV, sealed.length - IV);
        try {
            if (ByteBuffer.wrap(plain).getLong() <= System.currentTimeMillis() / 1000L + 60) {
                forgetSlot(slotFile, slotAlias);
                return null;
            }
            return Arrays.copyOfRange(plain, 8, plain.length);
        } finally {
            Arrays.fill(plain, (byte) 0);
        }
    }

    private void forgetSlot(AtomicFile slotFile, String slotAlias) throws Exception {
        slotFile.delete();
        KeyStore ks = store();
        if (ks.containsAlias(slotAlias)) ks.deleteEntry(slotAlias);
        if (slotFile.getBaseFile().exists()) throw new IOException();
    }

    void save(byte[] grant, long expirySeconds) throws Exception {
        saveSlot(file, alias, grant, expirySeconds);
    }

    byte[] load() throws Exception {
        return loadSlot(file, alias, MIN_GRANT, MAX_GRANT);
    }

    void forget() throws Exception {
        forgetSlot(file, alias);
    }

    // Dedicated encrypted slot for CEF-free Xbox Live / MSA OAuth token persistence.
    void saveXboxGrant(byte[] grant, long expirySeconds) throws Exception {
        if (grant == null || grant.length < 16 || grant.length > 16384) throw new IOException();
        saveSlot(xboxFile, xboxAlias, grant, expirySeconds);
    }

    byte[] loadXboxGrant() throws Exception {
        return loadSlot(xboxFile, xboxAlias, 16, 16384);
    }

    void clearXboxGrant() throws Exception {
        forgetSlot(xboxFile, xboxAlias);
    }
}
