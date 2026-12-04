package com.procheck.cloud;

import com.procheck.engine.InterfaceChangeDetector;
import com.procheck.engine.InterfaceChangeDetector.Watch;
import org.springframework.beans.factory.config.YamlMapFactoryBean;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.io.ClassPathResource;

import static com.procheck.cloud.Values.*;

@Configuration(proxyBeanMethods = false)
class InterfaceImpactConfig {
    @Bean
    InterfaceChangeDetector voucherDownloadChangeDetector() {
        var yaml = new YamlMapFactoryBean();
        yaml.setResources(new ClassPathResource("interface-contracts/电子凭证接口契约草案.yml"));
        var document = yaml.getObject();
        if (document == null || number(document, "formatVersion") != 1) {
            throw new IllegalStateException("接口契约格式不受支持");
        }
        var contract = objects(document.get("interfaces")).stream()
                .filter(entry -> "evasp.voucher.download-by-id".equals(entry.get("id")))
                .findFirst().orElseThrow();
        var trigger = objects(contract.get("alertTriggers")).stream()
                .filter(entry -> InterfaceChangeDetector.TRIGGER_TYPE.equals(entry.get("type"))
                        && Boolean.TRUE.equals(entry.get("enabled")))
                .findFirst().orElseThrow();
        var endpoint = object(contract.get("endpoint"));
        var watches = objects(contract.get(required(trigger, "scope"))).stream()
                .map(entry -> new Watch(required(entry, "file"), required(entry, "symbol"),
                        required(entry, "observation"), str(entry, "responseLocation"))).toList();
        return new InterfaceChangeDetector(required(contract, "id"), contract.get("version").toString(),
                required(trigger, "id"), required(endpoint, "method") + " " + required(endpoint, "path"), watches);
    }
}
