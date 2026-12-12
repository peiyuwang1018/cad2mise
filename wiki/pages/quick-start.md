---
key: quick-start
title: 快速开始
section: Start here
nav_order: 1
summary: 安装 cad2mise，跑通测试，在三个测试装配体和夹爪上生成计划，并在浏览器里逐步查看。命令都在 macOS 的终端里执行，每一步说明它做了什么、应该看到什么。
---

## 0. 准备 {#prepare}

| 需要 | 说明 |
| --- | --- |
| Python 3.10 或更新 | 终端里输入 `python3 --version` 查看 |
| `uv`（可选） | 更快的 Python 环境工具；没有也可以用 `pip` |
| 浏览器 | 播放器用到 WebGL，Chrome、Safari、Firefox 都可以 |
| 网络 | 安装依赖、播放器加载 three.js 时需要 |

下面所有命令都在仓库文件夹里执行。先进入它：

```bash
cd ~/Documents/"HIWI work"/cad2mise
```

路径里有空格，所以 `"HIWI work"` 要加引号。

## 1. 安装 {#install}

```bash
uv venv && source .venv/bin/activate
uv pip install -e ".[dev]"
```

- `uv venv` 在仓库里建一个独立的 Python 环境 `.venv/`，装的包不会影响系统里的 Python；
- `source .venv/bin/activate` 激活它，之后终端提示符前面会出现 `(cad2mise)`；
- `-e ".[dev]"` 以可编辑方式安装：改了 `src/` 里的代码不用重装，`[dev]` 额外装上测试用的 `pytest`、`cadquery`。

没有 `uv` 的话，用 `python3 -m venv .venv`、`source .venv/bin/activate`、`pip install -e ".[dev]"` 三条命令代替。

每次新开终端都要重新 `source .venv/bin/activate`。

## 2. 跑测试 {#tests}

```bash
pytest -v
```

应该看到 7 个 `PASSED`。第一次运行要加载 OpenCascade，大约 20 秒；之后会快很多。

## 3. 在测试件上生成计划 {#fixtures}

```bash
python tests/fixtures/build_fixtures.py
cad2mise tests/fixtures/out/housing_example.step -o out/housing_example
cad2mise tests/fixtures/out/motor_bracket.step  -o out/motor_bracket
```

第一条用 CadQuery 生成三个答案已知的 STEP 装配体，放在 `tests/fixtures/out/`。后两条对其中两个生成计划。箱体例子的输出：

```text
9 parts -> 9 items: 5 fastener, 3 made, 1 purchased
   1. Place housing as the base.
   2. Fit bearing.  [after [1]]
   3. Fit end_cap, then fasten with 4 × ISO 4762 - M3 x 12 (hex key 2.5 mm).  [after [2]]
   4. Fit plate, then fasten with 1 × ISO 4762 - M3 x 10 (hex key 2.5 mm).  [after [1]]
```

方括号里是这一步必须等哪几步完成。第 4 步只依赖第 1 步：铭牌和轴承之间没有先后关系，先装哪个都对。

每个 `out/<名字>/` 里有三个文件，含义见 [0.1 流程总览 §5](pipeline.html#outputs)。

## 4. 在浏览器里查看 {#viewer}

浏览器不允许网页直接读取本地文件，所以要在仓库里起一个本地网页服务器。**新开一个终端窗口**：

```bash
cd ~/Documents/"HIWI work"/cad2mise
python3 -m http.server 8000
```

看到 `Serving HTTP on :: port 8000` 就说明起来了，这个窗口保持开着。然后在浏览器打开：

- 箱体例子：<http://localhost:8000/viewer/?dir=../out/housing_example/>
- 电机支架：<http://localhost:8000/viewer/?dir=../out/motor_bracket/>

| 操作 | 方法 |
| --- | --- |
| 切换步骤 | 方向键 ← / →，或右上角的按钮和滑块 |
| 旋转、平移、缩放 | 左键拖动、右键拖动、滚轮 |
| 只看已装部分 | 取消勾选“显示未装的零件” |
| 中英文 | 右上角 EN / 中 |

手册里也嵌了同一个播放器：[0.1 流程总览 §5](pipeline.html#outputs) 是箱体例子，[夹爪测试 §2](gripper-findings.html#symptoms) 是夹爪。手册页面要通过网址或本地网页服务器打开，播放器才能读到模型；直接双击 `site/index.html` 时，这两个播放器会提示打不开。

颜色：橙色是当前步骤，灰蓝是自制件，浅黄是外购件，深灰是紧固件，半透明是还没装的零件。用完在服务器窗口按 `Ctrl + C` 关掉。

## 5. 在夹爪上运行 {#gripper}

```bash
mkdir -p local
cp ../Remibot/kitchen_arm_ws/sim/cad/remibot_simplified_with_gripper.step local/
cad2mise local/remibot_simplified_with_gripper.step -o local/out --config eval/gripper/config.yaml
cad2mise-eval local/out eval/gripper/reference.yaml
cad2mise-check local/remibot_simplified_with_gripper.step --config eval/gripper/config.yaml \
    --plan local/out/assembly_plan.json
```

第一条生成计划和关系图，第二条把计划和标准答案对比，打印先后关系违反、悬空步数等指标，第三条逐步检查这份计划能不能真的装出来（[检查器](checker.html)）。先 `pip install embreex` 会快很多。`--config` 读入项目配置 `eval/gripper/config.yaml`，它等价于下面这些参数，另外还带着胶粘、舵机输出这类几何看不出来的连接：

```bash
cad2mise local/remibot_simplified_with_gripper.step -o local/out \
    --only "*Gripper_New:1/*" --unit "*Servo:1/*" --unit "*MGN7*" --base "零部件1"
```

| 参数 | 作用 |
| --- | --- |
| `--only` | 只保留匹配的零件，这里是夹爪子装配体 |
| `--unit`（可重复） | 匹配且互相接触的零件合成一个外购单元：舵机；导轨连同滑块 |
| `--base` | 指定基件，这里是舵机座 `零部件1` |

`local/` 在 `.gitignore` 里，放进去的 STEP 不会被提交。大约一分半钟后输出各类连接的数量、27 步和 5 条警告，然后打开 <http://localhost:8000/viewer/?dir=../local/out/>。这份结果里有不少明显不合理的地方，逐条分析见[夹爪测试](gripper-findings.html)。

## 6. 修改这份手册 {#wiki}

手册网址：<https://peiyuwang1018.github.io/cad2mise/>。源文件在 `main` 分支的 `wiki/`，网页发布在 `gh-pages` 分支。

| 文件 | 内容 |
| --- | --- |
| `wiki/pages/*.md` | 每一页的正文，开头是标题、分区、侧栏顺序等信息 |
| `wiki/data/labels.yml`、`icons.yml` | 界面文字、分区名称、每页的图标 |
| `wiki/templates/page.html` | 页面模板 |
| `wiki/assets/` | 样式、脚本、图片 |
| `tools/build_wiki.py` | 把上面的文件生成为网页，输出到 `site/` |
| `tools/publish_wiki.sh` | 生成网页，并把它作为一个新提交放到 `gh-pages` 分支 |

本地预览：

```bash
pip install jinja2 markdown pygments pyyaml    # 第一次需要
python tools/build_wiki.py
open site/index.html
```

`site/` 在 `.gitignore` 里，不会提交到 `main`。页面只用相对链接，直接双击打开就能看；但嵌入的 3D 播放器需要网页服务器：`python -m http.server -d site 8001`，然后打开 <http://localhost:8001/>。

发布：

```bash
git add wiki tools && git commit -m "Handbook: ..."   # 先提交源文件
tools/publish_wiki.sh                                 # 生成网页，提交到 gh-pages
git push origin main gh-pages
```

`publish_wiki.sh` 不会切换分支，也不会动你正在改的文件：它把 `site/` 的内容直接写成 `gh-pages` 上的一个新提交。推送后一两分钟，网页就会更新。
