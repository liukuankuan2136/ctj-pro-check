"use strict";
const $ = id => document.getElementById(id);
const state = {token: "", repositories: [], view: "rules", sequence: 0, demo: false};
const statusText = {
  NOT_TRIGGERED:"未触发", NOT_COVERED:"未覆盖", PASS:"通过", HIT:"原始命中", ERROR:"执行错误",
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
  const details = el("details"); details.append(el("summary", title)); parent.append(details); return details;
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
  const sequence = ++state.sequence;
  for (const link of document.querySelectorAll("nav button")) {
    link.hidden = link.dataset.view === "queue" && !reviews();
    if (link.dataset.view === state.view) link.setAttribute("aria-current","page"); else link.removeAttribute("aria-current");
  }
  const next = el("div");
  const views = {rules:renderRules, runs:renderRuns, queue:renderFindings, mine:renderFindings};
  await views[state.view](next);
  if (sequence === state.sequence) $("content").replaceChildren(next);
}
function readiness(rule, node) {
  const book = rule.handbook;
  const fields = {"规则版本":rule.ruleVersion,"检测能力":catalogLabel(rule.capability),
    "检测器":rule.detectorId ? rule.detectorId + " @" + rule.detectorVersion : null,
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
  for (const related of rule.relatedRules ?? []) node.append(el("p", related.ruleId + " · " + related.gap));
  if (rule.business) for (const [key, values] of Object.entries(rule.business)) {
    const fields = {scenarios:"业务场景",passCriteria:"通过标准",requiredEvidence:"证据要求",manualVerification:"人工验证条件"};
    node.append(el("p", (fields[key] || key) + " · " + values.join(" · ")));
  }
  if (rule.moduleReadiness) node.append(table(["模块","适用性","绑定","可触发","接收角色","判定原因"],rule.moduleReadiness.map(r =>
    [r.moduleKey,catalogLabel(r.applicability),r.publishedBinding ? (r.enabled ? "已启用" : "已停用") : "未绑定",
      r.canTrigger ? "是" : "否", label(r.recipientRole), r.reason])));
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
      const title = [rule.ruleId,rule.title,rule.handbook?.level ? catalogLabel(rule.handbook.level) : null,
        catalogLabel(rule.capability)].filter(Boolean).join(" · ");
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
  if (repository().remoteUrl) root.append(metadata({"Git 地址":repository().remoteUrl}));
  const published = await api(prefix() + "/effective-rules" + branchQuery());
  const overview = section("当前发布",root);
  overview.append(metadata({"快照":published.snapshotId,"适用的已启用规则":published.effectiveRuleCount,
    "可触发规则":published.triggerableRuleCount}));
  overview.append(table(["模块","仓库路径","技术栈"],published.modules.map(m=>[m.moduleKey,m.pathPrefix || "/",m.stacks.join(" / ")])));
  for (const rule of published.rules) readiness(rule,proof(rule.title + " · " + rule.ruleId,overview));
  const catalog = section("规则目录",root);
  if (!admin()) {
    await renderCatalog(catalog,null);
    return;
  }
  const draft = await api(prefix() + "/rule-draft" + branchQuery());
  const editor = section("发布草稿",root), rows = el("div"), preview = el("div");
  editor.append(metadata({"草稿版本":draft.draftVersion,"草稿基准":draft.basedOnSnapshotId}));
  if (draft.basedOnSnapshotId !== published.snapshotId) {
    editor.append(el("p","草稿基准已变化。保留当前编辑，核对当前发布后可更新基准。"));
    editor.append(button("更新草稿基准", async () => {
      draft.basedOnSnapshotId = published.snapshotId;
      $("notice").textContent = "草稿已选用当前发布作为基准，保存或预览以继续。";
    }));
  }
  function bindingEditor(binding) {
    const row = proof(binding.ruleId + " · " + (binding.moduleKey ?? "整分支"),rows);
    const module = select([["","整分支"],...published.modules.map(m=>[m.moduleKey,m.moduleKey])]);
    const recipient = select([["DEVELOPER","开发"],["PRODUCT","产品"]]);
    const versions = select(draft.catalog.filter(r => r.ruleId === binding.ruleId).map(r => [r.ruleVersion,r.ruleVersion]));
    module.value = binding.moduleKey ?? ""; recipient.value = binding.recipientRole ?? "DEVELOPER"; versions.value = binding.ruleVersion;
    const enabled = el("input"); enabled.type="checkbox"; enabled.checked=binding.enabled;
    const params = el("textarea"); params.value = JSON.stringify(binding.parameters ?? {}, null, 2);
    const reason = el("input"); reason.placeholder="例外原因"; reason.value=binding.exception?.reason ?? "";
    const expiry = el("input"); expiry.placeholder="ISO 8601 到期时间"; expiry.value=binding.exception?.expiresAt ?? "";
    const fields = el("div",null,"row");
    fields.append(field("启用",enabled),field("版本",versions),field("范围",module),field("接收",recipient));
    row.append(fields,field("例外原因",reason),field("到期时间",expiry),el("p","规则参数"),params,
      button("移除此绑定", () => row.remove()));
    row.collect = () => ({ruleId:binding.ruleId,ruleVersion:versions.value,moduleKey:module.value || null,enabled:enabled.checked,
      recipientRole:recipient.value,parameters:JSON.parse(params.value),...(reason.value || expiry.value ? {exception:{reason:reason.value,expiresAt:expiry.value}} : {})});
  }
  draft.bindings.forEach(bindingEditor);
  const selectable = draft.catalog.filter(rule=>rule.capability!=="NAVIGATION");
  const available = select(selectable.map((rule,i)=>[i,rule.ruleId + " · " + rule.title + " @" + rule.ruleVersion]));
  const releaseRequest = () => ({targetBranch:$("branch").value,basedOnSnapshotId:draft.basedOnSnapshotId,
    bindings:[...rows.children].map(row=>row.collect())});
  const controls = el("div",null,"toolbar");
  controls.append(available,button("添加绑定", () => bindingEditor({...selectable[Number(available.value)],enabled:false})),
    button("保存草稿", async () => {await api(prefix()+"/rule-draft"+branchQuery(),"PUT",{...releaseRequest(),draftVersion:draft.draftVersion}); await render();}),
    button("预览",async () => {
      const response=await api(prefix()+"/rule-releases/preview","POST",releaseRequest());
      preview.replaceChildren(el("h3","发布后预计"));
      for (const conflict of response.conflicts) preview.append(el("p",conflict.ruleId+" · "+conflict.reason));
      for (const rule of response.rules) readiness(rule,proof(rule.title,preview));
    }),button("发布",async () => {
      const released=await api(prefix()+"/rule-releases","POST",releaseRequest());
      await render(); $("notice").textContent="已发布 "+released.snapshotId;
    },true));
  editor.append(rows,controls,preview);
  await renderCatalog(catalog,rule=>bindingEditor({...rule,enabled:false}));
}
async function renderRuns(root) {
  root.append(el("h1","合并请求与运行"));
  const tools=el("div",null,"toolbar");
  const demo = repository().repositoryId === "repo-demo";
  const branchPath = prefix() + "/branch-runs" + branchQuery();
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
    const panel=section("!"+mr.mrIid+" · "+mr.sourceBranch,root);
    panel.append(metadata({"当前提交":mr.headSha,"状态":label(mr.status)}));
    if (reviews() && mr.active) panel.append(button("重新审查",async () => {
      const queued=await api(prefix()+"/merge-requests/"+mr.mrIid+"/rescan","POST"); await render(); openRun(queued.runId);
    }));
    const path=prefix()+"/merge-requests/"+mr.mrIid+"/runs";
    const grid=el("div");
    panel.append(grid);
    await renderRunHistory(grid, path);
  }
  if (!mrs.length && demo) root.append(el("p","当前目标分支还没有审查运行。"));
  root.append(runDetail);
  runList=runDetail;
}
async function renderRunHistory(grid, path, emptyText) {
  const page = await api(path);
  if (!page.items.length && emptyText) { grid.append(el("p",emptyText)); return; }
  function appendRows(items) {
    grid.append(table(["运行","状态","尝试","待审提交","时间"],items.map(r=>{
      const status = el("span",label(r.status));
      status.dataset.runStatus = r.runId;
      return [button(r.runId,()=>openRun(r.runId)),status,r.attempt,r.headSha,r.createdAt];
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
  const target=$("run-detail") || runList;
  if(!target) return;
  target.dataset.run=id;
  const r=await api("/runs/"+id);
  if(!target.isConnected || target.dataset.run!==id) return;
  for (const status of document.querySelectorAll("[data-run-status]")) {
    if (status.dataset.runStatus === id) status.textContent = label(r.status);
  }
  target.replaceChildren();
  const panel=section("运行明细",target);
  panel.append(metadata({"运行":r.runId,"状态":label(r.status),"基准提交":r.baseSha,"待审提交":r.headSha,
    "规则快照":r.snapshotId,"已执行规则":r.executedRuleCount,"新增命中":r.newHits.length,
    "新建待办":r.mrIid == null ? "分支审查仅保存报告" : r.createdFindingCount,"原因":r.reason}));
  if (["QUEUED","RUNNING"].includes(r.status)) {setTimeout(()=>{if(target.isConnected && target.dataset.run===id) safely(()=>openRun(id));},650);return;}
  const aspects = {source:"自动检查",evidence:"证据验证",evidenceBaseline:"基准证据",
    sourceBaseline:"源码基准",model:"依赖模型",effectiveModel:"Maven 有效模型"};
  panel.append(table(["规则","模块","路径","分项","覆盖","原因"],r.coverage.map(c=>
    [c.ruleId,c.moduleKey,c.path,aspects[c.aspect] ?? c.aspect,label(c.status),c.reason])));
  if (r.evidenceReviews?.length) {
    const evidence = section("证据验证",target);
    evidence.append(table(["规则","模块","环境","对象","结论","基准证据","目标证据","原因"],
      r.evidenceReviews.map(row=>[row.ruleId,row.moduleKey,row.environment,row.target,label(row.status),
        row.baselineEvidenceIds.join("、"),row.headEvidenceIds.join("、"),row.reason])));
    const dimensions = {AUTOMATIC:"自动化",INDEPENDENT:"独立性",REPEATABLE:"可重复性"};
    for (const row of r.evidenceReviews.filter(item=>item.components?.length)) {
      proof(row.ruleId+" · "+row.moduleKey+" · "+row.target,evidence).append(
        table(["维度","规则版本","结论","目标证据","原因"],row.components.map(item=>[
          dimensions[item.dimension] ?? item.dimension,item.ruleId+" @"+item.ruleVersion,label(item.status),
          item.headEvidenceIds.join("、"),item.reason])));
    }
  }
  if (r.interfaceAlerts?.length) showInterfaceAlerts(r.interfaceAlerts, target);
  const deps=section("直接依赖变更",target);
  if (!r.dependencyChanges.length) deps.append(el("p","本次没有直接依赖变更。"));
  else deps.append(table(["变更","模块与位置","坐标","版本 / scope","版本依据","策略"],r.dependencyChanges.map(d=>[
    label(d.changeType),d.moduleKey+" · "+d.pomPath+":"+d.line+(d.conditional?" · 条件生效 "+d.profile:""),
    d.groupId+":"+d.artifactId+":"+d.type+(d.classifier?":"+d.classifier:""),
    (d.before?.version ?? d.before?.declaredVersion ?? "—")+" / "+(d.before?.scope ?? "—")+" → "+(d.after?.version ?? d.after?.declaredVersion ?? "—")+" / "+(d.after?.scope ?? "—"),
    [d.versionBasis,d.versionReason].filter(Boolean).join(" · "),
    [label(d.policyDecision),d.policyReason,d.policy?.purpose,d.policy?.basis,d.policy?.alternative].filter(Boolean).join(" · ")])));
  for(const [title,hits] of [["新增或扩大命中",r.newHits],["待审提交原始命中",r.rawHits]]){
    const list=proof(title+" · "+hits.length,target);
    for(const hit of hits) showEvidence(hit,proof(hit.title+" · "+hit.ruleId,list));
  }
}
function showInterfaceAlerts(alerts, target) {
  const panel = section("接口变更预警", target);
  const groups = new Map();
  for (const alert of alerts) {
    if (!groups.has(alert.interfaceId)) groups.set(alert.interfaceId, []);
    groups.get(alert.interfaceId).push(alert);
  }
  const location = (evidence, path, changedLine) =>
    [evidence?.path ?? path, changedLine ?? evidence?.startLine].filter(Boolean).join(":");
  for (const items of groups.values()) {
    const first = items[0];
    const details = proof(first.operation + " · " + items.length + " 处", panel);
    details.open = true;
    details.append(metadata({"接口": first.interfaceId, "契约版本": first.contractVersion, "触发条件": first.triggerId}));
    details.append(table(["结论", "变更对象", "关注点", "票种", "基准位置", "待审位置", "字段变化"], items.map(alert => [
      alert.status, alert.symbol, [alert.scope, alert.responseLocation].filter(Boolean).join(" · "),
      alert.voucherTypeStatus, location(alert.before, alert.oldPath, alert.oldChangedLine),
      location(alert.after, alert.path, alert.newChangedLine),
      (alert.fields ?? []).map(field => field.name + " " + (field.before ?? "—")
        + " → " + (field.after ?? "—")).join("；")
    ])));
  }
}

function showEvidence(f, panel) {
  if (f.findingDisposition) panel.append(metadata({"派发状态":catalogLabel(f.findingDisposition),"待办":f.findingId}));
  for (const related of f.relatedRules ?? []) panel.append(el("p", related.ruleId + " · " + related.gap));
  panel.append(el("p",f.description),el("p",f.verification),el("p",f.insufficientEvidenceReason));
  if(f.details?.changeType) panel.append(metadata({"路径":f.details.path,"变更":label(f.details.changeType),"提交":f.details.commitSha}));
  const versions = f.details?.effectiveDependencies ?? f.details?.sourceDependencies;
  if (versions?.length) panel.append(table(["子项目 POM","依赖坐标","有效版本","材料"],
    versions.map(row=>[row.modulePom,row.coordinate,row.version,row.declarationRef ?? "Git 声明"])));
  for (const evidence of f.evidence) {
    panel.append(el("p",evidence.path+(evidence.startLine?" · "+evidence.startLine:"")+" · "+evidence.revision));
    if(evidence.anchorText) panel.append(el("pre",evidence.anchorText));
  }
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
      const finding=proof(summary.title+" · "+label(summary.status)+" · "+label(summary.assignmentStatus),results);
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
  parent.append(metadata({"问题":f.findingId,"处理人":f.assigneeId,"指派依据":f.assignmentReason,"规则快照":f.snapshotId,
    "复验快照":f.resolvedSnapshotId,"复验提交":f.resolvedHeadSha}));
  showEvidence(f,parent);
  parent.append(table(["动作","记录人","提交","依据","时间"],f.history.map(h=>[h.action,h.actorName,h.headSha,h.note,h.changedAt])));
  if(["RESOLVED","DISMISSED"].includes(f.status)) return;
  const note=el("textarea");note.placeholder="填写处理依据";
  const controls=el("div",null,"toolbar");
  async function apply(action,extra={}){
    await api(path+"/actions","POST",{action,expectedVersion:f.version,note:note.value,...extra}); await reload();
  }
  if (reviews()){
    const members=(await api(prefix()+"/members?role="+f.recipientRole)).items;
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
