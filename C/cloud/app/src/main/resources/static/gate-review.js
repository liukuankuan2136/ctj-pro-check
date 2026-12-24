"use strict";
async function renderGateReview(root) {
  const url = prefix()+"/gate-review"+branchQuery();
  const editable = reviews() || repository().roles.includes("PRODUCT");
  const data = await api(url);
  root.append(el("h1","业务门禁与复核"));
  if (!data.available) {
    root.append(el("p","此仓库和目标分支暂无已接入的源码回放报告。"));
    return;
  }
  const report = data.report;
  const labels = {BLOCK:"阻断", REVIEW:"业务复核", INCOMPLETE:"证据不足", PASS:"通过",PROPOSED:"候选规则"};
  const choices = {KEEP:"保持原约束", ALLOW:"允许此次变化", PENDING:"需要进一步确认"};
  const names = {
    endpoint:"原接口地址兼容性","filter.range":"可用下载模式","filter.jsonData":"结构化数据返回条件",
    "filter.files":"文件返回条件","data.vouType":"凭证类型格式","data.jsonData":"结构化数据字段",
    "files.fileBase64":"文件正文","files.fileName":"文件名称","files.fileType":"文件类型",
    "files.fileHash":"摘要字段赋值","files.isStandard":"标准化标识","files.exclude":"附件筛选方向",
    "files.digestSource":"摘要来源","query.idSeparator":"复合凭证 ID 解析","query.excludeDraft":"草稿过滤",
    "query.deleted":"删除过滤","query.org":"单位数据隔离","query.conditionalOrg":"单位过滤条件",
    "payload.useStatus":"报销状态编码","payload.entryStatus":"入账状态字段名","payload.details":"明细字段名",
    "file.bytes":"下载文件字节","detail.lookup":"详情查询","detail.response":"详情结果封装",
    "batch.mime":"压缩包响应类型","batch.write":"压缩包写入","batch.ids":"批量查询范围",
    "batch.group":"附件归集","batch.permission":"批量下载权限声明",coverage:"检查覆盖"
  };
  const prompts = {
    "query.excludeDraft":"草稿能否对外提供？同时存在正式版和草稿时应取哪条？",
    "query.org":"上游在哪里验证单位权限？请提供混合本单位和异单位凭证的预期结果及验证记录。",
    "query.conditionalOrg":"哪些调用方可以不传单位？缺少单位或查不到单位时应如何处理？",
    "query.idSeparator":"允许多个前缀吗？请给出 A_B_123 应解析出的凭证 ID。",
    "files.exclude":"JSON、ENTRY 和普通附件分别应该保留还是排除？",
    "files.digestSource":"fileHash 用于校验内容还是标识文件？请说明正确的数据来源。",
    "payload.useStatus":"已使用、未使用分别应输出什么值和类型？旧客户端是否支持布尔值？",
    "payload.entryStatus":"解密后的字段应叫 entryStatus 还是 entry_status？是否有实测响应？",
    "payload.details":"哪些票种要求返回 items？3000 是否使用原始字段？",
    endpoint:"旧客户端能否沿用原地址？需要核对网关的兼容映射。",
    "filter.range":"模式 1 仅文件、2 仅数据、3 全部。缺少 3 会拒绝同时下载请求。",
    "filter.jsonData":"模式 2 和 3 都应组装结构化数据。",
    "data.jsonData":"旧客户端依赖 jsonData。移除原字段可能导致无法读取数据。",
    "data.vouType":"凭证类型需要保留文本编码格式。",
    "files.fileBase64":"文件条目应写入正文，避免只返回文件名。",
    "batch.mime":"ZIP 下载应声明 application/zip。"
  };
  function display(k,v) {
    if (v==null) return "未找到";
    if (typeof v==="boolean") return ({"query.excludeDraft":["未检测到草稿过滤","排除草稿"],
      "query.conditionalOrg":["始终按单位过滤","按需过滤单位"],"files.fileBase64":["未写入正文","写入正文"],
      "query.deleted":["未检测到删除过滤","排除已删除记录"],"query.org":["未检测到单位条件","按单位过滤"]
    }[k] || (k.startsWith("files.")?["未赋值","已赋值"]:["未检测到","已检测到"]))[Number(v)];
    if (Array.isArray(v)) return v.map(x=>display(k,x)).join("、")||"无";
    return ({string:"字符串",integer:"整数",Integer:"整数",Boolean:"布尔值",getFileSummary:"文件摘要",
      getId:"文件编号",lastIndexOf:"最后一个下划线",indexOf:"第一个下划线",notIn:"排除 JSON、ENTRY",
      in:"只保留 JSON、ENTRY","null org argument":"未传单位参数","verified scope":"已核实授权范围"})[v] || String(v);
  }
  const caps = Object.entries(report.capabilities);
  const items = caps.flatMap(([cap,c])=>Object.entries(c.checks).map(([key,row])=>({cap,c,key,row,
    history:data.history.filter(h=>h.capability===cap && h.rule===key),
    needs:["REVIEW","INCOMPLETE","PROPOSED"].includes(row.status)})));
  const info=section("源码回放 · "+labels[report.status],root);
  info.append(el("p",report.baseSha.slice(0,9)+" → "+report.headSha.slice(0,9)+"　报告更新于 "+new Date(data.updated).toLocaleString()),
    el("p","先确认业务要求，再写依据。验收样例可留空。候选规则尚未执行，保存意见不会改变本次结果。","muted"));
  if (!editable) info.append(el("p","当前为只读。管理员、评审或产品人员可以填写意见。"));
  const tools=el("div",null,"toolbar"), area=el("div");
  const scope=select([["","全部能力"],...caps.map(([k,c])=>[k,c.title])]);
  const mode=select([["todo","待补充"],["done","已填写"],["all","全部检查"],...Object.entries(labels)]);
  if(!items.some(i=>i.needs&&!i.history.length)) mode.value="all";
  const count=el("span");
  tools.append(field("能力 ",scope),field("状态 ",mode),count,button("刷新",render));
  root.append(tools,area);
  function draw(){
    area.replaceChildren();
    const scoped=items.filter(i=>!scope.value||scope.value===i.cap);
    const counts=el("div",null,"toolbar");
    for(const [s,title] of Object.entries(labels)){
      counts.append(button(title+" "+scoped.filter(i=>i.row.status===s).length,()=>{mode.value=s;draw()},mode.value===s));
    }
    area.append(counts);
    const visible=scoped.filter(i=>mode.value==="all"||mode.value===i.row.status||
      (mode.value==="todo"&&i.needs&&!i.history.length)||(mode.value==="done"&&i.history.length));
    count.textContent="显示 "+visible.length+" 项，待补充 "+scoped.filter(i=>i.needs&&!i.history.length).length+" 项";
    if (!visible.length) area.append(el("p","当前筛选下没有记录。"));
    for (const [cap,c] of caps) {
      const rows=visible.filter(i=>i.cap===cap);
      if(!rows.length) continue;
      const panel=section(c.title,area);
      panel.append(el("small",c.path?"POST "+c.path:"候选规则 · 待确认，未生效","muted"));
      for(const i of rows){
        const {row,key,history}=i;
        const proposed=row.status==="PROPOSED";
        const box=el("details"), title=el("summary",labels[row.status]+"　"+(row.title||names[key]||key)+(history.length?"　· 已填写":""));
        box.append(title);
        const dl=el("dl");
        for (const [name,val] of [["基线",row.base],["本次提交",row.actual],["检查预期",row.expected]]) {
          dl.append(el("dt",name),el("dd",display(key,val)));
        }
        if(proposed) {
          box.append(el("p",row.question));
          if(row.note) box.append(el("p",row.note,"muted"));
          if(!history.length) box.append(el("p","以下是建议稿，尚未确认。","muted"));
          if(!editable || history.length) {
            const draft=el("details");
            draft.append(el("summary","查看原始建议稿"),el("p",row.expected),el("p",row.basis),el("p",row.sample));
            box.append(draft);
          }
        }
        else box.append(dl);
        box.append(el("small",key+(row.line?" · 第 "+row.line+" 行附近":""),"muted"));
        if (prompts[key]&&row.status!=="PASS") box.append(el("p",prompts[key]));
        if (history.length) {
          const log=el("details");log.append(el("summary","复核记录 · "+history.length+" 版"));
          for(const h of history) log.append(el("h3",(h.decision==="ADOPT"?"采纳":h.decision==="REVISE"?"调整":h.decision==="SKIP"?"不适用":choices[h.decision])+" · "+h.author+" · "+new Date(h.time).toLocaleString()),
            el("p","预期行为　"+h.expected),el("p","依据　"+h.basis),el("p","样例　"+(h.example||"未填写")));
          box.append(log);
        }
        if(i.needs&&editable){
          const old=i.draft||history[0]||(proposed?{expected:row.expected,basis:row.basis,example:row.sample}:{}), form=el("form"), decision=select(Object.entries(proposed?
            {ADOPT:"采纳",REVISE:"调整",SKIP:"不适用",PENDING:"需要进一步确认"}:choices));
          if(proposed) {
            decision.prepend(new Option("请选择复核意见",""));
            decision.required=true;
          }
          decision.value=old.decision||(proposed?"":"PENDING");
          form.append(field("复核意见　",decision));
          const controls={};
          for(const [id,label,hint] of [["expected","预期行为","说明适用对象、条件、应返回的结果及例外"],
            ["basis","判断依据","填写需求编号、接口文档章节、业务确认记录或验证报告位置"],
            ["example","验收样例（选填）","举一个例子，写清做什么、应该看到什么。"]]){
            const t=controls[id]=el("textarea");t.required=id!=="example";t.maxLength=2000;t.placeholder=hint;t.value=old[id]||"";
            form.append(field(label,t));
          }
          const save=el("button","保存复核意见","primary"), message=el("span");
          const preview=el("div"), generate=el("button","AI 生成样例");
          generate.type="button";
          generate.onclick=async()=>{
            const expected=controls.expected.value.trim();
            if(!expected){preview.textContent="请先写预期行为。";controls.expected.focus();return}
            generate.disabled=true;preview.textContent="正在生成…";
            try{
              const result=await api(url.replace("?","/example?"),"POST",{id:data.id,capability:cap,rule:key,expected});
              const apply=el("button","采用样例");
              apply.type="button";
              apply.onclick=()=>{
                if(expected!==controls.expected.value.trim()){preview.textContent="预期行为已变化，请重新生成。";return}
                controls.example.value=result.example;
                i.draft=values();preview.replaceChildren();controls.example.focus();
              };
              preview.replaceChildren(el("p",result.example),apply);
            }catch(e){preview.textContent=e.message}
            finally{generate.disabled=false}
          };
          form.append(generate,el("small","　只在点击时发送规则名称和预期行为。请勿填写敏感数据。","muted"),preview);
          const values=()=>({decision:decision.value,...Object.fromEntries(Object.entries(controls).map(([k,t])=>[k,t.value]))});
          form.oninput=()=>{i.draft=values()};
          form.append(save,message);
          form.onsubmit=async event=>{
            event.preventDefault();save.disabled=true;
            try{
              const result=await api(url,"POST",{id:data.id,capability:cap,rule:key,revision:history[0]?.revision||0,...values()});
              delete i.draft;
              history.unshift(result);
              draw();
              area.prepend(el("p","已保存「"+c.title+" · "+(row.title||names[key]||key)+"」。可在“已填写”中查看或修订。"));
            }catch(e){message.textContent=e.message;save.disabled=false}
          };
          box.append(form);
        }
        panel.append(box);
      }
    }
  }
  scope.onchange=mode.onchange=draw;draw();
}
