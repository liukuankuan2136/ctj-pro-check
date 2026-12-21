package com.procheck.cloud;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.procheck.engine.Review.Module;
import org.springframework.core.env.Environment;
import org.springframework.core.env.Profiles;
import org.springframework.stereotype.Component;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.security.MessageDigest;
import java.util.*;
import java.util.regex.Pattern;

import static com.procheck.cloud.Values.*;

/** 从演示配置或仓库登记读取身份和成员关系，在仓库范围内校验访问角色。 */
@Component
final class Access {
    static final String DEMO_REPO = "repo-demo";
    static final String DEMO_REMOTE = "https://gitlab.example.test/pro-check/demo-fixture.git";
    record User(String userId, String displayName, String token, Set<String> emails, Map<String, Set<String>> memberships) {
        Set<String> roles(String repo) { return memberships.getOrDefault(repo, Set.of()); }
        Map<String, Object> publicData() { return map("userId", userId, "displayName", displayName); }
    }
    record Repo(String repositoryId, String productName, String repositoryName, Set<String> targetBranches,
                Set<String> aliases, Path git, List<Module> modules, String gitlabInstance, Long gitlabProject, String remoteUrl) {
        Repo {
            if (gitlabInstance != null) gitlabInstance = gitlabInstance.replaceFirst("/+$", "");
        }

        Map<String, Object> publicData() {
            return map("repositoryId", repositoryId, "productName", productName, "repositoryName", repositoryName);
        }
    }

    final boolean demo;
    private final Map<String, Repo> repos = new LinkedHashMap<>();
    private final Map<String, User> users = new LinkedHashMap<>();

    Access(Environment env, ObjectMapper json) {
        demo = env.acceptsProfiles(Profiles.of("demo"));
        if (demo) {
            var mapperStacks = env.getProperty("PROCHECK_DEMO_MYSQL", Boolean.class, false)
                    ? Set.of("MYBATIS_INTERFACE", "MYSQL") : Set.of("MYBATIS_INTERFACE");
            repos.put(DEMO_REPO, new Repo(DEMO_REPO, "Pro Check 演示产品", "demo-fixture", Set.of("main"),
                    Set.of(normalize(DEMO_REMOTE)), Path.of(env.getProperty("PROCHECK_DEMO_REPO", "B/demo/fixture-repo")).toAbsolutePath(),
                    List.of(new Module("app-web", "app-web", Set.of("SPRING_MVC")),
                            new Module("ledger-mybatis", "ledger-mybatis", mapperStacks),
                            new Module("ledger-jdbc", "ledger-jdbc", Set.of("JDBC", "H2")),
                            new Module("shared-util", "shared-util", Set.of("JAVA")),
                            new Module("root", "", Set.of("INFRASTRUCTURE"))), "https://gitlab.example.test", 1L, null));
            addDemo(env.getProperty("PROCHECK_DEMO_ADMIN_TOKEN"), "admin", "演示管理员", "ADMIN");
            addDemo(env.getProperty("PROCHECK_DEMO_DEV_TOKEN"), "dev", "演示开发者", "DEVELOPER");
            addDemo(env.getProperty("PROCHECK_DEMO_PRODUCT_TOKEN"), "product", "演示产品人员", "PRODUCT");
            String secondDeveloper = env.getProperty("PROCHECK_DEMO_SECOND_DEV_TOKEN");
            if (secondDeveloper != null) {
                addDemo(secondDeveloper, "dev-second", "第二位演示开发者", "DEVELOPER");
            }
            String ci = env.getProperty("PROCHECK_DEMO_CI_TOKEN");
            if (ci != null) {
                addDemo(ci, "ci", "演示 CI 证据提交者", "EVIDENCE_CI");
            }
        }
        String configuration = env.getProperty("PROCHECK_REGISTRY");
        if (configuration != null) loadRegistry(configuration, json);
        else if (!demo) throw new IllegalStateException("需要 PROCHECK_REGISTRY 公司仓库与身份适配配置");
        if (users.values().stream().anyMatch(u -> u.token() == null || u.token().isBlank())
                || users.values().stream().map(User::token).distinct().count() != users.size()) {
            throw new IllegalStateException("访问令牌必须非空且彼此不同");
        }
    }

    private record RepoConfig(String repositoryId, String productName, String repositoryName, Set<String> targetBranches,
                              List<String> aliases, String git, List<Module> modules, String gitlabInstance, Long gitlabProject) {}
    private record Registry(List<RepoConfig> repositories, List<User> users, Set<String> demoAdminRepositories) {}

    private void loadRegistry(String configuration, ObjectMapper json) {
        try {
            Registry config = json.readValue(Files.readString(Path.of(configuration)), Registry.class);
            for (RepoConfig entry : config.repositories()) {
                Set<String> aliases = new HashSet<>();
                String remoteUrl = null;
                for (String alias : entry.aliases()) {
                    aliases.add(normalize(alias));
                    if (remoteUrl == null && (alias.startsWith("https://") || alias.startsWith("http://"))) {
                        URI remote = URI.create(alias);
                        if (remote.getUserInfo() == null && remote.getQuery() == null && remote.getFragment() == null) {
                            remoteUrl = alias;
                        }
                    }
                }
                if (entry.modules().stream().map(Module::pathPrefix).distinct().count() != entry.modules().size()
                        || entry.modules().stream().map(Module::moduleKey).distinct().count() != entry.modules().size()) {
                    throw new IllegalArgumentException("仓库模块键或路径重复");
                }
                Repo repo = new Repo(entry.repositoryId(), entry.productName(), entry.repositoryName(),
                        entry.targetBranches(), aliases, Path.of(entry.git()).toAbsolutePath(), entry.modules(),
                        entry.gitlabInstance(), entry.gitlabProject(), remoteUrl);
                if (repos.putIfAbsent(repo.repositoryId(), repo) != null) throw new IllegalArgumentException("仓库 ID 重复");
            }
            for (User user : config.users()) {
                if (users.putIfAbsent(user.userId(), user) != null) throw new IllegalArgumentException("用户 ID 重复");
            }
            if (demo && config.demoAdminRepositories() != null) {
                User admin = users.get("demo-admin");
                var memberships = new HashMap<>(admin.memberships());
                for (String id : config.demoAdminRepositories()) {
                    repo(id);
                    memberships.put(id, Set.of("ADMIN"));
                }
                users.put(admin.userId(), new User(admin.userId(), admin.displayName(), admin.token(), admin.emails(), memberships));
            }
            if (repos.isEmpty() || users.isEmpty()) throw new IllegalArgumentException("配置需要仓库与用户");
        } catch (Exception e) {
            throw new IllegalStateException("PROCHECK_REGISTRY 配置无效", e);
        }
    }

    private void addDemo(String token, String name, String display, String role) {
        String id = "demo-" + name;
        users.put(id, new User(id, display, token,
                Set.of(id + "@example.test"), Map.of(DEMO_REPO, Set.of(role))));
    }

    User authenticate(String header) {
        if (header == null || !header.startsWith("Bearer ")) throw Problem.auth();
        String token = header.substring(7);
        return users.values().stream().filter(u -> equalSecret(u.token(), token)).findFirst().orElseThrow(Problem::auth);
    }

    static boolean equalSecret(String expected, String provided) {
        return expected != null && provided != null && MessageDigest.isEqual(
                expected.getBytes(StandardCharsets.UTF_8), provided.getBytes(StandardCharsets.UTF_8));
    }

    Repo repo(String id) {
        Repo result = repos.get(id);
        if (result == null) throw Problem.missing();
        return result;
    }

    Repo require(User user, String id, String... roles) {
        Repo repo = repo(id);
        Set<String> current = user.roles(id);
        if (current.isEmpty() || roles.length > 0 && Arrays.stream(roles).noneMatch(current::contains)) throw Problem.forbidden();
        return repo;
    }

    boolean reviewer(User user, String repo) { return user.roles(repo).stream().anyMatch(Set.of("ADMIN", "REVIEWER")::contains); }
    List<Repo> repos(User user) { return repos.values().stream().filter(r -> !user.roles(r.repositoryId()).isEmpty()).toList(); }
    List<User> members(String repo, String role) { return users.values().stream().filter(u -> u.roles(repo).contains(role)).toList(); }
    Repo gitlab(String instance, long project) {
        return repos.values().stream().filter(r -> Objects.equals(r.gitlabInstance(), instance)
                && Objects.equals(r.gitlabProject(), project)).findFirst().orElseThrow(Problem::missing);
    }

    Repo resolve(User user, String remote) {
        String key = normalize(remote);
        return repos(user).stream().filter(r -> r.aliases().contains(key)).findFirst().orElseThrow(Problem::missing);
    }

    private static final Pattern SCP = Pattern.compile("(?:[^@/:]+@)?([^/:]+):([^/].*)");
    static String normalize(String remote) {
        try {
            String value = remote.strip();
            if (!value.contains("://")) {
                var match = SCP.matcher(value);
                if (!match.matches()) throw Problem.bad("无效 Git remote");
                value = "ssh://" + match.group(1) + "/" + match.group(2);
            }
            URI uri = URI.create(value);
            if (uri.getHost() == null || !Set.of("http", "https", "ssh", "git").contains(uri.getScheme())) throw Problem.bad("无效 Git remote");
            int port = uri.getPort();
            boolean defaultPort = port < 0 || port == 443 && uri.getScheme().equals("https")
                    || port == 22 && uri.getScheme().equals("ssh") || port == 80 && uri.getScheme().equals("http");
            String path = uri.getPath().replaceFirst("/+$", "").replaceFirst("\\.git$", "");
            return uri.getHost().toLowerCase(Locale.ROOT) + (defaultPort ? "" : ":" + port) + path;
        } catch (IllegalArgumentException e) {
            throw Problem.bad("无效 Git remote");
        }
    }
}
