# 用离线 MCP 核对跨境购物报价

教学连接器提供两个只读工具。它直接使用仓库里的 [汇率表](../../app/domain/catalog/exchange_rate.py)、[运费和税费规则](../../app/domain/shipping/tariff_schedule.py) 以及 [金额对象](../../app/domain/catalog/money.py)。适用于离线演示、独立询价和币种换算。没有实时牌价、承运商时效、物流轨迹或支付能力。

## 在仓库根目录复现

使用项目 Python 环境。以下 PowerShell 命令每次生成新目录，避免覆盖上次报告。打包和购物验收均不需要模型、凭据或 Docker。购物验收要求完整教学目录。

```powershell
$out = "eval/verification/mcp-$(Get-Date -Format yyyyMMdd-HHmmss)"
.\.venv\Scripts\python.exe -m scripts.extensions.build_teaching_mcp --output $out
.\.venv\Scripts\python.exe -m scripts.eval.mcp_shopping --output "$out/shopping.json"
.\.venv\Scripts\python.exe -m examples.extensions.benchmark_discovery --output "$out/discovery.json"
```

- `teaching-quotes.zip` 是可导入扩展中心的包。打包器只收录固定清单、入口和必需的领域代码，修改规则后需重建和复核 ZIP 指纹。
- `connector-policies.example.json` 是管理员审阅用的策略片段。打包器和验收程序都不会安装扩展或修改运行配置。
- `shopping.json` 记录教学目录指纹、包指纹、被筛掉的商品、三份报价与六次调用摘要。运行程序从固定源码重新构建同一包，并使用 Python MCP SDK 启动临时目录中的受信任教学入口。它不接受用户上传的 ZIP、命令或入口参数。产品的 stdio 执行始终要求 Docker 沙箱。
- `discovery.json` 使用合成目录和真实发现函数，记录 8 个正例、2 个反例、撤权可见性和摘要字节数。它不测试真实模型的意图识别。

## 两个工具如何配合

设买家想对比 EU 地区配送的耳机，预算 200 EUR。购物验收加载 3,700 件商品、7,105 个 SKU，用商品搜索的精确 ID 路径核对 P1004、P1023、P3080、P3082。P3080 缺货，剩余三款分别核对汇率和到手价。预算仅用于比较，不提交订单。

以 P1023-S1 为例，先把原币 189 USD 换算为 EUR。所有币种的最小单位都按教学项目约定乘 100，包括 JPY。以下为 `convert_currency` 的参数。

```json
{"amount_minor":18900,"from_currency":"USD","to_currency":"EUR"}
```

再使用原币商品小计请求 `shipping_quote`。德国按教学规则用 EU。多件时 `subtotal_minor` 是全部商品小计，`quantity` 只影响首件和续件运费。请勿传地址、姓名或订单号。

```json
{"subtotal_minor":18900,"currency":"USD","target_currency":"EUR","ship_to":"EU","quantity":1,"category":"数码配件"}
```

教学结果为商品 172.04 EUR、运费 9.62 EUR、税费 2.64 EUR，合计 184.30 EUR。两次都使用原币输入，避免重复折算。商品卡已有 `landed_price` 时直接采用它，不能再次叠加运费和税费。工具标注 `live=false`，`delivery_days=null` 表示未知。

## 在 Globex 里使用

1. 管理员核对 ZIP 来源和 SHA256。准备支持 Unix socket 的已配置 Docker 隔离环境，使用签名身份或现有受控本机演示模式。不要在宿主执行来历不明的扩展。
2. 在隔离环境备份数据目录中的 `connector-policies.json`（若存在），将示例条目合并进候选文件并核对差异。策略键绑定清单哈希，无法代替对包内容的核验。只授权所需的工具，保留其他策略不变。试验通过后按现有管理员流程应用。
3. 在「扩展 → 连接器」导入 ZIP，检查连接，核对两个工具的参数格式，授权后分别试用。展开「最近调用」核对状态、耗时和来源。每个买家每个组件保留最近 100 条，界面展示最近 20 条。重新检查连接会清空原工具授权。
4. 试用阶段保持草稿。正式启用仍需平台完整扩展评测、安全矩阵及买家明确授权。不要把离线报告当作启用凭据。
5. 启用后，主 Agent 先调用 `discover_extensions(query="运费")` 读取摘要。每页最多 12 个工具，下一页保留检索词并传 `offset=next_offset`。按返回的 `extension_id`（即连接器的 `id`）、`version` 和 `tool` 再调用同一函数获得输入 Schema。最后通过 `invoke_extension_connector` 传入这三项和 `arguments`。目录变化、撤权或版本更新时重新发现。
6. 回滚时停用连接器，恢复策略备份或仅移除本次新增的条目。无需删除扩展库和历史记录。若更换为外部服务，沿用 [受控 HTTPS 接入](README.md#沙箱与-mcp-运行边界)，单独审查地址、工具与数据范围，不向离线程序注入令牌。
