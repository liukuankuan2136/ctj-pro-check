package com.procheck.graph;

import com.adrninistrator.jacg.util.JACGClassMethodUtil;
import com.adrninistrator.javacg2.conf.JavaCG2ConfigureWrapper;
import com.adrninistrator.javacg2.entry.JavaCG2Entry;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;

import static com.adrninistrator.javacg2.conf.enums.JavaCG2ConfigKeyEnum.*;
import static com.adrninistrator.javacg2.conf.enums.JavaCG2OtherConfigFileUseListEnum.OCFULE_JAR_DIR;
import static com.adrninistrator.javacg2.common.enums.JavaCG2OutPutFileTypeEnum.*;

/** One artifact per process. Never load application classes or execute application builds. */
public final class Extract {
    public static void main(String[] args) throws IOException {
        Path jar = Path.of(args[0]).toRealPath();
        Path dir = Files.createDirectory(Path.of(args[1]).toAbsolutePath());
        var config = new JavaCG2ConfigureWrapper(true);
        config.setOtherConfigList(OCFULE_JAR_DIR, List.of(jar.toString()));
        config.setMainConfig(CKE_OUTPUT_ROOT_PATH, dir.toString());
        config.setMainConfig(CKE_CONTINUE_WHEN_ERROR, "false");
        config.setMainConfig(CKE_PARSE_METHOD_CALL_TYPE_VALUE, "true");
        config.setMainConfig(CKE_FIRST_PARSE_INIT_METHOD_TYPE, "true");
        var analyzer = new JavaCG2Entry(config);
        if (!analyzer.run()) throw new IOException("JavaCG2 analysis failed");
        var result = analyzer.getJavaCG2InputAndOutput().getJavaCG2OutputInfo();
        if (Files.size(Path.of(result.getMainFilePath(OPFTE_DUP_CLASS_INFO))) > 0)
            throw new IOException("ambiguous duplicate classes");

        // The 4.2.0 file format is confined here. Preserve the argument list for overloaded methods.
        try (var rows = Files.newBufferedReader(Path.of(result.getMainFilePath(OPFTE_METHOD_INFO)));
             var out = Files.newBufferedWriter(dir.resolve("methods.tsv"))) {
            for (String line; (line = rows.readLine()) != null;) {
                String[] f = line.split("\t", -1);
                if (f.length != 8) throw new IOException("unknown method format");
                out.write(String.join("\t", f[0], JACGClassMethodUtil.getClassMethodNameFromFull(f[0]),
                        f[1], f[2], f[3], f[5], f[6]));
                out.newLine();
            }
        }
        try (var rows = Files.newBufferedReader(Path.of(result.getMainFilePath(OPFTE_METHOD_CALL)));
             var out = Files.newBufferedWriter(dir.resolve("edges.tsv"))) {
            for (String line; (line = rows.readLine()) != null;) {
                String[] f = line.split("\t", -1);
                if (f.length != 13 || !f[3].startsWith("(") || f[3].indexOf(')') < 2)
                    throw new IOException("unknown call format");
                if ("0".equals(f[1])) continue;
                out.write(f[2] + "\t" + f[3].substring(f[3].indexOf(')') + 1));
                out.newLine();
            }
        }
    }
}
