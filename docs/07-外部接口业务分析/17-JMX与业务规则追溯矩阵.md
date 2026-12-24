# 17-JMX与业务规则追溯矩阵

状态：结构化追溯已建立（部分步骤→规则映射待人工确认） · 最近更新：2026-12-24

结构化步骤清单：[13-JMX步骤追溯矩阵.json](ledgers/13-JMX步骤追溯矩阵.json)（1,025个HTTP步骤，stableId唯一）。原Excel/JMX差异见[16](16-JMX脚本全量差异分析.md)与[12-JMX差异分析](ledgers/12-JMX差异分析.json)。

## 1. 追溯链与稳定标识（FIX-09/10）

```
原始Excel用例（SFxxxx）
  → JMX脚本（8份之一，含sha256）
  → 控制器/CriticalSectionController（场景名+索引）
  → 步骤序号（globalStepSeq/controllerStepSeq）
  → stableId = fileKey#controllerIndex#globalStepSeq
  → 接口编号（F001-F0010等）
  → 请求参数/上下文变量（vouId/entryIds等）
  → 断言（ResponseAssertion/JSONPathAssertion）
  → 业务规则（rules.json）
  → 业务门禁（gates.json）
```

- 原始节点名仅作为`rawName`保存，不作为唯一ID；重复节点示例：`【F004-1】删除凭证-单张`（11处）、`【F004-2】删除凭证-多张`（3处）、`【F004-7】`（两种业务语义）、`【F004-8】`（两种业务语义）。
- 每步保存：sourceFile、fileKey、controller/controllerIndex、stepSeq、controllerStepSeq、rawName、nodeType、interfaceId、ownEnabled、parentEnabled、effectiveEnabled、path；禁用节点保留但`effectiveEnabled=false`。
- stableId在本轮快照中唯一（1025/1025）；后续脚本改变需重新生成并比对sha256。

## 2. 外部接口场景与门禁/规则映射（摘要）

| 接口 | JMX场景/步骤示例 | 业务规则（rules.json） | 门禁 | 备注/证据 |
| --- | --- | --- | --- | --- |
| F001 | API脚本 F001-1..F001-10 查询列表 | AUTH-003/006、STATE-002、query.excludeDraft、QUERY-001/002、API-004/009 | G01/G09/G04 | 9个vouType查询；脚本断言`code=0000`为主；无列表字段完整断言 |
| F002 | F002-1..F002-9 下载（filter="2"） | MODE-001~004、FILE-001/002/003/005/006/009/010、DATA-001~007、CROSS-*、API-* | G01/G04/G05/G09 | 仅filter="2"；未覆盖1/3/非法值；`filter`以字符串传输；缺解密/摘要断言 |
| F003 | F003-1..F003-15上传 | AUTH-005-UPLOAD、UPLOAD-001~003、FILE-009/010、STATE-007 | G02/G05/G06/G09 | 10类上传含1700/其他；fileHash 64位hex（SM3线索，非MD5）；逐条断言`successCount` |
| F004 | F004-1/2/3/4/5/7/8 删除 | STATE-007/002/003、AUTH-005-DELETE、AUTH-003/006、CROSS-004、SIDE-001、IDEM-001 | G03/G06/G09 | SF0013/14/15/18删除失败文案；SF0016/17删除成功；原始F004-7/8编号重复需stableId |
| F005 | F005-1..F005-6更新状态 | AUTH-005-STATUS、STATE-003/007、ENTRY-001/002、DATA-005/006、SIDE-001 | G03/G04/G06/G09 | JMX实参bizType1-5,status=1；SF0018批量bizType=1三条；ENTRY-002交叉路径未覆盖 |
| F006 | F006-1..F006-12生成入账 | AUTH-005-ENTRY、ENTRY-001~005、DATA-004/006、FILE-*, SIDE-001 | G04/G06/G09 | 单张entryInfo按票种；F006-12批量receiverXbrlContent（SF0022）；断言文案“生成入账信息成功” |
| F007 | F007-2(vouIds)/F007-3(entryIds)/F007-4(vouIds批量) | AUTH-005-REVOKE、ENTRY-001/002/005、AUTH-003、SIDE-001 | G04/G06/G09 | 按entryIds脚本未校验存在性；撤销后状态回退DB回读缺失 |
| F008 | F008-1凭证查验（SF0020） | CHECK-001/002/003、STATE-003、AUTH-001/003/006、API-008/009 | G07/G01/G09 | 断言“响应成功”；缺第三方失败/日志/状态回写断言；单位端该场景被禁用 |
| F009 | F009-1按月查询作废列表 | CANCEL-001、STATE-004、AUTH-003/006 | G08/G01/G09 | JDBC造数但脚本无响应断言；key格式/空记录待确认 |
| F0010 | F0010-1..F0010-9查询入账文件 | ENTRY-004、FILE-002/003/005、DATA-001/003/004、CROSS-001、AUTH-003/006 | G04/G05/G09 | 断言`code=0000`；缺文件解密/摘要/entryId后续关联断言 |

## 3. G03重点场景JMX证据（FIX-10）

| 原场景 | JMX控制器/步骤原始证据 | 脚本预期 | 人工确认状态 |
| --- | --- | --- | --- |
| SF0013 入账后删除异常 | `F005-1`更新入账状态→`F004-3`删除 | F005“更新成功”；F004“删除失败：凭证状态为已使用无法删除” | JMX期望；STATE-007人工确认按代码，不等于逐条人工确认 |
| SF0014 报销后删除异常 | F005-2→F004-4 | 同上 | 同上 |
| SF0015 归档后删除异常 | F005-3→F004-5 | 同上 | 同上 |
| SF0016 验真后删除 | F005-4→F004-7（单张） | F005“更新成功”；F004“删除成功” | JMX期望删除成功；与源码一致，需业务人工确认是否保留 |
| SF0017 支付后删除 | F005-5→F004-8（单张） | F005“更新成功”；F004“删除成功” | 同上 |
| SF0018 批量更新状态后删除异常 | F005-6（bizType=1,status=1，3条）→F004-7多张 | F005“更新成功”；F004删除失败同文案 | JMX期望；无部分删除DB回读断言 |
| SF0001/SF0002 基础删除 | F004-1/F004-2 | “删除成功” | 基础上传-删除脚本证据 |

**已发现的JMX证据与规则/源码分类**：
1. **规则补充依据**：上述删除预期；F003样例fileHash 64位hex；F002场景仅filter="2"；F006/F007两种撤销标识用法。
2. **待确认项脚本证据**：TYPE-1801/3000样例参数；FILE-009算法线索；F006校验字段/记账编号样例。
3. **与源码/人工口径冲突/差异**：FILE-009 MD5口径vs源码SM3；F004-7/F004-8原始编号重复；F009无断言；SJ管理端规则结果不是外部接口契约。
4. **测试实现细节**：MinIO/DB预处理器、硬编码环境凭据、JSON提取变量名、SJMeter并发/定时器等，不转为业务规则。

## 4. 结构化差异对账结论

- 8份脚本均完成只读解析并与Excel/人工台账交叉核对；未把任何JMX断言自动标为CONFIRMED。
- 二级/单位端、普通/DM、SJ0002/SJ0003差异见[16](16-JMX脚本全量差异分析.md)；DM变体无JDBC回读且禁用部分场景；单位端部分步骤被禁用；均不得作为完整有效证据。
- 仍待补充：G03-C09/C10等场景JMX未覆盖；F002 filter=1/3/非法值；文件摘要/解密断言；DB回读/副作用断言；第三方查验失败/日志；作废列表响应断言；JMX步骤到全部业务规则的细粒度人工确认映射。
