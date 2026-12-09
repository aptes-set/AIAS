package com.example.demo;

import javax.servlet.http.HttpServletRequest;
import java.sql.Statement;

/** Deliberately vulnerable fixture: SQL injection via string concatenation. */
public class UserController {

    private final Statement statement;

    public UserController(Statement statement) {
        this.statement = statement;
    }

    public String findUser(HttpServletRequest request) throws Exception {
        String name = request.getParameter("name");
        String sql = "SELECT id, email FROM users WHERE name = '" + name + "'";
        return statement.executeQuery(sql).toString();
    }
}
