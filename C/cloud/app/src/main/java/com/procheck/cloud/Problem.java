package com.procheck.cloud;

import org.springframework.http.HttpStatus;

final class Problem extends RuntimeException {
    final HttpStatus status;
    final String code;
    final Object details;

    Problem(HttpStatus status, String code, String message, Object details) {
        super(message);
        this.status = status;
        this.code = code;
        this.details = details;
    }
    static Problem bad(String message) { return bad(message, null); }
    static Problem bad(String message, Object details) {
        return new Problem(HttpStatus.BAD_REQUEST, "INVALID_ARGUMENT", message, details);
    }
    static Problem auth() { return new Problem(HttpStatus.UNAUTHORIZED, "AUTH_REQUIRED", "需要有效的访问凭据", null); }
    static Problem forbidden() { return new Problem(HttpStatus.FORBIDDEN, "FORBIDDEN", "没有该操作的权限", null); }
    static Problem missing() { return new Problem(HttpStatus.NOT_FOUND, "NOT_FOUND", "找不到请求对象", null); }
    static Problem conflict() { return new Problem(HttpStatus.CONFLICT, "VERSION_CONFLICT", "对象已更新，请刷新后重试", null); }
    static Problem changed() { return new Problem(HttpStatus.CONFLICT, "SYNC_CHANGED", "分页结果已变化，请重新同步", null); }
    static Problem sync(String message) { return new Problem(HttpStatus.BAD_GATEWAY, "GIT_SYNC_FAILED", message, null); }
}
