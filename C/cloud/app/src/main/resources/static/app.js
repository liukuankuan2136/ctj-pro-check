"use strict";
const $ = id => document.getElementById(id);
const state = {token: "", userId: "", repositories: [], view: "rules", sequence: 0, demo: false};
let aiPoll = null;
let aiPollRun = null;
function clearAiPoll() {
  if (aiPoll) clearInterval(aiPoll);
  aiPoll = null;
  aiPollRun = null;
}
const statusText = {
  NOT_TRIGGERED:"未触发", NOT_COVERED:"未覆盖", PASS:"通过", HIT:"命中", ERROR:"执行错误",
  QUEUED:"排队中", RUNNING:"执行中", COMPLETE:"已完成", PARTIAL:"部分覆盖", FAILED:"失败", SUPERSEDED:"已替代",
  HISTORICAL:"历史", PENDING:"待指派", ASSIGNED:"已指派", NEEDS_VERIFICATION:"待验证", OPEN:"待处理",
  AWAITING_RESCAN:"待复扫", RESOLVED:"已解决", DISMISSED:"已驳回", DEVELOPER:"开发", PRODUCT:"产品",
  APPROVED:"已登记批准", DENIED:"禁用", REVIEW:"需核对", ADDED:"新增", CHANGED:"变更", REMOVED:"退出"
};
const catalogLabels = {
  MANDATORY:"强制", RECOMMENDED:"推荐", REFERENCE:"参考", NAVIGATION:"父条导航",
  AUTOMATED:"可自动检查", PENDING_IMPLEMENTATION:"待实现检测器", PARTIAL_MAPPING:"已有部分映射",
  MANUAL_REVIEW:"需人工评审", TEST_REQUIRED:"需测试证据", ENVIRONMENT_REQUIRED:"需环境证据",
  DETECTOR_UNAVAILABLE:"检测能力缺失", SOURCE:"源码", REVIEW:"评审", TEST:"测试", ENVIRONMENT:"环境",
  APPLICABLE:"适用", NOT_APPLICABLE:"不适用", UNKNOWN:"技术栈未确认", NOT_ENABLED:"未启用",
  EXCEPTED:"例外生效", STACK_UNKNOWN:"技术栈未确认", INVALID_PARAMETERS:"参数无效",
  MISSING_DETECTOR:"缺少检测器", EVIDENCE_REQUIRED:"需要补充证据", READY:"可触发", EVIDENCE_READY:"按证据验证",
  SUMMARY_READY:"汇总分项证据",
  CREATED:"新建待办", EXISTING:"已有待办", REOPENED:"重新打开原待办", NOT_DISPATCHED:"未产生待办"
};
const label = value => statusText[value] ?? value ?? "—";
const catalogLabel = value => catalogLabels[value] ?? label(value);
const actionText = {
  ASSIGN:"指派处理人", REPORT_FALSE_POSITIVE:"反馈误报", REQUEST_RESCAN:"请求重新检查",
  CONFIRM_VERIFIED:"确认已修复", DISMISS:"驳回问题", REJECT_FEEDBACK:"保留待办",
  HEAD_UPDATED:"发现新提交", HIT_RECONFIRMED:"当前提交仍命中", RECHECK_RESOLVED:"复验通过",
  DISCOVERED:"发现新问题", AUTO_ASSIGNED:"自动指派"
};
const policyText = {APPROVED:"允许", DENIED:"拒绝", REVIEW:"需人工核对"};
const changeText = {ADDED:"新增", CHANGED:"变更", REMOVED:"移除"};
const parameterTypes = {
  TEXT:"文本", PACKAGE_PREFIXES:"包前缀列表", PATHS:"路径列表", POLICY_SET:"策略集合",
  LIBRARY_GROUPS:"依赖库分组", DIRECT_DEPENDENCIES_BY_POM:"按 POM 的直接依赖"
};
const stackText = {
  SPRING_MVC:"Spring MVC", SPRING_BOOT:"Spring Boot", MYBATIS_INTERFACE:"MyBatis 接口",
  JDBC:"JDBC", H2:"H2 数据库", JAVA:"Java", INFRASTRUCTURE:"基础设施", UNKNOWN:"技术栈未确认"
};
const stackLabel = value => stackText[value] ?? value;
function shortId(value, length = 8) {
  if (value == null || value === "") return "—";
  const text = String(value);
  return text.length > length + 1 ? "…" + text.slice(-length) : text;
}
function idNode(value) {
  const node = el("code", shortId(value));
  if (value != null && value !== "") node.title = String(value);
  return node;
}
function shortSha(value, length = 8) {
  if (value == null || value === "") return "—";
  const text = String(value);
  return text.length > length + 1 ? text.slice(0, length) + "…" : text;
}
function shaNode(value) {
  const node = el("code", shortSha(value));
  if (value != null && value !== "") node.title = String(value);
  return node;
}
function fileLabel(path, line) {
  if (!path) return "—";
  return String(path).split("/").pop() + (line ? ":" + line : "");
}
function fileNode(path, line) {
  const node = el("span", fileLabel(path,line));
  if (path) node.title = path + (line ? ":" + line : "");
  return node;
}
function timeText(value) {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? String(value) :
    date.toLocaleString("zh-CN", {year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hour12:false});
}
function timeNode(value) {
  const node = el("span", timeText(value));
  if (value) node.title = String(value);
  return node;
}
function labelLine(primary, secondary) {
  const node = el("span");
  node.append(el("span", primary));
  if (secondary) node.append(el("span", " · " + secondary, "secondary"));
  return node;
}
function technical(fields) {
  const entries = Object.entries(fields).filter(([, value]) => value != null && value !== "");
  if (!entries.length) return null;
  const details = el("details");
  details.append(el("summary", "技术详情"), metadata(Object.fromEntries(entries)));
  return details;
}
function appendTechnical(parent, fields) {
  const node = technical(fields);
  if (node) parent.append(node);
}
function commitRange(base, head) {
  const node = el("span");
  node.append(el("span", "基线 "), shaNode(base), el("span", " → 本次 "), shaNode(head));
  return node;
}
function idList(value) {
  const items = Array.isArray(value) ? value : [];
  if (!items.length) return "—";
  const node = el("span", items.map(item => shortId(item, 6)).join("、"));
  node.title = items.join("、");
  return node;
}
function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (className) node.className = className;
  return node;
}
function button(name, action, primary = false) {
  const node = el("button", name, primary ? "primary" : "");
  node.addEventListener("click", () => safely(action));
  return node;
}
function select(values) {
  const node = el("select");
  setOptions(node, values);
  return node;
}
function setOptions(node, values) {
  const selected = node.value;
  const options = values.map(([key, value]) => {
    const option = el("option", value);
    option.value = key;
    return option;
  });
  node.replaceChildren(...options);
  if (options.some(option=>option.value===selected)) node.value=selected;
}
function field(name, node) { const wrapper = el("label", name); wrapper.append(node); return wrapper; }
function section(title, node = $("content")) { const panel = el("div", null, "panel"); panel.append(el("h2", title)); node.append(panel); return panel; }
function proof(title, parent) {
  const details = el("details"), summary = el("summary");
  if (title instanceof Node) summary.append(title); else summary.textContent = title;
  details.append(summary); parent.append(details); return details;
}
function metadata(object) {
  const details = el("dl");
  for (const [key, value] of Object.entries(object)) {
    const item = el("dd");
    if (value instanceof Node) item.append(value);
    else item.textContent = value ?? "—";
    details.append(el("dt", key), item);
  }
  return details;
}
function table(headers, rows) {
  const wrap = el("div", null, "table-scroll"), grid = el("table"), head = el("tr");
  headers.forEach(title => head.append(el("th", title)));
  const heading = el("thead");
  heading.append(head);
  grid.append(heading);
  const body = el("tbody"); grid.append(body);
  for (const row of rows) {
    const tr = el("tr");
    for (const value of row) {
      const td = el("td");
      if (value instanceof Node) td.append(value); else td.textContent = value ?? "—";
      tr.append(td);
    }
    body.append(tr);
  }
  wrap.append(grid); return wrap;
}
async function api(path, method = "GET", body) {
  const response = await fetch("/api/v1" + path, {method, headers:{
    Authorization:"Bearer " + state.token, ...(body ? {"Content-Type":"application/json"} : {})
  }, body:body ? JSON.stringify(body) : undefined});
  const data = await response.json();
  if (!response.ok) throw new Error(data.message || response.statusText);
  return data;
}
async function safely(action) {
  $("notice").textContent = "";
  try { await action(); } catch (error) { $("notice").textContent = error.message; }
}
const repository = () => state.repositories.find(r => r.repositoryId === $("repo").value);
const prefix = () => "/repositories/" + encodeURIComponent(repository().repositoryId);
const branchQuery = () => "?targetBranch=" + encodeURIComponent($("branch").value);
const reviews = () => repository().roles.some(role => ["ADMIN","REVIEWER"].includes(role));
const admin = () => repository().roles.includes("ADMIN");
let runList;
$("login").addEventListener("submit", event => {
  event.preventDefault();
  safely(async () => {
    state.token = $("token").value;
    const who = await api("/me");
    state.userId = who.userId;
    state.repositories = (await api("/repositories")).items;
    $("token").value = "";
    $("identity").textContent = who.displayName;
    $("login").hidden = true;
    $("logout").hidden = false;
    $("workspace").hidden = state.repositories.length === 0;
    if (!state.repositories.length) { $("content").replaceChildren(el("p","当前账号没有可访问的仓库。")); return; }
    setOptions($("repo"),state.repositories.map(r => [r.repositoryId, r.productName + " / " + r.repositoryName]));
    await chooseRepo();
  });
});
$("logout").addEventListener("click", () => location.reload());
$("repo").addEventListener("change", () => safely(chooseRepo));
$("branch").addEventListener("change", () => safely(render));
for (const link of document.querySelectorAll("nav button")) link.addEventListener("click", () => safely(async () => {
  state.view = link.dataset.view; await render();
}));
async function chooseRepo() {
  setOptions($("branch"),repository().targetBranches.map(b => [b,b]));
  if (!reviews() && ["rules","queue"].includes(state.view)) state.view = "mine";
  await render();
}
async function render() {
  clearAiPoll();
  const sequence = ++state.sequence;
  for (const link of document.querySelectorAll("nav button")) {
    link.hidden = link.dataset.view === "queue" && !reviews();
    if (link.dataset.view === state.view) link.setAttribute("aria-current","page"); else link.removeAttribute("aria-current");
  }
  const next = el("div");
  const views = new Map([
    ["rules", renderRules], ["runs", renderRuns], ["gates", window.renderGateReview],
    ["queue", renderFindings], ["mine", renderFindings]
  ]);
  const view = views.get(state.view);
  if (typeof view !== "function") {
    next.append(el("p","该页面的组件未加载，请重新加载管理后台。"),
      button("重新加载", () => location.reload()));
  } else {
    await view(next);
  }
  if (sequence === state.sequence) $("content").replaceChildren(next);
}
function readiness(rule, node) {
  const book = rule.handbook;
  const fields = {"规则版本":"v" + rule.ruleVersion,"检测能力":catalogLabel(rule.capability),
    "触发条件":rule.triggerCondition,"通过条件":rule.passCondition};
  if (book) {
    const source = el("a",`嵩山版 ${book.version} · 原书第 ${book.page} 页`);
    source.href = "/handbooks/songshan-1.7.0/Java开发手册（嵩山版）.pdf#page=" + book.physicalPage;
    source.target = "_blank";
    source.rel = "noopener";
    Object.assign(fields,{"原书来源":source,"章节":book.chapter + " / " + book.section,
      "原级别":catalogLabel(book.level ?? "NAVIGATION"),"主要取证":rule.evidenceKinds.map(catalogLabel).join("、"),
      "适用前提":rule.applicability,"所需材料":rule.evidenceRequirement,"覆盖边界":rule.coverageBoundary,"验证方法":rule.verification});
  }
  if (rule.examples?.length) fields["样例"] = rule.examples.join(" · ");
  node.append(el("p", rule.decision), metadata(fields));
  for (const related of rule.relatedRules ?? []) node.append(el("p", "相关条款 " + related.ruleId + "：" + related.gap));
  if (rule.business) for (const [key, values] of Object.entries(rule.business)) {
    const labels = {scenarios:"业务场景",passCriteria:"通过标准",requiredEvidence:"证据要求",manualVerification:"人工验证条件"};
    node.append(el("p", (labels[key] || key) + "：" + values.join("；")));
  }
  if (rule.moduleReadiness) node.append(table(["模块","适用性","绑定","可触发","接收角色","判定原因"],rule.moduleReadiness.map(r =>
    [r.moduleKey,catalogLabel(r.applicability),r.publishedBinding ? (r.enabled ? "已启用" : "已停用") : "未绑定",
      r.canTrigger ? "是" : "否", label(r.recipientRole), r.reason])));
  appendTechnical(node, {"检测器": rule.detectorId ? rule.detectorId + " @" + rule.detectorVersion : null});
}
async function renderCatalog(panel, addBinding) {
  const form = el("form",null,"toolbar");
  const search = el("input"); search.type="search"; search.placeholder="编号或标题";
  const chapter = select([["","全部章节"]]);
  const group = select([["","全部小节"]]);
  const level = select([["","全部原级别"], ...["MANDATORY","RECOMMENDED","REFERENCE","NAVIGATION"].map(key=>[key,catalogLabel(key)])]);
  const capability = select([["","全部检测能力"], ...["AUTOMATED","PENDING_IMPLEMENTATION","PARTIAL_MAPPING",
    "MANUAL_REVIEW","TEST_REQUIRED","ENVIRONMENT_REQUIRED","DETECTOR_UNAVAILABLE","NAVIGATION"].map(key=>[key,catalogLabel(key)])]);
  const submit = el("button","检索"); submit.type="submit";
  form.append(field("规则检索",search),field("章节",chapter),field("小节",group),field("原级别",level),
    field("检测能力",capability),submit);
  const count = el("p",null,"muted"), results = el("div"), pagination = el("div",null,"toolbar");
  panel.append(form,count,results,pagination);
  let sections = [], pageIndex = 0, cursors = [null], request = 0;
  function fillGroups() {
    setOptions(group,[["","全部小节"],...sections.filter(s=>!chapter.value || String(s.chapterNumber)===chapter.value)
      .map(s=>[s.sectionCode,s.sectionCode+" "+s.section])]);
  }
  async function loadPage(reset) {
    const current = ++request;
    if (reset) {pageIndex=0; cursors=[null];}
    const query = new URLSearchParams(branchQuery().slice(1));
    query.set("limit","20");
    for (const [key,value] of [["q",search.value.trim()],["chapter",chapter.value],["section",group.value],
      ["level",level.value],["capability",capability.value],["cursor",cursors[pageIndex]]]) {
      if (value) query.set(key,value);
    }
    const page = await api(prefix()+"/rule-catalog?"+query);
    if (current!==request) return;
    if (!sections.length) {
      sections = page.sections;
      const chapters = [...new Map(sections.map(s=>[s.chapterNumber,s.chapter]))];
      setOptions(chapter,[["","全部章节"],...chapters]);
      fillGroups();
    }
    count.textContent = `检索到 ${page.total} 条 · 嵩山版共 ${page.handbookCount} 条`;
    results.replaceChildren();
    pagination.replaceChildren();
    if (!page.items.length) results.append(el("p","没有符合筛选条件的条款。"));
    function lookup(ruleId) {
      search.value=ruleId; chapter.value=""; fillGroups(); group.value=""; level.value=""; capability.value="";
      return loadPage(true);
    }
    for (const rule of page.items) {
      const title = labelLine(rule.title ?? rule.ruleId, rule.title ? rule.ruleId : null);
      const extra = [rule.handbook?.level ? catalogLabel(rule.handbook.level) : null, catalogLabel(rule.capability)].filter(Boolean);
      if (extra.length) title.append(el("span", " · " + extra.join(" · "), "secondary"));
      const detail = proof(title,results);
      detail.addEventListener("toggle",()=>{
        if (!detail.open || detail.children.length>1) return;
        readiness(rule,detail);
        const navigation = el("div",null,"toolbar");
        if (rule.handbook?.parentRuleId) {
          navigation.append(button("查看父条 "+rule.handbook.parentRuleId,()=>lookup(rule.handbook.parentRuleId)));
        }
        for (const child of rule.childRuleIds ?? []) navigation.append(button("查看分项 "+child,()=>lookup(child)));
        if (addBinding && rule.capability!=="NAVIGATION") {
          navigation.append(button("加入发布草稿",()=>{
            addBinding(rule);
            $("notice").textContent="已加入当前编辑，请核对范围、启用状态后预览。";
          }));
        }
        if (navigation.children.length) detail.append(navigation);
      });
    }
    if (pageIndex>0) pagination.append(button("上一页",()=>{pageIndex--; return loadPage(false);}));
    if (page.nextCursor) {
      cursors[pageIndex+1]=page.nextCursor;
      pagination.append(button("下一页",()=>{pageIndex++; return loadPage(false);}));
    }
  }
  form.addEventListener("submit",event=>{event.preventDefault(); safely(()=>loadPage(true));});
  chapter.addEventListener("change",()=>{fillGroups(); safely(()=>loadPage(true));});
  for (const control of [group,level,capability]) control.addEventListener("change",()=>safely(()=>loadPage(true)));
  await loadPage(true);
}
async function renderRules(root) {
  root.append(el("h1","产品与规则"));
  const published = await api(prefix() + "/effective-rules" + branchQuery());
  const overview = section("当前发布",root);
  overview.append(metadata({
    "发布版本": published.snapshotId ? idNode(published.snapshotId) : "尚未发布",
    "生效规则": published.effectiveRuleCount + " 条",
    "可执行规则": published.triggerableRuleCount + " 条"}));
  appendTechnical(overview, {"规则快照 ID": published.snapshotId ? idNode(published.snapshotId) : null});
  overview.append(table(["模块","仓库路径","技术栈"],published.modules.map(m=>[m.moduleKey,m.pathPrefix || "/",m.stacks.map(stackLabel).join(" / ")])));
  for (const rule of published.rules) readiness(rule,proof(labelLine(rule.title ?? rule.ruleId, rule.title ? rule.ruleId : null),overview));
  const catalog = section("规则目录",root);
  if (!admin()) {
    await renderCatalog(catalog,null);
    return;
  }
  const draft = await api(prefix() + "/rule-draft" + branchQuery());
  const editor = section("发布草稿",root), rows = el("div"), preview = el("div");
  editor.append(metadata({
    "草稿修订": draft.draftVersion === 0 ? "未保存修改" : "已保存 " + draft.draftVersion + " 次",
    "基于版本": draft.basedOnSnapshotId ? idNode(draft.basedOnSnapshotId) : "尚未发布"}));
  appendTechnical(editor, {"草稿基准快照": draft.basedOnSnapshotId ? idNode(draft.basedOnSnapshotId) : null});
  if (draft.basedOnSnapshotId !== published.snapshotId) {
    editor.append(el("p","草稿基准已变化。保留当前编辑，核对当前发布后可更新基准。"));
    editor.append(button("更新草稿基准", async () => {
      draft.basedOnSnapshotId = published.snapshotId;
      $("notice").textContent = "草稿已选用当前发布作为基准，保存或预览以继续。";
    }));
  }
  function bindingEditor(binding) {
    const definition = draft.catalog.find(r => r.ruleId === binding.ruleId);
    const row = proof(labelLine(definition?.title ?? binding.ruleId, binding.ruleId),rows);
    const module = select([["","整分支"],...published.modules.map(m=>[m.moduleKey,m.moduleKey])]);
    const recipient = select([["DEVELOPER","开发"],["PRODUCT","产品"]]);
    const versions = select(draft.catalog.filter(r => r.ruleId === binding.ruleId).map(r => [r.ruleVersion,"版本 " + r.ruleVersion]));
    module.value = binding.moduleKey ?? ""; recipient.value = binding.recipientRole ?? "DEVELOPER"; versions.value = binding.ruleVersion;
    const enabled = el("input"); enabled.type="checkbox"; enabled.checked=binding.enabled;
    const params = el("textarea"); params.value = JSON.stringify(binding.parameters ?? {}, null, 2);
    const reason = el("input"); reason.placeholder="例外原因（可留空）"; reason.value=binding.exception?.reason ?? "";
    const expiry = el("input"); expiry.placeholder="到期时间，例：2026-12-31T23:59:59+08:00"; expiry.value=binding.exception?.expiresAt ?? "";
    const parameterNote = Object.entries(definition?.parameters ?? {}).map(([name, spec]) => {
      const type = parameterTypes[spec?.type] ?? spec?.type ?? "参数";
      return name + "（" + type + (spec?.required ? "，必填" : "") + "）";
    }).join("；");
    const fields = el("div",null,"row");
    fields.append(field("启用",enabled),field("版本",versions),field("范围",module),field("接收",recipient));
    row.append(fields,field("例外原因",reason),field("到期时间",expiry),
      el("p", parameterNote ? "规则参数：" + parameterNote : "规则参数：该规则没有参数。", "secondary"), params,
      button("移除此绑定", () => row.remove()));
    row.collect = () => ({ruleId:binding.ruleId,ruleVersion:versions.value,moduleKey:module.value || null,enabled:enabled.checked,
      recipientRole:recipient.value,parameters:JSON.parse(params.value),...(reason.value || expiry.value ? {exception:{reason:reason.value,expiresAt:expiry.value}} : {})});
  }
  draft.bindings.forEach(bindingEditor);
  const selectable = draft.catalog.filter(rule=>rule.capability!=="NAVIGATION");
  const available = select(selectable.map((rule,i)=>[i,rule.title + "（" + rule.ruleId + " · v" + rule.ruleVersion + "）"]));
  const releaseRequest = () => ({targetBranch:$("branch").value,basedOnSnapshotId:draft.basedOnSnapshotId,
    bindings:[...rows.children].map(row=>row.collect())});
  const controls = el("div",null,"toolbar");
  controls.append(available,button("添加绑定", () => bindingEditor({...selectable[Number(available.value)],enabled:false})),
    button("保存草稿", async () => {await api(prefix()+"/rule-draft"+branchQuery(),"PUT",{...releaseRequest(),draftVersion:draft.draftVersion}); await render();}),
    button("预览",async () => {
      const response=await api(prefix()+"/rule-releases/preview","POST",releaseRequest());
      preview.replaceChildren(el("h3","发布后预计"));
      for (const conflict of response.conflicts) preview.append(el("p",
        (draft.catalog.find(rule=>rule.ruleId===conflict.ruleId)?.title ?? conflict.ruleId) + "：" + conflict.reason));
      for (const rule of response.rules) readiness(rule,proof(rule.title,preview));
    }),button("发布",async () => {
      const released=await api(prefix()+"/rule-releases","POST",releaseRequest());
      await render(); $("notice").textContent="已发布规则版本 " + shortId(released.snapshotId);
    },true));
  editor.append(rows,controls,preview);
  await renderCatalog(catalog,rule=>bindingEditor({...rule,enabled:false}));
}
async function renderRuns(root) {
  root.append(el("h1","合并请求与运行"));
  const tools=el("div",null,"toolbar");
  const demo = repository().repositoryId === "repo-demo";
  const branchPath = prefix() + "/branch-runs" + branchQuery();
  tools.append(button("业务门禁与复核", async () => { state.view="gates"; await render(); }));
  tools.append(button("刷新",render));
  if (reviews()) {
    const scan = button(demo ? "扫描演示分支" : "审查最新提交", async () => {
      scan.disabled = true;
      try {
        const queued = await api(demo ? "/demo/scan" : branchPath, "POST");
        await render();
        await openRun(queued.runId);
      } finally { scan.disabled = false; }
    }, true);
    tools.append(scan);
  }
  root.append(tools);
  const mrs=(await api(prefix()+"/merge-requests"+branchQuery())).items;
  const runDetail=el("div"); runDetail.id="run-detail";
  if (!demo) {
    const branch = section("分支审查",root);
    branch.append(el("p","使用服务器已同步的分支快照，按当前发布规则检查最新提交相对第一父提交的变更。"));
    const grid = el("div");
    branch.append(grid);
    await renderRunHistory(grid, branchPath, "当前目标分支还没有分支审查记录。");
  }
  for (const mr of mrs) {
    const panel=section("合并请求 !"+mr.mrIid,root);
    panel.append(el("p", [mr.sourceBranch,mr.targetBranch].filter(Boolean).join(" → "), "secondary"));
    const details={"最新提交":shaNode(mr.headSha),"状态":label(mr.status)};
    if (mr.mrUrl) {
      const link=el("a","在 GitLab 查看"); link.href=mr.mrUrl; link.target="_blank"; link.rel="noopener";
      details["MR"]=link;
    }
    panel.append(metadata(details));
    appendTechnical(panel, {"当前运行":mr.currentRunId ? idNode(mr.currentRunId) : null,
      "最近完成运行":mr.lastCompletedRunId ? idNode(mr.lastCompletedRunId) : null});
    if (reviews() && mr.active) panel.append(button("重新审查",async () => {
      const queued=await api(prefix()+"/merge-requests/"+mr.mrIid+"/rescan","POST"); await render(); openRun(queued.runId);
    }));
    const path=prefix()+"/merge-requests/"+mr.mrIid+"/runs";
    const grid=el("div");
    panel.append(grid);
    await renderRunHistory(grid, path, "这个 MR 还没有审查记录。");
  }
  if (!mrs.length && demo) root.append(el("p","当前目标分支还没有审查运行。"));
  root.append(runDetail);
  runList=runDetail;
}
async function renderRunHistory(grid, path, emptyText) {
  const page = await api(path);
  if (!page.items.length && emptyText) { grid.append(el("p",emptyText)); return; }
  function appendRows(items) {
    grid.append(table(["审查","状态","本次提交","时间"],items.map(r=>{
      const status = el("span",label(r.status));
      status.dataset.runStatus = r.runId;
      const open = button("第 " + (r.attempt ?? 1) + " 次",()=>openRun(r.runId));
      open.title = "运行 ID：" + r.runId;
      return [open,status,shaNode(r.headSha),timeNode(r.createdAt)];
    })));
  }
  appendRows(page.items);
  if (page.nextCursor) grid.append(button("加载更早的运行",async function more(){
    const data=await api(path+(path.includes("?")?"&":"?")+"cursor="+encodeURIComponent(page.nextCursor));
    page.nextCursor=data.nextCursor;
    grid.lastElementChild.remove();
    appendRows(data.items);
    if(page.nextCursor) grid.append(button("加载更早的运行",more));
  }));
}
async function openRun(id) {
  clearAiPoll();
  const target=$("run-detail") || runList;
  if(!target) return;
  target.dataset.run=id;
  const r=await api("/runs/"+id);
  if(!target.isConnected || target.dataset.run!==id) return;
  for (const status of document.querySelectorAll("[data-run-status]")) {
    if (status.dataset.runStatus === id) status.textContent = label(r.status);
  }
  target.replaceChildren();
  const panel=section("本次审查结果",target);
  const ruleSnapshot=r.ruleSnapshot ?? {};
  const definitions=new Map((ruleSnapshot.definitions ?? []).map(d=>[d.ruleId,d]));
  const ruleName=ruleId=>{
    const definition=definitions.get(ruleId);
    if (!definition) return el("code", ruleId);
    const node=el("span", definition.title ?? ruleId);
    node.title=ruleId;
    return node;
  };
  const interfaceAlerts=r.interfaceAlerts ?? [];
  const dependencies=r.dependencyChanges ?? [];
  const details={
    "状态":label(r.status),
    "对比提交":commitRange(r.baseSha,r.headSha),
    "规则版本":ruleSnapshot.publishedAt ? "发布于 " + timeText(ruleSnapshot.publishedAt) : idNode(r.snapshotId),
    "执行规则":(r.executedRuleCount ?? 0) + " 条",
    "新增问题":(r.newHits ?? []).length + " 个",
    "生成待办":r.mrIid == null ? "分支审查不生成待办" : (r.createdFindingCount ?? 0) + " 个"
  };
  if (interfaceAlerts.length) details["接口预警"]=interfaceAlerts.length + " 处";
  if (r.graphImpact) details["调用图"]=el("span",graphSummary(r.graphImpact));
  if (dependencies.length) details["依赖变更"]=dependencies.length + " 项";
  if (!(r.newHits ?? []).length && (interfaceAlerts.length || dependencies.length)) {
    const names=[interfaceAlerts.length ? "接口变更预警" : null, dependencies.length ? "依赖变更" : null].filter(Boolean);
    details["结果说明"]="本次没有新增问题；" + names.join("和") + "摘要见下方。";
  }
  if (r.reason) details["说明"]=r.reason;
  panel.append(metadata(details));
  appendTechnical(panel, {
    "运行 ID":idNode(r.runId),
    "规则快照 ID":r.snapshotId ? idNode(r.snapshotId) : null,
    "基准提交":shaNode(r.baseSha),
    "待审提交":shaNode(r.headSha),
    "审查引擎":r.engineVersion,
    "规则发布人":ruleSnapshot.publishedBy,
    "第几次审查":r.attempt ? "第 " + r.attempt + " 次" : null});
  if (["QUEUED","RUNNING"].includes(r.status)) {setTimeout(()=>{if(target.isConnected && target.dataset.run===id) safely(()=>openRun(id));},650);return;}
  const aspects = {source:"源码检查",evidence:"证据验证",evidenceBaseline:"基准证据",
    sourceBaseline:"源码基准",model:"依赖检查",effectiveModel:"Maven 有效依赖"};
  const aspectLabel = c => c.aspect ? (aspects[c.aspect] ?? c.aspect)
    : (c.activationStatus === "READY" ? "源码检查" : "—");
  const coverage=r.coverage ?? [];
  if (!coverage.length) panel.append(el("p","本次没有规则覆盖记录。","secondary"));
  else panel.append(table(["规则","模块","文件","检查项","结果","说明"],coverage.map(c=>
    [ruleName(c.ruleId),c.moduleKey,fileNode(c.path),aspectLabel(c),label(c.status),c.reason])));
  if (r.evidenceReviews?.length) {
    const evidence = section("证据验证",target);
    evidence.append(table(["规则","模块","环境","对象","结论","基准证据","目标证据","说明"],
      r.evidenceReviews.map(row=>[ruleName(row.ruleId),row.moduleKey,row.environment,row.target,label(row.status),
        idList(row.baselineEvidenceIds),idList(row.headEvidenceIds),row.reason])));
    const dimensions = {AUTOMATIC:"自动化",INDEPENDENT:"独立性",REPEATABLE:"可重复性"};
    for (const row of r.evidenceReviews.filter(item=>item.components?.length)) {
      const title=(definitions.get(row.ruleId)?.title ?? row.ruleId) + " · " + row.moduleKey + " · " + row.target;
      proof(title,evidence).append(
        table(["维度","规则","版本","结论","目标证据","说明"],row.components.map(item=>[
          dimensions[item.dimension] ?? item.dimension,ruleName(item.ruleId),
          item.ruleVersion ? "v" + item.ruleVersion : "—",label(item.status),
          idList(item.headEvidenceIds),item.reason])));
    }
  }
  if (r.graphImpact) {
    const slot=el("div");
    target.append(slot);
    showGraph(r,slot);
    if (r.graphImpact.status==="PENDING") {
      const pollGraph=async()=>{
        if (!slot.isConnected || target.dataset.run!==id) return;
        const updated=await api("/runs/"+id);
        if (!slot.isConnected || target.dataset.run!==id) return;
        if (updated.graphImpact?.status==="PENDING") return setTimeout(()=>safely(pollGraph),4000);
        if (!updated.graphImpact) return;
        details["调用图"].textContent=graphSummary(updated.graphImpact);
        slot.replaceChildren();
        showGraph(updated,slot);
      };
      setTimeout(()=>safely(pollGraph),4000);
    }
  }
  if (interfaceAlerts.length) showInterfaceAlerts(interfaceAlerts, target, r.runId);
  const deps=section("直接依赖变更",target);
  const dependencyVersion=d =>
    (d.before?.version ?? d.before?.declaredVersion ?? "—")+"（"+(d.before?.scope ?? "—")+"） → "+
    (d.after?.version ?? d.after?.declaredVersion ?? "—")+"（"+(d.after?.scope ?? "—")+"）";
  const dependencyLocation=d => d.moduleKey+" · "+d.pomPath+(d.line?":"+d.line:"")+
    (d.conditional?"（条件生效："+d.profile+"）":"");
  const dependencyCoordinate=d => {
    const node=el("span",d.groupId+":"+d.artifactId);
    const extra=[d.type,d.classifier].filter(Boolean).join(":");
    node.title=d.groupId+":"+d.artifactId+(extra?":"+extra:"");
    return node;
  };
  const dependencyPolicy=d => {
    const node=el("div");
    node.append(el("div",policyText[d.policyDecision] ?? d.policyDecision ?? "—"));
    const detail=[d.policyReason,d.policy?.purpose,d.policy?.basis,d.policy?.alternative].filter(Boolean).join("；");
    if (detail) node.append(el("div",detail,"secondary"));
    return node;
  };
  if (!dependencies.length) deps.append(el("p","本次没有直接依赖变更。"));
  else deps.append(table(["变化","依赖","模块与位置","版本变化","版本依据","团队策略"],dependencies.map(d=>[
    changeText[d.changeType] ?? label(d.changeType),dependencyCoordinate(d),dependencyLocation(d),dependencyVersion(d),
    [d.versionBasis,d.versionReason].filter(Boolean).join("；"),dependencyPolicy(d)])));
  const hitGroups=[["新增或扩大的问题",r.newHits ?? []],["本次检查的全部命中（未去重）",r.rawHits ?? []]];
  const visibleHits=hitGroups.filter(([,hits])=>hits.length);
  if (visibleHits.length) {
    for(const [title,hits] of visibleHits){
      const list=proof(title+" · "+hits.length,target);
      for(const hit of hits) showEvidence(hit,proof(labelLine(hit.title,hit.ruleId),list));
    }
  } else if (interfaceAlerts.length || dependencies.length) {
    target.append(el("p","本次没有产生问题命中；变更摘要见上方接口预警或依赖变更。","secondary"));
  }
}
function showInterfaceAlerts(alerts, target, runId) {
  alerts.forEach((alert, index) => alert.__aiIndex = index);
  const panel = section("接口变更预警", target);
  const hasImpact = alerts.some(alert => alert.impact || (alert.impactPoints ?? []).length);
  if (hasImpact) panel.append(el("p", "影响说明由字段签名和接口契约推导，未包含实际调用方清单；依赖关系仍需人工确认。", "secondary"));
  const products = new Map();
  for (const alert of alerts) {
    const key = alert.productId || alert.productName || "";
    if (!products.has(key)) products.set(key, {name: alert.productName || alert.productId || null, interfaces: new Map()});
    const product = products.get(key);
    if (!product.name) product.name = alert.productName || alert.productId || null;
    if (!product.interfaces.has(alert.interfaceId)) product.interfaces.set(alert.interfaceId, []);
    product.interfaces.get(alert.interfaceId).push(alert);
  }
  const location = (evidence, path, changedLine) => {
    const file = evidence?.path ?? path, line = changedLine ?? evidence?.startLine;
    const node = fileNode(file, line);
    return {node, label: fileLabel(file, line)};
  };
  const changeLocation = alert => {
    const before = location(alert.before, alert.oldPath, alert.oldChangedLine);
    const after = location(alert.after, alert.path, alert.newChangedLine);
    if (before.label !== "—" && after.label !== "—" && before.label !== after.label) {
      const node = el("div"), first = el("div"), second = el("div");
      first.append(el("span","基准 "), before.node);
      second.append(el("span","待审 "), after.node);
      node.append(first, second);
      return node;
    }
    return after.label ? after.node : before.node;
  };
  const fieldChanges = alert => (alert.fields ?? []).map(field =>
    field.name + "：" + (field.before ?? "无") + " → " + (field.after ?? "无")).join("；")
    || "未发现字段签名变化";
  const impactCell = alert => {
    const box = el("div");
    const points = alert.impactPoints ?? [];
    if (!alert.impact && !points.length) {
      box.append(el("div", [alert.scope, alert.responseLocationLabel ?? alert.responseLocation]
        .filter(Boolean).join(" · ") || "—"));
    } else {
      if (alert.impact) box.append(el("div", alert.impact, "secondary"));
      if (points.length) {
        const list = el("ul", null, "impact-points");
        for (const point of points) list.append(el("li", point));
        box.append(list);
      }
    }
    box.append(aiBlock(alert));
    return box;
  };
  const attributesOf = alert => {
    if (alert.attributes && Object.keys(alert.attributes).length) return alert.attributes;
    return alert.voucherTypeStatus ? {"票种核验": alert.voucherTypeStatus} : {};
  };
  const supplementaryText = alert => {
    const entries = Object.entries(attributesOf(alert));
    return entries.length ? entries.map(([key, value]) => key + "：" + value).join("；") : "—";
  };
  for (const product of products.values()) {
    if (product.name) panel.append(el("h3", product.name));
    for (const items of product.interfaces.values()) {
      const first = items[0];
      const title = first.interfaceTitle
        ? first.interfaceTitle + "（" + first.operation + "）"
        : first.operation;
      const details = proof(title + " · " + items.length + " 处变化", panel);
      details.open = true;
      const fields = [...new Set(items.flatMap(alert => (alert.fields ?? []).map(field => field.name)))];
      details.append(el("p", fields.length ? "涉及字段：" + fields.join("、") : "本次变化未涉及响应字段签名。", "secondary"));
      const groupHasImpact = items.some(alert => alert.impact || (alert.impactPoints ?? []).length);
      const hasSupplementary = items.some(alert => Object.keys(attributesOf(alert)).length);
      const headers = ["结论", "代码对象", "代码位置", groupHasImpact ? "影响说明" : "关注点"];
      if (hasSupplementary) headers.push("补充信息");
      headers.push("字段变化");
      details.append(table(headers, items.map(alert => {
        const row = [alert.status, alert.symbol, changeLocation(alert), impactCell(alert)];
        if (hasSupplementary) row.push(supplementaryText(alert));
        row.push(fieldChanges(alert));
        return row;
      })));
      appendTechnical(details, {"接口 ID": first.interfaceId, "接口名称": first.interfaceTitle,
        "产品": first.productName, "契约版本": first.contractVersion,
        "触发条件": first.triggerId, "基准提交": first.baseSha ? shaNode(first.baseSha) : null,
        "待审提交": first.headSha ? shaNode(first.headSha) : null});
    }
  }
  if (runId && alerts.some(alert => alert.aiStatus === "PENDING" || alert.aiStatus === "RUNNING")) {
    watchAi(runId);
  }
}

function aiBlock(alert) {
  const box = el("div", null, "ai-block");
  box.dataset.aiIndex = alert.__aiIndex ?? "";
  renderAiContent(box, alert);
  return box;
}

function renderAiContent(box, alert) {
  box.replaceChildren();
  const status = alert.aiStatus;
  if (!status || status === "DISABLED" || status === "SKIPPED") { box.hidden = true; return; }
  box.hidden = false;
  if (status === "PENDING" || status === "RUNNING") {
    box.append(el("div", "AI 解读生成中…", "ai-title"));
    box.append(el("p", "模型正在分析本次变更，完成后本区块会自动更新。", "secondary"));
    return;
  }
  if (status === "FAILED") {
    box.append(el("div", "AI 解读不可用", "ai-title"));
    box.append(el("p", alert.aiError ?? "模型未返回结果。", "secondary"));
    return;
  }
  box.append(el("div", "AI 解读（待人工确认）", "ai-title"));
  const metaLine = [compatibilityLabel(alert.aiCompatibility),
    alert.aiContextCoverage === "PARTIAL" ? "上下文不完整" : null,
    alert.aiConfidence ? "置信度 " + confidenceLabel(alert.aiConfidence) : null]
    .filter(Boolean).join("，");
  if (metaLine) box.append(el("p", metaLine, "secondary"));
  if (alert.aiSummary) box.append(el("p", alert.aiSummary));
  if (alert.aiImpactPoints?.length) {
    const list = el("ul", null, "impact-points");
    for (const point of alert.aiImpactPoints) list.append(el("li", point));
    box.append(list);
  }
  if (alert.aiAffectedFields?.length) {
    box.append(el("p", "可能受影响字段：" + alert.aiAffectedFields.join("、"), "secondary"));
  }
  if (alert.aiContractFields?.length) {
    box.append(el("p", "涉及契约字段：" + alert.aiContractFields.join("、"), "secondary"));
  }
  if (alert.aiUncertainty?.length) {
    const list = el("ul", null, "impact-points");
    for (const item of alert.aiUncertainty) list.append(el("li", "待确认：" + item));
    box.append(list);
  }
  if (alert.aiEvidence?.length) {
    box.append(el("p", "引用：" + alert.aiEvidence.map(item =>
      "第 " + item.line + " 行 " + (item.quote ?? "")).join("；"), "secondary"));
  }
  const meta = [alert.aiModel, alert.aiElapsedMs ? "耗时 " + Math.round(alert.aiElapsedMs / 1000) + " 秒" : null]
    .filter(Boolean).join("，");
  if (meta) box.append(el("p", meta, "secondary"));
}

function compatibilityLabel(value) {
  switch (value) {
    case "BREAKING": return "兼容性：破坏性变更";
    case "POTENTIALLY_BREAKING": return "兼容性：可能破坏";
    case "COMPATIBLE": return "兼容性：兼容";
    case "UNKNOWN": return "兼容性：未确认";
    default: return null;
  }
}

function confidenceLabel(value) {
  return value === "HIGH" ? "高" : value === "LOW" ? "低" : "中";
}

function watchAi(runId) {
  clearAiPoll();
  aiPollRun = runId;
  aiPoll = setInterval(async () => {
    if (aiPollRun !== runId) return clearAiPoll();
    try {
      const run = await api("/runs/" + runId);
      if (aiPollRun !== runId) return;
      let pending = false;
      (run.interfaceAlerts ?? []).forEach((alert, index) => {
        const node = document.querySelector(`[data-ai-index="${index}"]`);
        if (node) renderAiContent(node, alert);
        if (alert.aiStatus === "PENDING" || alert.aiStatus === "RUNNING") pending = true;
      });
      if (!pending) clearAiPoll();
    } catch (error) {
      // 单次轮询失败不打断页面，下一轮继续。
    }
  }, 4000);
}

function graphSummary(g) {
  const state={PENDING:"等待制品或分析中",NO_BINDING:"未匹配已启用的契约版本",MISSING_ARTIFACT:"缺少制品或清单，请补齐后重扫",
    ERROR:"分析或制品校验失败",BUSY:"队列已满，请重扫",INTERRUPTED:"分析中断，请重扫",TIMEOUT:"分析超时"};
  if (!["ANALYZED","PARTIAL"].includes(g.status)) return state[g.status] ?? "状态未知";
  return (g.status==="PARTIAL" ? "覆盖不完整 · " : "") + g.changedCount+" 个变化方法 · "+g.pathCount+" 条影响路径";
}

function showGraph(run,target) {
  const g=run.graphImpact;
  const panel=section("调用图与接口影响",target);
  panel.append(el("p",graphSummary(g)),el("p","静态路径用于选择需要复验的接口。路径可达并不能证明业务结果已变化。","secondary"));
  if (g.skipped?.length) panel.append(el("p","未匹配契约版本的接口 · "+g.skipped.join("、")));
  for (const row of g.missingEntries ?? []) panel.append(el("p",row.version+" 未找到入口 · "+row.id));
  if (g.unmappedCount) panel.append(el("p","未关联入口的变化方法 "+g.unmappedCount+" 个，示例 "+g.unmappedSample.join("、")));
  for (const row of g.paths ?? []) {
    const node=el("details");
    node.append(el("summary",row.title+" v"+row.contractVersion+" · "+row.version+" · "+row.path.at(-1)),
      el("p",row.id+" · "+row.ruleId+" · "+(row.version==="base" ? run.baseSha : run.headSha)));
    const chain=el("ol");
    for (const method of row.path) chain.append(el("li",method));
    node.style.overflowWrap="anywhere";
    node.append(chain);
    panel.append(node);
  }
  if (g.pathCount>g.paths?.length) panel.append(el("p","仅展示 "+g.paths.length+" 条代表路径。"));
}

function showEvidence(f, panel) {
  if (f.findingDisposition) panel.append(metadata({"待办处理":catalogLabel(f.findingDisposition)}));
  for (const related of f.relatedRules ?? []) panel.append(el("p","相关条款 " + related.ruleId + "：" + related.gap));
  if (f.description) panel.append(el("p",f.description));
  if (f.verification) panel.append(el("p","验证方式：" + f.verification));
  if (f.insufficientEvidenceReason) panel.append(el("p","证据不足原因：" + f.insufficientEvidenceReason));
  if(f.details?.changeType) panel.append(metadata({"文件":f.details.path,
    "变更类型":changeText[f.details.changeType] ?? label(f.details.changeType),
    "提交":f.details.commitSha ? shaNode(f.details.commitSha) : "—"}));
  const versions = f.details?.effectiveDependencies ?? f.details?.sourceDependencies;
  if (versions?.length) panel.append(table(["模块 POM","依赖","版本","声明位置"],
    versions.map(row=>[row.modulePom,row.coordinate,row.version,row.declarationRef ?? "Git 声明"])));
  for (const evidence of f.evidence ?? []) {
    const location=evidence.path+(evidence.startLine?":"+evidence.startLine:"");
    const item=el("p");
    item.append(el("code",location),el("span"," · 提交 "),shaNode(evidence.revision));
    panel.append(item);
    if(evidence.anchorText) panel.append(el("pre",evidence.anchorText));
  }
  if (f.findingDisposition && f.findingId) appendTechnical(panel, {"待办 ID": idNode(f.findingId)});
}
async function renderFindings(root) {
  const queue=state.view==="queue";
  root.append(el("h1",queue?"评审工作列表":"我的待办"));
  const status=select([["","全部指派状态"],["PENDING","待指派"],["ASSIGNED","已指派"]]);
  const show=el("input");show.type="checkbox";
  const controls=el("div",null,"toolbar"), results=el("div");
  if(queue) controls.append(status);
  controls.append(field("显示已处理",show));root.append(controls,results);
  async function load(cursor=null){
    const params=new URLSearchParams({includeResolved:show.checked});
    if (queue && status.value) params.set("assignmentStatus",status.value);
    if (!queue) params.set("repositoryId",repository().repositoryId);
    if(cursor) params.set("cursor",cursor);
    const path=queue?prefix()+"/findings":"/me/findings";
    const page=await api(path+"?"+params);
    if(!cursor) results.replaceChildren();
    for(const summary of page.items){
      const title=labelLine(summary.title,label(summary.status)+" · "+label(summary.assignmentStatus));
      const finding=proof(title,results);
      finding.addEventListener("toggle",()=>{if(finding.open && finding.children.length===1) safely(()=>findingDetail(summary.findingId,finding,show,load));});
    }
    if (!page.items.length) results.append(el("p","此筛选范围没有待办。"));
    if (page.nextCursor) {
      const more=button("加载更多",async()=>{await load(page.nextCursor);more.remove();});
      results.append(more);
    }
  }
  for(const control of [status,show]) control.addEventListener("change",()=>safely(()=>load()));
  await load();
}
async function findingDetail(id,parent,show,reload) {
  const path="/findings/"+id,f=await api(path);
  const members=reviews() && f.recipientRole ? (await api(prefix()+"/members?role="+f.recipientRole)).items : [];
  const assignee=!f.assigneeId ? "未指派" : f.assigneeId===state.userId ? "我"
    : (members.find(m=>m.userId===f.assigneeId)?.displayName ?? "已指派（用户信息不可见）");
  parent.append(metadata({"状态":label(f.status),"处理人":assignee,"指派说明":f.assignmentReason || "—"}));
  appendTechnical(parent, {"待办 ID":idNode(f.findingId),
    "规则快照 ID":f.snapshotId ? idNode(f.snapshotId) : null,
    "复验快照 ID":f.resolvedSnapshotId ? idNode(f.resolvedSnapshotId) : null,
    "复验提交":f.resolvedHeadSha ? shaNode(f.resolvedHeadSha) : null});
  showEvidence(f,parent);
  parent.append(table(["处理","操作人","提交","说明","时间"],f.history.map(h=>[
    actionText[h.action] ?? label(h.action),h.actorName==="system"?"系统":h.actorName,
    shaNode(h.headSha),h.note || "—",timeNode(h.changedAt)])));
  if(["RESOLVED","DISMISSED"].includes(f.status)) return;
  const note=el("textarea");note.placeholder="填写处理依据";
  const controls=el("div",null,"toolbar");
  async function apply(action,extra={}){
    await api(path+"/actions","POST",{action,expectedVersion:f.version,note:note.value,...extra}); await reload();
  }
  if (reviews()){
    if(members.length){
      const recipient=select(members.map(m=>[m.userId,m.displayName]));
      controls.append(recipient,button("指派",()=>apply("ASSIGN",{targetUserId:recipient.value})));
    }
    const mr=(await api(prefix()+"/merge-requests")).items.find(m=>m.mrIid===f.mrIid);
    if(mr?.active){
      if(f.status==="NEEDS_VERIFICATION") controls.append(button("确认验证",()=>apply("CONFIRM_VERIFIED",{reviewedHeadSha:mr.headSha})));
      controls.append(button("驳回",()=>apply("DISMISS",{reviewedHeadSha:mr.headSha})));
      if(f.feedbackPending) controls.append(button("保留待办",()=>apply("REJECT_FEEDBACK",{reviewedHeadSha:mr.headSha})));
    }
  } else if(f.assignmentStatus==="ASSIGNED"){
    if(f.source==="STATIC") controls.append(button("请求复扫",()=>apply("REQUEST_RESCAN")));
    controls.append(button("反馈误报",()=>apply("REPORT_FALSE_POSITIVE")));
  }
  if(controls.children.length) parent.append(note,controls);
}
