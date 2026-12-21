package com.procheck.cloud;

/** 运行结果已落库，可以开始异步生成 AI 解读。 */
record InterfaceAlertsReady(String runId) { }
