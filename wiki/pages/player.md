---
key: player
title: 分步播放器
section: Start here
nav_order: 2
summary: 在手册里直接查看 cad2mise 生成的分步计划：零件沿拆出方向飞入，右侧是每一步的说明、工具和先后约束的理由。可以在几个示例之间切换。
---

点上方的示例切换计划。点一下画面后用 ← / → 切换步骤；拖动旋转，右键拖动平移，滚轮缩放；右上角 EN / 中 切换语言。橙色是当前步骤，半透明是还没装的零件。

<div class="player-tabs">
<a href="assets/viewer/index.html?dir=../plans/housing_example/" target="player-frame">箱体例子</a>
<a href="assets/viewer/index.html?dir=../plans/motor_bracket/" target="player-frame">电机支架</a>
<a href="assets/viewer/index.html?dir=../plans/gripper-v01/" target="player-frame">夹爪 · 0.1 计划</a>
</div>

<iframe class="viewer-embed player" name="player-frame" src="assets/viewer/index.html?dir=../plans/gripper-v01/" title="分步播放器"></iframe>

<p class="viewer-hint"><a href="assets/viewer/index.html?dir=../plans/gripper-v01/">在新窗口中全屏打开</a> · 播放器需要通过网址或本地网页服务器打开（<code>python -m http.server -d site 8001</code>），直接双击 html 文件时读不到模型。</p>

## 示例 {#examples}

| 示例 | 内容 | 看什么 |
| --- | --- | --- |
| 箱体例子 | 箱体、轴承、端盖和 4 颗螺钉、侧面铭牌 | 第 3 步端盖必须在轴承之后（阻挡）；第 4 步铭牌只依赖第 1 步，两条支路互不相关 |
| 电机支架 | 支架、电机和 4 颗螺钉、同步轮 | 同步轮只靠电机轴托着（支撑规则）；电机在支架背面，要转过去看 |
| 夹爪 · 0.1 计划 | Remibot 夹爪，27 步 | 0.1 算法的问题：第 3–4 步连接件悬空，第 5–6 步导轨沿轴向插入，第 26 步一步 20 颗紧固件。分析见[夹爪测试](gripper-findings.html) |

0.2 的规划器（[正着装](design-v02.html#search)）实现后，这里会加上新的夹爪计划，和 0.1 的放在一起对照。
