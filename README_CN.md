# cad2mise

**cad2mise**：从一个 CAD 装配体，得到给装配者的 *mise en place*——哪个零件放在哪里、按什么顺序装、用什么工具、在哪一步检查。

[English](README.md)

*Mise en place* 是厨房里的规矩：开火之前，所有东西都备好、放到位。cad2mise 读入一个 STEP 装配体，为一个没人见过的产品做同样的准备：零件之间的先后约束、分步计划、每一步的工具，以及每条约束的理由。它是 [Remibot 协作装配演示](https://peiyuwang1018.github.io/remibot/guides/assembly-demo_CN/)的离线部分；在线部分（感知、任务调度、机械臂备料）读取它输出的 `assembly_plan.json`。

状态：**0.1，早期。** 下面的规则在答案已知的小装配体上测试通过。带闭环连杆的真实装配体仍会出现循环约束（见“已知局限”）。

## 安装

```bash
uv venv && uv pip install -e ".[dev]"      # 或者 pip install -e ".[dev]"
```

需要 Python 3.10 或更新版本。CAD 内核是 OpenCascade，通过 `cadquery-ocp` 调用；`cadquery` 只在生成测试装配体时需要。`pip install -e ".[fast]"` 会装上 Embree（`embreex`）做射线求交，阻挡分析和检查快 10–20 倍。

## 使用

```bash
cad2mise assembly.step -o out/                       # 默认参数生成计划
cad2mise assembly.step --summary                     # 只按类别列出零件，不规划
# 只看一个子装配体，两个外购件各按一体处理，并指定基件
# （默认基件是最低的零件，并列时取最大的）
cad2mise gripper.step -o out/ --only "*Gripper_New:1/*" \
    --unit "*Servo:1/*" --unit "*MGN7*" --base "零部件1"
# 同样的设置写在项目配置里，配置还能写 CAD 看不出来的连接（胶粘、舵机输出）
cad2mise gripper.step -o out/ --config eval/gripper/config.yaml
# 把计划和人写的标准答案对比打分
cad2mise-eval out/ eval/gripper/reference.yaml
# 逐步检查计划：放入、接触、固定、工具、后续零件（写出 out/check.json）
cad2mise-check gripper.step --config eval/gripper/config.yaml --plan out/assembly_plan.json
# 检查手写的顺序，并写出播放器能打开的计划
cad2mise-check gripper.step --config eval/gripper/config.yaml --sequence eval/gripper/sequence.yaml \
    -o out_ref/ --model out/model.glb
```

`out/` 中的输出：

| 文件 | 内容 |
| --- | --- |
| `parts.json` | 每个实体：id、装配路径、尺寸、体积、所属的项 |
| `assembly_plan.json` | 项、带理由的先后约束、约简后的偏序、步骤、警告；格式见 [`schemas/assembly_plan.schema.json`](schemas/assembly_plan.schema.json) |
| `model.glb` | 每个项一个节点，按类别着色（自制件、外购件、紧固件） |
| `graph.json` | 零件之间的连接及其来源：螺钉固定、压入（确认前是候选）、转动副、移动副、胶粘、接触 |

## 查看计划

`viewer/index.html` 逐步播放计划：当前步骤的零件沿拆出方向飞入，已装的零件保留，未装的半透明；右侧面板显示步骤说明、所需工具和这一步每条先后约束的理由。它需要一个本地网页服务器（浏览器不允许直接读取 `file://` 下的文件），并需要联网加载 three.js：

```bash
cad2mise tests/fixtures/out/housing_example.step -o out/housing_example
python -m http.server 8000
# 然后在浏览器打开 http://localhost:8000/viewer/?dir=../out/housing_example/
```

← / → 切换步骤；拖动旋转，右键拖动平移，滚轮缩放。

## 先后约束怎么来

先把零件归成**项**，也就是人一次拿起、处理的东西：紧固件按名称中的标准号识别（ISO 4762、ISO 4032、DIN 912 等）；被 `--unit` 匹配且彼此接触的零件合并成一个外购单元（导轨和滑块、舵机）。

每个项的候选拆出方向是六个坐标方向，加上它的圆柱面轴线。方向阻挡 `B_d(i, j)` 用表面采样点的射线判断：`i` 上的点沿 `d` 移动时进入 `j`，或者 `j` 上的点沿 `-d` 移动时进入 `i`。采样点先向自身内部收进 0.25 mm，这样网格划分不同的重合曲面（轴和孔）不会被当成干涉。

先后规则（`i -> j`：`i` 先于 `j` 装），每条都在 `constraints[].text` 中保留理由：

| 规则 | 含义 |
| --- | --- |
| 阻挡 | 在基件留给 `i` 的拆出方向中，`j` 挡住了全部，所以 `j` 必须先拆 |
| 紧固件 | 紧固件在它接触的所有零件之后装 |
| 螺母 | 螺母在它的螺钉之后装 |
| 支撑 | 只接触另一个零件（不是基件）的零件，要等那个零件先装 |
| 工具 | 如果某个零件会占据扳手需要的空间，螺钉要在它之前拧 |

紧固件并入它所依赖的最后一个零件的步骤。最后把顺序倒过来，检查每一步能否沿直线拆出。

## 测试

```bash
pytest
```

`tests/fixtures/build_fixtures.py` 用 CadQuery 生成三个答案已知的 STEP 装配体：

| 测试件 | 预期 | 检验 |
| --- | --- | --- |
| `housing_example` | 箱体 → 轴承 → 端盖 → 4 颗螺钉；箱体 → 铭牌 → 螺钉；两支互不相关 | 阻挡、紧固件、独立支路 |
| `motor_bracket` | 支架 → 电机 → {4 颗螺钉、同步轮}；螺钉和同步轮互不相关 | 紧固件归组、支撑、每步的内六角扳手 |
| `tool_access` | 底座 → 螺钉 → 桥架 | 工具可达 |

## 已知局限

- **只有两两约束。** “先拆 A 或先拆 B”这类析取约束和子装配体不做判断，只给出警告。这些情况需要完整的规划器，例如 [Assemble Them All](https://github.com/yunshengtian/Assemble-Them-All) 或 [ASAP](https://asap.csail.mit.edu)（未包含；复制代码前先确认它们的许可）。
- **闭环连杆和叠层结构。** 在 Remibot 夹爪上（101 个实体，69 个紧固件），计划大约一分钟算完，但手指叠层的一部分形成了由紧固件、支撑和工具约束组成的循环，中间连杆和舵机在规划顺序下找不到直线拆出路径。警告中会列出涉及的零件。
- **名称只是线索。** 紧固件和外购件靠名称识别，叫“Body1”的零件得不到语义。作转轴用的台阶螺钉（如 MSB04-10）目前算外购件，不算紧固件。
- **还没有稳定性检查。** 只靠重力放着的零件不会被检查是否会掉。

## 下一步

在 Remibot 夹爪上的测试表明，0.1 只保证“几何上不冲突”，不保证“人会这样装”：有悬空的零件、沿轴向插入的导轨、归错步骤的螺钉。0.2 改为正向规划：从基件开始，每一步都经过检查再往前走。

1. 已完成：夹爪标准答案和评价脚本（M0）；螺纹、压入、胶粘、运动副的关系图（M1）；逐步检查器，检查沿首选方向放入、接触、重力下的固定、分级的工具可达和后续零件，必要时让机构动一动（推开滑块、转动曲柄）腾出空间（M2）。按标准答案手写的夹爪顺序全部通过，0.1 的计划 27 步里 16 步出错；
2. 下一步：在检查器上做正向规则规划器，取代 0.1 的拓扑排序（M3），再做 LLM 规划器与之对比（M4）；
3. 以后：闭环的安装位形、可选模块与并行支路、组件配方（线轨、销轴连接、舵机）。

分析和设计写在手册里（见下）。

## 手册

手册网址：<https://peiyuwang1018.github.io/cad2mise/>。内容包括快速开始、分步播放器、0.1 流程总览、检查器、夹爪测试、0.2 设计、参考资料和按日期记录的工作日志，目前只有中文，英文版随后补上。源文件在 `wiki/`；`python tools/build_wiki.py` 生成到 `site/`，`tools/publish_wiki.sh` 把生成结果提交到 `gh-pages` 分支。

## 许可

MIT，见 [LICENSE](LICENSE)。不要提交真实的客户或供应商 CAD：`.gitignore` 排除了所有 STEP 文件和 `local/` 文件夹。
