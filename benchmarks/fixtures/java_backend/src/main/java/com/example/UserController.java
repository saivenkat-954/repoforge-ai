package com.example;

import java.util.List;

public interface UserRepository {
    List<String> findAll();
}

public class UserController {
    private final UserRepository repository;

    public UserController(UserRepository repository) {
        this.repository = repository;
    }

    // TODO: support cursor pagination
    @GetMapping("/users")
    public List<String> listUsers(int limit) {
        return repository.findAll();
    }
}
