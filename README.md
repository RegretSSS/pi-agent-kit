# pi-agent-kit

把 [pi](https://github.com/earendil-works/pi-coding-agent) 变成可长期生产使用的编码 agent:跨会话记忆、后台任务、上下文治理、机械可验证的工程纪律,一条命令部署。

## 采用的手段与措施

- **问题即 lint**:每个踩过的坑固化成一条机械规则(一规则一文件:结构约定 → pattern 源码扫描,行为语义 → behavioral 加载真模块重放原始失败输入),`pytest + run-lints.sh` 双 gate 全绿才允许提交
- **memory 系统**:`node:sqlite` FTS5 trigram 中文全文检索、双桶 scoped(项目桶按 cwd 映射不进仓/全局桶)、查重闸(规则腔分流到 lints)、增量更新(append 段落/命名小节替换,围栏感知)、项目全量+全局分层索引注入、trigram 自动召回(recall 消息,会话内不重复,compact 后重注入)
- **tasks 后台任务**:append-only journal 单一真相、跨会话状态增量重放、pid 复用防护(`/proc` starttime)、owner 必收通知
- **todo**:待办清单,同时刻仅一个 in_progress;done 只留最近 3 条、pending 只留最近 40 条,更旧的自动沉降,完成数是累计值;每条是一行能被标 done 的动作,不是日志;状态逐操作增量落盘(一次操作一条,不再整表重写),旧的整表快照仍可读
- **task-prune**:任务级上下文剪裁——todo 任务标 done 后,下一次任务开工或登记时把它的过程条目(从 in_progress 调用到 done 结果)从模型视图里确定性剪掉(不调模型;最小净回收 3 万 token,相邻小任务串联凑门槛),换成一条滚动的「任务边界保留段」(任务名、一句完成描述、原始区间、变更清单);产物型调用(write/edit/写盘 bash)及其结果保留,非产物结果置换为占位,用户消息一律不动,原始条目留在会话文件里;todo 的 `done` 在本扩展在场时要求 `completion`(一句话结论,`todo.requireCompletion` 可改);`taskPrune.*` 可调阈值与开关,`/prune` 看暗账(D49;设计见 `docs/task-prune-plan.md`)
- **compact 闭环**:模型在自然工作边界自主发起压缩(摘要强制携带 `<fold-index>` 索引头,单活代际链,蒸馏并集),压缩完成自动注入 `[compact 完成]` 续作唤醒词(按 fold-index 重定位,willRetry 时不扰)
- **context-gauge 自主运行监控**:工具结果按需附加水位+时钟行(5min 时间档/5% 水位档/30% 提示 50% 催压缩/50% 后每工具直报);`setDDL` 设期限后时钟段换成「已过/剩余」(收尾窗每个工具结果都报);不再自绘 TUI 状态栏,pi 原生 footer 够用——频控对齐 CC gauge_hook
- **pi-guard**:每条 bash 命令跑在各自的 cgroup scope 里(slice 聚合内存硬顶、禁 swap),对失控的临时脚本判型——空转热循环即停、附证据并删掉它的输出转存件,无界累积被内核终止时在回执里说明,合法大内存与缓慢增长只标注不动;systemd 不可用时降级为仅观测
- **quiet-tui**:工具调用折叠成单行(自写;同一实测台 101 行 → 18 行),codemode 也收(脚本首行 + 嵌套调用进度一行),思考+工具循环收成一行概览(`▸ 思考 ×N · 工具 ×M · 时长`),点击展开,展开的思考段点正文行收起,Ctrl+T 显示全部思考时回到单行(D37);鼠标点遍每一行都命中所属行、不抛(D38);正文是分界、同一段正文只封口一次,其后的调用并进同一组(D40);概览语言跟用户提问走(中文「思考 ×N · 工具 ×M」/英文 `Thinking ×N · Tools ×M`,`quietTui.language` 可强制,D41);Ctrl+O 展开时委托回 pi 原渲染器;只改显示,不改 schema、模型可见结果不变
- **thinking-effort**:anthropic 预算模式下 pi 把 max/xhigh 折成 high(预算 16384);模型自己声明了这两档的 effort 映射时,改发 `adaptive` + `output_config.effort`(D39;magpie 的 GLM 选 max 就记成 max,不再记成 high)
- **session-trim**:pi 把整份会话历史攥在内存里(aicontest 508MB 的会话常驻 1.3GB,上下文其实只有压缩后的 0.5MB);加载完、每次压缩与导航后就把内存里的条目裁到最近 3 次压缩,窗口外的条目只留骨架,正文在首次访问时从会话文件读回——底栏统计、`/tree`、`/fork` 仍是全量;文件不动,裁后主动触发 GC(实测 141MB 的会话 272MB → 149MB,整份读一遍后自动回落)(D42、D44)
- **两个拦截扩展**:`no-long-sleep`——会话内 `sleep` 折算超过 100 秒即拦,指向 `task_create`/定时任务;`no-rogue-background`——`nohup`/`setsid`/`disown`/结尾 `&` 的后台化即拦,不允许后台跑完不通报的任务
- **后台工具统一(D25)**:task_create + bg_list / bg_status / bg_log / bg_stop / bg_schedule——命令任务、子代理、workflow run、定时任务一套句柄(12 个工具收到 6 个);子代理与 workflow 走 pi-subagents kit 分支的 RPC 通道,不可达时回落本机 journal
- **AGENTS.md 管理节部署**:CommonMark 围栏感知的节级替换,幂等,节外用户内容原样保留
- **codemode 选取决策树**:≥3 轮工具往返的目标编译成脚本,中间态留在脚本内只 return 结论
- **七轮对抗性审计**:21 项确认缺陷全部修复并钉回归(含 6 次"修复引入回归"由轻量回归轮抓出),详见 `DECISIONS.md`

## 配合使用的项目

- [pi](https://github.com/earendil-works/pi-coding-agent) — 宿主编码 agent
- [@tintinweb/pi-subagents](https://github.com/tintinweb/pi-subagents) — subagent 与 SubagentWorkflow 编排;后台工具统一依赖它 kit 分支的补丁(D24),没有补丁时回落本机 journal
- 模型侧:任意 Anthropic/OpenAI 兼容端点(生产实测 GLM 系列)

## 安装

一条命令(克隆到 `~/.pi-agent-kit` 并部署):

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/RegretSSS/pi-agent-kit/master/quick-install.sh)
```

等价手动方式:

```bash
git clone https://github.com/RegretSSS/pi-agent-kit ~/.pi-agent-kit
~/.pi-agent-kit/deploy.sh
```

部署内容:`~/.agents/AGENTS.md` 管理节、`extensions/` 下的全部扩展(名单见「结构」)、`~/.agents/skills/` 下的 queue-watch 与 subagent-workflows、pi-subagents 的 kit 补丁同步;装有 Claude Code 的机器自动同步 MCP server 配置。重启 pi 生效。

可选:在你的项目仓启用提交 gate(双钩子:lint gate + 拒绝 AI 署名):

```bash
~/.pi-agent-kit/scripts/enable-gate.sh /path/to/your-repo
```

## 结构

```
agents-md/    AGENTS.md 管理节版本化真相
extensions/   pi 扩展(compact-tool / context-gauge / memory / no-long-sleep / no-rogue-background / pi-guard / quiet-tui / session-trim / task-prune / tasks / thinking-effort / todo)
lints/        机械规则(一规则一文件,run-lints.sh 自动发现)
package.json / tsconfig.json   类型检查(devDependency typescript;lints/extension_types_check.py 对已装 pi 的声明跑 tsc,D30)
scripts/      run-lints / enable-gate / sync-mcp / sync-subagents-kit,另有一次性的记忆迁移工具
skills/       queue-watch / subagent-workflows
tests/        pytest(pytest 驱动 node 直载 TS 模块;每条 lint 的反向用例也在这里)
DECISIONS.md  全部选型决策与接受边界
```
