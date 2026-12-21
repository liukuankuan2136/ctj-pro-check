package com.procheck.engine;

import com.procheck.engine.Review.Input;

import javax.tools.ForwardingJavaFileManager;
import javax.tools.JavaFileObject;
import javax.tools.SimpleJavaFileObject;
import javax.tools.StandardJavaFileManager;
import javax.tools.StandardLocation;
import java.io.IOException;
import java.net.URI;
import java.net.URISyntaxException;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/** Supplies compiler symbols from the same module and revision as the primary Java file. */
final class SnapshotJavaFiles extends ForwardingJavaFileManager<StandardJavaFileManager> {
    private static final String JAVA_EXTENSION = ".java";
    private static final int MAX_CONTEXT_FILES = 128;
    private final Input input;
    private final String revision;
    private final String primaryPath;
    private final List<String> paths;
    private final Map<String, File> context = new HashMap<>();
    private String primaryRoot;

    SnapshotJavaFiles(StandardJavaFileManager manager, Input input, String revision, String primaryPath) {
        super(manager);
        this.input = input;
        this.revision = revision;
        this.primaryPath = primaryPath;
        paths = input.git().paths(revision).stream().filter(input::owns)
                .filter(path -> path.endsWith(JAVA_EXTENSION)).toList();
    }

    void setPrimaryPackage(String packageName) {
        String directory = packageName.isEmpty() ? "" : packageName.replace('.', '/') + "/";
        String suffix = directory + fileName(primaryPath);
        if (primaryPath.equals(suffix) || primaryPath.endsWith("/" + suffix)) {
            primaryRoot = primaryPath.substring(0, primaryPath.length() - suffix.length());
        }
    }

    @Override
    public boolean hasLocation(Location location) {
        return location == StandardLocation.SOURCE_PATH || super.hasLocation(location);
    }

    @Override
    public boolean contains(Location location, javax.tools.FileObject file) throws IOException {
        if (location == StandardLocation.SOURCE_PATH && file instanceof File) {
            return true;
        }
        return super.contains(location, file);
    }

    @Override
    public Iterable<JavaFileObject> list(Location location, String packageName, Set<JavaFileObject.Kind> kinds,
                                         boolean recurse) throws IOException {
        if (location != StandardLocation.SOURCE_PATH) {
            return super.list(location, packageName, kinds, recurse);
        }
        if (!kinds.contains(JavaFileObject.Kind.SOURCE) || recurse) {
            return List.of();
        }
        String packagePath = packageName.replace('.', '/');
        Map<String, List<String>> candidates = new HashMap<>();
        for (String path : paths) {
            if (!path.equals(primaryPath) && matchesPackage(path, packagePath)) {
                candidates.computeIfAbsent(fileName(path), ignored -> new ArrayList<>()).add(path);
            }
        }
        List<JavaFileObject> files = new ArrayList<>();
        for (String name : candidates.keySet().stream().sorted().toList()) {
            List<String> matches = candidates.get(name);
            String preferred = preferredPath(packagePath, name, matches);
            if (preferred == null) {
                continue;
            }
            File cached = context.get(preferred);
            if (cached != null) {
                files.add(cached);
            } else if (context.size() < MAX_CONTEXT_FILES) {
                String binaryName = (packageName.isEmpty() ? "" : packageName + ".")
                        + name.substring(0, name.length() - JAVA_EXTENSION.length());
                input.git().read(revision, preferred).ifPresent(source -> {
                    File file = new File(preferred, Review.normalize(source), binaryName);
                    context.put(preferred, file);
                    files.add(file);
                });
            }
        }
        return files;
    }

    @Override
    public String inferBinaryName(Location location, JavaFileObject file) {
        return file instanceof File source ? source.binaryName : super.inferBinaryName(location, file);
    }

    @Override
    public boolean isSameFile(javax.tools.FileObject first, javax.tools.FileObject second) {
        if (first instanceof File || second instanceof File) {
            return first.toUri().equals(second.toUri());
        }
        return super.isSameFile(first, second);
    }

    private String preferredPath(String packagePath, String name, List<String> matches) {
        if (primaryRoot != null) {
            String candidate = primaryRoot + (packagePath.isEmpty() ? "" : packagePath + "/") + name;
            if (matches.contains(candidate)) {
                return candidate;
            }
        }
        return matches.size() == 1 ? matches.get(0) : null;
    }

    private boolean matchesPackage(String path, String packagePath) {
        int delimiter = path.lastIndexOf('/');
        String directory = delimiter < 0 ? "" : path.substring(0, delimiter + 1);
        if (packagePath.isEmpty()) {
            return primaryRoot != null && directory.equals(primaryRoot);
        }
        return directory.equals(packagePath + "/") || directory.endsWith("/" + packagePath + "/");
    }

    private static String fileName(String path) {
        return path.substring(path.lastIndexOf('/') + 1);
    }

    static final class File extends SimpleJavaFileObject {
        private final String text;
        private final String binaryName;

        File(String path, String text, String binaryName) {
            super(uri(path), Kind.SOURCE);
            this.text = text;
            this.binaryName = binaryName;
        }

        @Override
        public CharSequence getCharContent(boolean ignoreEncodingErrors) {
            return text;
        }

        private static URI uri(String path) {
            try {
                return new URI("snapshot", "", "/" + path, null);
            } catch (URISyntaxException e) {
                throw new IllegalArgumentException("Java 路径无法作为源码标识", e);
            }
        }
    }
}
