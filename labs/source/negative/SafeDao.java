package com.example.demo;

import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;

/** Negative sample: parameterized query, no concatenation, no readObject. */
public class SafeDao {

    private final Connection connection;

    public SafeDao(Connection connection) {
        this.connection = connection;
    }

    public String findEmail(String name) throws Exception {
        String sql = "SELECT id, email FROM users WHERE name = ?";
        PreparedStatement statement = connection.prepareStatement(sql);
        statement.setString(1, name);
        try (ResultSet rs = statement.executeQuery()) {
            return rs.next() ? rs.getString("email") : "";
        }
    }
}
