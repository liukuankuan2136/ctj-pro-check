package com.procheck.cloud;

import com.procheck.engine.Review.Detector;
import java.util.List;
import java.util.Map;

/** 一次成功加载的接口契约快照；重载时整份替换，读方不会看到半套数据。 */
record InterfaceSnapshot(Map<String, Detector> detectors,
                        Map<String, Map<String, Object>> catalog,
                        List<InterfaceInfo> interfaces,
                        List<ScriptInfo> scripts,
                        List<String> warnings,
                        String revision) {
    static InterfaceSnapshot empty() {
        return new InterfaceSnapshot(Map.of(), Map.of(), List.of(), List.of(), List.of(), "");
    }

    record InterfaceInfo(String interfaceId, String version, String productId, String productName,
                         String detectorId, String detectorVersion, String sourceFile,
                         List<String> catalogRules) { }

    /**
     * 契约声明的脚本依赖。当前只检查本地目录；GIT 源预留给脚本迁移后使用。
     * 这里只记录“脚本是什么、影响哪里”，不把脚本变化直接当成运行预警。
     */
    record ScriptInfo(String interfaceId, String interfaceVersion, String watchId, String source,
                      String file, String observation, List<Map<String, Object>> affects,
                      String status, String sha256, long size, String error,
                      Map<String, List<Map<String, String>>> rows) {
        ScriptInfo(String interfaceId, String interfaceVersion, String watchId, String source,
                   String file, String observation, List<Map<String, Object>> affects,
                   String status, String sha256, long size, String error) {
            this(interfaceId, interfaceVersion, watchId, source, file, observation, affects,
                    status, sha256, size, error, Map.of());
        }
    }
}
