package example;

import java.io.File;
import java.nio.file.Path;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;

import org.apache.maven.model.Dependency;
import org.apache.maven.model.Parent;
import org.apache.maven.model.Repository;
import org.apache.maven.model.building.DefaultModelBuilderFactory;
import org.apache.maven.model.building.DefaultModelBuildingRequest;
import org.apache.maven.model.building.FileModelSource;
import org.apache.maven.model.building.ModelSource;
import org.apache.maven.model.resolution.ModelResolver;
import org.apache.maven.model.resolution.UnresolvableModelException;

/** 只在合成仓库中读取 Maven 构建出的有效模型，外部模型由演示材料离线提供。 */
class MavenEffectiveModelProbe {
    private record FixtureModels(Path directory) implements ModelResolver {
        @Override public ModelSource resolveModel(String group, String artifact, String version)
                throws UnresolvableModelException {
            File file = directory.resolve(artifact + "-" + version + ".xml").toFile();
            if (!group.equals("fixture.external") || !file.isFile()) {
                throw new UnresolvableModelException("隔离样例未提供模型", group, artifact, version);
            }
            return new FileModelSource(file);
        }

        @Override public ModelSource resolveModel(Parent parent) throws UnresolvableModelException {
            return resolveModel(parent.getGroupId(), parent.getArtifactId(), parent.getVersion());
        }

        @Override public ModelSource resolveModel(Dependency dependency) throws UnresolvableModelException {
            return resolveModel(dependency.getGroupId(), dependency.getArtifactId(), dependency.getVersion());
        }

        @Override public void addRepository(Repository repository) {}
        @Override public void addRepository(Repository repository, boolean replace) {}
        @Override public ModelResolver newCopy() { return this; }
    }

    public static void main(String[] args) throws Exception {
        Path root = Path.of(args[0]).toAbsolutePath();
        var active = args[1].isEmpty() ? List.<String>of() : List.of(args[1].split(","));
        read(root, root.resolve("pom.xml"), active, new LinkedHashSet<>());
    }

    private static void read(Path root, Path pom, List<String> active, Set<Path> visited) throws Exception {
        pom = pom.toRealPath();
        if (!pom.startsWith(root) || !visited.add(pom)) {
            throw new IllegalStateException("排除无效的合成 reactor 路径 " + pom);
        }
        var request = new DefaultModelBuildingRequest();
        request.setPomFile(pom.toFile());
        request.setActiveProfileIds(active);
        request.setModelResolver(new FixtureModels(root.resolve("fixture-models")));
        var result = new DefaultModelBuilderFactory().newInstance().build(request);
        var model = result.getEffectiveModel();
        String path = root.relativize(pom).toString().replace('\\', '/');
        var profiles = result.getModelIds().stream().flatMap(id -> result.getActivePomProfiles(id).stream())
                .map(profile -> profile.getId()).distinct().sorted().toList();
        System.out.println("MODULE|" + path + "|" + String.join(",", profiles));
        for (var dependency : model.getDependencies()) {
            System.out.println(String.join("|", "DEPENDENCY", path, dependency.getGroupId() + ":" + dependency.getArtifactId(),
                    dependency.getVersion(), dependency.getType(), dependency.getClassifier() == null ? "" : dependency.getClassifier()));
        }
        for (var child : model.getModules()) {
            Path target = pom.getParent().resolve(child);
            read(root, child.endsWith("pom.xml") ? target : target.resolve("pom.xml"), active, visited);
        }
    }
}
