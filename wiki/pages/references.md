---
key: references
title: 参考资料
section: Project
nav_order: 31
math: true
summary: 读过的论文和资料：每篇做了什么、对 cad2mise 有什么用，以及读到了什么程度。分为经典装配规划、物理仿真规划、LLM 与装配和 CAD、零件连接学习四组。
---

## 0. 说明 {#about}

每条注明阅读程度：**正文**表示读过全文的方法部分；**摘要**表示只读了摘要、项目页或页面上的概述，结论以原文为准。新读的资料加在对应分组的末尾，并在[工作日志](roadmap-log.html)里记一笔。

| 分组 | 回答的问题 |
| --- | --- |
| [1. 经典装配规划](#classic) | 先后关系从哪里来，怎样表示所有可行的计划 |
| [2. 物理仿真规划](#physics) | 怎样保证计划在几何和物理上可行 |
| [3. LLM 与装配、CAD](#llm) | 语言模型在哪个环节有用，怎样和确定性的检查配合 |
| [4. 零件连接与其他](#joints) | 怎样从 CAD 认出零件之间的连接方式 |

## 1. 经典装配规划 {#classic}

### Wilson & Latombe：非方向阻挡图 {#ndbg}

R. H. Wilson, J.-C. Latombe, *Geometric reasoning about mechanical assembly*, Artificial Intelligence 71(2), 1994。阅读程度：摘要。

- **做了什么：** 指出零件几何加相对位置并不直接给出装拆运动所需的信息，提出非方向阻挡图（NDBG）描述装配体的内部结构，并给出从几何模型计算它的方法。
- **对本项目：** cad2mise 的方向阻挡 $$B_d(i,j)$$ 就是这一思路的简化版（只取有限个候选方向）。0.2 的“首选方向上的阻挡”是在它上面加了经验。

### Homem de Mello & Sanderson：AND/OR 图 {#andor}

L. S. Homem de Mello, A. C. Sanderson, *AND/OR graph representation of assembly plans*, IEEE Transactions on Robotics and Automation 6(2), 1990。阅读程度：摘要。

- **做了什么：** 用 AND/OR 图紧凑地表示一个产品所有可能的装配计划，节点是子装配体，超边是把两个子装配体合在一起的操作。
- **对本项目：** 0.2 输出的“偏序加模块”是 AND/OR 图里的一条路径。装配者不按计划顺序装时，监测要判断的是有没有违反先后关系，而不是有没有偏离某条固定顺序。

### 12-13 补读：经典理论里的几块基石 {#classic-1213}

| 工作 | 要点 | 对 cad2mise 的意义 | 阅读程度 |
| --- | --- | --- | --- |
| Bourjault 1984；De Fazio & Whitney 1987，*Simplified generation of all mechanical assembly sequences*，IEEE J. Robotics & Automation 3(6) | 联系图（liaison graph）加先后关系问题：每条联系问两个"能否在……之前"的问题，由回答推出全部可行顺序 | 先后关系本来就是"零件间的联系"层面的事实，不是一步步试出来的 | 摘要 |
| Halperin, Latombe, Wilson 2000，*A general framework for assembly planning: the motion space approach*，Algorithmica | 把运动空间划分成单元，每个单元里阻挡关系不变；任何不和其余部分碰撞的刚性子集都能直接读出来，覆盖单步平移、多步平移和无穷小运动 | 子装配体（台面组件）是这个框架自然的输出，不需要我们逐类手写"轴组件、轴承座组件、螺钉串" | 摘要 |
| Latombe & Wilson 1995，*Assembly sequencing with toleranced parts*，Sandia SAND94-3124 | 名义几何可行不等于实际可行；考虑公差后，求对所有公差内实例都可行的顺序 | 正好对应"零间隙横塞"和 0.25 mm 内缩的问题：应该是一条公差层面的规则，而不是补丁 | 摘要 |
| Jones & Wilson 1996，*A survey of constraints in automated assembly planning*，ICRA；Jones, Wilson, Calton 1998，*On constraints in assembly planning*，IEEE T-RA | 把约束分成：必须满足的要求、要优化的指标、给规划器的建议；战略层与战术层；制造要求与规划器自身的需要 | 我们的代价表把"可行性存疑"和"偏好"混在一起，这正是要分开的地方 | 摘要 |
| Wilson 1998，*Geometric reasoning about assembly tools*，Artificial Intelligence 98 | 工具的"使用体积"加放置约束，工具能否使用变成一次干涉查询；调研了上百种工具 | 我们的工具射线是它的简化版，方向是对的 | 摘要 |
| Mantripragada & Whitney 1998，*The Datum Flow Chain*，Research in Engineering Design 10 | 把连接分成两类：传递定位约束的"配合"（mate）和只提供支撑的"接触"（contact）；装配顺序要和定位逻辑一致 | 从第一性原理看，装配是一步步建立定位约束的过程；连接类型应该是模型里的一等公民 | 摘要 |
| Lee 1994，*Subassembly identification and evaluation for assembly planning*，IEEE T-SMC 24；Lee & Yi 1993 子装配体稳定性 | 从联系图递归分解为子装配体；不可分的零件先合并；按稳定性、方向性、可操作性评价，AO* 搜索 | 台面组件、"先合并不可分的零件"都是 30 年前就系统化的做法 | 摘要 |
| Horváth, Kis, Kovács, Fekula 2021，*Assembly planning by disjunctive programming and geometrical reasoning*，SZTAKI | 上层用混合整数规划选任务、顺序、工具和夹具；下层做碰撞检测，碰撞变成"这几个对象至少一个不在场"的析取约束反馈给上层，循环到无碰撞 | 另一种架构：几何检查只负责产生约束和解释，搜索交给求解器 | 正文概述 |
| Cebulla 2024，*Assembly Sequence Planning Using Deep Learning Approaches*，KIT 博士论文（Asfour 组） | 归纳先后关系的四个来源：专家、相似案例、CAD 可行性检查、学习预测；方法是拆卸法加 GNN 引导搜索、MCTS | 同在 KIT（H²T）；先后关系来源的分类可以直接用 | 前两章概述 |

## 2. 物理仿真规划 {#physics}

### Assemble Them All {#atl}

Y. Tian 等，*Assemble Them All: Physics-Based Planning for Generalizable Assembly by Disassembly*，ACM TOG（SIGGRAPH Asia）2022。[arXiv](https://arxiv.org/abs/2211.03977)。阅读程度：摘要。

- **做了什么：** 在物理仿真里用拆卸法规划，处理平移和旋转装配（螺钉、榫卯），并公开了一个由数千个真实 CAD 装配体组成的基准。
- **对本项目：** 几何可行性的参照和评估基准。它的输出是机器人可执行的路径，不考虑人的习惯和工具空间。

### ASAP {#asap}

Y. Tian 等，*ASAP: Automated Sequence Planning for Complex Robotic Assembly with Physical Feasibility*，ICRA 2024。[arXiv](https://arxiv.org/abs/2309.16909)。阅读程度：摘要。

- **做了什么：** 在 Assemble Them All 的基础上加入重力稳定性：每个中间子装配体在支撑面和有限个夹持零件的条件下要保持稳定；用树搜索加图神经网络引导，提高效率。
- **对本项目：** 0.2 §5.1 的稳定性检查来自同一个问题。我们用线性规划近似，它用物理仿真。学习只用来给搜索排序，可行性仍由检查保证，这个分工和 0.2 一致。

### End-to-End Autonomous Generation of Human Assembly Plans {#vonarx}

F. A. von Arx, M. Schlafly, M. D. Fuge，2026-10。[arXiv:2610.09781](https://arxiv.org/abs/2610.09781)。阅读程度：摘要。

- **做了什么：** 输入只有网格装配体，没有连接信息和紧固件标注；输出分步装配手册，或者装不出来时的失败报告和设计建议。序列由物理仿真中的拆卸得到，用体现装配友好性（DfA）原则的代价函数打分；多模态 LLM 负责写手册、标注工具和给出设计反馈。在 136 个 5–30 个零件的装配体上，比“总是先拆最外面的零件”的基线减少 35% 的模拟装配时间；工具选对的步骤占 88.6%。
- **12-13 读了方法部分：** 拆卸法，在物理仿真里检查三件事：有无碰撞路径、工具能否施加、剩余部分在最多扶住两件时是否稳定。束搜索（k=4），代价是五项 DfA 指标（少翻面、自上而下、步间距离近、自由度不受限、少扶持）的加权和；权重先手定，再用 TPE 对一个机械臂时间代理指标优化。子装配体从拆卸检查得到的阻挡矩阵里枚举，只到两层。作者明确说：故意不用学习的策略，因为没有"顺序—人工时间"的数据，而可解释的代价项能追溯到 DfA 原则、能重新加权。局限：约 30 个零件以内，只有刚体，卡扣和靠摩擦的连接不处理，子装配体方向只限坐标轴。
- **对本项目：** **目标和我们最接近，需要优先读全文。** 从摘要看，它没有提到活动件、安装位形和在线引导，这三点可能是 cad2mise 的差异所在，要读完正文再下结论。

## 3. LLM 与装配、CAD {#llm}

### GOPR-CAD {#gopr}

Y. Pang, Y. Li, X. Yue, L. Zheng，*GOPR-CAD: Graph-of-Operations Progressive Reasoning for CAD Generation*，AAAI 2027。[arXiv:2611.11470](https://arxiv.org/abs/2611.11470)，[项目页](https://pangyt233.github.io/GOPR-CAD/)，[代码](https://github.com/pangyt233/GOPR-CAD)。阅读程度：摘要和项目页。

- **做了什么：** 文本生成 CAD。语言模型作为决策者，在封装好的 CAD 操作上逐步搭出一张可执行的操作图；确定性编译器把操作图转换成 CAD 模型。不需要额外训练，可以换用不同的语言模型。在 300 个来自《机械手册》的标准零件需求（MHCAD）上结构成功率 82.7%。
- **对本项目：** 分工可以直接借鉴：LLM 在封装好的装配动作上做规划，确定性的检查器负责验证几何和物理（[0.2 设计 §11.3](design-v02.html#llm)）。它的“特征—关系—参数—验证”分步过程，对应我们的“零件角色—关系图—装配动作—检查”。

### CADMate {#cadmate}

J. Chen 等，*CADMate: Generating CAD Assembly Plan with Geometric Chain-of-Thought and Spatial Physical Rewards*，ACL 2026。[ACL Anthology](https://aclanthology.org/2026.acl-long.834/)。阅读程度：摘要。

- **做了什么：** 把 CAD 装配定义为参数化动作预测：给定参考设计图和拆散的零件，多模态 LLM 逐个预测零件的 6 自由度变换。分三阶段训练（CAD 领域适应、几何思维链、空间与物理奖励），并构建了 4.5 万个装配体的数据集，效果超过 GPT-5 等通用模型。
- **对本项目：** 端到端学习路线的代表。它预测的是零件放到哪里（位姿），不是人按什么顺序、用什么工具装，可以作为对照。

### Timmermann：相似产品的 AI 装配与拆卸规划 {#timmermann}

D. Timmermann，*KI-basierte dynamische Montageplanung und Demontageplanung von ähnlichen Produkten*，KIT 博士论文（FZI，评阅人 Dillmann、Fleischer），2026。[KITopen](https://publikationen.bibliothek.kit.edu/1000193182/181010895)。阅读程度：前言和概述。

- **做了什么：** 从 STEP AP214 自动建立知识图谱（几何、尺寸、公差、材料），LLM 据此为新的产品变体生成无碰撞的装配序列；验证算法和视觉语言定位模块检查结果并反馈给 LLM。提出“装配可供性”（affordance，按 DIN 8580 的接合方式分类），由语义规划器把序列细化成机器人单元可执行的符号计划。前提假设包括：要求可行但不要求最优；只针对已知产品的变体。
- **对本项目：** “知识图谱 + LLM + 验证反馈”和 0.2 §11 的思路很接近，而且同在卡尔斯鲁厄。差别在于它面向机器人单元和已知产品的变体，我们面向人和没见过的产品。值得读第 5、6 章，并考虑联系作者或 FZI 的相关组。

### 其他 LLM 装配工作 {#llm-other}

| 工作 | 要点 | 阅读程度 |
| --- | --- | --- |
| [D-RMGPT](https://arxiv.org/abs/2408.11761)（2024） | GPT-4V 识别当前装配状态，GPT-4 规划下一个零件并让机器人递送；装配者偏离建议顺序时能调整。先后关系人工给出 | 摘要 |
| [CoViLLM](https://arxiv.org/abs/2603.11461)（MSEC 2026） | 深度相机定位 + 识别新零件 + LLM 按操作员的自然语言指令动态生成装配序列，在 NIST 装配板上验证 | 摘要 |
| [Automated Assembly Instruction Generation from CAD Models Using Grounded LLMs](https://arxiv.org/abs/2610.11896)（2026-10） | 人在回路的装配说明生成；顺序来自约束记录建的先后图加一次拓扑排序，几何干涉留作补充验证 | 摘要 |
| [Procedura](https://arxiv.org/abs/2608.26238)（2026） | 智能体生成 3D 模型：每个零件带有与已放零件之间的类型化配合，零件列表按装配图的拓扑顺序排列 | 摘要 |
| [BrickGPT](https://arxiv.org/abs/2505.05469)（2025） | 自回归生成乐高模型，推理时做有效性检查和物理感知的回滚，保证可搭建、稳定 | 摘要 |

共同的经验是：LLM 单独一次给出的计划常常不可行，配上外部验证和反馈修正后好得多。

### 面向人的装配说明 {#human}

| 工作 | 要点 | 阅读程度 |
| --- | --- | --- |
| Agrawala 等 2003，*Designing effective step-by-step assembly instructions*，SIGGRAPH；Heiser 等 2004，认知设计原则的识别与验证 | 从认知心理学实验总结装配说明的原则，并据此自动生成步骤；和工厂说明书相比，装配时间平均少 35%，错误少 50% | 摘要 |
| Wang 等 2022，*IKEA-Manual*，NeurIPS 数据集 | 102 件宜家家具的 3D 零件和官方说明书，标注了装配计划（层次结构）和步骤对应 | 摘要 |

我们的用户是人，评价标准应该来自人写的说明书和人做的实验，而不是机械臂的时间。

## 4. 零件连接与其他 {#joints}

### JoinABLe {#joinable}

K. D. D. Willis 等，*JoinABLe: Learning Bottom-up Assembly of Parametric CAD Joints*，CVPR 2022。阅读程度：摘要。

- **做了什么：** 利用参数化 CAD 文件里本来就有的弱监督，学习两个零件之间怎样连接，不需要类别标签或人工指导；同时发布 Fusion 360 Gallery 装配数据集，包含配合、接触面、孔和装配图结构。
- **对本项目：** 0.2 关系图的“配合层”（螺钉固定、压装、销–孔、导轨–滑块）目前靠规则识别。这类方法和数据集可以在以后替代或补充规则。
