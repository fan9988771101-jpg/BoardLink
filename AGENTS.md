# BoardLink 全局工程与 Git 开发提交规范

> 本文件为 **BoardLink** 仓库的强制开发规则，所有协作者与 AI Agent（Antigravity、DSH 等）在后续全部迭代中必须严格遵守。

---

## 1. 密钥与缓存隔离（安全红线）

- 每次执行 `git add` / `git commit` 前，必须检查 `git status` 与 `.gitignore`。
- `.gitignore` 必须持续排除：`.env`、`.env.*`、任何 API Key / 密钥配置文件（如 `secrets.*`、`*.key`、`*api_key*`、`*.local.yaml`、`*.local.json`）、`.venv/`、`__pycache__/`、`.pytest_cache/`、临时输出目录（`outputs/`、`tmp/`）及本地日志文件（`*.log`）。
- **严禁将任何 API Key、令牌、个人隐私信息或本地虚拟环境推送至公开仓库**。

## 2. 小步高频提交

- 本项目需保留真实、连续、可追溯的持续开发记录。
- 每完成一个独立子任务（例如：摸底文档完成、单个核心模块写通、单个测试案例构建、一组单元测试补齐），立即执行一次 `git add` → `git commit` → `git push`。
- 禁止攒到整个大阶段结束才一次性上传成品。

## 3. 先验证、后提交

- 凡涉及代码或配置改动，提交前**必须先运行对应的单元测试（如 `pytest -v`）或 CLI 验证命令**（如 `boardlink doctor` / `boardlink dump`），确认全部通过后再提交推送，确保 `main` 分支始终处于可运行状态。

## 4. 标准 Commit Message

- 统一采用 **`type(scope): 简明中文说明`** 格式，提交类型精简统一使用 **`feat`** / **`test`** / **`docs`** 三类即可，一句话说清改了什么：
  - `docs(schema): 记录真实 eprj3 字段与 CLI 能力`
  - `docs(rules): 新增全局 Git 开发与提交规范`
  - `feat(parser): 实现接插件解析器`
  - `feat(geometry): 实现双排针面对面刚体投影映射`
  - `test(parser): 补充真实样本解析单元测试`

## 5. 里程碑同步打勾

- 每当一个完整的 Milestone（如 M1、M2、M3、M4、M5）验收通过时，同步更新 `README.md` 进度表，将对应项的 `- [ ]` 改为 `- [x]`（并按需同步更新 `docs/ACCEPTANCE.md` 状态），随本次提交一并推送。

## 6. 推送后汇报

- 每次完成 `git push` 后，向用户简要汇报：
  1. 本次 Commit Hash 与 Commit Message；
  2. 涉及新增/改动的文件列表；
  3. 测试与验证命令的通过情况；
- 汇报后暂停并等待下一步指令。
