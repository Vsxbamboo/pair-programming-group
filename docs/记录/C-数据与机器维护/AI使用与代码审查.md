# C（数据维护 + 机器维护）AI 使用与代码审查

## 1. 用了哪些 AI，做了什么

| 时间 | AI | 做的事 | 产出 |
|---|---|---|---|
| 2026-11-10 | AI 助手（旧会话） | 生成项目骨架、接口契约、契约测试、参考实现 | `3886904` 至 `7c7d830` |
| 2026-11-11 | AI 助手 | 对照契约测试实现库存、统计、机器模拟器；C 阅读、运行测试后提交 | `8106916` |
| 2026-11-26 | GPT / Codex | C 合并测试、深入测试，发现 BUG-03、BUG-06 和负用量问题 | `docs/测试/2026-11-26-*` |
| 2026-11-27 | AI 助手（A 的会话） | 修复 BUG-02 至 BUG-10，其中改了 C 的库存和机器文件 | `9a4df46` |
| 2026-12-01 | AI 助手 | 补 MAC-05 与回归测试、整理 C 的个人记录、更新需求状态 | 本次提交 |

C 编码时的对话原文没有存进仓库，2026-11-11 那一行按提交内容整理。

## 2. AI 质疑与回应

活动 2 要求让 AI 按数据一致性等方面质疑设计。仓库里保存下来的质疑来自 2026-11-26 的 C 合并测试和深入测试；C 的回应是复核修复并补回归测试。

以下按 `format.jpg` 最后一段“可验证性”的写法改写：每条给出具体机制、参数/边界值和验收方式。图片中的 TLS1.3、bcrypt、1000 并发、漏洞扫描是支付与账号模块的示例；C 不处理支付、密码和个人隐私数据，不照搬这些指标，相关安全指标由 B/A 的支付与接口层验收。

| AI 质疑 | 技术口径（可验证写法） | 是否采纳 |
|---|---|---|
| 两个补货请求同时到达，会都读到旧库存、都通过容量检查，最终超过容量（BUG-03） | `restock` 的 `get_stock` 读取、`current.quantity + quantity <= material.capacity` 校验、`apply_stock_changes` 写入、`add_restock` 记录四步置于同一 `threading.Lock` 临界区；超容量请求返回 `INVALID_ARGUMENT` 且库存与补货记录零变更。并发保证范围限定为单进程，多进程/多实例需仓库层条件更新，不在本期验收范围。 | 采纳，并限定范围 |
| 制作刚好结束时调用 `clear_fault`，返回的 `busy` 还是旧值（BUG-06） | `clear_fault` 返回前先按 `Clock.now_ms()` 执行 `_refresh()`；当 `now - start_ms >= job_ms` 时先把任务置为 `DONE`、`progress = 100`，再构造 `MachineState`，因此返回的 `busy` 与实际是否仍有 RUNNING 任务一致。 | 采纳 |
| `consume({'milk': -1})` 会把牛奶从 5000 加到 5001 | `consume` 对每个用量校验 `isinstance(v, int) and v >= 0`（负数、小数返回 `INVALID_ARGUMENT`）；过滤 0 用量后以 `{k: -v}` 调用 `apply_stock_changes`，由 Repository 保证单次原子扣减，失败时库存零变更。 | 采纳 |
| 10000 个字符的操作人也被接受（F6） | `operator` 去首尾空白后长度必须落在 `[1, seed.MAX_OPERATOR_LEN]`，`seed.MAX_OPERATOR_LEN = 20`；超出返回 `INVALID_ARGUMENT`，与维护页输入框的 20 字符上限一致。 | 采纳 |
| 并发补货是否必须支持多维护员同时操作（D4/I7） | 本期验收范围是单机、单屏、单顾客：补货锁只保证单进程内互斥，不承诺多进程吞吐或响应时间 SLA；多进程/多实例部署需在 Repository 层用条件更新（如 `UPDATE ... WHERE quantity + ? <= capacity`）保证。 | 部分采纳，写清局限 |
| 热门组合里大杯订单为什么显示中杯代表配方 | 分组键为 `(base_id, tuple(sorted(addon_ids)))`，按 03 号文档 §7 忽略 `size`、`temperature`、`sugar`；排序键为 `(-count, label)`，`label` 中加料按 `material_id` 升序。代表配方的杯型是默认值，不是原订单属性。 | 不采纳，确认是设计 |
| 要不要补 STA-03 的客单价、加料率、按星期分布 | 属于加分项，本期验收以必做项和 MAC-05 为准；STA-03 未实现，已在 01、06 号文档标注“未做”，不把它计入 43/43 的契约测试通过数。 | 本轮不采纳，留作后续 |
| 制作失败要不要自动退款 | 按 SAL-05，退款由维护人员通过订单服务发起；C 的 `MachineSimulator` 只把任务置为 `FAILED` 并记录故障码，不修改订单和支付状态。 | 不采纳，保持职责边界 |

### 2.1 技术口径与验收标准

| 模块 | 可验证的技术口径 | 验收方式 |
|---|---|---|
| 库存扣减 | `apply_stock_changes(deltas)` 单次原子调用；未知原料 → `NOT_FOUND`；任一 `quantity + delta < 0` → `OUT_OF_STOCK`，`details.missing` 按 `material_id` 升序；两类错误下所有原料数量零变更。 | `test_inventory.py::TestConsume`、`test_repository.py::TestStock` |
| 库存状态 | `quantity <= 0 → EMPTY`；`0 < quantity < material.warn_threshold → LOW`；`quantity >= material.warn_threshold → OK`；状态不落库，由 `StockLevel.status` 实时计算。 | `test_repository.py::TestStock::test_initial_stock_and_status` |
| 补货 | `material_id` 非空字符串；`quantity` 为 `int` 且 `> 0`（排除 `bool`）；`operator.strip()` 长度 `[1, 20]`；`current.quantity + quantity <= capacity`；四步同临界区。 | `test_inventory.py::TestRestock` |
| 统计过滤 | 仅 `OrderStatus.COMPLETED`；`created_at ∈ [since_ms, until_ms)`；`since_ms=None` 不设下界，`until_ms=None` 不设上界；返回对象的 `since_ms` 默认 0、`until_ms` 默认 `clock.now_ms()`。 | `test_stats.py::test_machine_and_time_filters` |
| 统计时区 | 按小时分布固定 UTC+8：`timezone(timedelta(hours=seed.TZ_OFFSET_HOURS))`，`seed.TZ_OFFSET_HOURS = 8`；不使用本机时区。 | `test_stats.py::test_by_hour_uses_beijing_time` |
| 热门组合 | 分组键 `(base_id, tuple(sorted(addon_ids)))`；排序 `(-count, label)`；取前 5；`label` 为“基底 + 加料…”，加料按 ID 升序。 | `test_stats.py::test_top_combos_*` |
| 制作进度 | `start_job` 后经过 `job_ms` 毫秒为 `DONE`；运行中 `progress = clamp((now - start_ms) * 100 // job_ms, 0, 99)`；`DONE` 时 `progress = 100`；同一任务进度单调不降。 | `test_machine.py::test_job_runs_to_done`、`test_progress_never_decreases` |
| 机器故障与刷新 | `inject_fault(code)` 后 `online=False`，RUNNING 任务立即 `FAILED` 且 `fault=code`；`clear_fault(code=None)` 清除指定/全部故障，返回前先 `_refresh()`。 | `test_machine.py::test_fault_during_job`、`test_clear_fault_returns_fresh_busy_state` |
| MAC-05 真实感 | 步骤 `落杯 → 加冰/加热 → 注入饮品 → [加糖] → [加料] → 封口`；`ice > 0` 用“加冰”，否则“加热”；`syrup > 0` 插“加糖”；任一加料用量 > 0 插“加料”；`set_cups_left(0)` 后下一单返回 `MACHINE_UNAVAILABLE` 并注入 `OUT_OF_CUPS`。 | `test_machine.py::test_real_*`（仅 real） |
| 并发/性能 | 单机单屏；补货锁只保证单进程互斥；不承诺 1000 并发用户、95% ≤2 秒或错误率 ≤0.1% 这类 SLA。 | 本期范围说明 |
| 支付/密码/隐私 | C 模块不处理支付、密码或个人隐私数据；TLS1.3、bcrypt cost≥12、漏洞扫描高危=0 等指标不适用于本模块。 | 由 B/A 的支付与接口层验收 |
| 验收命令 | `pytest tests/contract/test_inventory.py tests/contract/test_stats.py tests/contract/test_machine.py -q`；real 43/43 通过；reference 40 通过 + 3 个 MAC-05 用例按设计跳过。 | 契约测试进度表 |

## 3. AI 代码审查清单

课程要求所有 AI 代码都要人工审查。下面是 C 需要能讲清楚的地方。勾选表示 C 已读懂，状态由 C 自己更新。

**库存 `drink/maintenance/inventory_service.py`**

- [ ] `check`：`stock.get(material_id, 0) < need` 视为不够，未知原料按 0 处理；返回值按 `material_id` 升序。
- [ ] `consume`：先校验每个用量为 `int` 且 `>= 0`，否则 `INVALID_ARGUMENT`；过滤 0 用量后调用 `apply_stock_changes({k: -v})`，由 Repository 保证原子性。
- [ ] `restock`：`material_id` 非空；`quantity` 为 `int` 且 `> 0`（排除 `bool`）；`operator.strip()` 长度 `[1, 20]`；`current.quantity + quantity <= capacity`；四步在同一 `threading.Lock` 临界区。
- [ ] 为什么库存状态不落库，而由 `StockLevel.status` 按 `quantity` 与 `material.warn_threshold` 实时计算。

**统计 `drink/maintenance/stats_service.py`**

- [ ] `summary`：只查 `statuses=[OrderStatus.COMPLETED]`；按 `created_at` 过滤，区间 `[since_ms, until_ms)`；`until_ms=None` 时查询不设上界，返回对象取 `clock.now_ms()`。
- [ ] `_combos`：分组键 `(base_id, tuple(sorted(addon_ids)))`；`label` 中加料按 ID 升序；排序键 `(-count, label)`，取前 5。
- [ ] 按小时固定 `timezone(timedelta(hours=8))`，只输出有数据的小时。
- [ ] `top_recipes` 与 `summary` 共用 `_combos`，只取前 `limit` 个。

**机器 `drink/maintenance/machine_simulator.py`**

- [ ] `_refresh` / `_progress_at`：`now - start_ms >= job_ms` 才 DONE；运行中 `progress = clamp((now-start)*100//job_ms, 0, 99)`，DONE 置 100，且单调不降。
- [ ] `start_job`：同一 `order_id` 已存在时直接返回；有故障或已有 RUNNING 任务时返回 `MACHINE_UNAVAILABLE`。
- [ ] `inject_fault`：`online=False`；RUNNING 任务立即 `FAILED`，`fault=code`。
- [ ] `clear_fault`：先 `_refresh()` 再 `_state()`，保证返回的 `busy` 是当前时刻的值。
- [ ] `_steps_for`：`ice > 0` 用“加冰”否则“加热”；`syrup > 0` 插“加糖”；任一 `pearl/pudding/coconut` > 0 插“加料”；接口没有温度字段，这是近似。
- [ ] `set_cups_left`：默认 `None`；`n <= 0` 时下一单返回 `MACHINE_UNAVAILABLE` 并注入 `OUT_OF_CUPS`。

**测试 `tests/contract/test_inventory.py`、`test_stats.py`、`test_machine.py`**

- [ ] MAC-05 三个 `test_real_*` 在 `"machine" not in system.real` 时 `pytest.skip`，reference 不误报。
- [ ] `test_clear_fault_returns_fresh_busy_state` 在 `clock.advance(JOB_MS)` 后断言 `busy=False`。
- [ ] `consume` 非法用量覆盖 `-1`、`1.5`；操作人覆盖 21 字符拒绝、20 字符接受。

**A 修改的 C 文件（`9a4df46`）**

- [ ] `inventory_service.py`：`restock` 四步同临界区；`operator.strip()` 长度 `[1, 20]`；`consume` 拒绝负数/小数。
- [ ] `machine_simulator.py`：`clear_fault` 返回前 `_refresh()`。
- [ ] 三处与 04 号文档 v0.4 对齐。

## 4. 审查中发现的 AI 错误和边界

- AI 第一次实现补货时没有加锁，容量检查和更新不是一个原子操作；深入测试用 Barrier 固定交错后复现，已改为锁内完成。
- `clear_fault` 最初直接返回 `_state()`，没有先结算制作进度；制作刚好结束时 `busy` 会短暂为 true，已修复。
- `consume` 最初只检查“不是整数或小于 0”，而 Python 的 `True` 是 `int` 子类，所以 `{'milk': True}` 会被当成 1 扣减。补货接口已经显式排除 `bool`，两处不一致。接口约定写的是“拒绝负数或非整数”，bool 是否算整数没有定义，本轮不改参考实现和正式实现，测试只覆盖负数和小数，作为已知边界记录，后续如需严格校验应同时改契约、参考实现和测试。
- 补 MAC-05 测试时，第一版试图对 reference 也断言步骤和杯子行为；参考实现只有一个步骤、也没有 `set_cups_left`，会误报。改为 real 专用、reference 跳过，保证“reference 永远全绿”。
- 2026-11-26 深入测试发现 `tests/deep` 里的回归用例会改写证据文件，后续执行时已用 git 恢复原样；C 的新测试放在 `tests/contract`，不改证据文件。
- `format.jpg` 最后一段的 TLS1.3、bcrypt、1000 并发、漏洞扫描是支付安全与性能的示例。C 的模块不处理支付、密码和个人隐私数据，因此记录中采用同等的“具体参数 + 量化口径 + 验收方式”写法，但不照搬这些指标；对应到 C 的验收是单进程并发范围、`[since_ms, until_ms)` 时间窗口、`[1, 20]` 操作人长度和 43/43 契约测试。
