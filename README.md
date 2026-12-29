# QDNA-ID — 本源量子平台移植版

原研究与公开 PoC 作者：**Osamah N. Neamah，Karabuk University**。论文：
[QDNA-ID: Quantum Device Native Authentication](https://arxiv.org/abs/2511.17692)。
本仓库将原 IBM 执行路径替换为本源量子 **pyqpanda3 0.5.1 / QCloudService**，
保留统计指纹、RSA/HMAC 签名、JSON 存储、Streamlit 分析界面和调度入口。

## 移植范围与实验含义

公开代码自述为简化 V0，**不等于论文的完整实验实现**。此版移植其原有的每轮 12 条二比特线路：
4 条 Bell、4 条 CHSH（设置 0/1/2/3 各一次）、4 条随机 RX/RY + CNOT。
保持门角度、随机种子到随机数的映射、线路顺序和计数对应关系。
论文中提及的 Ramsey、门压力、串扰等完整线路族和全部统计指标未在原公开代码中实现，
本次迁移也不将其标为已复现。

CHSH 使用 `S = E00 + E01 + E10 - E11`，理想值为 `2√2`。
`chsh_violation` 表示点估计 `abs(S) > 2`，等于 2 不算违背。
有限 shots 下还需置信区间与重复实验才能作统计判断。
**远程返回的 CHSH 数据不能单独证明服务没有使用模拟器，也不是无漏洞设备无关认证。**
这里的真机选择依赖平台的芯片元数据和任务记录；本地 RSA 签名证明文件完整性，
并非本源平台签发的硬件证明。

## 安装与密钥

Rocky Linux x86_64 服务器可直接使用 [Docker 部署说明](docs/docker-rocky.md)。
首次安装前请决定是否迁移原有签名密钥和实验数据。

推荐 Python 3.11。Windows PowerShell：

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

使用已有的 **`QC_API`** 环境变量，无需 IBM 账号或令牌。优先读当前进程变量，Windows 下
再读取用户级、系统级变量，兼容桌面程序尚未继承系统变量的情况。密钥不写入代码、
诊断输出或实验存档。若尚未配置，可在当前 PowerShell 设置：

```powershell
$env:QC_API = "<本源量子 API key>"
```

Linux/macOS 使用 `export QC_API="<本源量子 API key>"`。
`qdna_id.yml` 是与 pip 依赖相对应的 Conda 环境文件。

## 运行

先只查询连接与可用真机，不提交计算任务：

```powershell
.\.venv\Scripts\python.exe challenge.py --diagnose
.\.venv\Scripts\python.exe challenge.py --list
```

从实际返回的设备列表选择后端，例如：

```powershell
.\.venv\Scripts\python.exe challenge.py --backend PQPUMESH8 --shots 1024 --seed qdna-baseline-01
.\.venv\Scripts\python.exe -m streamlit run app.py
```

每轮默认将 12 条线路作为列表，通过 SDK 原生批量接口**一次提交，共用一个任务 ID**。
仪表盘的“提交方式”默认选择“批量提交”；`--shots` 为**每条线路**的 shots（256–1024），会使用平台计算额度。
开发与回归验证使用下方离线测试命令。真机示例和定时调度会产生费用，仅在明确决定开展付费实验后运行。
**平台限制：2026-12-24 的 `PQPUMESH8` 最小批量复测提交 2 条线路，仍仅返回 1 份计数。**
客户端已接通批量提交与恢复，但该设备尚未通过完整批量结果验证；再次提交仍可能产生费用。
返回不完整时程序保留 ID 并报错，不入库、不复制结果，也不自动改成 12 次付费提交。
待平台解决此返回问题后，可直接使用默认批量模式。需要使用已验证的逐线路执行路径时，
显式添加 `--submission-mode per_circuit`，或在仪表盘选择“逐线路提交（兼容模式）”。
逐线路模式的任务执行时间可能分散，跨平台实验应记录和考虑时间漂移。
本源平台将 `PQPUMESH8` 标为光量子计算机；如需与论文超导硬件对应，应从 `--list` 中
选择可实际提交的 `WK_C180*` 超导后端。不同架构的标定字段与噪声指纹不可直接等同。
当前验证按用户指示使用较快的 `PQPUMESH8`。此前指定的超导资源为 `WK_C180_3`，
已受理两条 Bell 任务，但尚未取得完整超导会话结果；本轮不再追加超导提交。
省略 `--backend` 时按 `QDNA_BACKEND` 环境变量或可用设备名的稳定顺序选择；
平台未提供队列长度，此处不声称选择了最短队列。

为比较设备噪声，默认按拓扑选取编号排序最前的可用相连物理比特对。
可用 `--qubits 3,4` 或 `QDNA_QUBITS=3,4` 固定比特，需保证在所选芯片上可用且相连。
同一设备跨轮比较时应保持比特对、种子、编译设置一致，并检查云端返回的实际映射。
`--seed` 或 `QDNA_SEED` 可固定种子；留空则每轮产生新种子。仪表盘同样支持输入固定种子。
默认开启映射、指定物理比特块，关闭线路优化、读出误差缓解和串扰抑制，
防止处理过程掩盖待测噪声。实际编译仍由平台执行，返回的映射线路会一起存档。

## 排队、失败与恢复

手动、定时、批量、逐线路和恢复任务默认每 5 秒查询一次，不设总等待时限。
如有需要，命令行可显式指定 `--timeout` 和 `--poll-interval`（秒）。
平台明确失败、已完成但结果不全或网络报错时保留检查点并结束等待。提交后立即保存任务 ID：

```text
qdna_jobs/QDNAID<UTC时间>_<随机后缀>.json
```

排队超时、网络中断或本地存档失败后，继续**同一轮实验**：

```powershell
.\.venv\Scripts\python.exe challenge.py --resume .\qdna_jobs\QDNAID<时间>_<后缀>.json
```

恢复使用保存的设备、shots、种子、比特对和提交方式，不允许通过命令行切换保存的提交方式。
批量模式仅查询已保存的一个任务，不重新提交；旧的逐线路会话仍兼容恢复，已有 ID 的线路只查询，
尚未提交的线路会继续提交。全部任务已有 ID 时，即使设备后来下线，也可查询已有任务。
不要把上例尖括号占位符直接当作路径。若首次提交阶段失败且 `job_ids` 全为空，不能恢复；
先检查平台任务历史，确认是否被受理，避免重复计费。
平台错误如 `resource is null` 会原样脱敏报告，设备“可见/可用”不保证该账号提交时有可分配资源。
程序不会自动换设备重试或改用模拟器。

显式请求平台 `probCount` 原始计数字段，并兼容 SDK 返回的十六进制态标签。
自动采集要求 12 份原始整数计数，每份总数等于 shots，不从概率补齐缺失线路。
批量模式记录任务内的线路/结果索引，逐线路模式记录各自任务 ID，
保证每条线路与计数对应；批量映射元数据按平台原始结构保存，不推测缺失的逐线路映射。

## 手动补传结果

在产生检查点的仪表盘打开 **结果补传**，选择目标会话，上传本源平台下载的已完成任务 JSON。
原页面若仍在等待，可在新页面打开同一仪表盘。已归档会话默认隐藏，勾选显示后只能比对计数。
也可以使用命令行离线补传，下面的文件名仅作示例。

```powershell
.\.venv\Scripts\python.exe challenge.py --resume qdna_jobs/QDNAID20261224105714_e25a560a.json --import-results FCDE9FFA64AC3D4BCFD3FFF7E7D3621D.json
```

- 补传不会联网、重新提交或取消任务。依据文件内部的 `taskId` 匹配检查点，按 `#1` 至 `#12` 排序。
  批量任务需要全部子任务，只有一份结果的文件不能恢复整轮。逐线路会话可分次上传各任务的单子任务文件。
- 原文件保存在 `qdna_jobs/imports/<会话编号>/`。逐线路会话未收齐时只暂存，可继续上传。
  单独使用 `--resume` 会复用已补传结果、查询剩余任务，且可能继续提交未运行的线路。
- 导出概率与检查点的采样次数须能唯一确定每个整数计数，绝对概率误差不超过 0.0000001，且每条总数必须等于 shots。
  存档区分原始计数、导出整数和由导出概率还原的计数，记录文件摘要和子任务编号。
  签名绑定本地导入结果，不证明上传文件来自平台。

## 实验存档和验证

```text
qdna_sessions/<backend>/
  QDNAID<时间>_<后缀>_raw.json
  QDNAID<时间>_<后缀>_features.json
  QDNAID<时间>_<后缀>_sign.json
```

原始文件保存整数计数、种子、12 条 OriginIR、SDK 版本、芯片拓扑与标定快照、
平台任务 ID、提交选项和平台返回的物理比特映射。快照为提交前查询的标定信息，
不等于平台保证的执行时实时标定。
RSA 签名同时绑定特征与整个 raw JSON 的 SHA-256，验证时检查原始文件哈希并重算特征。
历史 IBM 文件仍可读，其旧签名只覆盖原特征，不能追溯性地获得新格式的原始数据保护。

```python
from verification import verify
report = verify("qdna_sessions", "<backend>", "<QDNAID>")
print(report["ok"], report["checks"])
```

RSA 密钥默认加载/创建于 `qdna_keys/`。可通过 `QDNA_RSA_PRIV_PEM` 和
`QDNA_RSA_PUB_PEM` 指定已有私钥、公钥文件；独立验证时应指定可信公钥。
HMAC-SHA256 使用独立密钥，读取优先级为：`QDNA_HMAC_KEY` 环境变量、
`QDNA_HMAC_KEY_FILE` 指定的 UTF-8 文本文件、项目目录的 `qdna_keys/hmac.key`。
当前本地已配置默认密钥文件；命令行和仪表盘在新实验中自动启用 HMAC，无需更改启动命令。
密钥文件以 64 位十六进制随机文本存储，作为 UTF-8 密钥文本使用，不另行进行十六进制解码。
`QDNA_HMAC_KEY_ID` 可指定密钥标识；未指定时使用密钥摘要生成非敏感标识。
签名记录仅保存标识与签名，不包含 HMAC 密钥。不复用 `QC_API` 作为签名密钥。
缺少所有密钥来源时 HMAC 仍为可选；指定文件不可读或为空时会报错，避免静默停用签名。
`qdna_keys/` 已被 Git 忽略，请妥善备份密钥；更换密钥会影响历史 HMAC 验证。
历史上未启用 HMAC 的记录不会自动补签。已运行的仪表盘需刷新或重新启动以加载代码更新。
缺失 RSA 签名或公钥不会被报告为验证通过。签名验证与 CHSH 违背是两个独立的检查。

## 定时采集

运行 `.\.venv\Scripts\python.exe -m streamlit run app.py` 后，打开 **定时任务**。
设备默认留空，必须明确选择至少一台设备。设置采集间隔（分钟或小时）、固定种子、
每条线路的 shots 和提交方式，然后点击 **启动定时采集**。前端默认等待一个间隔后执行首轮，
勾选“启动后立即采集首轮”可立即开始。启动前会显示预计每轮真机任务数，运行期间持续使用额度。

同一仪表盘进程只运行一个计划，所有浏览器页面共享。刷新、关闭网页不会停止采集。
退出仪表盘进程后计划结束，重启时不会自动恢复。运行期间可查看下一次采集时间（UTC）、
当前设备和最近 20 条采集记录。要修改配置，请先点 **停止定时采集**。
停止后跳过尚未提交的线路和设备，并结束本地轮询。已发出的云端任务不会被取消，可稍后恢复或补传。
逐线路模式若只完成部分线路，可从错误信息中的检查点手动恢复。

每轮依次处理所选设备，设备间隔 30 秒。前一轮尚未完成时跳过重叠轮次。
设备不可用或采集失败时记录错误，不切换设备补跑。之后的计划仍会按时触发新一轮。
若使用 PQPUMESH8，请注意上文的批量返回限制。

也可以单独启动命令行调度器。它与仪表盘进程相互独立，**首轮立即执行**，用 Ctrl+C 停止。
请避免同时为相同设备启动两套计划。

```powershell
.\.venv\Scripts\python.exe config.py --backend WK_C180_3 --seed qdna-baseline-01
```

重复传入 `--backend` 可选择多台设备，省略时读取 `QDNA_BACKEND`，未指定设备则退出。
`--seed` 默认取 `QDNA_SEED` 或 `qdna-baseline-01`。命令行的 `QDNA_RUN_INTERVAL_HOURS`、
`QDNA_STAGGER_SECONDS`、`QDNA_SHOTS` 分别默认为 12、30、1024。

## 验证迁移

离线回归不访问云端、不消耗额度：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

覆盖理想 CHSH 值、随机门与原始数学语义的一致性、位序、种子重放、真实设备筛选、
原始计数校验、提交选项、失败/超时、不重复提交的恢复路径，以及存档签名和篡改检测。
批量回归还覆盖单次提交 12 条线路、结果顺序、缺失结果拦截、恢复不重交、双签名和旧逐线路兼容；
定时采集测试覆盖设备选择、固定种子、跨轮执行、刷新与停止，均使用模拟的真机调用。
本地模拟仅用于这些测试，生产采集入口仅允许真机。
实际云端验证状态见 [本次验证记录](docs/originq-validation.md)。

## 接口依据与引用

- [本源 QCloudService / QCloudOptions 官方接口](https://qcloud.originqc.com.cn/document/pyqpanda3-docs/zh/api/qcloud/service)
- [本源量子云计算教程](https://qcloud.originqc.com.cn/document/pyqpanda3-docs/zh/tutorial/cloud-computing)
- [本源 QCloudJob 官方接口](https://qcloud.originqc.com.cn/document/pyqpanda3-docs/zh/api/qcloud/job)
- [本源平台设备类型说明](https://qcloud.originqc.com.cn/en/ai/runtime_mcp)
- [原论文](https://arxiv.org/abs/2511.17692)

本项目原作者及原研究署名保持不变。使用与再分发受仓库 [LICENSE](LICENSE) 约束。
