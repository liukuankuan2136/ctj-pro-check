package com.procheck.cloud;

import com.procheck.engine.Review.Detector;
import java.util.List;
import java.util.Map;

/** 一次成功加载的接口契约快照；重载时整份替换，读方不会看到半套数据。 */
record InterfaceSnapshot(Map<String, Detector> detectors,
                        Map<String, Map<String, Object>> catalog,
                        List<InterfaceInfo> interfaces,
                        List<String> warnings,
                        String revision) {
    static InterfaceSnapshot empty() {
        return new InterfaceSnapshot(Map.of(), Map.of(), List.of(), List.of(), "");
    }

    record InterfaceInfo(String interfaceId, String version, String productId, String productName,
                         String detectorId, String detectorVersion, String sourceFile,
                         List<String> catalogRules) { }
}
