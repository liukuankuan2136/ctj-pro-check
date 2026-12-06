package com.procheck.cloud;

import com.procheck.engine.Review.Detector;
import com.procheck.engine.StaticDetectors;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.sql.init.dependency.DependsOnDatabaseInitialization;
import org.springframework.context.annotation.Bean;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.scheduling.concurrent.ThreadPoolTaskScheduler;
import java.util.List;

@SpringBootApplication
@EnableScheduling
public class Cloud {
    public static void main(String[] args) { SpringApplication.run(Cloud.class, args); }

    @Bean @DependsOnDatabaseInitialization Rules rules(List<Detector> extensions, List<RuleCatalog> catalogs,
                                                        Datastore store, Access access) {
        var detectors = new java.util.ArrayList<>(StaticDetectors.all());
        detectors.addAll(extensions);
        var rules = new Rules(detectors, store, access);
        catalogs.forEach(catalog -> rules.addCatalog(catalog.resource()));
        return rules;
    }

    /** 接口契约重载不应拖慢运行队列等其它定时任务。 */
    @Bean ThreadPoolTaskScheduler taskScheduler() {
        var scheduler = new ThreadPoolTaskScheduler();
        scheduler.setPoolSize(2);
        scheduler.setThreadNamePrefix("procheck-scheduler-");
        return scheduler;
    }
}
