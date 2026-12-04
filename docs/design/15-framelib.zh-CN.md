# 15 · 机架库

## 1. 目的

实验室里的小飞机是各种 FPV 机架。Relay 此前只有四个模拟机机型预设（`11` §8.1、`12` §2.2），换一种机架就要手填
轴距和桨径，也没有地方查某个机架的孔位、板厚。[Wren Frame Archive](https://www.wrenfpv.cn/) 收了 35 个机架的参数和
可拆解的三维模型。本版把它采集成 Relay 里的一份只读数据：人、接口和智能体都能查，模拟机可以直接按某个机架来飞。

## 2. 采集

`backend/tools/framelib_collect.py`，只用标准库，两步：

- `fetch`：读档案的目录，再逐个读机架的描述、零件清单和模型，以及缩略图和实拍照片，写到 `vehicles/frames/archive/`（在 git 里）。
  一次一个请求，请求之间停 0.7 秒；已有的文件不重复下载。
- `build`：从 `archive/` 生成 `backend/relay/framelib/catalog.json`、`vehicles/frames/CATALOG.md`，并把许可允许的模型复制到
  `backend/relay/framelib/models/<id>/`。`build --check` 在目录不是最新时以 1 退出。

`archive/` 里是网络上取来的文件：工具只解析 JSON 和 GLB，路径先校验（不接受 `..`、绝对路径），不执行其中任何内容。

`build` 做的事：

| 项 | 做法 |
|---|---|
| 参数 | `20\30.5` 这类写法拆成数值列表；“待补充”等记为未知；布局拆成种类和角度 |
| 电机位置 | 档案给出电机中心和机体的上、前方向；换算成机体轴（前、左、上）下相对中心的毫米坐标 |
| 几何 | 电机最大间距、前后轮距、前后距离、前臂夹角 |
| 板厚 | 机臂、层板类零件包围盒的最小边，只取 8 mm 以内的（桁架臂、立板不算） |
| 体积 | 模型里每个零件网格对原点的有向四面体体积之和；超过包围盒体积的结果丢弃 |
| 碳板约重 | 机臂、层板、主体、电机座类零件的体积 × 1.55 g/cm³；任一零件算不出体积就不给 |
| 许可 | 档案记为 CC0、CC BY 的模型可再分发；其余只记状态、许可和原始地址 |

34 个标了轴距的机架里，26 个的实测电机间距与标注相差不超过 0.3 mm，其余在 2 mm 以内，只有 MV5 差 9.2 mm
（标注 234，模型 243.2）；前臂夹角与标注的角度一致。这可作为提取正确的旁证。

## 3. 接口

只读，和其他状态读取一样不需要会话。

| 接口 | 说明 |
|---|---|
| `GET /library/frames` | `{source, notes, count, frames}`。筛选：`q`（名称、标签、设计师）、`layout`、`prop_min` / `prop_max`（寸）、`stack` / `motor`（孔位，mm）、`open_only` |
| `GET /library/frames/{id}` | 单个机架的全部数据，含 `parts`、`motors_mm` |
| `GET /library/frames/{id}/model` | GLB（毫米）。随 Relay 发布的，或操作员放进数据目录 `framelib/<id>/model.glb` 的；否则 404 |

模拟机的机型请求（`POST /sims` 的 `frame`、`PUT /sims/{id}/frame`、孪生档案的 `frame`）新增 `library: <id>`：
用该机架的 `sim_frame`，同时给出的其他字段优先。库里没有的 id 返回 `invalid_request`。

智能体侧：MCP 飞行服务与 Copilot 新增只读工具 `relay_frames`（`sticks` 等级下也可用）；`frame` 参数接受 `library`。
SDK：`library_frames(**filters)`、`library_frame(id)`、`set_frame(sim, library=...)`。

界面：模拟机检视器的机型编辑里多一行“从机架库选择”，选中后把数值填进表单，下面一行显示该机架的要点，
“应用”仍走原来的 `PUT /sims/{id}/frame`。

## 4. 模拟机机型怎么来的

档案只描述机架，没有电机、电池和整机重量。`sim_frame` 的轴距和桨寸取自档案，其余是本项目按桨寸给的典型装机：

| 桨 (寸) | 起飞重量 (kg) | 电池 |
|---|---|---|
| 2 | 0.095 | 2S 450 mAh |
| 2.5 | 0.15 | 3S 550 mAh |
| 3 | 0.24 | 4S 650 mAh |
| 3.5 | 0.33 | 4S 850 mAh |
| 5 | 0.68 | 6S 1300 mAh |
| 6 | 0.85 | 6S 1500 mAh |
| 7 | 1.15 | 6S 3000 mAh |
| 7.5 | 1.3 | 6S 3300 mAh |
| 8 | 1.6 | 6S 4000 mAh |
| 9 | 2.2 | 6S 5000 mAh |
| 10 | 2.6 | 6S 6000 mAh |

中间的桨寸线性插值。六轴、X8 按电机数放大重量和电池，仍按四旋翼物理飞。电机推力沿用预设的：选总推力与
“三倍重量”之比最接近 1 的预设，得到的推重比在 1.9 到 6.1 之间。真实的 5 寸竞速机推重比远高于此；模拟机的目的
是让尺寸和重量对，不是复现竞速手感。固件孪生仍按悬停油门参数换算推力（`11` §5），不受这张表影响。

## 5. 许可与边界

- 档案对各机架记的授权状态不同：2 个是 CC0、CC BY，1 个禁止商用，17 个“已开源但未说明许可”，15 个“未开源”或
  “待补充”，其中有商业产品的机架。CC0、CC BY 是档案的记载，原始页面拦截自动访问，未能在原站核实。
- 全部 35 个机架的模型和档案原件（描述、零件清单、拆解数据、缩略图、照片）在 `vehicles/frames/archive/`：项目负责人
  确认已取得授权（2026-12-01）。这些文件保留各自的条款，不适用 ANet Relay 的许可。
- 安装包带哪些模型见 §8。后端找模型的顺序：后端自带的（`backend/relay/framelib/models/`，CC0、CC BY 的两个，附署名）、
  安装包的 `resources/framelib/`、数据目录 `framelib/<id>/model.glb`、源码目录的 `archive/`。
- Relay 不在运行时访问档案站；下载模型访问的是本仓库。

## 6. 没有做的

- 舞台上按机架模型显示飞机：档案的模型只有机架，没有电机和桨，节点约定也和 Relay 的飞机模型不同（`12` §5.5）。
- 机架浏览界面（列表、拆解）；三维预览只在机型编辑器里有一个转台（§8）。
- 按真实布局（宽 X、DC 的前后轮距）计算力臂：物理模型仍是对称的四旋翼 X。`motors_mm` 已经在数据里。
- 从机架和选定的电机、电池估算整机重量。

## 7. 验收

- 0.6.3 的分发版与模型下载见 §8 末尾。

- `backend/tests/test_framelib.py`：目录完整、标注轴距与实测电机间距一致、只有许可允许的模型在仓库里；每个机架的
  `sim_frame` 都能通过物理模型校验且推重比在范围内；采集工具的数值解析、路径校验、电机几何和 GLB 体积（10 × 20 × 30 mm
  的盒子为 6 cm³）；筛选；接口，包括数据目录里的模型、按机架创建模拟机和改机型、未知 id。
- `web/src/twin/twin.test.ts`：机架填表与下发的请求体、要点文本。
- MCP、Copilot 的工具清单与数量测试。

## 8. 两种分发版与模型下载（0.6.3）

全部模型约 90 MB。0.6.3 起每个平台出两个包，功能和目录完全相同，只差自带的模型：

| 分发版 | 文件名 | 自带模型 |
|---|---|---|
| 轻量版 | `ANet-Relay-<版本>-<系统>-<架构>.<扩展名>` | 8 个：后端里的 Pragma 5、Forty 9，加 `scripts/dist.mjs` 里 `LIGHT_MODELS` 列的 6 个（每个尺寸级别一个） |
| 全量版 | `ANet-Relay-<版本>-full-<系统>-<架构>.<扩展名>` | `vehicles/frames/archive/` 的全部 35 个 |

- 打包：`node scripts/dist.mjs <平台> --edition light|full` 把该分发版的模型放到 `build/framelib/<id>/model.glb`
  （附 `edition.json`），`electron-builder.yml` 的 `extraResources` 带到 `resources/framelib/`。Electron 启动后端时
  设 `RELAY_FRAMELIB_DIR`。发布流程在同一次构建里先打轻量版再打全量版，发布前检查两种都在。
- 逐个下载：`POST /library/frames/{id}/model/fetch`（应用操作：操作员，或开了应用控制的会话）。地址是本仓库
  `raw.githubusercontent.com/ANetResearch/ANet-Relay/v<版本>/vehicles/frames/archive/<id>/model.glb`，取不到时
  再试 `main`；`RELAY_FRAMELIB_URL` 可换成别的镜像。文件大小和 SHA-256 必须与 `catalog.json` 的 `model.bytes`、
  `model.sha256` 一致才落盘（先写 `.part` 再改名），否则 502 `model_unavailable`，不留文件。已有的模型不重复下载。
- 删除：`DELETE /library/frames/{id}/model` 只删数据目录里下载的，随包的不动。
- 列表里每个机架的 `model.origin` 为 `packaged`、`downloaded` 或 `null`；`models: {available, downloaded}` 是汇总。
- 界面：机型编辑器选中机架后多一行“模型 · 1.4 MB · 已内置 / 已下载 / 未下载”，未下载时有“下载”，已下载的有
  “删除”；有模型时下面显示一个 150 px 高的三维转台（`web/src/twin/FramePreview.tsx`，按档案的 up / front 摆正，
  系统设置了减少动态效果时不转）。
- 智能体：SDK 有 `library_model_fetch()`、`library_model_remove()`；MCP 和 Copilot 没有加工具（模型对它们没有用处）。

验收：`backend/tests/test_framelib.py` 的 `test_models_download_one_at_a_time`（随包目录、下载并逐字节一致、无权限被拒、
校验不符被拒且不留文件、上游 404、删除）和 `test_model_addresses_follow_the_version`；`electron/test/autopilots.test.mjs`
的 `RELAY_FRAMELIB_DIR`；浏览器对真实后端：随包的 Mark4 显示转台，未下载的 VK7 点“下载”后从 GitHub 取到并显示，再删除。
