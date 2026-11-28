# 评测集登记（EDU-EVAL-001，工具准备中）

`golden_dataset_manifest.csv` 目前只有表头。docs/10 要求在学生正式使用前，用不少于 300 道**有授权、经审校、已标注**的题目建立模型质量基线。首批待审候选已在本机整理。

## 从候选题到正式登记

本机分派表为 `var/v14-source-inventory/regional-evaluation-review-order.csv`。按「学科」「地区线索」筛选，四川和重庆的数学、物理、化学各有 50 道首批题和 10 道替补。从「组内顺序」开始分派，保留候选编号作为追踪依据。可从本机分组交接包 `var/v14-source-inventory/regional-evaluation-review-by-subject.zip` 提取并分派各组 CSV。六组共 360 行，已逐行与总表核对。

本轮交接核对了 360 条候选编号，均唯一且包含题号与题面位置。分派表引用的 32 份题面和 32 份解析原件均可读取，重新计算的 SHA-256 与全部登记行一致。目前 360 条均标为「待分配及核实授权」，审核人员字段均为空。

与分派表配套的登记工作表在 `var/v14-source-inventory/regional-evaluation-registration-worksheets.zip`。六份 CSV 使用正式登记表列结构，预填候选编号、学科和地区线索，按同组首批、替补顺序排列。审校时据候选编号回查分派表。确认实际地区、许可和学科标注后，只将已通过的行复制到正式登记表。覆盖核对见同目录的 `regional-evaluation-registration-worksheet-check.json`。

1. **分派。** 管理员按学科填写审核人员。管理员也可承担审校，但提交人和审核人须为不同账号。
2. **确认许可。** 记录授权凭据、地域、期限、对外使用范围和外部模型评测许可。来源路径和摘要用于定位原件。拟调用外部模型的题，须核对许可覆盖本次评测方式。
3. **核对题目。** 审核人员对照题面和解析原件，确认题号、题面边界、图表、答案和解析。标明知识点、难度和作答方式。主观题另存评分细则引用。发现重复、错配或许可不明时记录原因，并从同组替补补齐。
4. **登记与复核。** 将通过授权和审校、已完成标注的题填入正式登记表。记录审核人、含时区的审核时间和答案引用。上线前按获批方案核对各组覆盖，留存登记校验与模型结果覆盖报告。

每行登记一道评测题：

| 列 | 说明 |
|---|---|
| `item_id` | 评测题 ID |
| `subject` / `question_type` / `answer_mode` | 学科、题型、作答方式 |
| `modality` | text / image / handwriting / chart |
| `region_code` / `exam_year` | 适用地区与考试年份，通用题留空 |
| `knowledge_codes` | 必填知识点编码，多个编码用分号分隔 |
| `difficulty` | 1–5 |
| `source_type` / `source_name` / `source_year` | 来源 |
| `source_license` / `license_evidence` | 许可类型与凭据位置 |
| `reviewer` / `reviewed_at` | 审校人与时间 |
| `answer_key_ref` / `rubric_ref` | 标准答案与评分细则的存放位置 |
| `notes` | OCR 噪声、等价答案、多解、单位遗漏等评测关注点 |

建议权重（docs/10，初始值，可调，不代表实测）：答案推导 35%、错误诊断与分步评价 20%、教学效果 20%、图文与手写识别 15%、延迟与成本 10%。

登记后运行 `uv run python tools/validate_evaluation_manifest.py`。
默认要求至少300条有效登记，输出JSON并以退出码1表示不完整；当前空模板应当返回1。
登记表使用 UTF-8 CSV（可带 BOM）。遇到编码错误或未闭合引号时，校验会报告格式错误，整份表计为零条有效登记。

两个校验命令均可重复指定 `--require-stratum REGION:SUBJECT:MINIMUM` 检查地区和学科组合。例如 `--require-stratum CN-50:math:50` 要求重庆数学至少 50 条有效登记。按获批的评测设计传入各组配额。

指定配额后，报告中的 `strata` 列出每组的最低题量和有效登记数。登记不足时，覆盖报告只返回这些组级统计，便于补题。
`--minimum 1` 仅用于小样/工具验证，不能代替正式题量要求。
工具检查列名、必填授权/审校/答案引用、重复ID、枚举、难度、年份和含时区的审校时间；主观题还需rubric引用。
报告按学科、地区、作答方式和模态统计有效登记。地区统计中的空键表示通用题，可据各维度计数核对质量基线的题型和地区覆盖。
`ready` 只表示登记字段完整，不验证凭据内容或引用文件存在，不是版权核验、学科审校或上线许可。
工具不读取试卷、答案及凭据，不联网；不要把真实学生信息或未授权材料放入公开仓库。

## 结果覆盖检查（EVAL-301A）

结果元数据可先用 `tools/summarize_evaluation.py` 汇总准确率、弃判、延迟和已知/未知费用。
另用下列命令将结果与登记表关联：

```
uv run python tools/check_evaluation_coverage.py evaluation/golden_dataset_manifest.csv private/results.jsonl
```

默认要求至少300道字段完整的登记。每条结果的 item_id 与 answer_mode 必须匹配登记，
provider/model 必须明确；重复请求不能充当新题目，不同 task/provider/model 分别统计。
每个已出现的组合都覆盖这份登记表的全部题目，才返回 ready=true 和退出码0。
因此同一份登记应只包含该评测范围实际要求覆盖的题目。缺结果、文件不可读或格式错误返回1，
只输出固定错误代码和计数，不输出题目、答案、授权凭据或审校人。

这里的 ready 表示组合的登记元数据覆盖完整。用可重复的 `--require-group TASK PROVIDER MODEL`
指定本次评测要求的任务、供应商和模型；缺失的指定组合会报告全部登记题目缺结果。
工具也不验证模型标识的真实性、许可证内容、学科质量或上线资格。
失败/弃判也是已尝试题目，不能用覆盖率代替准确率或有效调用成功率。
已完成检查的报告包含 `manifest_sha256` 和 `results_sha256`，用于核对生成报告时的两份元数据文件。
检查期间发现文件发生变化时，返回 `metadata_changed_during_check`，须待写入完成后再运行。
`--minimum 1` 仅用于工程小样，不替代正式300题要求；当前空登记表必须失败。

2026-11-26 试点交接复验：登记、覆盖与结果汇总测试 42 项通过，见 `var/v14-formal-evaluation-gates.xml`。使用正式登记表执行覆盖检查返回 `incomplete_registration`，退出码为 1，见 `var/v14-formal-evaluation-coverage.json`。候选分派表中的 360 条记录尚未计入正式评测。

2026-11-17工具证据：`var/evaluation-coverage-green.log`，与登记校验和结果汇总共37项通过；
实际空模板检查见 `var/evaluation-coverage-current-dataset.log`，退出1。
未知模型仍能错误通过的中间失败用例见 `var/evaluation-coverage-red.log`，修复后通过。
