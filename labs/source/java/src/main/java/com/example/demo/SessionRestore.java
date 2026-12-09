package com.example.demo;

import java.io.ByteArrayInputStream;
import java.io.ObjectInputStream;
import java.util.Base64;

/** Deliberately vulnerable fixture: Java native readObject on user input. */
public class SessionRestore {

    public Object restore(String payload) throws Exception {
        byte[] raw = Base64.getDecoder().decode(payload);
        ObjectInputStream stream = new ObjectInputStream(new ByteArrayInputStream(raw));
        return stream.readObject();
    }
}
