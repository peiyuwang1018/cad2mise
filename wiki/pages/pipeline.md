---
key: pipeline
title: 0.1 流程总览
section: Method
nav_order: 10
math: true
summary: 当前版本从 STEP 到计划的五个环节：读取装配树、把零件归成项、方向阻挡分析、五条先后规则、排序与分步。每一节对应一个源文件，最后列出三个输出文件和已知局限。
---

## 0. 总览 {#overview}

| 环节 | 源文件 | 输入 → 输出 |
| --- | --- | --- |
| 1. 读取 | `step_io.py` | STEP → 零件列表：名称、装配路径、位姿、三角网格、圆柱面轴线 |
| 2. 归项 | `semantics.py` | 零件 → 项：紧固件、外购单元、自制件 |
| 3. 阻挡 | `blocking.py` | 项的网格 → 方向阻挡关系 $$B_d(i,j)$$ |
| 4. 规则 | `plan.py` | 阻挡、接触、紧固件 → 带理由的先后约束 |
| 5. 排序 | `plan.py` | 约束 → 偏序 → 步骤；拆卸校验 |
| 输出 | `export.py` | `parts.json`、`assembly_plan.json`、`model.glb` |

<figure class="tfig">
<div class="flow" style="--cols:5" data-edges="step -> read; read -> items; items -> block; block -> rules; rules -> cyc; cyc -> topo; topo -> steps; steps -> check; check -> out">
<div class="fnode io" data-id="step" style="grid-area:1/1" data-note="一个 STEP 装配体文件。可以用 --only 只取其中一个子装配体。"><b>STEP</b><span>装配体文件</span></div>
<div class="fnode" data-id="read" style="grid-area:1/2" data-note="用 OpenCascade 的 XCAF 接口遍历装配树，累乘每一层的位姿，把零件划分成三角网格，并记下所有圆柱面的轴线（孔、轴、销）。见 §1。"><b>1 读取装配树</b><span>零件、位姿、网格、孔轴</span><code>step_io.py</code></div>
<div class="fnode" data-id="items" style="grid-area:1/3" data-note="把零件归成“项”：按标准号认出紧固件并给出所需扳手；被 --unit 匹配且互相接触的零件合成一个外购单元；其余是自制件。见 §2。"><b>2 归成项</b><span>紧固件 · 外购单元 · 自制件</span><code>semantics.py</code></div>
<div class="fnode" data-id="block" style="grid-area:1/4" data-note="对每个项和每个候选方向（6 个坐标方向加孔轴），用表面采样点发射线，判断它沿这个方向移动会不会撞上别的项。采样点先往内收 0.25 mm，避免重合曲面被误判。见 §3。"><b>3 方向阻挡</b><span>B<sub>d</sub>(i, j)，射线检测</span><code>blocking.py</code></div>
<div class="fnode" data-id="rules" style="grid-area:1/5" data-note="阻挡、紧固件、螺母、支撑、工具五条规则，每条约束都带一句中英文理由。见 §4。"><b>4 五条先后规则</b><span>每条约束带理由</span><code>plan.py</code></div>
<div class="fnode" data-id="cyc" style="grid-area:2/5" data-note="规则之间可能互相矛盾形成循环：找出强连通分量，把其中的约束整组丢掉并写进警告；再去掉能由别的约束推出的边，剩下的是偏序。"><b>5 去环 + 传递约简</b><span>剩下的是偏序</span></div>
<div class="fnode warn" data-id="topo" style="grid-area:2/4" data-note="对偏序做一次拓扑排序，并列时非紧固件优先、体积大的优先。偏序里只有“必须”的先后关系，所以连接件可以排在导轨前面，悬空。夹爪测试 §3.1。"><b>6 拓扑排序</b><span>并列时按体积挑</span></div>
<div class="fnode warn" data-id="steps" style="grid-area:2/3" data-note="每个非紧固件一步；紧固件并入它所接触的零件里最后装的那个的步骤。所以连接件的 M2×6 跟着导轨走了，手指叠层一步十几颗螺钉。夹爪测试 §3.3。"><b>7 分步</b><span>紧固件挂在最后一个依赖上</span></div>
<div class="fnode" data-id="check" style="grid-area:2/2" data-note="把顺序倒过来逐个拆，检查每个零件能否沿直线拆出，记下第一个可行方向（优先 +z），作为播放器里零件飞入的方向。拆不出的写进警告。"><b>8 拆卸校验</b><span>记下拆出方向</span></div>
<div class="fnode io" data-id="out" style="grid-area:2/1" data-note="parts.json（零件表）、assembly_plan.json（项、约束、偏序、步骤、警告）、model.glb（播放器用的模型）。见 §5。"><b>输出</b><span>计划、零件表、模型</span></div>
<p class="flow-note">把鼠标移到某一步上查看说明。前四步算出带理由的两两约束，后四步把约束变成步骤；橙色两步是夹爪测试中出问题的地方。</p>
</div>
<figcaption><b>图 1.</b> 0.1 的流程。先算出所有两两约束再排序，所以“已装部分连成一体、不会掉”这类对状态的要求无法表达（<a href="gripper-findings.html#causes">夹爪测试 §3</a>）。0.2 的正向规划见 <a href="design-v02.html#search">0.2 设计 §2</a>。</figcaption>
</figure>

原理部分（方向阻挡、偏序、为什么不能只给一条顺序）写在 Remibot 手册的[协作装配演示 §3](https://peiyuwang1018.github.io/remibot/guides/assembly-demo_CN/#algorithm)。本页只说明代码怎样实现。

## 1. 读取装配树 {#read}

`read_step` 用 OpenCascade 的 XCAF 接口读入 STEP，从根节点递归遍历装配树。每遇到一个引用节点，就把它的局部变换乘到累积变换上；到达叶子零件时，把形状移到装配位置，划分成三角网格，同时记下所有圆柱面的轴线。零件 id 是装配路径，例如 `gripper_with_connector:1/Gripper_New:1/MGN7R:1`，同名实例自动加后缀区分。

## 2. 归成项 {#items}

**项**是人一次拿起、处理的东西：

| 类别 | 识别方式 |
| --- | --- |
| 紧固件 | 名称里的标准号：ISO 4762、ISO 4032、ISO 7040、DIN 912 等，同时解析出规格（M3×12）和所需工具 |
| 外购单元 | 被 `--unit` 匹配、且彼此接触的零件合成一个项；名称带供应商料号（MGN、MSB、5909K1 等）的零件标为外购件 |
| 自制件 | 其余零件 |

接触关系用表面采样点的最近距离判断，阈值默认 0.2 mm（`--contact-tol`）。

## 3. 方向阻挡 {#blocking}

每个项的候选拆出方向是六个坐标方向，加上它的圆柱面轴线（去掉夹角小于 3° 的重复方向）。$$B_d(i,j)=1$$ 表示 $$i$$ 沿 $$d$$ 平移时会撞上 $$j$$。判断方法是从 $$i$$ 的表面采样点沿 $$d$$ 发射线，看是否进入 $$j$$；再从 $$j$$ 的采样点沿 $$-d$$ 发射线，看是否进入 $$i$$。命中数超过阈值才算阻挡。

采样点先沿法向往零件内部收进 0.25 mm。轴和孔这类本来重合的表面，两边网格划分不同，不收进的话会被误判成干涉。

## 4. 五条先后规则 {#rules}

记 $$i\prec j$$ 为“$$i$$ 先于 $$j$$ 装”。每条约束都保存它的来源，播放器和讲解里显示的就是这段理由。

| 规则 | 条件 | 例子 |
| --- | --- | --- |
| 阻挡 | 在基件留给 $$i$$ 的候选方向中，$$j$$ 单独挡住了全部，则 $$i\prec j$$ | 轴承 $$\prec$$ 端盖 |
| 紧固件 | 紧固件在它接触的所有零件之后 | 端盖 $$\prec$$ 螺钉 |
| 螺母 | 螺母在它的螺钉之后 | 螺钉 $$\prec$$ 螺母 |
| 支撑 | 只接触一个非基件零件 $$j$$ 的零件，在 $$j$$ 之后 | 电机 $$\prec$$ 同步轮 |
| 工具 | 某个零件占据了拧螺钉所需的扳手空间，螺钉在它之前 | 螺钉 $$\prec$$ 桥架 |

扳手空间近似为螺钉头上方的一个圆柱，长度和半径取扳手的尺寸。

## 5. 排序、分步与输出 {#outputs}

1. **去环。** 规则之间可能矛盾，形成循环。找出强连通分量，丢掉其中的约束，并在警告里列出涉及的零件。
2. **传递约简。** 去掉能由其他约束推出的边，剩下的就是 `order`。
3. **排序。** 对偏序做一次拓扑排序。并列时非紧固件优先，再按体积从大到小。
4. **分步。** 每个非紧固件一步；紧固件并入它所依赖的零件里最后装的那一个的步骤。
5. **拆卸校验。** 把顺序倒过来逐个拆，检查每个零件能否沿直线拆出，记下第一个可行方向，作为播放器里零件飞入的方向（优先 $$+z$$）。拆不出的零件写进警告。

<figure class="tfig">
<iframe class="viewer-embed" src="assets/viewer/index.html?dir=../plans/housing_example/" title="箱体例子的分步播放器" loading="lazy"></iframe>
<figcaption><b>交互.</b> 箱体例子的计划，由下表的 <code>assembly_plan.json</code> 和 <code>model.glb</code> 驱动。第 3 步端盖和螺钉从上方飞入，右侧“为什么在这一步”是阻挡约束的理由；第 4 步铭牌只依赖第 1 步。 <a href="player.html">在播放器页面查看</a>，或<a href="assets/viewer/index.html?dir=../plans/housing_example/">全屏打开</a>。</figcaption>
</figure>

| 文件 | 内容 |
| --- | --- |
| `parts.json` | 每个零件实例：id、装配路径、尺寸、体积、所属的项 |
| `assembly_plan.json` | 项、带理由的约束、约简后的偏序、步骤、警告；格式见 `schemas/assembly_plan.schema.json` |
| `model.glb` | 每个项一个节点，按类别着色，播放器读取它 |
| `graph.json` | 0.2 的关系图（12-11 加入）：零件之间的连接（螺钉固定、压入、转动副、移动副、胶粘、接触）及其来源，见 [0.2 设计 §11.1](design-v02.html#layers-graph) |

## 6. 已知局限 {#limits}

[夹爪测试](gripper-findings.html)暴露了这一版的主要问题：

- 偏序只记录几何上**必须**的先后关系，拓扑排序在并列时只看体积，会产生悬空零件和侧向插入（[§3.1](gripper-findings.html#partial-order)）；
- “优先 $$+z$$”用的是 CAD 坐标，与装配时的朝向无关（[§3.2](gripper-findings.html#up)）；
- 紧固件挂在最后一个依赖上，而不是它压住的零件上（[§3.3](gripper-findings.html#fastener-step)）；
- 没有连通性、稳定性和子装配体（[§3.4](gripper-findings.html#connectivity)）；
- 只有两两约束，析取约束（“先拆 A 或先拆 B”）只给警告。

改进方案见 [0.2 设计](design-v02.html)。
