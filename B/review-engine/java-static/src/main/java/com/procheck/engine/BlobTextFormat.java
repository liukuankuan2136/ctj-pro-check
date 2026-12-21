package com.procheck.engine;

import com.procheck.engine.Review.Detector;
import com.procheck.engine.Review.Evidence;
import com.procheck.engine.Review.Hit;
import com.procheck.engine.Review.Input;
import com.procheck.engine.Review.Output;
import com.procheck.engine.Review.Result;
import java.nio.ByteBuffer;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/** 在 Git 原始对象中识别非法 UTF-8 和非 Unix 换行，不经过工作区规范化。 */
final class BlobTextFormat implements Detector {
    @Override public String id() { return "repo.blob-text-format"; }

    @Override public Result scan(Input input) {
        var out = new Output();
        for (String path : input.paths()) {
            if (!path.toLowerCase(Locale.ROOT).endsWith(".java")) {
                continue;
            }
            try {
                var baseline = analyze(input, input.git().base(), input.previousPath(path));
                var latest = analyze(input, input.git().head(), path);
                if (latest.unavailable || baseline.unavailable) {
                    out.raw.addAll(latest.hits);
                    out.mark(path, "NOT_COVERED", "快照来源缺少原始文件字节");
                    continue;
                }
                out.compare(path, baseline.hits, latest.hits);
                if (baseline.nonLf > 0 && latest.nonLf > baseline.nonLf) {
                    latest.hits.stream().filter(hit -> hit.key().equals("non-lf")).forEach(out.added::add);
                }
            } catch (IllegalArgumentException e) {
                out.mark(path, "ERROR", e.getMessage());
            }
        }
        return out.result();
    }

    private record Analysis(boolean unavailable, List<Hit> hits, int nonLf) {}

    private static Analysis analyze(Input input, String revision, String path) {
        var bytes = input.git().readBytes(revision, path);
        if (bytes.isEmpty()) {
            return new Analysis(input.git().paths(revision).contains(path), List.of(), 0);
        }
        byte[] source = bytes.get();
        var hits = new ArrayList<Hit>();
        var buffer = ByteBuffer.wrap(source);
        String text = null;
        try {
            text = StandardCharsets.UTF_8.newDecoder().decode(buffer).toString();
        } catch (CharacterCodingException e) {
            int line = byteLine(source, buffer.position());
            hits.add(hit("non-utf8", "Git 文件的原始字节包含非法 UTF-8",
                    "提交中的原始文件无法以 UTF-8 解码。", revision, path, source, null, line,
                    Map.of("firstInvalidByteOffset", buffer.position())));
        }
        int firstNonLf = -1;
        int crlf = 0;
        int bareCr = 0;
        for (int offset = 0; offset < source.length; offset++) {
            if (source[offset] == '\r') {
                if (firstNonLf < 0) {
                    firstNonLf = offset;
                }
                if (offset + 1 < source.length && source[offset + 1] == '\n') {
                    crlf++;
                } else {
                    bareCr++;
                }
            }
        }
        if (firstNonLf >= 0) {
            hits.add(hit("non-lf", "Git 文件包含非 LF 换行",
                    "提交中的原始文件有 " + crlf + " 处 CRLF 和 " + bareCr + " 处独立 CR。",
                    revision, path, source, text, byteLine(source, firstNonLf),
                    Map.of("crlfCount", crlf, "bareCrCount", bareCr)));
        }
        return new Analysis(false, List.copyOf(hits), crlf + bareCr);
    }

    private static int byteLine(byte[] source, int before) {
        int line = 1;
        for (int offset = 0; offset < before; offset++) {
            if (source[offset] == '\n' || source[offset] == '\r'
                    && (offset + 1 == source.length || source[offset + 1] != '\n')) {
                line++;
            }
        }
        return line;
    }

    private static Hit hit(String key, String title, String reason, String revision, String path, byte[] source,
                           String decoded, int line, Map<String, Object> measurements) {
        String digest;
        try {
            digest = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(source));
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
        var details = new LinkedHashMap<>(measurements);
        details.put("rawByteSha256", digest);
        var location = decoded == null ? new Evidence(revision, path, line, line, null, digest, null, null)
                : Review.evidence(revision, path, decoded, line, line, null);
        return new Hit(key, title, reason, "按 UTF-8 和 LF 保存源文件并复查实际提交。",
                List.of(location), List.of(location), null, null, details);
    }
}
