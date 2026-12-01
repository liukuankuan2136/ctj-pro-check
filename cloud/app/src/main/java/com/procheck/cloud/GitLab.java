package com.procheck.cloud;

import com.procheck.cloud.Access.Repo;
import org.springframework.core.env.Environment;
import org.springframework.stereotype.Component;
import java.net.URI;
import java.net.http.*;
import java.time.Duration;
import java.util.*;
import static com.procheck.cloud.Values.*;

@Component
final class GitLab {
    private final Datastore db;
    private final Access access;
    private final Runs runs;
    private final String webhookToken;
    private final String apiToken;
    private final String instance;
    private final HttpClient http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(4)).build();

    GitLab(Datastore db, Access access, Runs runs, Environment env) {
        this.db = db;
        this.access = access;
        this.runs = runs;
        webhookToken = env.getProperty("PROCHECK_GITLAB_WEBHOOK_TOKEN");
        apiToken = env.getProperty("PROCHECK_GITLAB_API_TOKEN");
        instance = env.getProperty("PROCHECK_GITLAB_INSTANCE", access.demo ? "https://gitlab.example.test" : "").replaceFirst("/+$", "");
        if (!instance.isEmpty()) {
            URI uri = URI.create(instance);
            if (!"https".equals(uri.getScheme()) || uri.getHost() == null || uri.getUserInfo() != null
                    || uri.getQuery() != null || uri.getFragment() != null) throw new IllegalStateException("GitLab 实例配置必须是可信 HTTPS URL");
        }
    }

    synchronized Map<String, Object> accept(String token, String event, Map<String, Object> body) {
        if (!Access.equalSecret(webhookToken, token) || webhookToken.isBlank()) throw Problem.auth();
        if (!"Merge Request Hook".equals(event) || !"merge_request".equals(body.get("object_kind"))) {
            return map("status", "IGNORED");
        }
        var project = object(body.get("project"));
        var attributes = object(body.get("object_attributes"));
        long projectId = number(project, "id");
        long iid = number(attributes, "iid");
        if (iid <= 0 || projectId <= 0) throw Problem.bad("GitLab 项目和 MR 编号必须为正数");
        Repo repo = access.gitlab(instance, projectId);
        if (access.demo) {
            if (iid != 1) throw Problem.missing();
            // The controlled webhook resolves the actual configured Git refs, independently of the event body.
            return runs.enqueueDemo(repo, false);
        }
        return refresh(repo, iid, false);
    }

    synchronized Map<String, Object> refresh(Repo repo, long iid, boolean retry) {
        if (access.demo) {
            if (!Access.DEMO_REPO.equals(repo.repositoryId()) || iid != 1) throw Problem.missing();
            return runs.enqueueDemo(repo, retry);
        }
        if (!instance.equals(repo.gitlabInstance()) || apiToken == null || apiToken.isBlank()) throw Problem.bad("该仓库缺少 GitLab API 配置");
        for (int attempt = 0; attempt < 3; attempt++) {
            var mr = fetch(repo, iid);
            if (number(mr, "iid") != iid || number(mr, "target_project_id") != repo.gitlabProject()) {
                throw Problem.bad("上游 MR 不属于已登记目标项目");
            }
            String target = required(mr, "target_branch");
            String source = required(mr, "source_branch");
            boolean active = "opened".equals(mr.get("state"));
            Map<String, Object> refs = mr.get("diff_refs") instanceof Map<?, ?> ? object(mr.get("diff_refs")) : Map.of();
            String base = str(refs, "base_sha");
            String head = str(refs, "head_sha");
            if (!active || base != null && head != null) {
                String assignee = mr.get("assignee") instanceof Map<?, ?> ? str(object(mr.get("assignee")), "username") : null;
                return runs.enqueue(repo, new Runs.Revision(iid, base, head, source, target,
                        safeUrl(str(mr, "web_url")), number(mr, "source_project_id"), number(mr, "target_project_id"), assignee, active), retry);
            }
            try { Thread.sleep(300L * (attempt + 1)); }
            catch (InterruptedException e) { Thread.currentThread().interrupt(); throw Problem.bad("GitLab MR 刷新中断"); }
        }
        throw new Problem(org.springframework.http.HttpStatus.SERVICE_UNAVAILABLE, "SNAPSHOT_UNAVAILABLE", "GitLab diff_refs 尚未生成", null);
    }

    private String safeUrl(String value) {
        return value != null && value.startsWith(instance + "/") ? value : null;
    }

    private Map<String, Object> fetch(Repo repo, long iid) {
        var request = HttpRequest.newBuilder(URI.create(instance + "/api/v4/projects/" + repo.gitlabProject() + "/merge_requests/" + iid))
                .header("PRIVATE-TOKEN", apiToken).timeout(Duration.ofSeconds(6)).GET().build();
        try {
            var response = http.send(request, HttpResponse.BodyHandlers.ofString());
            if (response.statusCode() == 404) throw Problem.missing();
            if (response.statusCode() != 200) throw upstream();
            return db.parse(response.body());
        } catch (java.io.IOException | IllegalStateException e) { throw upstream(); }
        catch (InterruptedException e) { Thread.currentThread().interrupt(); throw upstream(); }
    }

    private Problem upstream() {
        return new Problem(org.springframework.http.HttpStatus.BAD_GATEWAY, "GITLAB_UNAVAILABLE", "无法读取 GitLab MR 元数据", null);
    }
}
